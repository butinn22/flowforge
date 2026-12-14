"""Agent-facing tools: build, validate, run and visualize FlowForge chains."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from . import chat, diagram, engine, store
from .contracts import ContractError
from .model import FlowError, available_command, normalize_flow, template


def _settings() -> dict:
    try:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly() or {}
    except Exception:
        return {}
    entry = ((config.get("plugins") or {}).get("entries") or {}).get("flowforge") or {}
    return entry.get("settings") or entry.get("config") or {}


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1)


def _error(message: str) -> str:
    return _json({"ok": False, "error": message})


def _load_flow(flow_id: str = "", flow: Any = None) -> dict:
    if isinstance(flow, dict) and flow.get("nodes"):
        return normalize_flow(flow)
    if flow_id:
        stored = store.get_flow(flow_id)
        if stored:
            return normalize_flow(stored)
    raise FlowError("Не найдена цепочка: передайте flow или существующий flow_id")


def tool_list(args: dict[str, Any], **_: Any) -> str:
    return _json({"ok": True, "flows": store.list_flows(summary=True),
                  "runs": store.list_runs(10)})


def tool_get(args: dict[str, Any], **_: Any) -> str:
    flow_id = str(args.get("flow_id") or "")
    if flow_id in ("", "template"):
        return _json({"ok": True, "flow": template(str(args.get("kind") or "branch")),
                      "note": "Шаблон — сохраните его через flow_save, чтобы получить id."})
    flow = store.get_flow(flow_id)
    if not flow:
        return _error(f"Цепочка «{flow_id}» не найдена")
    return _json({"ok": True, "flow": flow})


def tool_validate(args: dict[str, Any], **_: Any) -> str:
    try:
        target = args.get("flow") if isinstance(args.get("flow"), dict) else None
        flow = _load_flow(str(args.get("flow_id") or ""), target)
        return _json({"ok": True, "order": flow["order"], "start": flow["start"],
                      "nodes": len(flow["nodes"]), "edges": len(flow["edges"])})
    except (FlowError, ContractError) as error:
        return _json({"ok": False, "issues": [str(error)]})


def tool_save(args: dict[str, Any], **_: Any) -> str:
    try:
        body = args.get("flow")
        if not isinstance(body, dict):
            return _error("flow обязателен (объект pipeline)")
        body = dict(body)
        if not body.get("command"):
            body["command"] = available_command(body.get("name") or "pipeline",
                                                store.commands(str(body.get("id") or "")))
        flow = normalize_flow(body)
        if flow["command"] and flow["command"] in store.commands(flow.get("id") or ""):
            return _error(f"Команда @flow/{flow['command']} уже занята другой цепочкой")
        saved = store.save_flow(flow)
        return _json({"ok": True, "id": saved["id"], "command": saved["command"],
                      "command_hint": f"@flow/{saved['command']}" if saved.get("command") else "",
                      "flow": saved})
    except (FlowError, ContractError) as error:
        return _error(str(error))


def _view(run, full=False):
    data = {k:v for k,v in run.items() if k not in ("snapshot","worker","pid","processStart")}
    if not full:
        for key in ("incoming","input","requirements"):
            data.pop(key,None)
        data["steps"] = [{k:v for k,v in step.items() if k not in ("input","output","prompt","text")}
                         for step in run["steps"]]
    return data


def tool_run(args: dict[str, Any], session_id="", conversation_id="", **_: Any) -> str:
    try:
        flow = _load_flow(str(args.get("flow_id") or ""), args.get("flow"))
        settings = _settings()
        run = engine.start_run(
            flow, str(args.get("input") or ""),
            cwd=chat.workspace(settings),
            step_timeout=int(settings.get("step_timeout_seconds") or engine.DEFAULT_TIMEOUT),
            max_turns=int(settings.get("max_turns") or engine.MAX_TURNS),
        )
        chat.bind(run, chat.session_ids(session_id, conversation_id))
        run = chat.follow(run, args)
        return _json({"ok": run.get("status") != "failed", "run": _view(run),
                      "hint": "Прогон идёт в фоне: flow_runs с run_id — статус, "
                              "flow_resume — ответ на шаг USER ENTER."})
    except (FlowError, ContractError) as error:
        return _error(str(error))


def tool_resume(args: dict[str, Any], **_: Any) -> str:
    try:
        answer = args.get("answer")
        if isinstance(answer, str) and answer.strip().startswith("{"):
            try:
                answer = json.loads(answer)
            except ValueError:
                answer = {"text": answer}
        rid = str(args.get("run_id") or "")
        current = engine.get_run(rid)
        pending = (current or {}).get("pending") or {}
        if not pending:
            return _error("Прогон не ждёт ввода")
        if pending.get("mode") == "permission":
            return _error("Разрешение даёт пользователь в карточке чата или через /flow approve " + rid +
                          ". Для показа вопроса используйте flow_runs с follow=true.")
        # Pin the inspected question even for legacy callers that omit step_index.
        index = args.get("step_index")
        run = engine.resume_run(rid, answer, step_index=pending["stepIndex"] if index is None else index)
        run = chat.follow(run, args)
        return _json({"ok": run.get("status") != "failed", "run": _view(run)})
    except (FlowError, ContractError) as error:
        return _error(str(error))


def tool_runs(args: dict[str, Any], **_: Any) -> str:
    run_id = str(args.get("run_id") or "")
    if run_id:
        run = engine.get_run(run_id)
        if not run:
            return _error("Прогон не найден")
        if args.get("follow"):
            run = chat.follow(run, args)
        return _json({"ok": True, "run": _view(run, full=args.get("full", True))})
    return _json({"ok": True, "runs": store.list_runs(int(args.get("limit") or 20))})


def tool_control(args, **_):
    try:
        rid = str(args.get("run_id") or "")
        if args.get("action") == "cancel":
            if not engine.cancel_run(rid):
                return _error("Нет активного прогона")
            run = engine.get_run(rid)
        elif args.get("action") == "retry":
            run = engine.retry_run(rid)
        else:
            return _error("Нужна команда cancel или retry")
        return _json({"ok": run["status"] != "failed", "run": _view(run)})
    except FlowError as error:
        return _error(str(error))


def tool_diagram(args: dict[str, Any], **_: Any) -> str:
    try:
        flow = _load_flow(str(args.get("flow_id") or ""), args.get("flow"))
        if flow.get("id") is None:
            flow["id"] = "draft"
        run = store.load_run(str(args.get("run_id") or "")) if args.get("run_id") else None
        flow = (run or {}).get("snapshot") or flow
        folder = store.data_dir() / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{flow.get('id', 'draft')}.html"
        path.write_text(diagram.html_page(flow, run), encoding="utf-8")
        return _json({"ok": True, "path": str(path), "media": f"MEDIA:{path}",
                      "nodes": len(flow["nodes"]), "edges": len(flow["edges"])})
    except (FlowError, ContractError) as error:
        return _error(str(error))


TOOLS: dict[str, tuple[Callable[..., str], str, dict, list]] = {
    "flow_control": (
        tool_control, "Cancel an active run or explicitly retry a failed step. Retry can repeat side effects.",
        {"run_id":{"type":"string"}, "action":{"type":"string","enum":["cancel","retry"]}},
        ["run_id","action"],
    ),
    "flow_list": (
        tool_list,
        "List FlowForge chains and the most recent pipeline runs (id, name, @flow/command, status).",
        {}, [],
    ),
    "flow_get": (
        tool_get,
        "Read one FlowForge chain as a full pipeline document (nodes, ports, contracts, edges), "
        "or the starter template when flow_id is omitted/'template'.",
        {"flow_id": {"type": "string", "description": "Chain id or its @flow/ command. Omit for the template."},
         "kind": {"type": "string", "enum": ["branch", "blank"], "description": "Template kind (default branch)."}},
        [],
    ),
    "flow_validate": (
        tool_validate,
        "Validate a chain document without saving: topology, contracts, ports, routes, reachability.",
        {"flow_id": {"type": "string", "description": "Chain id to validate"},
         "flow": {"type": "object", "description": "Inline chain document to validate instead of a stored one"}},
        [],
    ),
    "flow_save": (
        tool_save,
        "Validate and save a chain document. Returns the chain id and its @flow/<command> chat command. "
        "Omit id to create, pass id to update.",
        {"flow": {"type": "object", "description": "Pipeline document: {version:2,name,command,nodes,edges}"}},
        ["flow"],
    ),
    "flow_run": (
        tool_run,
        "Run @flow/<command> from ordinary chat. Pass the original task as input. Omit wait_seconds "
        "for native progress, clarification and confirmation cards. Each block runs a Hermes agent "
        "with its JSON Input, validates the <output> block against the block contract, then routes by "
        "conditions. Returns compact status. Use flow_runs for full outputs. On waiting, ask the user before flow_resume.",
        {"flow_id": {"type": "string", "description": "Chain id or @flow/command"},
         "flow": {"type": "object", "description": "Inline chain document to run instead of a stored one"},
         "input": {"type": "string", "description": "User input: text, or a JSON object string for typed contracts"},
         "interactive": {"type":"boolean","description":"Native Hermes questions, default true when interactive"},
         "wait_seconds": {"type": "number", "description": "Max 900, 0 for background. Omit for interactive runs."}},
        [],
    ),
    "flow_resume": (
        tool_resume,
        "Answer a paused USER ENTER block (comment or approval) and continue the run. "
        "Approval answers are {\"approved\": true|false, \"comment\": \"...\"}.",
        {"run_id": {"type": "string", "description": "Run id returned by flow_run"},
         "step_index": {"type":"integer","description":"pending.stepIndex to reject stale replies"},
         "wait_seconds": {"type":"number","description":"Seconds to wait, default 10"},
         "answer": {"type": "object", "description": "The block's Output: {\"approved\": true, \"comment\": \"...\"} or any object"}},
        ["run_id", "answer"],
    ),
    "flow_runs": (
        tool_runs,
        "Read a run's live log (pass run_id) or list recent runs.",
        {"run_id": {"type": "string", "description": "Run id for the full step log"},
         "follow": {"type":"boolean","description":"Reattach with live status and native user questions"},
         "full": {"type":"boolean","description":"Set false for compact status without raw agent replies"},
         "limit": {"type": "integer", "description": "How many recent runs to list (default 20)"}},
        [],
    ),
    "flow_diagram": (
        tool_diagram,
        "Render a chain (optionally with one run's trace) to a standalone dark HTML artifact. "
        "Returns a MEDIA: line you can show in chat.",
        {"flow_id": {"type": "string", "description": "Chain id or @flow/command"},
         "flow": {"type": "object", "description": "Inline chain document instead of a stored one"},
         "run_id": {"type": "string", "description": "Optional run id to overlay visited blocks and routes"}},
        [],
    ),
}


# ── in-session slash command ───────────────────────────────────────────────

_SLASH_HELP = (
    "FlowForge\n"
    "  /flow                        — список цепочек и последних прогонов\n"
    "  /flow run <имя|@flow/x> <вход> — запустить цепочку (идёт в фоне)\n"
    "  /flow show <имя>             — шаги и маршруты цепочки\n"
    "  /flow status <id>           — шаги и результат\n"
    "  /flow answer <id> <текст>   — ответить на вопрос\n"
    "  /flow approve|revise <id> [комментарий] — согласование\n"
    "  /flow cancel|retry <id>     — отменить или повторить шаг\n"
    "  /flow runs                   — последние прогоны"
)


def slash_command(raw: str, *, session_id="", source=None, **_context) -> str:
    """``/flow …`` — the chat twin of ``@flow/<command>`` from the source module."""
    parts = (raw or "").split()
    action = parts[0].lower() if parts else ""
    argument = parts[1] if len(parts) > 1 else ""
    if action in ("", "list"):
        flows = store.list_flows(summary=True)
        if not flows:
            return _SLASH_HELP
        lines = [f"{flow['name']} · @flow/{flow['command'] or '—'} · "
                 f"{flow['nodes']} блоков, {flow['edges']} связей" for flow in flows]
        runs = store.list_runs(3)
        if runs:
            lines += ["", "Последние прогоны:"] + [
                f"  {run['flowName']} — {run['status']} ({run['id']})" for run in runs]
        return "\n".join(lines)
    if action == "runs":
        runs = store.list_runs(int(argument or 10) if argument.isdigit() else 10)
        if not runs:
            return "Прогонов пока нет."
        return "\n".join(f"{run['startedAt']} · {run['flowName']} · {run['status']} · "
                         f"{run['steps']} шагов · {run['id']}" for run in runs)
    if action == "show":
        flow = store.get_flow(argument)
        if not flow:
            return f"Цепочка «{argument}» не найдена."
        rows = [f"Цепочка «{flow['name']}» (@flow/{flow.get('command') or '—'})"]
        for step, node_id in enumerate(flow.get("order") or [], 1):
            node = next((item for item in flow["nodes"] if item["id"] == node_id), {})
            rows.append(f"  {step}. {node.get('name')} · {node.get('kind')}"
                        + (f" · бот {node['agentId']}" if node.get("agentId") else ""))
        for edge in flow.get("edges") or []:
            condition = edge.get("condition") or {}
            shown = {"else": "иначе", "exists": f"{condition.get('path')} задано",
                     "eq": f"{condition.get('path')} = {condition.get('value')!r}",
                     "neq": f"{condition.get('path')} ≠ {condition.get('value')!r}"}.get(
                condition.get("op"), "")
            rows.append(f"  {edge['from']} → {edge['to']}"
                        + (f" · {shown}" if shown else "")
                        + (" · возврат" if edge.get("feedback") else ""))
        return "\n".join(rows)
    if action in ("cancel", "retry", "answer", "approve", "revise", "status"):
        message = raw.split(None, 2)[2] if len(parts) > 2 else ""
        try:
            if action == "cancel":
                return "Прогон отменён" if engine.cancel_run(argument) else "Нет активного прогона"
            if action == "retry":
                run = engine.retry_run(argument)
            elif action == "status":
                run = engine.get_run(argument)
                if not run:
                    return "Прогон не найден"
            else:
                answer = ({"answer": message} if action == "answer"
                          else {"approved":action == "approve","comment":message})
                run = engine.resume_run(argument, answer)
            return _describe(run)
        except (ContractError, FlowError) as error:
            return str(error)
    if action == "run":
        if len(parts) < 3:
            return "Введите /flow run <имя> <задача>"
        flow = store.get_flow(argument)
        if not flow:
            return f"Цепочка «{argument}» не найдена. /flow — список."
        text = raw.split(None, 2)[2] if len(raw.split(None, 2)) > 2 else ""
        settings = _settings()
        try:
            run = engine.start_run(
                normalize_flow(flow), text,
                cwd=chat.workspace(settings),
                step_timeout=int(settings.get("step_timeout_seconds") or engine.DEFAULT_TIMEOUT),
                max_turns=int(settings.get("max_turns") or engine.MAX_TURNS),
                budget=0.0,
            )
            chat.bind(run, chat.session_ids(session_id, source=source))
        except (FlowError, ContractError) as error:
            return f"Не удалось запустить: {error}"
        if run["status"] == "running":
            return f"Запущен прогон {run['id']} · {run['flowName']}\n/flow status {run['id']}"
        return _describe(run)
    return _SLASH_HELP


def _describe(run):
    lines = [f"Прогон {run['id']} · {run['status']}"]
    for step in run.get("steps") or []:
        route = (step.get("route") or {}).get("to")
        lines.append(f"  {step['index']}. {step['node']} — {step['status']}"
                     + (f" → {route}" if route else ""))
    if run.get("pending"):
        lines.append(f"Ждёт ответа: {run['pending']['node']} — {run['pending']['prompt']}")
        pending = run["pending"]
        data = pending.get("input") or {}
        lines.append(str(data.get("questions") or data.get("result") or data.get("plan") or "")[:3000])
        actions = {"approval":["approve","revise"],"permission":["approve","cancel"]}.get(pending["mode"],["answer"])
        lines.extend(f"/flow {action} {run['id']} …" for action in actions)
    elif run["status"] == "running":
        lines.append(f"/flow status {run['id']}")
    if run.get("result"):
        result = run["result"]
        lines.append("Итог: " + str(result.get("answer") or json.dumps(result, ensure_ascii=False))[:3500])
    if run.get("error"):
        lines.append("Ошибка: " + run["error"])
    return "\n".join(lines)

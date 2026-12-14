"""Session-local links and native interactive Hermes tool progress."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import engine, store
from .model import FlowError


def workspace(settings):
    configured = settings.get("agent_cwd")
    if configured:
        return str(configured)
    try:
        from agent.runtime_cwd import scoped_session_cwd
        cwd = scoped_session_cwd()
        if cwd and Path(cwd).is_dir():
            return cwd
    except ImportError:
        pass
    return ""


def session_ids(session_id="", conversation_id="", source=None):
    ids = {session_id, conversation_id}
    try:
        from gateway.session_context import bound_session_env
        ids.add(bound_session_env("HERMES_UI_SESSION_ID"))
        if bound_session_env("HERMES_SESSION_PLATFORM") == "local":
            ids.add(bound_session_env("HERMES_SESSION_CHAT_ID"))
    except ImportError:
        pass
    if getattr(getattr(source, "platform", None), "value", None) == "local":
        ids.add(source.chat_id)
    return {i for i in ids if isinstance(i, str) and i.strip()}


def _key(session_id):
    return "chat-" + hashlib.sha256(session_id.encode()).hexdigest()


def linked_ids(session_id):
    if not session_id:
        return []
    path = store.data_dir() / (_key(session_id) + ".json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def bind(run, ids):
    for sid in ids:
        key = _key(sid)
        with store.lock(key):
            entries = [run["id"]] + [i for i in linked_ids(sid) if i != run["id"]]
            store._write_atomic(store.data_dir() / (key + ".json"), entries[:30])


def card(run):
    result = run.get("result") or {}
    fields = ("index", "node", "kind", "status", "model", "resumed", "durationMs", "route")
    steps = [{k: s.get(k) for k in fields} for s in run["steps"]]
    pending = run.get("pending")
    if pending:
        pending = {k:pending.get(k) for k in ("mode","stepIndex","prompt","node","input")}
    return dict(id=run["id"], flowName=run["flowName"], status=run["status"], pending=pending,
                steps=steps, error=run.get("error"), result=result, startedAt=run["startedAt"])


def question(pending):
    data = pending.get("input") or {}
    mode = pending["mode"]
    if mode == "comment":
        return data.get("questions") or pending["prompt"], None
    if mode == "permission":
        body = data.get("plan") or data.get("task") or data.get("text") or data
        choices = ["Оставить на паузе", "Разрешить один раз", "Отменить прогон"]
    else:
        body = data.get("result") or data
        choices = ["Оставить на паузе", "Согласовать", "На доработку"]
    return pending["prompt"] + "\n" + str(body)[:3500], choices


def native_answer(pending, callback):
    from tools.clarify_tool import clarify_tool

    def ask(text, choices=None):
        raw = clarify_tool([dict(question=text, choices=choices)], callback=callback)
        reply = json.loads(raw)
        if reply.get("outcome") != "submitted":
            return ""
        return ((reply.get("responses") or [{}])[0].get("user_response") or "").strip()

    text, choices = question(pending)
    decision = ask("FlowForge · " + pending["node"] + "\n" + text, choices)
    if not decision:
        return None
    if not choices:
        return {"answer":decision}
    if decision == choices[1]:
        return {"approved":True}
    if decision == choices[2]:
        if pending["mode"] == "permission":
            return {"approved":False}
        comment = ask("Что изменить перед повторным согласованием?")
        return {"approved":False,"comment":comment} if comment else None
    return None


def follow(run, args):
    """Use only the caller's live tool bindings. A detached viewer can never grant approval."""
    try:
        from tools.context import current_tool_progress, is_interrupted
        from tools.mcp.elicitation import current_form_asker
        from gateway.session_finite import finite_turn_required
        callback = current_form_asker()
        report = current_tool_progress()
        finite = finite_turn_required()
    except ImportError:
        callback = report = None
        finite = True
    interactive = callback is not None and not finite and args.get("interactive", True)
    budget = float(args.get("wait_seconds", 900 if interactive else 10) or 0)
    if not interactive and not report:
        return engine._wait(run, max(0, min(budget, 900)))
    deadline = time.monotonic() + min(900, budget)
    previous = None
    while run and time.monotonic() < deadline:
        if is_interrupted():
            if run["status"] in ("running", "waiting"):
                engine.cancel_run(run["id"])
            return engine.get_run(run["id"])
        last = run["steps"][-1] if run["steps"] else {}
        marker = len(run["steps"]), run["status"]
        if report and marker != previous:
            label = last.get("node") or run["flowName"]
            report(marker[0], None, f"FlowForge · {run['id']} · {marker[0]} · {label} · {marker[1]}")
        previous = marker
        if run["status"] == "waiting" and interactive:
            pending = run["pending"]
            answer = native_answer(pending, callback)
            if answer is None:
                return engine.get_run(run["id"])
            try:
                run = engine.resume_run(run["id"], answer, step_index=pending["stepIndex"])
            except FlowError:
                current = engine.get_run(run["id"])
                if current.get("pending") == pending:
                    raise
                run = current
            continue
        if run["status"] != "running":
            break
        time.sleep(0.55)
        run = engine.get_run(run["id"])
    return run

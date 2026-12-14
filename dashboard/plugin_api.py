"""FlowForge backend routes, mounted at ``/api/plugins/flowforge/``.

Serves the builder UI (also as one inlined document for the desktop app's sandboxed
frame) and the REST surface the UI talks to.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

logger = logging.getLogger(__name__)

_UI_DIR = (Path(__file__).resolve().parent / "ui").resolve()
_PLUGIN_ROOT = _UI_DIR.parent.parent

if str(_PLUGIN_ROOT.parent) not in sys.path:  # make ``flowforge.core`` importable
    sys.path.insert(0, str(_PLUGIN_ROOT.parent))

from flowforge.core import chat, diagram, engine, store  # noqa: E402
from flowforge.core.contracts import ContractError  # noqa: E402
from flowforge.core.model import FlowError, available_command, normalize_flow, template  # noqa: E402

router = APIRouter()
_STATIC = {"index.html", "app.js", "builder.js", "dialog.js", "styles.css"}
_ASSET = re.compile(r"^[a-z0-9._-]+$", re.IGNORECASE)


def _profile_model(home: Path) -> dict:
    """Model/provider/effort a profile's config.yaml uses (best-effort, read-only)."""
    path = home / "config.yaml"
    out = {"model": "", "provider": "", "effort": ""}
    try:
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
    except Exception:
        return out
    model = data.get("model") or {}
    if isinstance(model, dict):
        out["model"] = str(model.get("default") or model.get("model") or model.get("name") or "")
        out["provider"] = str(model.get("provider") or "")
    elif isinstance(model, str):
        out["model"] = model
    agent = data.get("agent") or {}
    if isinstance(agent, dict):
        out["effort"] = str(agent.get("reasoning_effort") or "")
    return out


def _profiles() -> list[dict]:
    """Every agent (profile) this Hermes home can run: ``hermes -p <id> chat``."""
    home = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))
    rows = [{"id": "default", "name": "default", **_profile_model(home)}]
    folder = home / "profiles"
    if folder.is_dir():
        for child in sorted(folder.iterdir()):
            if child.is_dir() and not child.name.startswith((".", "_")):
                rows.append({"id": child.name, "name": child.name, **_profile_model(child)})
    return rows


def _settings() -> dict:
    try:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly() or {}
    except Exception:
        return {}
    entry = ((config.get("plugins") or {}).get("entries") or {}).get("flowforge") or {}
    return entry.get("settings") or entry.get("config") or {}


def _flow_or_404(flow_id: str) -> dict:
    flow = store.get_flow(flow_id)
    if not flow:
        raise HTTPException(status_code=404, detail="Цепочка не найдена")
    return flow


def _save(body: dict) -> dict:
    flow = dict(body.get("flow") or body)
    if not flow.get("command"):
        flow["command"] = available_command(flow.get("name") or "pipeline",
                                            store.commands(str(flow.get("id") or "")))
    try:
        clean = normalize_flow(flow, allow_dangling=True)
    except (FlowError, ContractError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if clean["command"] and clean["command"] in store.commands(clean.get("id") or ""):
        raise HTTPException(status_code=409, detail=f"Команда @flow/{clean['command']} уже занята")
    try:
        return store.save_flow(clean)
    except FlowError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


# ── flows ──────────────────────────────────────────────────────────────────

@router.get("/health")
def health() -> dict:
    return {"ok": True, "version": "1.1.0", "flows": len(store.list_flows()), "runs": len(store.list_runs(50)),
            "hermes": engine.hermes_executable(), "data": str(store.data_dir())}


@router.get("/agents")
def agents() -> dict:
    return {"profiles": _profiles()}


@router.get("/template")
def template_route(kind: str = Query("branch")) -> dict:
    return {"flow": template("blank" if kind == "blank" else "branch")}


@router.get("/flows")
def flows() -> dict:
    return {"flows": store.list_flows(summary=True), "runs": store.list_runs(10)}


@router.get("/flows/{flow_id}")
def flow_get(flow_id: str) -> dict:
    return {"flow": _flow_or_404(flow_id)}


@router.post("/flows")
def flow_save(payload: dict = Body(...)) -> dict:
    saved = _save(payload)
    return {"flow": saved, "ok": True, "warnings": saved.get("warnings") or []}


@router.delete("/flows/{flow_id}")
def flow_delete(flow_id: str) -> dict:
    if not store.delete_flow(flow_id):
        raise HTTPException(status_code=404, detail="Цепочка не найдена")
    return {"ok": True}


@router.post("/validate")
def flow_validate(payload: dict = Body(...)) -> dict:
    try:
        flow = normalize_flow(dict(payload.get("flow") or payload))
    except (FlowError, ContractError) as error:
        return {"ok": False, "issues": [str(error)]}
    return {"ok": True, "nodes": len(flow["nodes"]), "edges": len(flow["edges"]),
            "order": flow["order"], "start": flow["start"]}


@router.get("/flows/{flow_id}/svg")
def flow_svg(flow_id: str, run: str = Query("")) -> dict:
    flow = _flow_or_404(flow_id)
    trace = store.load_run(run) if run else None
    return {"svg": diagram.svg((trace or {}).get("snapshot") or flow, trace)}


@router.get("/flows/{flow_id}/export")
def flow_export(flow_id: str, run: str = Query("")) -> HTMLResponse:
    flow = _flow_or_404(flow_id)
    trace = store.load_run(run) if run else None
    page = diagram.html_page((trace or {}).get("snapshot") or flow, trace)
    return HTMLResponse(page)


# ── runs ───────────────────────────────────────────────────────────────────

def public_run(run):
    return {k: v for k,v in run.items() if k not in ("snapshot","worker","pid","processStart")}


@router.get("/chat")
def chat_runs(session: str, stored: str = "") -> dict:
    ids = dict.fromkeys(chat.linked_ids(session) + chat.linked_ids(stored))
    rows = [run for rid in ids if (run := engine.get_run(rid))]
    rows.sort(key=lambda r:r["startedAt"],reverse=True)
    visible = [r for r in rows if r["status"] in ("running","waiting") or r is rows[0]]
    return {"runs": [chat.card(run) for run in visible]}


@router.get("/runs")
def runs(limit: int = Query(10), flowId: str = "") -> dict:
    return {"runs": store.list_runs(max(1, min(limit, 100)), flowId)}


@router.get("/runs/{run_id}")
def run_get(run_id: str) -> dict:
    run = engine.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Прогон не найден")
    return {"run": public_run(run)}


@router.post("/runs")
def run_start(payload: dict = Body(...)) -> dict:
    flow_id = str(payload.get("flowId") or "")
    flow = store.get_flow(flow_id)
    if not flow:
        raise HTTPException(status_code=404, detail="Цепочка не найдена")
    try:
        flow = normalize_flow(flow)
    except (FlowError, ContractError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        settings = _settings()
        run = engine.start_run(
            flow, str(payload.get("input") or ""),
            cwd=str(settings.get("agent_cwd") or ""),
            step_timeout=int(settings.get("step_timeout_seconds") or engine.DEFAULT_TIMEOUT),
            max_turns=int(settings.get("max_turns") or engine.MAX_TURNS),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {"run": public_run(run)}


@router.post("/runs/{run_id}/answer")
def run_answer(run_id: str, payload: dict = Body(...)) -> dict:
    if not store.load_run(run_id):
        raise HTTPException(status_code=404, detail="Прогон не найден")
    try:
        answer = payload.get("answer")
        if isinstance(answer, str) and answer.strip().startswith("{"):
            answer = json.loads(answer)
        run = engine.resume_run(run_id, answer, step_index=payload.get("stepIndex"))
        return {"run": public_run(run)}
    except FlowError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/runs/{run_id}/retry")
def run_retry(run_id: str) -> dict:
    try:
        return {"run": public_run(engine.retry_run(run_id))}
    except FlowError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/runs/{run_id}/cancel")
def run_cancel(run_id: str) -> dict:
    engine.cancel_run(run_id)
    run = engine.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Прогон не найден")
    return {"run": public_run(run)}


# ── UI ─────────────────────────────────────────────────────────────────────

def _read(name: str) -> str:
    path = (_UI_DIR / name).resolve()
    if path.parent != _UI_DIR or not path.exists():
        raise HTTPException(status_code=404, detail="Не найдено")
    return path.read_text(encoding="utf-8")


def _bundle() -> str:
    """Inline the ES modules into one plain script (imports stripped, dependency order)."""
    chunks = []
    for name in ("dialog.js", "builder.js", "app.js"):
        source = _read(name)
        source = re.sub(r"^\s*import[^;]*?from\s+'\./[^']+';?\s*$", "", source, flags=re.MULTILINE)
        source = re.sub(r"^export\s*\{[^}]*\};?\s*$", "", source, flags=re.MULTILINE)
        source = re.sub(r"^export\s+(class|function|async function|const|let|var)\s", r"\1 ", source,
                        flags=re.MULTILINE)
        chunks.append(f"/* ── {name} ── */\n{source}")
    return "\n".join(chunks)


@router.get("/document")
def ui_document_json() -> dict:
    """The same self-contained document as ``/ui.html``, wrapped in JSON.

    ``ctx.rest`` in the desktop app only accepts JSON answers, so the sandboxed-frame
    page reads this route instead of fetching HTML.
    """
    page = _ui_document_text()
    return {"html": page, "bytes": len(page.encode("utf-8"))}


@router.get("/ui.html", response_class=PlainTextResponse)
def ui_document() -> PlainTextResponse:
    """Whole UI as one self-contained document (desktop sandboxed frame)."""
    return PlainTextResponse(_ui_document_text(), media_type="text/html; charset=utf-8")


def _ui_document_text() -> str:
    page = _read("index.html")
    page = re.sub(r'<link rel="stylesheet" href="(?:assets/)?styles\.css">',
                  lambda _: f"<style>\n{_read('styles.css')}\n</style>", page)
    page = re.sub(r'<script type="module" src="(?:assets/)?app\.js"></script>',
                  lambda _: '<script>window.__FF_TOKEN__ = "__FF_TOKEN__"</script>\n'
                  + f"<script>\n{_bundle()}\n</script>", page)
    page = page.replace("<head>", '<head>\n<meta name="color-scheme" content="dark">', 1)
    return page


@router.get("/ui", response_class=HTMLResponse)
def ui_page() -> HTMLResponse:
    return HTMLResponse(_read("index.html"))


@router.get("/assets/{name}")
@router.get("/ui/{name}")
def ui_asset(name: str) -> Any:
    if not _ASSET.match(name) or name not in _STATIC:
        raise HTTPException(status_code=404, detail="Не найдено")
    path = (_UI_DIR / name).resolve()
    if not path.exists() or path.parent != _UI_DIR:
        raise HTTPException(status_code=404, detail="Не найдено")
    media = {"html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8",
             "css": "text/css; charset=utf-8"}.get(path.suffix.lstrip("."), "application/octet-stream")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type=media)

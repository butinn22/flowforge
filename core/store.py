"""Durable storage for FlowForge flows and runs (plugin-data/flowforge)."""

from __future__ import annotations

import json
import os
import re
import tempfile
from filelock import FileLock
from .model import FlowError
import time
import uuid
from pathlib import Path
from typing import Any, Optional

_ROOT: Path | None = None  # Explicit data directory in an independent worker.


def lock(key: str):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key):
        raise FlowError("Некорректный ID")
    return FileLock(str(data_dir() / (key + ".lock")), timeout=10)


def data_dir() -> Path:
    if _ROOT is not None:
        return _ROOT
    try:
        from plugins.plugin_storage import plugin_data_dir
        root = plugin_data_dir("flowforge")
    except Exception:
        home = os.environ.get("HERMES_HOME") or str(Path.home() / ".hermes")
        root = Path(home) / "plugin-data" / "flowforge"
    root = Path(root)
    (root / "runs").mkdir(parents=True, exist_ok=True)
    return root


def _flows_file() -> Path:
    return data_dir() / "flows.json"


def _write_atomic(path: Path, payload: Any) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8",
                                     delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
        try:
            json.dump(payload, f, ensure_ascii=False, allow_nan=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        for retry in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if retry == 5:
                    raise
                time.sleep(0.02 * (retry + 1))
    finally:
        tmp.unlink(missing_ok=True)


def _read() -> dict:
    try:
        data = json.loads(_flows_file().read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"version": 1, "flows": []}
    except (OSError, ValueError) as error:
        raise FlowError(f"Не удалось прочитать flows.json: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("flows"), list) or not all(
            isinstance(f, dict) for f in data["flows"]):
        raise FlowError("Некорректная структура flows.json")
    return data


def _write(data: dict) -> None:
    _write_atomic(_flows_file(), data)


def list_flows(summary: bool = False) -> list[dict]:
    flows = [dict(flow) for flow in _read()["flows"]]
    flows.sort(key=lambda flow: flow.get("updatedAt") or "", reverse=True)
    if not summary:
        return flows
    return [{"id": flow.get("id"), "name": flow.get("name"), "command": flow.get("command"),
             "nodes": len(flow.get("nodes") or []), "edges": len(flow.get("edges") or []),
             "updatedAt": flow.get("updatedAt")} for flow in flows]


def get_flow(flow_id: str) -> Optional[dict]:
    flow_id = flow_id.removeprefix("@flow/")
    if not flow_id:
        return None
    for flow in _read()["flows"]:
        if flow.get("id") == flow_id or (flow.get("command") and flow.get("command") == flow_id):
            return dict(flow)
    return None


def save_flow(flow: dict) -> dict:
    with lock("flows"):
        return _save_flow(flow)


def _save_flow(flow: dict) -> dict:
    data = _read()
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    clean = dict(flow)
    existing = None
    if clean.get("id"):
        existing = next((item for item in data["flows"] if item.get("id") == clean["id"]), None)
    if clean.get("command") and any(item is not existing and item.get("command") == clean["command"]
                                    for item in data["flows"]):
        raise FlowError("Команда уже занята другой цепочкой")
    if existing is not None:
        clean["id"] = existing["id"]
        clean["createdAt"] = existing.get("createdAt", now)
    else:
        clean["id"] = clean.get("id") or uuid.uuid4().hex[:12]
        clean["createdAt"] = now
    clean["updatedAt"] = now
    flows = [item for item in data["flows"] if item.get("id") != clean["id"]]
    flows.insert(0, clean)
    _write({**data, "flows": flows})
    return clean


def delete_flow(flow_id: str) -> bool:
    with lock("flows"):
        return _delete_flow(flow_id)


def _delete_flow(flow_id: str) -> bool:
    data = _read()
    flows = [flow for flow in data["flows"] if flow.get("id") != flow_id]
    if len(flows) == len(data["flows"]):
        return False
    _write({**data, "flows": flows})
    return True


def commands(exclude_id: str = "") -> list[str]:
    return [flow.get("command") for flow in _read()["flows"]
            if flow.get("command") and flow.get("id") != exclude_id]


# ── runs ────────────────────────────────────────────────────────────────────

def save_run(run: dict) -> dict:
    run = dict(run)
    run["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    _write_atomic(data_dir() / "runs" / f"{run['id']}.json", run)
    return run


def load_run(run_id: str) -> Optional[dict]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        return None
    path = data_dir() / "runs" / f"{run_id}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_runs(limit: int = 20, flow_id: str = "") -> list[dict]:
    folder = data_dir() / "runs"
    rows = []
    for path in folder.glob("*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if flow_id and row.get("flowId") != flow_id:
            continue
        rows.append({"id": row.get("id"), "flowId": row.get("flowId"), "flowName": row.get("flowName"),
                     "status": row.get("status"), "startedAt": row.get("startedAt"),
                     "finishedAt": row.get("finishedAt"), "steps": len(row.get("steps") or []),
                     "error": row.get("error")})
    rows.sort(key=lambda row: row.get("startedAt") or "", reverse=True)
    return rows[:limit]

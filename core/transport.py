"""One-shot Hermes CLI transport. Only the terminal stream result is a reply."""
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import time
from pathlib import Path

from .model import FlowError


def hermes_executable():
    if os.environ.get("HERMES_BIN"):
        return os.environ["HERMES_BIN"]
    home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
    for folder in (home, home.parent.parent, home.parent):
        path = folder / "bin" / ("hermes.exe" if os.name == "nt" else "hermes")
        if path.is_file():
            return str(path)
    return shutil.which("hermes") or "hermes"


def hermes_command():
    exe = hermes_executable()
    if Path(exe).is_file():
        return [exe]
    return [s.strip('"') for s in shlex.split(exe, posix=os.name != "nt")]


def _child_env():
    env = dict(os.environ)
    for k in list(env):
        if k.startswith(("HERMES_SESSION_", "HERMES_PARENT_", "HERMES_TURN_", "HERMES_KANBAN_",
                         "HERMES_GATEWAY_", "HERMES_DASHBOARD_")) or k in (
                "HERMES_PROFILE", "HERMES_RESUME", "TERMINAL_CWD", "HERMES_YOLO"):
            del env[k]
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", FLOWFORGE_CHILD="1")
    return env


def _stop(proc):
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"),
                            "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=5)


def _error(text):
    tail = " ".join(str(text).splitlines()[-4:])[-800:]
    return re.sub(r"(?i)(?:bearer\s+|sk-|(?:token|key|secret)\s*[:=]\s*)[^\s,]+", "[скрыто]", tail)


def account_usage(step, previous):
    """Resident sessions can report cumulative usage, restored sessions only this turn."""
    raw = step.get("tokens") or {}
    before = previous.get("sessionTokens", previous.get("tokens")) or {}
    step["reportedTokens"] = raw
    step["tokenSource"] = "unverified"
    step["tokens"] = {}
    home = os.environ.get("HERMES_HOME")
    if not home or not before or not raw:
        return
    root = Path(home)
    profile = step.get("profile") or "default"
    if profile != "default":
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", profile):
            return
        root = root / "profiles" / profile
    try:
        db = sqlite3.connect((root / "state.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)
        try:
            row = db.execute("SELECT input_tokens,output_tokens,cache_read_tokens,cache_write_tokens "
                             "FROM sessions WHERE id=?", (step["sessionId"],)).fetchone()
        finally:
            db.close()
    except (OSError, sqlite3.Error):
        return
    if not row or not all(isinstance(n, int) and n >= 0 for n in row):
        return
    uncached, output, read, write = row
    prompt = uncached + read + write
    totals = dict(input=prompt, output=output, cache_read=read, cache_write=write, total=prompt+output)
    if not all(isinstance(before.get(k), int) and before[k] <= v for k,v in totals.items()):
        return
    delta = {k:v - before[k] for k,v in totals.items()}
    if not delta["total"] or delta["cache_read"] + delta["cache_write"] > delta["input"]:
        return
    for source, expected in (("turn", delta), ("cumulative", totals)):
        if all(raw.get(k) == v for k, v in expected.items()):
            step.update(tokens=delta, sessionTokens=totals, tokenSource=source)
            return


def call(node, prompt, cwd, timeout, max_turns, cancelled, resume=""):
    argv = hermes_command()
    if node.get("agentId") and node["agentId"] != "default":
        argv += ["-p", node["agentId"]]
    argv += ["chat", "--query-file", "-", "--oneshot", "--format", "stream-json", "-Q"]
    if resume:
        # The gateway pins model, policy, tools and cwd to the original session.
        argv += ["--resume", resume]
    else:
        argv += ["--max-turns", str(max_turns)]
        if node.get("isolated"):
            argv.append("--ignore-rules")
        if node.get("toolsets"):
            argv += ["-t", node["toolsets"]]
        if node.get("modelId"):
            argv += ["-m", node["modelId"], "--provider", node.get("provider") or "auto"]
        if node.get("effort"):
            argv += ["--reasoning", node["effort"]]
    label = f"Блок «{node['name']}»"
    if cancelled():
        raise FlowError("Прогон отменён")
    try:
        with subprocess.Popen(argv, cwd=node.get("cwd") or cwd, env=_child_env(),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                              start_new_session=os.name != "nt") as proc:
            deadline = time.monotonic() + timeout
            data = prompt.encode("utf-8")
            try:
                while True:
                    try:
                        out, err = proc.communicate(data, timeout=0.5)
                        break
                    except subprocess.TimeoutExpired:
                        data = None
                        if cancelled():
                            raise FlowError("Прогон отменён")
                        if time.monotonic() >= deadline:
                            raise FlowError(f"{label}: превышен таймаут {timeout} с")
            finally:
                _stop(proc)
    except OSError as exc:
        raise FlowError(f"{label}: не удалось запустить Hermes ({exc})") from exc
    result = {}
    model = ""
    for line in out.decode("utf-8", "replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            model = event.get("model", "")
        if event.get("type") == "result":
            result = event
    code = proc.returncode or result.get("exit_code")
    if code or result.get("error") or not result:
        message = result.get("error") or err.decode("utf-8", "replace") or "Нет события result"
        raise FlowError(f"{label}: Hermes (код {code}) · {_error(message)}")
    text = (result.get("text") or "").strip()
    if not text or not result.get("session_id"):
        raise FlowError(f"{label}: нет ответа или ID сессии Hermes")
    return dict(text=text, sessionId=result["session_id"], model=node.get("modelId") if resume else model or node.get("modelId"),
                provider=node.get("provider"), profile=node.get("agentId"),
                durationMs=result.get("duration_ms"), tokens=result.get("tokens") or {})

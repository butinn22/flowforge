"""Paid Hermes smoke test. Auto-approves the bundled example in a scratch directory."""
import sys
import time
import json
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from flowforge.core import engine, store

example = Path(__file__).resolve().parents[1] / "examples" / "boss-review-deepseek.json"
flow = json.loads(example.read_text(encoding="utf-8"))
assert all(n["modelId"] == "deepseek-flash" and n["provider"] == "deepseek"
           for n in flow["nodes"] if n["kind"] == "agent")
folder = store.data_dir() / "smoke" / uuid.uuid4().hex[:8]
folder.mkdir(parents=True)
task = ("Вычисли 19 + 23. Создай ровно один файл sum.txt в текущей рабочей папке "
        "с ответом цифрами в UTF-8 без BOM. Проверь чтением. Других файлов не создавай. Ответь по-русски.")
if "--clarify" in sys.argv:
    task = ("Создай файл sum.txt в текущей рабочей папке с суммой двух чисел. "
            "Числа пока не заданы. Обязательно спроси меня, какие два числа складывать.")
run = engine.start_run(flow, task, cwd=str(folder), step_timeout=180, max_turns=10)
print(run["id"], folder, flush=True)
last = None
approvals = clarifications = 0
deadline = time.monotonic() + 1000
while time.monotonic() < deadline:
    run = engine.get_run(run["id"])
    key = run["status"], run["current"], len(run["steps"])
    if key != last:
        print(key, run.get("error"), flush=True)
        last = key
    if run["status"] == "waiting":
        pending = run["pending"]
        if pending["mode"] == "permission":
            assert pending["nodeId"] == "execute"
            answer = {"approved": True}
        elif pending["mode"] == "comment":
            clarifications += 1
            answer = {"answer": "Числа 19 и 23. Сумму запиши цифрами в sum.txt в текущей папке, UTF-8 без BOM, проверь чтением. Больше ничего не создавай."}
        else:
            assert (folder / "sum.txt").read_text(encoding="utf-8").strip() == "42", pending
            approvals += 1
            answer = ({"approved": False, "comment": "Сохрани число 42, ещё раз прочитай файл и отрази повторную проверку в evidence."}
                      if approvals == 1 and "--rework" in sys.argv else {"approved": True})
        run = engine.resume_run(run["id"], answer, step_index=pending["stepIndex"])
    elif run["status"] != "running":
        break
    time.sleep(0.7)
assert run["status"] == "done", run.get("error")
agents = [s for s in run["steps"] if s["kind"] == "agent"]
assert all(s["model"] == "deepseek-flash" and s["sessionId"] for s in agents)
sessions = {}
for step in agents:
    assert step["resumed"] == (step["sessionKey"] in sessions)
    assert sessions.setdefault(step["sessionKey"], step["sessionId"]) == step["sessionId"]
assert len(set(sessions.values())) == len(sessions)
assert approvals == 1 + ("--rework" in sys.argv)
assert "--clarify" not in sys.argv or clarifications > 0
assert "42" in json.dumps(run["result"])
assert "PASS" in next(s["output"]["review"] for s in reversed(agents) if s["nodeId"] == "verify")
print("OK", len(agents), "calls", len(sessions), "sessions", run["result"])

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from flowforge.core import engine, store, tools
from flowforge.core.contracts import ContractError, parse_output
from flowforge.core.model import FlowError, normalize_flow, template
from flowforge.dashboard import plugin_api as api


def short_flow(kind="comment"):
    f = template("blank")
    mid = dict(id="mid", name="Mid", kind="enter", mode=kind)
    if kind == "agent":
        mid = dict(id="mid", name="Mid", kind="agent", prompt="Return a sum",
                   outputSchema={"required": ["sum"]})
    f["nodes"].append(mid)
    f["edges"].append({**f["edges"][0], "from": "mid"})
    f["edges"][0]["to"] = "mid"
    return normalize_flow(f)


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "runs").mkdir()
        for p in (patch.object(store, "data_dir", return_value=self.root),
                  patch.object(tools, "_settings", return_value={}),
                  patch.dict(os.environ, {"HERMES_BIN": f'"{sys.executable}" "{self.root / "bot.py"}"'})):
            p.start()
            self.addCleanup(p.stop)

    def test_usage_across_restored_and_resident_turns(self):
        db = sqlite3.connect(self.root / "state.db")
        db.execute("CREATE TABLE sessions (id,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens)")
        db.execute("INSERT INTO sessions VALUES ('abc', 18, 12, 72, 0)")
        db.commit()
        db.close()
        first = dict(input=40, output=7, cache_read=32, cache_write=0, total=47)
        second = dict(input=50, output=5, cache_read=40, cache_write=0, total=55)
        totals = dict(input=90, output=12, cache_read=72, cache_write=0, total=102)
        with patch.dict(os.environ, {"HERMES_HOME": str(self.root)}):
            for raw, source in [(second,"turn"), (totals,"cumulative")]:
                step = dict(sessionId="abc", tokens=raw)
                engine.transport.account_usage(step, {"tokens": first})
                self.assertEqual(step["reportedTokens"], raw)
                self.assertEqual(step["tokenSource"], source)
                self.assertEqual(step["tokens"], second)
                self.assertEqual(step["sessionTokens"], totals)
            step = dict(sessionId="missing", tokens=first)
            engine.transport.account_usage(step, {"tokens": first})
            self.assertEqual(step["tokens"], {})
            self.assertEqual(step["tokenSource"], "unverified")

    def test_hermes_mutation_warning_blocks_success(self):
        self.fake_cli()
        bot = self.root / "bot.py"
        bot.write_text(bot.read_text().replace("</output>", "</output> ⚠️ File-mutation verifier: FAILED"), encoding="utf-8")
        run = engine.start_run(short_flow("agent"), "x", budget=10)
        self.assertEqual(run["status"], "failed")
        self.assertIn("неудачном изменении", run["error"])

    def fake_cli(self, code="", exit_code=0):
        (self.root / "bot.py").write_text(
            'import json,sys,time,uuid\nsys.stdin.read()\n' + code +
            '\nprint(json.dumps(dict(type="system",subtype="init",model="fake")))\n'
            'print(json.dumps(dict(type="result",exit_code=0,session_id=uuid.uuid4().hex,'
            'text=\'<output>{"sum":42}</output>\',duration_ms=7,tokens={"total":8})))\n'
            f'sys.exit({exit_code})\n', encoding="utf-8")

    def paused(self, kind="comment"):
        runner = engine.PipelineRunner(short_flow(kind))
        run = runner.advance(runner.new_run("original"))
        self.assertEqual(run["status"], "waiting")
        return runner, run

    def test_order_follows_edges(self):
        self.assertEqual(short_flow()["order"], ["start", "mid", "result"])

    def test_approval_strict_boolean(self):
        runner, run = self.paused("approval")
        with self.assertRaises((ContractError, FlowError)):
            runner.resume(run, {"approved": "false"})
        self.assertEqual(store.load_run(run["id"])["status"], "waiting")

    def test_comment_keeps_original_and_one_step(self):
        runner, run = self.paused()
        result = runner.resume(run, {"text": "clarification"})
        self.assertEqual(result["result"], {"text": "original", "answer": "clarification"})
        self.assertEqual(len(result["steps"]), 3)

    def test_cancel_pending_prevents_resume(self):
        _, run = self.paused()
        engine.cancel_run(run["id"])
        self.assertIsNone(store.load_run(run["id"])["pending"])
        with self.assertRaises(FlowError):
            engine.resume_run(run["id"], {"answer": "late"})

    def test_pause_survives_without_flow_and_rejects_stale_click(self):
        _, run = self.paused()
        with self.assertRaises(FlowError):
            engine.resume_run(run["id"], {"answer": "wrong"}, step_index=99)
        result = engine.resume_run(run["id"], {"answer": "ok"}, budget=10)
        self.assertEqual(result["status"], "done")
        with self.assertRaises(FlowError):
            engine.resume_run(run["id"], {"answer": "late"})

    def test_nonzero_exit_never_routes_stdout(self):
        self.fake_cli(exit_code=3)
        f = short_flow("agent")
        f["nodes"][-1]["outputSchema"] = None
        run = engine.start_run(f, "test", budget=10)
        self.assertEqual(run["status"], "failed")
        self.assertIn("3", run["error"])

    def test_stream_result_and_session(self):
        self.fake_cli()
        run = engine.start_run(short_flow("agent"), "test", budget=10)
        self.assertEqual(run["result"], {"sum": 42}, run["error"])
        self.assertTrue(run["steps"][1]["sessionId"])
        self.assertEqual(run["steps"][1]["tokens"]["total"], 8)

    def test_input_size_and_step_limit(self):
        with self.assertRaises(FlowError):
            engine.start_run(short_flow(), "x"*80001)
        with patch.object(engine, "MAX_STEPS", 1):
            runner = engine.PipelineRunner(short_flow())
            self.assertEqual(runner.advance(runner.new_run("abc"))["status"], "failed")

    def test_storage_never_overwrites_corrupt_flows(self):
        path = self.root / "flows.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaises(FlowError):
            store.save_flow(short_flow())
        self.assertEqual(path.read_text(), "{")

    def test_bad_output(self):
        for text in ['{"x":NaN}', '{"approved":false,"approved":true}']:
            with self.assertRaises(ContractError):
                parse_output(text, {"type":"object"})

    def test_unsafe_export_id(self):
        with self.assertRaises(FlowError):
            normalize_flow({**template("blank"), "id": "../escape"})

    def test_command_alias(self):
        store.save_flow({**short_flow(), "command":"sample"})
        self.assertTrue(json.loads(tools.tool_validate({"flow_id":"@flow/sample"}))["ok"])

    def test_dashboard_frame_can_authenticate(self):
        self.assertIn('window.__FF_TOKEN__ = "__FF_TOKEN__"', api.ui_document_json()["html"][:50000])


    def test_return_to_block_resumes_session_after_restart(self):
        self.fake_cli()
        bot = self.root / "bot.py"
        bot.write_text(bot.read_text().replace("uuid.uuid4().hex",
            '(sys.argv[sys.argv.index("--resume")+1] if "--resume" in sys.argv else uuid.uuid4().hex)'))
        f = short_flow("agent")
        f["nodes"].append(dict(id="ask",name="Approval",kind="enter",mode="approval"))
        f["edges"][-1]["to"] = "ask"
        f["edges"].extend([
            {"from":"ask","to":"mid","fromPort":"right:1","toPort":"left:1",
             "condition":{"op":"eq","path":"approved","value":False},"feedback":True,"limit":1},
            {"from":"ask","to":"result","fromPort":"right:2","toPort":"left:2",
             "condition":{"op":"eq","path":"approved","value":True}}])
        run = engine.start_run(f,"first",budget=10)
        again = engine.resume_run(run["id"],{"approved":False},budget=10)
        self.assertEqual(again["status"], "waiting", again["error"])
        self.assertEqual(again["steps"][3]["sessionId"],run["steps"][1]["sessionId"])
        self.assertTrue(again["steps"][3]["resumed"])
        second = engine.start_run(f,"second",budget=10)
        self.assertNotEqual(second["steps"][1]["sessionId"], run["steps"][1]["sessionId"])
        with self.assertRaises(FlowError):
            engine.resume_run(run["id"],{"approved":False})
        done = engine.resume_run(run["id"],{"approved":True},budget=10)
        self.assertEqual(done["status"], "done")

    def test_bad_approval_http_error(self):
        _, run = self.paused("approval")
        with self.assertRaises(api.HTTPException) as exc:
            api.run_answer(run["id"], {"answer":{"approved":"true"}})
        self.assertEqual(exc.exception.status_code,400)

    def test_retry_after_failing_cli(self):
        self.fake_cli(exit_code=3)
        run = engine.start_run(short_flow("agent"), "test", budget=10)
        self.fake_cli()
        retry = engine._wait(engine.retry_run(run["id"]),10)
        self.assertEqual([s["status"] for s in retry["steps"]], ["done","failed","done","done"])

    def test_timeout_and_cancel(self):
        self.fake_cli("time.sleep(10)")
        run = engine.start_run(short_flow("agent"),"test",step_timeout=1,budget=6)
        self.assertEqual(run["status"],"failed")
        self.assertIn("таймаут",run["error"])
        run = engine.start_run(short_flow("agent"), "test",budget=1)
        self.assertEqual(engine.get_run(run["id"])["steps"][-1]["status"],"running")
        self.assertTrue(engine.cancel_run(run["id"]))
        time.sleep(1)
        self.assertEqual(engine.get_run(run["id"])["status"],"cancelled")


    def test_chat_binding_and_permission(self):
        self.fake_cli()
        f = short_flow("agent")
        f["nodes"][-1]["confirmBefore"] = True
        run = json.loads(tools.tool_run({"flow":f, "input":"hello", "wait_seconds":5},
                                       session_id="original-chat"))["run"]
        self.assertEqual(run["status"],"waiting")
        self.assertEqual(run["pending"]["mode"],"permission")
        denied = json.loads(tools.tool_resume({"run_id":run["id"], "answer":{"approved":True}}))
        self.assertFalse(denied["ok"])
        self.assertEqual(engine.get_run(run["id"])["status"],"waiting")
        self.assertEqual(api.chat_runs("original-chat")["runs"][0]["id"],run["id"])
        self.assertEqual(api.chat_runs("unrelated-chat")["runs"],[])
        done = engine.resume_run(run["id"],{"approved":True},budget=5)
        self.assertEqual(done["result"],{"sum":42})
        self.assertEqual(len([s for s in done["steps"] if s["kind"]=="agent"]),1)
        blocked = engine.start_run(f,"first",budget=5)
        blocked = engine.resume_run(blocked["id"],{"approved":False},budget=5)
        self.assertEqual(blocked["status"],"cancelled")
        self.assertFalse(any(s["kind"]=="agent" for s in blocked["steps"]))

    def test_immutable_fields_across_handoff(self):
        self.fake_cli()
        f = short_flow("agent")
        f["nodes"][-1]["outputSchema"] = {"required":["sum","goal"],"properties":{
            "sum":{"type":"number"},"goal":{"type":"string","x-flowforge-from-input":True}}}
        run = engine.start_run(f,'{"goal":"unchanged"}',budget=5)
        self.assertEqual(run["result"],{"sum":42,"goal":"unchanged"},run.get("error"))

    def test_two_roles_cannot_share_a_session_with_different_policies(self):
        f = template()
        f["nodes"][1].update(sessionGroup="a",toolsets="terminal")
        f["nodes"][2].update(sessionGroup="a",toolsets="file")
        with self.assertRaises(FlowError):
            normalize_flow(f)

    def test_example_flows_are_portable(self):
        for path in (Path(__file__).resolve().parents[1] / "examples").glob("*.json"):
            with self.subTest(path=path.name):
                example = json.loads(path.read_text(encoding="utf-8"))
                self.assertFalse(set(example) - {"version", "command", "name", "nodes", "edges"})
                for node in normalize_flow(example)["nodes"]:
                    self.assertFalse(node.get("cwd"))
                    if node["kind"] == "agent":
                        self.assertEqual(node["agentId"], "default")

    def test_native_user_input_and_progress(self):
        try:
            from tools.mcp.elicitation import bound_form_asker
            from tools.context import bound_tool_progress
        except ModuleNotFoundError as exc:
            if exc.name != "tools":
                raise
            self.skipTest("Hermes runtime required for native forms")
        questions, events = [], []
        def ask(batch):
            questions.append(batch[0]["question"])
            return {"outcome":"submitted","answers":{"q0":"extra context"}}
        with bound_form_asker(ask), bound_tool_progress(lambda *a, **k: events.append(a),"flow_run","c1"):
            result = json.loads(tools.tool_run({"flow":short_flow(),"input":"original"},session_id="s"))
        self.assertEqual(result["run"]["status"],"done")
        self.assertEqual(result["run"]["result"]["answer"],"extra context")
        self.assertTrue(events)
        self.assertEqual(len(questions),1)

    def test_native_cancel_is_not_approval(self):
        try:
            from tools.mcp.elicitation import bound_form_asker
        except ModuleNotFoundError as exc:
            if exc.name != "tools":
                raise
            self.skipTest("Hermes runtime required for native forms")
        with bound_form_asker(lambda _: {"outcome":"cancelled","answers":{}}):
            result = json.loads(tools.tool_run({"flow":short_flow("approval"),"input":"original"},session_id="s"))
        self.assertEqual(result["run"]["status"],"waiting")

    def test_legacy_resume_is_pinned_to_the_observed_question(self):
        run = engine.start_run(short_flow(), "test", budget=5)
        with patch.object(engine, "resume_run", side_effect=FlowError("already closed")) as resume:
            result = json.loads(tools.tool_resume({"run_id":run["id"], "answer":"reply"}))
        self.assertFalse(result["ok"])
        self.assertEqual(resume.call_args.kwargs["step_index"], run["pending"]["stepIndex"])

    def test_slash_command_binds_to_chat(self):
        store.save_flow({**short_flow(),"command":"sample"})
        result = tools.slash_command("run sample hello",session_id="only-here")
        run = api.chat_runs("only-here")["runs"][0]
        self.assertIn(run["id"],result)
        self.assertEqual(engine._wait(engine.get_run(run["id"]),5)["status"],"waiting")

"""Real command boundaries with isolated state and recording workers."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import support
from test_engine import DispatchBase


class PlanTest(DispatchBase):
    def setUp(self):
        super().setUp()
        self.reply(events=[{"type": "thread.started", "thread_id": "demo"}], report="Done")

    def rows(self, plan="demo"):
        data = json.loads(self.cli("plan", "show", plan, "--json"))
        return {step["id"]: step for step in data["steps"]}

    def add(self, name, *parents):
        self.cli("plan", "add", "demo/" + name, "--title", name, *(s for p in parents for s in ("--after", p)))

    def launch(self, name, *extra, expected=0):
        return self.cli("run", "--engine", "codex", "--brief", self.brief, "--repo", self.repo,
                        "--step", "demo/" + name, "--name", name, *extra, expected=expected)

    def test_only_a_ready_decision_needs_a_person_and_the_answer_is_private(self):
        from aaron_dispatch.monitor import server
        self.add("first")
        self.cli("plan", "ask", "demo/tone", "--question", "Which cover?", "--after", "first",
                 "--suggestion", "Plain", "--impact", "Affects print")
        self.add("print", "tone")
        self.assertEqual(self.rows()["tone"]["state"], "waiting")
        self.assertIn("waiting", self.cli("plan", "answer", "demo/tone", "early", expected=1))
        self.cli("plan", "done", "demo/first", "sample reviewed")
        view = server.load_runs(self.state)["plans"][0]["steps"][1]
        self.assertEqual((view["state"], view["question"], view["suggestion"], view["impact"]),
                         ("needs", "Which cover?", "Plain", "Affects print"))
        self.assertIn("waiting", self.launch("print", expected=1))
        self.assertFalse(self.calls.exists())
        self.cli("plan", "answer", "demo/tone", "only-in-cli")
        self.assertIn("only-in-cli", self.cli("plan", "show", "demo"))
        ui = server.load_runs(self.state)
        self.assertNotIn("only-in-cli", json.dumps(ui))
        self.assertNotIn("Which cover?", json.dumps(ui))
        self.assertEqual(self.rows()["print"]["state"], "ready")
        self.cli("plan", "answer", "demo/tone", "changed", expected=1)
        self.cli("plan", "done", "demo/print", "print preview checked")
        self.assertEqual(server.load_runs(self.state)["plans"], [])

    def test_each_parent_is_required_in_either_order_and_unrelated_work_is_free(self):
        for first, last in [("left", "right"), ("two", "one")]:
            for name in sorted([first, last]):
                self.add(name)
            target = first + "-join"
            self.add(target, first, last)
            self.cli("plan", "done", "demo/" + first, "verified")
            self.assertIn("waiting", self.launch(target, expected=1))
            self.assertEqual(self.rows()[last]["state"], "ready")
            self.cli("plan", "done", "demo/" + last, "verified")
            self.assertEqual(self.rows()[target]["state"], "ready")
        plain = self.start("codex", name="ordinary")
        self.assertNotIn("step", plain)

    def test_no_advance_on_process_exit_or_stale_or_failed_check(self):
        self.add("code")
        self.add("next", "code")
        self.launch("code", "--check", "test -e checked")
        run = self.rows()["code"]["run"]
        self.assertEqual(self.rows()["code"]["state"], "review")
        self.assertIn("review", self.launch("code", expected=1))
        self.cli("plan", "done", "demo/code", "bypass", expected=1)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        accept = ("clean", run, "--verdict", "pass", "--note", "checked")
        self.assertIn("check", self.cli(*accept, expected=1))
        self.cli("check", run, expected=1)
        self.assertIn("check", self.cli(*accept, expected=1))
        self.assertEqual(self.rows()["next"]["state"], "waiting")
        self.assertIn("waiting", self.launch("next", expected=1))
        self.out = self.state / "runs" / run
        (Path(self.meta()["worktree"]) / "checked").touch()
        self.cli("check", run)
        self.cli("followup", run, "--brief", self.brief)
        self.assertIn("check", self.cli(*accept, expected=1))
        self.cli("check", run)
        self.assertIn("demo/next", self.cli(*accept))
        self.assertEqual(self.rows()["next"]["state"], "ready")
        self.launch("next")

    def test_failure_does_not_ask_or_unlock_and_a_retry_is_explicit(self):
        self.add("build")
        self.add("verify", "build")
        self.launch("build")
        old = self.rows()["build"]["run"]
        self.cli("clean", old, "--verdict", "fail", "--note", "incomplete")
        self.assertEqual(self.rows()["build"]["state"], "blocked")
        self.assertIn("waiting", self.launch("verify", expected=1))
        self.assertIn("blocked", self.launch("build", expected=1))
        self.cli("plan", "retry", "demo/build")
        self.assertEqual(self.rows()["build"]["state"], "ready")
        self.assertEqual(self.rows()["verify"]["state"], "waiting")

    def test_invalid_edges_conflicts_and_worker_edits_are_rejected(self):
        self.add("index")
        for ref, extra in [("demo/index", []), ("demo/link", ["--after", "missing"]),
                           ("demo/self", ["--after", "self"]), ("../bad", []), ("demo/out", ["--after", "other/index"])]:
            with self.subTest(ref=ref):
                self.cli("plan", "add", ref, "--title", "new", *extra, expected=1)
        with patch.dict(os.environ, AGENT_DISPATCH_RUN="worker"):
            self.cli("plan", "done", "demo/index", "bypass", expected=1)
        self.assertEqual(list(self.rows()), ["index"])
        self.assertEqual(self.rows()["index"]["state"], "ready")

    def test_two_launchers_cannot_both_start_the_same_step(self):
        self.add("only")
        command = [sys.executable, support.LAUNCHER, "run", "--engine", "codex", "--model", "sol",
                   "--repo", self.repo, "--kind", "code", "--brief", self.brief, "--why", "test",
                   "--step", "demo/only", "--name"]
        processes = [subprocess.Popen([*command, name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True) for name in ("first", "second")]
        logs = [p.communicate(timeout=45)[0] for p in processes]
        self.assertEqual(sorted(p.returncode for p in processes), [0, 1], logs)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertEqual(self.rows()["only"]["run"], self.last_call()["dispatch_run"])

    def test_takeover_moves_ownership_once_and_preserves_the_old_work(self):
        self.add("copy")
        self.add("next", "copy")
        self.reply(events=[{"type":"result", "is_error":True, "session_id":"s",
                            "result":"You've hit your 5-hour limit · resets 10:50am (UTC)"}], edit="partial", exit=1)
        old = self.start("claude", "--step", "demo/copy", expected=75)
        self.assertEqual(self.rows()["copy"]["state"], "blocked")
        self.assertIn("settle", self.cli("plan", "close", "demo", expected=1))
        self.reply(events=[{"type":"thread.started", "thread_id":"cx"}], report="ok")
        cmd = ("run", "--continue", old["id"], "--engine", "codex", "--name", "takeover")
        self.cli(*cmd)
        self.cli(*cmd, expected=1)
        run = self.rows()["copy"]["run"]
        self.assertNotEqual(old["id"], run)
        self.cli("clean", old["id"], "--verdict", "unavailable", "--note", "limited")
        self.assertEqual(self.rows()["next"]["state"], "waiting")
        self.cli("clean", run, "--verdict", "pass", "--note", "verified")
        self.assertEqual(self.rows()["next"]["state"], "ready")

    def test_retiring_a_plan_waits_for_both_sides_of_a_handoff(self):
        self.add("copy")
        self.launch("copy")
        first = self.rows()["copy"]["run"]
        self.cli("run", "--continue", first, "--engine", "codex", "--name", "successor")
        successor = self.rows()["copy"]["run"]
        self.cli("clean", successor, "--verdict", "pass", "--note", "verified")
        self.assertIn("settle", self.cli("plan", "close", "demo", expected=1))
        self.cli("clean", first, "--verdict", "unavailable", "--note", "handed off")
        self.cli("plan", "close", "demo")
        self.assertEqual(self.rows()["copy"]["state"], "done")

    def test_withdraw_a_decision_without_releasing_children_or_erasing_history(self):
        self.cli("plan", "ask", "demo/gate", "--question", "Which version?")
        self.add("next", "gate")
        self.cli("plan", "add", "other/solo", "--title", "Unaffected")
        self.assertIn("demo/gate", self.cli("plan", "show"))
        self.cli("plan", "close", "demo")
        self.assertNotIn("demo/gate", self.cli("plan", "show"))
        self.assertIn("other/solo", self.cli("plan", "show"))
        self.assertIn("closed", self.launch("next", expected=1))
        self.cli("plan", "answer", "demo/gate", "retired", expected=1)
        self.assertEqual(self.rows()["next"]["state"], "waiting")
        self.assertFalse(self.calls.exists())

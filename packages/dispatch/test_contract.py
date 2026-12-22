"""Dispatch contract v2, held from two sides.

RecordTests: the validator accepts a v1 record and names each way a record can break the contract.
ConformanceTests: a dispatch engine, driven only through its command line with a stand-in coding
agent, behaves as docs/dispatch-contract.md says. They test the engine beside this file
(bin/aaron-dispatch); AARON_DISPATCH_BIN names another engine to hold to the same contract.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract  # noqa: E402

ENGINE = os.environ.get("AARON_DISPATCH_BIN") or str(Path(__file__).resolve().parent / "bin" / "aaron-dispatch")

RECORD = {
    "id": "20260102-030405-add-export", "engine": "codex", "model": "example-model", "effort": "high",
    "kind": "code", "why": "self-contained change with a test", "orchestrator": "claude",
    "orchestrator_session": "session-1", "task": "DEMO-12", "repo": "/work/app",
    "worktree": "/state/worktrees/20260102-030405-add-export",
    "branch": "dispatch/20260102-030405-add-export", "base_ref": "HEAD",
    "base_sha": "0123456789abcdef0123456789abcdef01234567", "with_dirty": False, "sparse": [],
    "network": False, "full_access": False, "test_needs": ["loopback"], "test_environment": "workspace-write",
    "timeout_seconds": 3600, "started": "2026-01-02T03:04:05+00:00", "ended": "2026-01-02T03:14:05+00:00",
    "status": "finished", "pid": 4242, "engine_exit": 0, "session": "thread-1",
    "ran_with": {"model": "example-model", "model_source": "flag", "effort": "high", "effort_source": "flag"},
    "metrics": {"elapsed_seconds": 600, "interventions": 1, "rework": {}, "delivery_seconds": 900},
    "followups": [{"n": 1, "started": "2026-01-02T03:20:00+00:00", "ended": "2026-01-02T03:25:00+00:00",
                   "status": "finished", "engine_exit": 0, "errors": []}],
    "verdict": "pass", "note": "tests pass", "reviewed_at": "2026-01-02T03:30:00+00:00",
}


def record(**changes):
    made = copy.deepcopy(RECORD)
    for key, value in changes.items():
        if value is KeyError:
            made.pop(key, None)
        else:
            made[key] = value
    return made


class RecordTests(unittest.TestCase):
    def problems(self, level="v1", **changes):
        return contract.validate_run_record(record(**changes), level)

    def test_a_v1_record_has_no_problems_and_extension_keys_are_left_alone(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems(account="second", gpu_jobs_at_start=[], anything_else={"a": 1}), [])

    def test_each_broken_promise_is_named(self):
        ended = dict(RECORD["followups"][0])
        for name, changes, expected in (
                ("required key gone", {"base_sha": KeyError}, "base_sha: missing"),
                ("wrong type", {"pid": "4242"}, "pid: str"),
                ("a bool is not a count", {"pid": True}, "pid: bool"),
                ("null where a value is promised", {"repo": None}, "repo: null"),
                ("unknown status", {"status": "done"}, "status: done"),
                ("unknown kind", {"kind": "chore"}, "kind: chore"),
                ("unknown verdict", {"verdict": "ok"}, "verdict: ok"),
                ("unknown test need", {"test_needs": ["gpu"]}, "test_needs: gpu"),
                ("not a commit", {"base_sha": "main"}, "base_sha: not a commit"),
                ("not a run id", {"id": "add-export"}, "id: not a run id"),
                ("not a timestamp", {"started": "yesterday"}, "started: not a timestamp"),
                ("no reason given", {"why": "  "}, "why: empty"),
                ("no kind", {"kind": KeyError}, "kind: missing"),
                ("ended without settings", {"ran_with": KeyError}, "ran_with: missing"),
                ("settings without a source", {"ran_with": {"model": None, "effort": None}},
                 "ran_with.model_source: missing"),
                ("verdict without a note", {"note": KeyError}, "note: missing on a reviewed run"),
                ("follow-ups out of order", {"followups": [dict(ended, n=2)]}, "followups[1].n: 2, expected 1"),
                ("finished round that failed", {"followups": [dict(ended, engine_exit=1)]},
                 "followups[1].engine_exit: 1 on a finished round"),
                ("status is not the last round's", {"status": "failed"},
                 "status: failed, but the last follow-up ended finished"),
                ("first round finished with a failure", {"followups": KeyError, "engine_exit": 2},
                 "engine_exit: 2 on a finished round"),
                ("timed out yet exited", {"followups": KeyError, "status": "timeout", "engine_exit": 0},
                 "engine_exit: 0 on a timed-out round")):
            with self.subTest(name):
                self.assertIn(expected, self.problems(**changes))

    def test_core_accepts_an_early_record_that_v1_rejects(self):
        early = {key: KeyError for key in ("kind", "why", "orchestrator", "full_access", "test_needs",
                                           "test_environment", "timeout_seconds", "ran_with", "metrics")}
        self.assertEqual(self.problems("core", **early), [])
        self.assertIn("kind: missing", self.problems("v1", **early))
        self.assertIn("pid: str", self.problems("core", pid="4242"))  # core still checks what is there

    def test_a_running_record_need_not_have_ended(self):
        running = {key: KeyError for key in ("ended", "engine_exit", "session", "ran_with", "metrics",
                                             "followups", "verdict", "note", "reviewed_at")}
        self.assertEqual(self.problems(status="running", **running), [])
        self.assertIn("ended: missing", self.problems(status="finished", **running))

    def test_each_status_has_one_exit_code(self):
        self.assertEqual({status: contract.exit_code_for(status) for status in contract.STATUS_EXIT},
                         {"finished": 0, "failed": 1, "setup_failed": 1, "rate_limited": 75,
                          "unavailable": 75, "timeout": 124})

    def test_v2_nested_types_and_legacy(self):
        self.assertEqual(contract.CONTRACT_VERSION, 2)
        self.assertEqual(contract.exit_code_for("stopped"), 1)
        self.assertEqual(self.problems("v2"), [])
        for key, value in dict(profile=7, key=False, clean_env="yes", reviews_run=[], reviews=[{}],
                               checks=[dict(name="ok", command="true", timeout=True)],
                               baseline=[1], check_runs=[dict(at="yesterday", results=[{}])],
                               preflight=dict(warnings=[1])).items():
            with self.subTest(field=key):
                self.assertTrue(any(key in p for p in self.problems("v2", **{key: value})))

    def test_a_routing_line_names_its_run_and_verdict(self):
        line = ("2026-01-02 | claude→codex | DEMO-12 | rework | tests pass after one follow-up "
                "(20260102-030405-add-export) | kind=code, elapsed=600s | why: self-contained change")
        self.assertEqual(contract.routing_line_run(line), ("20260102-030405-add-export", "rework"))
        self.assertEqual(contract.routing_line_run(line.split(" | kind=")[0]),
                         ("20260102-030405-add-export", "rework"))
        self.assertIsNone(contract.routing_line_run(line.replace("| rework |", "| note |")))
        self.assertIsNone(contract.routing_line_run(line.replace(" (20260102-030405-add-export)", "")))

    def test_a_run_directory_holds_what_its_record_promises(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / RECORD["id"]
            run.mkdir()
            (run / "meta.json").write_text(json.dumps(record(applied="2026-01-02T03:40:00+00:00")))
            self.assertEqual(sorted(contract.run_dir_problems(run)),
                             ["applied.patch: missing", "brief.md: missing", "followup-1.md: missing"])
            for name in ("brief.md", "followup-1.md", "applied.patch"):
                (run / name).write_text("x\n")
            self.assertEqual(contract.run_dir_problems(run), [])
            moved = run.rename(Path(tmp) / "20260102-030405-other")
            self.assertEqual(contract.run_dir_problems(moved), ["id: differs from the directory name"])
            (moved / "meta.json").write_text("{")
            self.assertEqual(contract.run_dir_problems(moved), ["meta.json: JSONDecodeError"])


FAKE_AGENT = r'''#!{python}
"""Stand-in for a headless coding agent: plays the reply named by FAKE_AGENT_REPLY."""
import json, os, sys, time
sys.stdin.read()
reply = json.load(open(os.environ["FAKE_AGENT_REPLY"]))
for path, text in reply.get("write", {{}}).items():
    open(path, "w").write(text)
time.sleep(reply.get("sleep", 0))
for event in reply.get("events", []):
    print(json.dumps(event), flush=True)
sys.exit(reply.get("exit", 0))
'''


@unittest.skipUnless(ENGINE, "set AARON_DISPATCH_BIN to the dispatch engine to test")
class ConformanceTests(unittest.TestCase):
    """One engine process per command, a stand-in agent on PATH, and nothing of the host's:
    its own HOME, state directory and repository."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dispatch-contract-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state, self.repo, bin_dir = self.tmp / "state", self.tmp / "app", self.tmp / "bin"
        for path in (self.state, self.repo, bin_dir, self.tmp / "home"):
            path.mkdir()
        agent = bin_dir / "claude"
        agent.write_text(FAKE_AGENT.format(python=sys.executable))
        agent.chmod(0o755)
        keychain = bin_dir / "security"  # no stored secrets on this machine
        keychain.write_text("#!/bin/sh\nexit 44\n")
        keychain.chmod(0o755)
        self.reply_file = self.tmp / "reply.json"
        tools = {str(Path(shutil.which(tool)).parent) for tool in ("git", "python3")}
        self.env = {"PATH": os.pathsep.join([str(bin_dir), *sorted(tools), "/usr/bin", "/bin"]),
                    "HOME": str(self.tmp / "home"), "AGENT_DISPATCH_HOME": str(self.state),
                    "FAKE_AGENT_REPLY": str(self.reply_file), "LANG": "C.UTF-8",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.git("init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("app\n")
        (self.repo / "neighbor.txt").write_text("unchanged\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "start")
        self.brief = self.tmp / "brief.md"
        self.brief.write_text("Add feature.txt.\n")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def reply(self, text="done", error=False, **more):
        self.reply_file.write_text(json.dumps({"events": [
            {"type": "system", "subtype": "init", "model": "stand-in", "session_id": "s-1"},
            {"type": "result", "is_error": error, "result": text, "session_id": "s-1"}], **more}))

    def engine(self, *args, env=None):
        return subprocess.run([ENGINE, *map(str, args)], env={**self.env, **(env or {})},
                              capture_output=True, text=True, timeout=120)

    def run_brief(self, name, *args, **kwargs):
        done = self.engine("run", "--engine", "claude", "--kind", "code", "--repo", self.repo,
                           "--brief", self.brief, "--why", "contract test", "--name", name, *args, **kwargs)
        found = sorted((self.state / "runs").glob(f"*-{name}")) if (self.state / "runs").is_dir() else []
        return done, (found[0] if found else None)

    def meta(self, run):
        return json.loads((run / "meta.json").read_text())

    def assert_contract(self, run):
        self.assertEqual(contract.run_dir_problems(run, "v1"), [])

    def test_baseline_and_rerun(self):
        self.reply(write={"feature.txt": "new\n"})
        cmd = "seq 1 23; test -f feature.txt"
        done, run = self.run_brief("gate", "--check", cmd, "--check", "test -f README.md")
        self.assertEqual(done.returncode, 0, done.stderr)
        meta = self.meta(run)
        self.assertEqual([r["exit"] for r in meta["baseline"]], [1, 0])
        self.assertEqual(meta["baseline"][0]["tail"].splitlines(), list(map(str, range(4, 24))))
        prompt = (run / "brief.md").read_text()
        for text in ("was passing before your change", "was failing before your change, exit 1", cmd):
            self.assertIn(text, prompt)
        for extra, code in [(("--cmd", "false"), 1), ((), 0)]:
            checked = self.engine("check", run.name, *extra)
            self.assertEqual(checked.returncode, code, checked.stderr)
            self.assertIn("changed", checked.stdout.splitlines()[0])
            self.assertIn("same", checked.stdout.splitlines()[1])
        history = self.meta(run)["check_runs"]
        self.assertEqual([[r["exit"] for r in check["results"]] for check in history], [[0, 0, 1], [0, 0]])
        self.assert_contract(run)

    def test_json_commands_and_tree_guard(self):
        self.reply(write={"feature.txt": "added\n", "README.md": "changed\n"})
        done, run = self.run_brief("snapshot")
        self.assertEqual(done.returncode, 0)
        wt = Path(self.meta(run)["worktree"])
        def git(*args):
            return self.git("-C", str(wt), *args).strip()
        before = git("status", "--porcelain")
        index = Path(git("rev-parse", "--absolute-git-dir")) / "index"
        stamp = index.stat().st_mtime_ns
        shown = self.engine("status", run.name, "--json")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        status = json.loads(shown.stdout)
        self.assertEqual((status["contract_version"], status["exit_code"]), (2, contract.exit_code_for("finished")))
        self.assertEqual(Path(status["final_path"]), run / "final.md")
        tree = status["tree"]
        diff = json.loads(self.engine("diff", run.name, "--json").stdout)
        self.assertEqual((diff["id"], diff["tree"]), (run.name, tree))
        self.assertEqual({f["path"]: f["status"] for f in diff["files"]}, {"feature.txt": "A", "README.md": "M"})
        self.assertIn("+added", Path(diff["patch_path"]).read_text())
        self.assertEqual(stamp, index.stat().st_mtime_ns)
        self.assertEqual(git("status", "--porcelain"), before)
        row, = json.loads(self.engine("list", "--json").stdout)
        self.assertEqual(row, {k: status.get(k) for k in "id engine status kind repo started ended verdict".split()})
        for name, content in (("README.md", "Changed\n"), ("extra", "new"), ("neighbor.txt", None)):
            with self.subTest(change=name):
                path = wt / name
                original = path.read_bytes() if path.exists() else None
                path.unlink() if content is None else path.write_text(content)
                try:
                    refused = self.engine("apply", run.name, "--expect-tree", tree)
                    self.assertEqual(refused.returncode, 1)
                    self.assertIn(tree, refused.stderr)
                    self.assertIn(json.loads(self.engine("status", run.name, "--json").stdout)["tree"], refused.stderr)
                    self.assertFalse((run / "applied.patch").exists())
                    self.assertEqual(self.git("status", "--porcelain"), "")
                finally:
                    path.unlink() if original is None else path.write_bytes(original)
        self.assertEqual(self.engine("apply", run.name, "--expect-tree", tree).returncode, 0)
        self.assertEqual((self.repo / "feature.txt").read_text(), "added\n")
        self.assertEqual(self.git("write-tree").strip(), self.git("rev-parse", "HEAD^{tree}").strip())

    def test_tree_sees_same_size_edit_with_preserved_timestamp(self):
        self.reply()
        _, run = self.run_brief("preserved")
        wt = Path(self.meta(run)["worktree"])
        path = wt / "neighbor.txt"
        self.git("config", "core.trustctime", "false")
        self.git("config", "core.checkStat", "minimal")
        os.utime(path, (1700000000, 1700000000))
        self.git("-C", str(wt), "add", "neighbor.txt")
        shown = self.engine("status", run.name, "--json")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        tree = json.loads(shown.stdout)["tree"]
        path.write_text("Unchanged\n")
        os.utime(path, (1700000000, 1700000000))
        refused = self.engine("apply", run.name, "--expect-tree", tree)
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assertIn(tree, refused.stderr)
        self.assertEqual((self.repo / "neighbor.txt").read_text(), "unchanged\n")

    def test_repeated_key_returns_original_failure(self):
        self.reply("broken", error=True, exit=1)
        done, run = self.run_brief("once", "--key", "ticket", "--json")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.reply()
        again, other = self.run_brief("twice", "--key", "ticket", "--json")
        self.assertEqual(again.returncode, 1)
        self.assertEqual(json.loads(again.stdout), {"id": run.name, "status": "failed"})
        self.assertIsNone(other)
        self.assertNotIn("twice", self.git("worktree", "list"))
        self.assertNotIn("twice", self.git("branch", "--list"))
        self.assertEqual(json.loads(self.engine("status", run.name, "--json").stdout)["exit_code"], 1)

    def test_stop_isolated_and_followup(self):
        import time
        self.reply()
        _, first = self.run_brief("first")
        self.reply(sleep=10, write={"ready": "yes"})
        def launch(*args):
            p = subprocess.Popen([ENGINE, *args, "--brief", str(self.brief)], env=self.env,
                                 text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.addCleanup(p.communicate)
            return p
        a = launch("followup", first.name)
        b = launch("run", "--engine", "claude", "--kind", "code", "--repo", str(self.repo),
                   "--why", "neighbor", "--name", "second")
        for _ in range(150):
            ready = list((self.state / "worktrees").glob("*/ready"))
            if len(ready) == 2:
                break
            time.sleep(.03)
        self.assertEqual(len(ready), 2)
        second, = (self.state / "runs").glob("*-second")
        for process, run in [(a, first), (b, second)]:
            stopped = self.engine("stop", run.name)
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            stdout, _ = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 1)
            self.assertIn("status stopped", stdout)
            self.assertEqual(self.meta(run)["status"], "stopped")
            self.assert_contract(run)
            repeat = self.engine("stop", run.name)
            self.assertEqual(repeat.returncode, 1)
            self.assertIn("stopped", repeat.stdout + repeat.stderr)
            if run == first:
                self.assertIsNone(b.poll())
                self.assertEqual(self.meta(second)["status"], "running")

    def test_a_run_is_isolated_reviewed_applied_and_logged(self):
        self.reply("Added feature.txt.", write={"feature.txt": "new\n"})
        done, run = self.run_brief("add")
        self.assertEqual(done.returncode, contract.EXIT_FINISHED, done.stdout + done.stderr)
        self.assert_contract(run)
        meta = self.meta(run)
        self.assertEqual((meta["status"], meta["engine"], meta["kind"], meta["why"], meta["session"]),
                         ("finished", "claude", "code", "contract test", "s-1"))
        self.assertEqual(meta["base_sha"], self.git("rev-parse", "HEAD").strip())
        for name in ("brief.md", "events.jsonl", "stderr.log", "final.md"):
            self.assertTrue((run / name).is_file(), name)
        self.assertIn("Added feature.txt.", (run / "final.md").read_text())
        # The work happened in the run's own worktree: the source checkout is as it was.
        self.assertTrue((Path(meta["worktree"]) / "feature.txt").is_file())
        self.assertFalse((self.repo / "feature.txt").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

        shown = self.engine("status", meta["id"])
        self.assertEqual(json.JSONDecoder().raw_decode(shown.stdout)[0], meta)
        diff = self.engine("diff", meta["id"])
        self.assertEqual(diff.returncode, 0)
        self.assertIn("feature.txt", diff.stdout)
        self.assertNotIn("neighbor.txt", diff.stdout)

        self.reply("Renamed it.", write={"feature.txt": "newer\n"})
        again = self.engine("followup", meta["id"], "--brief", self.brief)
        self.assertEqual(again.returncode, contract.EXIT_FINISHED, again.stdout + again.stderr)
        self.assert_contract(run)
        self.assertEqual([(f["n"], f["status"]) for f in self.meta(run)["followups"]], [(1, "finished")])

        applied = self.engine("apply", meta["id"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual((self.repo / "feature.txt").read_text(), "newer\n")
        self.assertEqual((self.repo / "neighbor.txt").read_text(), "unchanged\n")
        self.assert_contract(run)

        # A verdict is the price of cleaning up; without one nothing is removed or logged.
        refused = self.engine("clean", meta["id"])
        self.assertNotEqual(refused.returncode, 0)
        self.assertTrue(Path(meta["worktree"]).is_dir())
        self.assertFalse((self.state / "routing-log.md").exists())
        cleaned = self.engine("clean", meta["id"], "--verdict", "pass", "--note", "as asked")
        self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
        self.assertFalse(Path(meta["worktree"]).exists())
        self.assertNotIn(meta["branch"], self.git("branch", "--list", meta["branch"]))
        self.assert_contract(run)
        final = self.meta(run)
        self.assertEqual((final["verdict"], final["note"]), ("pass", "as asked"))
        lines = (self.state / "routing-log.md").read_text().splitlines()
        self.assertEqual([contract.routing_line_run(line) for line in lines], [(meta["id"], "pass")])
        self.assertIn("| why: contract test", lines[0])

    def test_each_way_a_round_ends_has_its_status_and_exit_code(self):
        for name, reply, args, status in (
                ("limited", dict(text="You've hit your usage limit", error=True, exit=1), (), "rate_limited"),
                ("broken", dict(text="Tool crashed", error=True, exit=1), (), "failed"),
                ("slow", dict(sleep=20), ("--timeout", "1"), "timeout")):
            with self.subTest(name):
                self.reply(**reply)
                done, run = self.run_brief(name, *args)
                self.assertEqual(done.returncode, contract.exit_code_for(status), done.stdout + done.stderr)
                self.assert_contract(run)
                meta = self.meta(run)
                self.assertEqual(meta["status"], status)
                if reply.get("error"):
                    self.assertEqual(meta["errors"], [reply["text"]])
        # One run ending badly leaves the others' worktrees and records alone.
        kept = [self.meta(run) for run in sorted((self.state / "runs").iterdir())]
        self.assertEqual(len(kept), 3)
        self.assertTrue(all(Path(meta["worktree"]).is_dir() for meta in kept))

    def test_a_run_is_refused_before_anything_is_created(self):
        self.reply()
        for name, drop, env in (("no-why", "--why", None), ("no-kind", "--kind", None),
                                ("nested", None, {"AGENT_DISPATCH_RUN": "20260102-030405-outer"})):
            with self.subTest(name):
                args = ["run", "--engine", "claude", "--kind", "code", "--repo", self.repo,
                        "--brief", self.brief, "--why", "contract test", "--name", name]
                if drop:
                    at = args.index(drop)
                    del args[at:at + 2]
                refused = self.engine(*args, env=env)
                self.assertNotIn(refused.returncode, (0, contract.EXIT_UNAVAILABLE, contract.EXIT_TIMEOUT))
                self.assertEqual(list((self.state / "runs").glob(f"*-{name}")), [])
                self.assertNotIn(name, self.git("worktree", "list"))


if __name__ == "__main__":
    unittest.main()

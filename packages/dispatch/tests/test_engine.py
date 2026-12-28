"""Exercise the dispatch CLI with throwaway git repositories and recording engine stand-ins."""
import contextlib
import datetime as dt
import fcntl
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import support


SCRIPT = support.LAUNCHER
FAKE_ENGINE = """
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
stdin = sys.stdin.read()
call = dict(argv=args, cwd=os.getcwd(), stdin=stdin, dispatch_run=os.environ.get("AGENT_DISPATCH_RUN"),
            env={k: v for k, v in os.environ.items() if k.startswith(("ANTHROPIC_", "CLAUDE", "USE_"))})
with open(os.environ['CALL_LOG'], 'a') as log:
    print(json.dumps(call), file=log)
queue = Path(os.environ['REPLY_QUEUE'])
waiting = queue.read_text().splitlines() if queue.exists() else []
if waiting:  # one reply per call while any are queued; REPLY answers once they are used up
    queue.write_text(''.join(line + '\\n' for line in waiting[1:]))
reply = json.loads(waiting[0] if waiting else os.environ['REPLY'])
for event in reply.get('events', []):
    print(json.dumps(event), flush=True)
print(reply.get('stderr', ''), file=sys.stderr)
if '-o' in args and 'report' in reply:
    Path(args[args.index('-o') + 1]).write_text(reply['report'])
if 'edit' in reply:
    Path('engine.txt').write_text(reply['edit'])
for name, text in reply.get('files', {}).items():  # e.g. the session log Codex keeps under ~/.codex
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text)
time.sleep(reply.get('delay', 0))
sys.exit(reply.get('exit', 0))
"""


class DispatchBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "dispatch"
        self.calls = self.root / "calls.jsonl"
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        for engine in ("codex", "claude"):
            program = bin_dir / engine
            program.write_text(f"#!{sys.executable}\n" + FAKE_ENGINE)
            program.chmod(0o755)
        env = patch.dict(os.environ, HOME=str(self.root), AGENT_DISPATCH_HOME=str(self.state),
                         AGENT_DISPATCH_RUN="",
                         PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                         CALL_LOG=str(self.calls), REPLY="{}", REPLY_QUEUE=str(self.root / "replies.jsonl"),
                         TMPDIR=str(self.tmp), AARON_DISPATCH_PLUGINS=str(self.root / "no-plugins"),
                         GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.start()
        self.addCleanup(env.stop)
        for key in [k for k in os.environ if k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID") or k.startswith("CODEX_")]:
            del os.environ[key]  # run as no orchestrator in particular; patch.dict restores them
        tempdir = patch.object(tempfile, "tempdir", str(self.tmp))
        tempdir.start()
        self.addCleanup(tempdir.stop)
        for key in ("AARON_DISPATCH_HOME", "AARON_DISPATCH_WORKER_RULES"):
            os.environ.pop(key, None)  # the state directory above and the shipped rules, whatever the caller has set
        self.dispatch = support.load_engine()
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q")
        (self.repo / ".gitignore").write_text("node_modules/\n")
        (self.repo / "tracked").write_text("original\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "-c", "user.name=test", "-c", "user.email=test@localhost",
                 "commit", "-qm", "fixture")
        self.brief = self.root / "task.md"
        self.brief.write_text("Implement the request.\n")

    def git(self, repo, *args):
        return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

    def cli(self, *args, expected=0, defaults=True):
        if defaults and args and args[0] == "run" and "--why" not in args and "--help" not in args:
            args = (*args, "--why", "fixture")
        if defaults and args and args[0] == "run" and "--kind" not in args and "--help" not in args:
            args = (*args, "--kind", "code")
        if (defaults and args and args[0] == "run" and "codex" in args and "--model" not in args
                and "--help" not in args):
            args = (*args, "--model", "sol")
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [str(SCRIPT), *map(str, args)]), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = self.dispatch["main"]()
            except SystemExit as exc:
                code = exc.code
                if isinstance(code, str):
                    print(code, file=stderr)
                    code = 1
        self.stdout, self.stderr = stdout.getvalue(), stderr.getvalue()
        output = self.stdout + self.stderr
        self.assertEqual(code, expected, output)
        return output

    def start(self, engine, *args, name="test", expected=0):
        self.output = self.cli("run", "--repo", self.repo, "--engine", engine, "--brief", self.brief,
                               "--name", name, *args, expected=expected)
        self.out, = (self.state / "runs").glob(f"*-{name}")
        return self.meta()

    def meta(self):
        return json.loads((self.out / "meta.json").read_text())

    @contextlib.contextmanager
    def in_flight(self, out=None):
        """A run as it is while its dispatcher works on a round: the record says running and the run's
        lock is held. A record that says running with nobody holding the lock is closed as stopped."""
        record = (out or self.out) / "meta.json"
        before = record.read_text()
        record.write_text(json.dumps({**json.loads(before), "status": "running"}))
        with open(record.with_name(".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                record.write_text(before)

    def reply(self, **kwargs):
        os.environ["REPLY"] = json.dumps(kwargs)

    def replies(self, *replies):
        """One reply per engine call from now on, in this order: what two rounds of one command get."""
        (self.root / "replies.jsonl").write_text("".join(json.dumps(reply) + "\n" for reply in replies))

    def last_call(self):
        return json.loads(self.calls.read_text().splitlines()[-1])


class DispatchTest(DispatchBase):

    def test_full_access(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "fa"}], report="Done")
        meta = self.start("codex", "--full-access", "--network", "--test-needs", "network", "loopback")
        args = self.last_call()["argv"]
        self.assertEqual(args[args.index("-s") + 1], "danger-full-access")
        self.assertNotIn("sandbox_workspace_write.network_access=true", args)
        self.assertTrue(meta["full_access"])
        self.assertIn("full access to this machine", self.last_call()["stdin"])
        self.assertNotIn("Work only inside", self.last_call()["stdin"])
        self.brief.write_text("Follow up.")
        self.cli("followup", meta["id"], "--brief", self.brief)
        self.assertIn('sandbox_mode="danger-full-access"', self.last_call()["argv"])

    def test_claude_prompt_resume_and_guard_env(self):
        self.reply(events=[{"type": "result", "is_error": False, "result": "Done.", "session_id": "cl-1"}])
        meta = self.start("claude", "--model", "sonnet", "--effort", "high")
        call = self.last_call()
        args = call["argv"]
        self.assertEqual(call["stdin"], self.dispatch["contract"](meta) + self.brief.read_text())
        self.assertEqual(call["cwd"], meta["worktree"])
        self.assertEqual(call["dispatch_run"], Path(meta["worktree"]).name)
        self.assertEqual(args[:5], ["-p", "--output-format", "stream-json", "--verbose",
                                    "--dangerously-skip-permissions"])
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertEqual(args[args.index("--effort") + 1], "high")
        denied = args[args.index("--disallowedTools") + 1:]
        self.assertEqual(denied, ["Bash(git commit:*)", "Bash(git push:*)", "Bash(git remote:*)", "Bash(gh:*)"])
        self.assertEqual((self.out / "final.md").read_text(), "Done.\n")
        self.brief.write_text("Resolve the findings.")
        self.reply(events=[{"type": "result", "is_error": False, "result": "Resolved.", "session_id": "cl-1"}])
        self.assertIn("Resolved.", self.cli("followup", meta["id"], "--brief", self.brief))
        resumed = self.last_call()
        self.assertEqual(resumed["argv"][resumed["argv"].index("--resume") + 1], "cl-1")
        self.assertTrue(resumed["stdin"].endswith("Resolve the findings."))

    # Shape captured from a real run on 2026-12-05 (claude 2.x stream-json --verbose).
    CLAUDE_STREAM = [
        {"type": "system", "subtype": "hook_started", "session_id": "cs-1"},
        {"type": "system", "subtype": "init", "session_id": "cs-1", "cwd": "/w"},
        {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "plan"}]},
         "session_id": "cs-1"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]},
         "session_id": "cs-1"},
        {"type": "rate_limit_event", "session_id": "cs-1"},
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "a.txt"}]},
         "session_id": "cs-1"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}}]},
         "session_id": "cs-1"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Fixed it."}]},
         "session_id": "cs-1"},
        {"type": "result", "subtype": "success", "is_error": False, "result": "Fixed it.",
         "session_id": "cs-1"},
        {"type": "system", "subtype": "task_summary", "session_id": "cs-1"}]

    def test_claude_limits_and_login_send_the_orchestrator_elsewhere(self):
        for name, text, code, status in (
                ("limit", "You've hit your weekly limit · resets Dec 10", 75, "rate_limited"),
                ("5-hour", "You've hit your 5-hour limit · resets 12:20pm (America/Santo_Domingo)", 75,
                 "rate_limited"),
                ("login", "Failed to authenticate: OAuth session expired", 75, "unavailable"),
                ("other", "Tool crashed", 1, "failed")):
            with self.subTest(name=name):
                self.reply(events=[{"type": "result", "is_error": True, "result": text, "session_id": "s"}],
                           exit=1)
                self.start("claude", name=name, expected=code)
                self.assertEqual(self.meta()["status"], status)
                self.assertEqual(self.meta()["errors"], [text])

    def test_the_orchestrator_names_the_engine_every_time(self):
        # No engine is the default: whoever orchestrates chooses one for each piece.
        output = self.cli("run", "--repo", self.repo, "--brief", self.brief, "--name", "unnamed", expected=2)
        self.assertIn("the following arguments are required: --engine", output)
        self.assertFalse(self.calls.exists())

    def test_a_review_that_changes_files_fails(self):
        self.reply(events=[{"type": "result", "is_error": False, "result": "Looks fine.", "session_id": "s"}],
                   edit="rewrote it")
        self.start("claude", "--kind", "review", name="review-edits", expected=1)
        meta = self.meta()
        self.assertEqual(meta["status"], "failed")
        self.assertEqual(meta["errors"], ["a review must not change files; changed: engine.txt"])
        self.reply(events=[{"type": "result", "is_error": False, "result": "Two findings.", "session_id": "s"}])
        self.assertEqual(self.start("claude", "--kind", "review", name="review-clean")["status"], "finished")
        # A review that runs out of time is still a timeout, so its session can be resumed.
        self.reply(events=self.CLAUDE_STREAM[:4], edit="partial", delay=5)
        self.start("claude", "--kind", "review", "--timeout", "1", name="review-slow", expected=124)
        self.assertEqual(self.meta()["status"], "timeout")

    def test_a_dispatched_engine_cannot_dispatch(self):
        with patch.dict(os.environ, AGENT_DISPATCH_RUN="20261205-parent"):
            output = self.cli("run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief,
                              "--name", "nested", expected=1)
            self.assertIn("itself dispatched run 20261205-parent", output)
            self.assertIn("itself dispatched", self.cli("followup", "anything", "--brief", self.brief,
                                                        expected=1))
        self.assertFalse((self.state / "runs").exists() and any((self.state / "runs").iterdir()))
        self.assertFalse(self.calls.exists())

    def test_clean_logs_a_verdict_once_and_requires_one(self):
        self.reply(events=[{"type": "result", "is_error": False, "result": "ok", "session_id": "s"}])
        meta = self.start("claude", "--task", "SLUG-1")
        self.assertIn("needs --verdict", self.cli("clean", meta["id"], expected=1))
        self.assertIn("needs --verdict", self.cli("clean", meta["id"], "--verdict", "pass", expected=1))
        self.assertTrue(Path(meta["worktree"]).exists())
        with patch.dict(os.environ, CLAUDECODE="1"):
            self.cli("clean", meta["id"], "--verdict", "rework", "--note", "fixed | one edge\ncase myself")
        line, = (self.state / "routing-log.md").read_text().splitlines()
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \| unknown→claude \| SLUG-1 \| rework \| "
                               r"fixed / one edge case myself \(" + meta["id"] + r"\) \| "
                               r"kind=code, env=host, elapsed=\d+s, delivery=\d+s, interventions=0, rework=yes,")
        self.assertFalse(Path(meta["worktree"]).exists())
        self.cli("clean", meta["id"])
        self.assertEqual(len((self.state / "routing-log.md").read_text().splitlines()), 1)

    def test_run_needs_a_reason_and_the_log_keeps_it(self):
        self.assertIn("needs --why", self.cli("run", "--repo", self.repo, "--engine", "claude",
                                              "--brief", self.brief, "--why", "  ", expected=1))
        self.assertFalse((self.state / "runs").exists() and any((self.state / "runs").iterdir()))
        self.reply(events=[{"type": "result", "is_error": False, "result": "ok", "session_id": "s"}])
        meta = self.start("claude", "--why", "needs a | second\nvendor's eyes")
        self.assertEqual(meta["why"], "needs a | second vendor's eyes")
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "applied as is")
        line, = (self.state / "routing-log.md").read_text().splitlines()
        self.assertTrue(line.endswith(" | why: needs a / second vendor's eyes"), line)
        self.assertEqual(self.meta()["note"], "applied as is")

    def codex_session_log(self, thread, *points):
        """A Codex session log (~/.codex/sessions) whose token_count events carry the weekly quota."""
        rows = [{"timestamp": "2026-12-19T12:00:00.000Z", "type": "session_meta", "payload": {"id": thread}}]
        for stamp, percent, resets in points:
            rows.append({"timestamp": stamp, "type": "event_msg", "payload": {
                "type": "token_count", "info": {}, "rate_limits": {"limit_id": "codex", "primary": {
                    "used_percent": percent, "window_minutes": 10080, "resets_at": resets}}}})
        path = self.root / ".codex" / "sessions" / "2026" / "12" / "19" / f"rollout-2026-12-19T08-00-00-{thread}.jsonl"
        return str(path), "".join(json.dumps(row) + "\n" for row in rows)

    def test_codex_runs_record_the_tokens_and_weekly_quota_each_round_used(self):
        far = 1797892118
        path, text = self.codex_session_log("older", ("2026-12-19T11:00:00.000Z", 40.0, far))
        Path(path).parent.mkdir(parents=True)
        Path(path).write_text(text)
        turn = {"type": "turn.completed", "usage": {"input_tokens": 600000, "cached_input_tokens": 550000,
                                                     "output_tokens": 3000, "reasoning_output_tokens": 30}}
        self.reply(events=[{"type": "thread.started", "thread_id": "q1"}, turn], report="ok",
                   files=dict([self.codex_session_log("q1", ("2026-12-19T12:01:00.000Z", 42.0, far),
                                                      ("2026-12-19T12:05:00.000Z", 43.0, far))]))
        meta = self.start("codex", "--model", "sol", name="metered")
        self.assertEqual(meta["usage"], {"input_tokens": 600000, "cached_input_tokens": 550000,
                                         "output_tokens": 3000, "reasoning_output_tokens": 30,
                                         "quota_before": 40.0, "quota_after": 43.0, "quota_resets_at": far,
                                         "quota_reset": False})
        self.assertIn("used 600k tokens in (550k cached), 3.0k out; weekly quota 40% -> 43%", self.output)

        second = {"type": "turn.completed", "usage": {"input_tokens": 100000, "cached_input_tokens": 90000,
                                                       "output_tokens": 1000, "reasoning_output_tokens": 0}}
        self.brief.write_text("Fix the boundary.\n")
        self.reply(events=[{"type": "thread.started", "thread_id": "q1"}, second], report="fixed",
                   files=dict([self.codex_session_log("q1", ("2026-12-19T12:05:00.000Z", 43.0, far),
                                                      ("2026-12-19T12:09:00.000Z", 44.0, far))]))
        self.cli("followup", meta["id"], "--brief", self.brief)
        self.assertEqual(self.meta()["followups"][0]["usage"]["quota_after"], 44.0)
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")
        line, = (self.state / "routing-log.md").read_text().splitlines()
        self.assertIn(", tokens_in=700k, cached=640k, tokens_out=4.0k, quota=+4", line)

        # A weekly reset between the two readings leaves the quota use unknown rather than negative.
        path, text = self.codex_session_log("older", ("2026-12-19T11:00:00.000Z", 97.0, far - 604800))
        Path(path).write_text(text)
        self.reply(events=[{"type": "thread.started", "thread_id": "q2"}, turn], report="ok",
                   files=dict([self.codex_session_log("q2", ("2026-12-19T12:01:00.000Z", 1.0, far))]))
        meta = self.start("codex", "--model", "sol", name="reset")
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")
        line = (self.state / "routing-log.md").read_text().splitlines()[-1]
        self.assertIn(", quota=reset", line)
        self.assertNotIn("quota=+", line)

    def test_a_codex_run_without_a_session_log_records_tokens_but_no_quota(self):
        turn = {"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 0,
                                                     "output_tokens": 10, "reasoning_output_tokens": 0}}
        self.reply(events=[{"type": "thread.started", "thread_id": "none"}, turn], report="ok")
        meta = self.start("codex", "--model", "sol", name="unmetered")
        self.assertEqual(meta["usage"]["input_tokens"], 1000)
        self.assertIsNone(meta["usage"]["quota_after"])
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")
        line, = (self.state / "routing-log.md").read_text().splitlines()
        self.assertIn(", tokens_in=1.0k, cached=0, tokens_out=10", line)
        self.assertNotIn("quota=", line)

    def write_jsonl(self, path, entries):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    def test_review_gathers_runs_and_orchestrator_sessions_in_the_window(self):
        self.reply(events=[{"type": "result", "is_error": False, "result": "ok", "session_id": "s"}])
        meta = self.start("claude", "--why", "second vendor for review")
        self.cli("clean", meta["id"], "--verdict", "rework", "--note", "missed the locale case")
        now = dt.datetime.now(dt.timezone.utc)
        recent, old = (now - dt.timedelta(hours=1)).isoformat(), (now - dt.timedelta(days=30)).isoformat()
        def tool(name, when, **inp):
            return {"type": "assistant", "timestamp": when, "cwd": "/work/app",
                    "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]}}
        projects = self.root / ".claude" / "projects"
        self.write_jsonl(projects / "app" / "coded.jsonl", [
            {"type": "user", "timestamp": old, "cwd": "/work/app", "message": {"content": "old ask"}},
            tool("Edit", old),  # before the window: not counted
            {"type": "user", "timestamp": recent, "message": {"content": "<system-reminder>x</system-reminder>"}},
            {"type": "user", "timestamp": recent, "message": {"content": "fix the export"}},
            tool("Edit", recent), tool("Write", recent),
            tool("Bash", recent, command="agent-dispatch run --engine codex --brief b.md --why x"),
            {"type": "assistant", "timestamp": recent, "isSidechain": True,
             "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {}}]}}])
        self.write_jsonl(projects / "app" / "stale.jsonl", [tool("Edit", old)])
        self.write_jsonl(projects / "wt" / "engine.jsonl", [
            {**tool("Edit", recent), "cwd": str(self.root / ".agent-dispatch" / "worktrees" / "r1")}])
        sessions = self.root / ".codex" / "sessions" / "2026" / "12" / "05"
        def codex(originator, *calls):
            return [{"type": "session_meta", "timestamp": recent,
                     "payload": {"originator": originator, "cwd": "/work/lib", "timestamp": recent}},
                    {"type": "response_item", "timestamp": recent, "payload": {
                        "type": "message", "role": "user",
                        "content": [{"type": "input_text", "text": "speed up import"}]}},
                    *({"type": "response_item", "timestamp": recent,
                       "payload": {"type": "custom_tool_call", "name": "exec", "input": c}} for c in calls)]
        self.write_jsonl(sessions / "desktop.jsonl", codex("Codex Desktop", "apply_patch <<'P'\n*** Begin Patch"))
        self.write_jsonl(sessions / "engine.jsonl", codex("codex_exec", "apply_patch x"))

        report = self.cli("review", "--print")
        self.assertIn("| claude | cli-default / cli-default | code | 1 | 0 | 1 | 0 | 0 | 0 |", report)
        self.assertIn(f"`{meta['id']}` unknown→claude (cli-default / cli-default) | — | **rework** | why: second vendor for review "
                      "| review: missed the locale case", report)
        self.assertIn("| claude | 1 | 0 | 0 | 1 | 0 | 2 | 1 | 0 |", report)
        self.assertIn("| codex | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 |", report)
        self.assertIn("— fix the export", report)
        self.assertIn("— speed up import", report)
        self.assertNotIn("old ask", report)
        self.cli("review")
        written, = (self.state / "reviews").glob("*.md")
        self.assertEqual(written.read_text().strip(), report.strip())

    def test_orchestrator_is_read_from_the_environment(self):
        orchestrator = self.dispatch["orchestrator"]
        clean_env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE" and not k.startswith("CODEX_")}
        with patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(orchestrator(), "unknown")
            with patch.dict(os.environ, CODEX_THREAD_ID="t"):
                self.assertEqual(orchestrator(), "codex")
            with patch.dict(os.environ, CLAUDECODE="1"):
                self.assertEqual(orchestrator(), "claude")
                with patch.dict(os.environ, CODEX_THREAD_ID="t"):  # Codex started from Claude's terminal
                    self.assertEqual(orchestrator(), "codex")

    def test_run_records_the_session_that_dispatched_it(self):
        # Several orchestrator sessions dispatch from this Mac at once; run-retro lists a run only in the retro
        # of the session recorded here (2026-12-06: a retro listed 5 runs, 4 of them other sessions').
        claude = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "e25889d2-fafa-4f8f-a760-ce3b2806362e"}
        # A Codex started from a Claude Code terminal also carries that session's variables (seen 2026-12-06).
        codex = {**claude, "CODEX_THREAD_ID": "01a24db5-205e-77f3-a1f1-da8e25478762"}
        cases = (("claude", claude, "codex", claude["CLAUDE_CODE_SESSION_ID"]),
                 ("codex", codex, "claude", codex["CODEX_THREAD_ID"]),
                 ("neither", {}, "codex", None))
        for name, env, engine, recorded in cases:
            with self.subTest(name):
                self.reply(events=[{"type": "thread.started", "thread_id": "t"}] if engine == "codex" else
                           [{"type": "result", "is_error": False, "result": "ok", "session_id": "s"}])
                clean = {k: v for k, v in os.environ.items()
                         if k not in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID") and not k.startswith("CODEX_")}
                with patch.dict(os.environ, {**clean, **env}, clear=True):
                    meta = self.start(engine, name=name)
                self.assertEqual(meta.get("orchestrator_session"), recorded)

    def test_an_orchestrator_does_not_dispatch_to_itself(self):
        for env, engine in (({"CLAUDECODE": "1"}, "claude"), ({"CODEX_THREAD_ID": "t"}, "codex")):
            with self.subTest(engine=engine):
                clean_env = {k: v for k, v in os.environ.items()
                             if k != "CLAUDECODE" and not k.startswith("CODEX_")}
                with patch.dict(os.environ, {**clean_env, **env}, clear=True):
                    output = self.cli("run", "--repo", self.repo, "--engine", engine, "--brief",
                                      self.brief, expected=1)
                self.assertIn("do this work yourself", output)
        self.assertFalse(self.calls.exists())

    def test_large_checkout_needs_sparse(self):
        # Measured from the tracked files at the base, not the repository's name.
        with patch.dict(self.dispatch["cmd_run"].__globals__, {"SPARSE_ABOVE_BYTES": 1}):
            output = self.cli("run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief,
                              expected=1)
        self.assertIn("pass --sparse", output)
        self.assertIn("GB at HEAD", output)
        self.assertFalse(self.calls.exists())

    def test_worktree_lock_retry_and_cleanup(self):
        dispatch = self.dispatch
        real_git = dispatch["git"]
        calls = {"n": 0}
        def flaky(repo, *args, check=True):
            if args[:2] == ("worktree", "add") and calls["n"] < 2:
                calls["n"] += 1
                raise subprocess.CalledProcessError(255, ["git"], stderr="fatal: Unable to create '/x/.git/refs.lock': File exists.")
            return real_git(repo, *args, check=check)
        dispatch["add_worktree"].__globals__["git"] = flaky
        time_module = dispatch["add_worktree"].__globals__["time"]
        real_sleep = time_module.sleep
        time_module.sleep = lambda s: None
        try:
            out = self.tmp / "lockrun"
            out.mkdir()
            dispatch["add_worktree"](self.repo, out, self.tmp / "wt-lock", "dispatch/lock-test", "HEAD")
            self.assertEqual(calls["n"], 2)
            self.assertTrue((self.tmp / "wt-lock").is_dir())
            calls["n"] = -100  # always fail
            def broken(repo, *args, check=True):
                if args[:2] == ("worktree", "add"):
                    raise subprocess.CalledProcessError(128, ["git"], stderr="fatal: invalid reference: nope")
                return real_git(repo, *args, check=check)
            dispatch["add_worktree"].__globals__["git"] = broken
            out2 = self.tmp / "badrun"
            out2.mkdir()
            with self.assertRaises(SystemExit):
                dispatch["add_worktree"](self.repo, out2, self.tmp / "wt-bad", "dispatch/bad", "nope")
            self.assertFalse(out2.exists())
            self.assertNotIn("dispatch/bad", real_git(self.repo, "branch", "--list", "dispatch/bad"))
        finally:
            dispatch["add_worktree"].__globals__["git"] = real_git
            time_module.sleep = real_sleep

    def test_stderr_outages(self):
        for index, diagnostic in enumerate(("HTTP 503", "Service Unavailable",
                                            "service temporarily unavailable", "Overloaded",
                                            "502 Bad Gateway")):
            with self.subTest(diagnostic=diagnostic):
                self.reply(stderr=diagnostic, exit=1)
                meta = self.start("codex", name=f"stderr-{index}", expected=75)
                self.assertEqual(meta["status"], "unavailable")

    def test_setup_baseline_diff_and_apply(self):
        (self.repo / "tracked").write_text("dirty\n")
        setup = ("mkdir node_modules && touch node_modules/package && echo setup > prepared "
                 "&& cat tracked && echo prepared >> tracked")
        self.reply(edit="engine result\n")
        meta = self.start("codex", "--with-dirty", "--setup", setup)
        self.assertEqual((self.out / "setup.log").read_text(), "dirty\n")
        self.assertEqual(meta["setup"], setup)
        self.assertEqual(meta["setup_exit"], 0)
        self.assertGreaterEqual(meta["setup_seconds"], 0)
        self.assertEqual(self.git(meta["worktree"], "rev-parse", "HEAD"), meta["base_sha"])
        self.assertEqual(self.git(meta["worktree"], "log", "-1", "--format=%s"),
                         "agent-dispatch baseline (setup)")
        self.assertIn("uncommitted state", self.git(meta["worktree"], "log", "-1", "--format=%s", "HEAD^"))
        diff = self.cli("diff", meta["id"])
        self.assertEqual([line for line in diff.splitlines() if line.startswith("diff --git")],
                         ["diff --git a/engine.txt b/engine.txt"])
        self.cli("apply", meta["id"])
        self.assertEqual((self.repo / "engine.txt").read_text(), "engine result\n")
        self.assertEqual((self.repo / "tracked").read_text(), "dirty\n")
        self.assertFalse((self.repo / "prepared").exists())
        self.assertFalse((self.repo / "node_modules").exists())

    def test_ignored_setup_needs_no_commit(self):
        meta = self.start("codex", "--setup", "mkdir node_modules")
        self.assertEqual(meta["base_sha"], self.git(self.repo, "rev-parse", "HEAD"))

    def test_diff_and_apply_during_setup(self):
        cli = shlex.join([sys.executable, str(SCRIPT.resolve())])
        setup = f'touch prepared && {cli} diff "${{PWD##*/}}" && {{ {cli} apply "${{PWD##*/}}"; echo "apply $?"; }}'
        meta = self.start("codex", "--setup", setup)
        # Setup output is not an agent change, and a run whose round has not ended cannot be applied.
        log = (self.out / "setup.log").read_text()
        self.assertRegex(log, rf"^agent-dispatch: {meta['id']} is still running; .*\napply 1\n$")
        self.assertFalse((self.repo / "prepared").exists())

    def test_setup_failure_and_timeout(self):
        for name, command, setup_exit in (("failure", "touch partial && echo broke >&2 && exit 7", 7),
                                          ("timeout", "echo waiting && sleep 30", 124)):
            with self.subTest(name=name):
                meta = self.start("codex", "--setup", command, "--setup-timeout", "1",
                                  name=name, expected=1)
                self.assertIn((self.out / "setup.log").read_text().strip(), self.output)
                self.assertEqual(meta["status"], "setup_failed")
                self.assertEqual(meta["setup_exit"], setup_exit)
                self.assertIn("setup_seconds", meta)
                self.assertFalse(self.calls.exists())
                self.assertEqual(self.cli("diff", meta["id"]), "")

    def test_codex_followup_and_numbering(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "first"}], report="Initial report")
        meta = self.start("codex", "--network", "--model", "test-model", "--effort", "high")
        originals = {p: p.read_bytes() for p in self.out.iterdir() if p.name != "meta.json"}
        self.brief.write_text("Fix the review finding.\n")
        self.reply(events=[{"type": "thread.started", "thread_id": "second"}], report="Fixed")
        self.assertIn("---- final report ----\nFixed", self.cli("followup", meta["id"], "--brief", self.brief))
        call = self.last_call()
        args = call["argv"]
        self.assertEqual(args[:3], ["exec", "resume", "first"])
        self.assertEqual(args[-1], "-")
        self.assertEqual(call["cwd"], meta["worktree"])
        self.assertIn('sandbox_mode="workspace-write"', args)
        self.assertIn("sandbox_workspace_write.network_access=true", args)
        self.assertIn('model_reasoning_effort="high"', args)
        self.assertEqual(args[args.index("-m") + 1], "test-model")
        self.assertNotIn("-s", args)
        self.assertNotIn("-C", args)
        self.assertEqual(call["stdin"], (self.out / "followup-1.md").read_text())
        self.assertTrue(call["stdin"].endswith(self.brief.read_text()))
        self.assertIn(meta["worktree"], call["stdin"])
        self.assertEqual((self.out / "followup-1.final.md").read_text(), "Fixed")
        self.assertIn("second", (self.out / "followup-1.events.jsonl").read_text())
        self.assertTrue((self.out / "followup-1.stderr.log").is_file())
        for path, content in originals.items():
            self.assertEqual(path.read_bytes(), content)
        record, = self.meta()["followups"]
        self.assertEqual(record, dict(n=1, started=record["started"], ended=record["ended"],
                                      status="finished", engine_exit=0, errors=[], timeout_seconds=3600,
                                      ran_with=record["ran_with"], usage=record["usage"]))
        self.assertEqual((record["ran_with"]["model"], record["ran_with"]["effort"]), ("test-model", "high"))
        self.assertIn('"followups"', self.cli("status", meta["id"]))
        self.reply(events=[{"type": "turn.failed", "error": {"message": "503"}}], exit=1)
        self.cli("followup", meta["id"], "--brief", self.brief, expected=75)
        self.assertEqual(self.last_call()["argv"][:3], ["exec", "resume", "second"])
        self.assertEqual(self.meta()["session"], "second")
        self.assertEqual(self.meta()["status"], "unavailable")
        self.assertEqual(self.meta()["followups"][1]["errors"], ["503"])
        self.assertEqual((self.out / "followup-2.final.md").read_text(), "")
        self.assertEqual((self.out / "followup-1.final.md").read_text(), "Fixed")

    def test_third_followup_needs_a_checked_premise(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "first"}])
        meta = self.start("codex")
        prompt = (self.out / "brief.md").read_text()
        for rule in ("whole standard", "unchanged code first", "[ran]"):
            self.assertIn(rule, prompt)
        for _ in range(2):
            self.cli("followup", meta["id"], "--brief", self.brief)
        calls = len(self.calls.read_text().splitlines())
        self.assertIn("needs --premise", self.cli("followup", meta["id"], "--brief", self.brief, expected=1))
        self.assertEqual(len(self.calls.read_text().splitlines()), calls)
        self.assertFalse((self.out / "followup-3.md").exists())
        self.cli("followup", meta["id"], "--brief", self.brief, "--premise", "the cache key ignores locale; "
                 "confirmed by a probe")
        self.assertIn("Checked premise: the cache key ignores locale", self.last_call()["stdin"])
        self.assertEqual(len(self.meta()["followups"]), 3)

    def test_followup_refusals(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "first"}], edit="done\n")
        meta = self.start("codex")
        for field, value, reason in (("session", None, "no session"),
                                     ("worktree", str(self.root / "missing"), "missing")):
            with self.subTest(field=field):
                (self.out / "meta.json").write_text(json.dumps({**meta, field: value}))
                self.assertIn(reason, self.cli("followup", meta["id"], "--brief", self.brief, expected=1))
        (self.out / "meta.json").write_text(json.dumps(meta))
        with self.in_flight():
            self.assertIn("still running", self.cli("followup", meta["id"], "--brief", self.brief, expected=1))
        for action, reason in (("apply", "applied"), ("clean", "cleaned")):
            self.cli(action, meta["id"], *(("--verdict", "pass", "--note", "ok") if action == "clean" else ()))
            self.assertIn(reason, self.cli("followup", meta["id"], "--brief", self.brief, expected=1))
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertEqual(list(self.out.glob("followup-*")), [])

    def test_diff_historical_and_missing_worktrees(self):
        self.reply(edit="engine result\n")
        meta = self.start("codex", name="applied")
        live = self.cli("diff", meta["id"])
        self.assertIn("diff --git a/engine.txt b/engine.txt", live)
        self.cli("apply", meta["id"])
        (Path(meta["worktree"]) / "extra.txt").write_text("newer\n")
        self.assertIn("diff --git a/extra.txt b/extra.txt", self.cli("diff", meta["id"]))
        self.assertEqual(self.stderr, "")
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")
        self.cli("diff", meta["id"])
        self.assertEqual((self.stdout, self.stderr), (live, ""))

        self.reply(edit="conflict\n")
        attempted = self.start("codex", name="attempted")
        attempted_diff = self.cli("diff", attempted["id"])
        self.cli("apply", attempted["id"], expected=1)
        self.assertNotIn("applied", self.meta())
        self.cli("clean", attempted["id"], "--verdict", "pass", "--note", "ok")
        self.cli("diff", attempted["id"])
        self.assertEqual((self.stdout, self.stderr), (attempted_diff, ""))

        # A change that was never applied is still there after a clean with a verdict.
        unapplied = self.start("codex", name="unapplied")
        unapplied_diff = self.cli("diff", unapplied["id"])
        self.cli("clean", unapplied["id"], "--verdict", "pass", "--note", "ok")
        self.cli("diff", unapplied["id"])
        self.assertEqual((self.stdout, self.stderr), (unapplied_diff, ""))

        # A record from before `clean` kept the change has nothing to show, and says so.
        record = self.out / "meta.json"
        older = json.loads(record.read_text())
        (self.out / older.pop("kept")["patch"]).unlink()
        record.write_text(json.dumps(older))
        self.cli("diff", unapplied["id"], expected=1)
        self.assertEqual(self.stdout, "")
        self.assertRegex(self.stderr, r"worktree.*patch")
        self.assertNotIn("Traceback", self.stderr)

    def test_metrics_setup_failure_is_timed_without_a_verdict(self):
        meta = self.start("codex", "--setup", "echo broke >&2 && exit 7", "--setup-timeout", "5",
                          name="setup-metrics", expected=1)
        self.assertEqual(meta["status"], "setup_failed")
        self.assertNotIn("verdict", meta)
        self.assertEqual(meta["metrics"]["elapsed_seconds"], wall_seconds(meta))
        self.assertGreaterEqual(meta["metrics"]["elapsed_seconds"], 0)
        self.assertEqual(meta["metrics"]["interventions"], 0)
        self.assertEqual(meta["metrics"]["rework"], {
            "followup_corrections": 0, "recorded": False})
        shown = status_meta(self.cli("status", meta["id"]))
        self.assertEqual(shown["metrics"], meta["metrics"])
        self.assertNotIn("verdict", shown)
        self.assertEqual(self.meta()["metrics"], meta["metrics"])

    def test_metrics_followup_gap_clarification_and_clean_fix(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "m1"}], report="Done",
                   edit="engine result\n")
        with patch.dict(os.environ, CLAUDECODE="1"):
            meta = self.start("codex", "--task", "MET-1", name="metrics")
        self.assertEqual(meta["orchestrator"], "claude")
        self.assertNotIn("verdict", meta)
        self.assertEqual(meta["metrics"]["elapsed_seconds"], wall_seconds(meta))
        self.assertEqual(meta["metrics"]["interventions"], 0)
        self.assertFalse(meta["metrics"]["rework"]["recorded"])
        self.assertEqual(status_meta(self.cli("status", meta["id"]))["metrics"], meta["metrics"])

        stored = self.meta()
        stored["started"] = (dt.datetime.fromisoformat(stored["started"]) - dt.timedelta(seconds=45)
                             ).isoformat(timespec="seconds")
        (self.out / "meta.json").write_text(json.dumps(stored, indent=2) + "\n")
        self.brief.write_text("What does the report mean?\n")
        self.reply(events=[{"type": "thread.started", "thread_id": "m2"}], report="It means done.")
        self.cli("followup", meta["id"], "--brief", self.brief, "--clarification")
        asked = self.meta()
        self.assertTrue(asked["followups"][0]["clarification"])
        self.assertGreaterEqual(asked["metrics"]["elapsed_seconds"], 45)
        self.assertEqual(asked["metrics"]["elapsed_seconds"], wall_seconds(asked))
        turn = asked["followups"][0]
        turn_seconds = round((dt.datetime.fromisoformat(turn["ended"])
                              - dt.datetime.fromisoformat(turn["started"])).total_seconds())
        self.assertGreater(asked["metrics"]["elapsed_seconds"], turn_seconds)
        self.assertEqual(asked["metrics"]["interventions"], 1)
        self.assertEqual(asked["metrics"]["rework"]["followup_corrections"], 0)

        before = self.meta()["metrics"]
        self.cli("status", meta["id"])
        self.cli("diff", meta["id"])
        self.cli("list")
        self.assertEqual(self.meta()["metrics"], before)

        self.brief.write_text("Fix the boundary.\n")
        self.reply(events=[{"type": "thread.started", "thread_id": "m3"}], report="Fixed.")
        self.cli("followup", meta["id"], "--brief", self.brief)
        corrected = self.meta()
        self.assertNotIn("clarification", corrected["followups"][1])
        self.assertEqual(corrected["metrics"]["interventions"], 2)
        self.assertEqual(corrected["metrics"]["rework"]["followup_corrections"], 1)
        self.assertTrue(corrected["metrics"]["rework"]["recorded"])
        self.cli("apply", meta["id"])
        self.assertEqual(self.meta()["metrics"], corrected["metrics"])

        with patch.dict(os.environ, CODEX_THREAD_ID="thread"):
            self.cli("clean", meta["id"], "--verdict", "pass", "--fixed-by-orchestrator",
                     "--note", "tightened one check")
        line, = (self.state / "routing-log.md").read_text().splitlines()
        final = self.meta()["metrics"]
        self.assertIn("claude→codex | MET-1 | pass |", line)
        self.assertIn(f"({meta['id']})", line)
        self.assertEqual(final["interventions"], 3)
        self.assertEqual(final["rework"]["followup_corrections"], 1)
        self.assertTrue(final["rework"]["recorded"])
        self.assertIn("interventions=3, rework=yes, corrections=1, supervisor_fix=True", line)
        self.assertEqual(line.count("interventions"), 1)
        with patch.dict(os.environ, CODEX_THREAD_ID="thread"):
            self.cli("clean", meta["id"], "--fixed-by-orchestrator", "--verdict", "rework",
                     "--note", "again")
        self.assertEqual((self.state / "routing-log.md").read_text().splitlines(), [line])
        self.assertEqual(self.meta()["metrics"]["interventions"], 3)
        self.assertEqual(self.meta()["verdict"], "pass")

    def test_metrics_verdict_rework_is_not_read_from_the_note(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "p"}], report="ok")
        passed = self.start("codex", name="passed")
        self.cli("clean", passed["id"], "--verdict", "pass", "--note", "no rework needed")
        self.assertFalse(self.meta()["metrics"]["rework"]["recorded"])
        self.assertEqual(self.meta()["metrics"]["interventions"], 0)
        self.reply(events=[{"type": "thread.started", "thread_id": "f"}], report="no")
        failed = self.start("codex", name="failedrun")
        self.cli("clean", failed["id"], "--verdict", "fail", "--note", "rework the whole thing")
        self.assertFalse(self.meta()["metrics"]["rework"]["recorded"])
        self.assertEqual(self.meta()["metrics"]["interventions"], 0)
        self.reply(events=[{"type": "thread.started", "thread_id": "r"}], report="no")
        reworked = self.start("codex", name="reworked")
        self.cli("clean", reworked["id"], "--verdict", "rework", "--note", "review found a hole")
        self.assertTrue(self.meta()["metrics"]["rework"]["recorded"])
        self.assertEqual(self.meta()["metrics"]["interventions"], 0)
        text = (self.state / "routing-log.md").read_text()
        self.assertEqual(text.count("rework=no"), 2)
        self.assertEqual(text.count("rework=yes"), 1)


class RetiredEngineTest(DispatchBase):
    def test_ergo_is_not_a_run_option(self):
        self.assertNotIn("ergo", self.cli("run", "--help"))
        output = self.cli("run", "--engine", "ergo", "--brief", self.brief, expected=2)
        self.assertIn("invalid choice", output)
        self.assertFalse((self.state / "runs").exists())

    def test_followup_of_a_retired_engine_preserves_the_run(self):
        run = self.state / "runs" / "historical"
        run.mkdir(parents=True)
        meta = {"id": run.name, "engine": "ergo", "worktree": str(self.repo),
                "session": "historical-session", "status": "finished", "kind": "code"}
        record = run / "meta.json"
        record.write_text(json.dumps(meta))
        # Keep the fixture offline even if a retired adapter is accidentally enabled again.
        with patch.dict(self.dispatch["main"].__globals__, run_engine=lambda *a, **kw: 0):
            output = self.cli("followup", run.name, "--brief", self.brief, expected=1)
        self.assertIn("no longer supported", output)
        self.assertEqual(json.loads(record.read_text()), meta)
        self.assertFalse((run / "followup-1.md").exists())


def wall_seconds(meta):
    """Seconds from the dispatch start to the latest stored engine return."""
    end = meta.get("ended")
    for item in meta.get("followups") or []:
        if isinstance(item, dict) and item.get("ended"):
            end = item["ended"]
    return round((dt.datetime.fromisoformat(end) - dt.datetime.fromisoformat(meta["started"])).total_seconds())


def status_meta(text):
    return json.JSONDecoder().raw_decode(text)[0]


if __name__ == "__main__":
    unittest.main()

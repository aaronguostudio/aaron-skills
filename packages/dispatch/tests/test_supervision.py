"""Who is working on a run: a dispatcher that dies, commands that arrive while a round is in flight,
and what `clean` keeps of a change before it removes the worktree."""
import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time
from unittest.mock import patch

from test_engine import SCRIPT, DispatchBase  # puts the package and contract.py on the path
import contract

# A stand-in agent that names its session, writes one file, waits, then writes a second: a dispatcher
# killed during the wait shows whether the agent went on working and whether the session was kept.
SLOW_AGENT = """
import json, os, sys, time
from pathlib import Path

sys.stdin.read()
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s-1", "model": "stand-in"}), flush=True)
Path("step1.txt").write_text("one\\n")
Path(os.environ["AGENT_PID_FILE"]).write_text(str(os.getpid()))
time.sleep(float(os.environ.get("AGENT_SLEEP", "0")))
Path("step2.txt").write_text("two\\n")
print(json.dumps({"type": "result", "is_error": False, "result": "done", "session_id": "s-1"}), flush=True)
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Supervision(DispatchBase):
    def setUp(self):
        super().setUp()
        (self.root / "bin" / "claude").write_text(f"#!{sys.executable}\n" + SLOW_AGENT)
        self.pid_file = self.root / "agent.pid"
        os.environ["AGENT_PID_FILE"] = str(self.pid_file)
        os.environ["AGENT_SLEEP"] = "0"

    def background(self, *args, sleep):
        """A dispatcher of its own, as an orchestrator's background task is, with the agent waiting `sleep`
        seconds between its two writes. Returns the process once the agent has made the first."""
        self.pid_file.unlink(missing_ok=True)
        process = subprocess.Popen([sys.executable, str(SCRIPT), *map(str, args)],
                                   env={**os.environ, "AGENT_SLEEP": str(sleep)},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.wait(self.pid_file.exists, "the agent to start")
        return process, int(self.pid_file.read_text())

    def wait(self, condition, what, seconds=10):
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"waited {seconds}s for {what}")
            time.sleep(.05)

    def holder(self, marker, content=""):
        """A process that holds `marker` the way a round's process does: inherited, open for reading and
        writing, in a session of its own."""
        fd = os.open(marker, os.O_RDWR | os.O_CREAT)
        os.write(fd, content.encode())
        fcntl.flock(fd, fcntl.LOCK_SH)
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], pass_fds=(fd,),
                                   start_new_session=True)
        os.close(fd)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def run_in_background(self, name, sleep):
        process, agent = self.background("run", "--repo", self.repo, "--engine", "claude", "--kind", "code",
                                         "--why", "fixture", "--brief", self.brief, "--name", name, sleep=sleep)
        self.out, = (self.state / "runs").glob(f"*-{name}")
        return process, agent

    def test_a_killed_dispatcher_stops_its_agent_and_closes_the_round(self):
        process, agent = self.run_in_background("orphan", sleep=6)
        worktree = Path(self.meta()["worktree"])
        process.send_signal(signal.SIGKILL)
        process.wait()

        # Nobody supervises the agent any more, so it must not go on working: well before its second write.
        self.wait(lambda: not alive(agent), "the agent to be stopped", seconds=4)
        self.assertFalse((worktree / "step2.txt").exists())
        # The record is closed without anyone running a command, with what the round left behind.
        self.wait(lambda: self.meta()["status"] != "running", "the record to be closed", seconds=6)
        meta = self.meta()
        self.assertEqual((meta["status"], meta["session"], meta["engine_exit"]), ("stopped", "s-1", None))
        self.assertIn("dispatcher", meta["errors"][0])
        self.assertEqual(contract.validate_run_record(meta), [])
        self.assertEqual((worktree / "step1.txt").read_text(), "one\n")

        # `stop` no longer reports a request nobody will read, and the documented ways on work.
        self.assertIn("is stopped", self.cli("stop", meta["id"], expected=1))
        self.cli("check", meta["id"], "--cmd", "test -f step1.txt")
        self.cli("followup", meta["id"], "--resume")
        meta = self.meta()
        self.assertEqual((meta["status"], meta["followups"][0]["resume"]), ("finished", True))
        self.assertEqual((worktree / "step2.txt").read_text(), "two\n")

    def test_the_guard_stops_the_agent_even_when_no_command_can_start(self):
        process, agent = self.run_in_background("no-cli", sleep=6)
        plugins = Path(os.environ["AARON_DISPATCH_PLUGINS"])
        plugins.mkdir(exist_ok=True)
        broken = plugins / "broken.py"
        broken.write_text("raise RuntimeError('a plugin that cannot be imported')\n")
        self.addCleanup(broken.unlink, missing_ok=True)
        process.send_signal(signal.SIGKILL)
        process.wait()
        self.wait(lambda: not alive(agent), "the agent to be stopped", seconds=4)
        self.assertFalse((Path(self.meta()["worktree"]) / "step2.txt").exists())
        self.assertEqual(self.meta()["status"], "running")  # nothing could run to close it
        broken.unlink()
        # The first command that can run closes the round (once the guard has let go of the run).
        self.wait(lambda: self.cli("list") is not None and self.meta()["status"] == "stopped", "the round to be closed")

    def test_a_dispatcher_killed_during_a_followup_leaves_a_numbered_round(self):
        meta = self.start("claude", name="second")
        self.assertEqual(meta["status"], "finished")
        note = self.root / "more.md"
        note.write_text("One more thing.\n")
        process, agent = self.background("followup", meta["id"], "--brief", note, sleep=6)
        process.send_signal(signal.SIGTERM)
        process.wait()

        self.wait(lambda: not alive(agent), "the agent to be stopped", seconds=4)
        self.wait(lambda: self.meta()["status"] != "running", "the record to be closed", seconds=6)
        meta = self.meta()
        cut, = meta["followups"]
        self.assertEqual((meta["status"], cut["n"], cut["status"], cut["engine_exit"]), ("stopped", 1, "stopped", None))
        self.assertLessEqual(cut["started"], cut["ended"])
        self.assertEqual(contract.validate_run_record(meta), [])
        # The next round is the second: the cut one keeps its number and its files.
        self.cli("followup", meta["id"], "--resume")
        self.assertEqual([(f["n"], f["status"]) for f in self.meta()["followups"]], [(1, "stopped"), (2, "finished")])

    def test_an_interrupted_dispatcher_closes_its_own_round(self):
        process, agent = self.run_in_background("interrupted", sleep=6)
        process.send_signal(signal.SIGINT)  # Ctrl-C: Python unwinds, so the dispatcher can say how it ended
        process.wait()
        # No guard is left to do it and no later command has run: the record is right when the process ends.
        meta = self.meta()
        self.assertEqual((meta["status"], meta["session"], meta["engine_exit"]), ("stopped", "s-1", None))
        self.assertFalse(alive(agent))
        self.assertFalse((Path(meta["worktree"]) / "step2.txt").exists())
        self.assertEqual(contract.validate_run_record(meta), [])

    def test_an_agent_nobody_guards_is_stopped_before_its_round_is_closed(self):
        # The guard can be killed before its dispatcher (a session torn down, the memory guard), or never
        # start. Then the next command finds the agent by the marker it holds and stops it first.
        process, agent = self.run_in_background("unguarded", sleep=6)
        run, worktree = self.meta()["id"], Path(self.meta()["worktree"])
        children = subprocess.run(["pgrep", "-P", str(process.pid)], capture_output=True, text=True).stdout.split()
        guards = [int(pid) for pid in children if int(pid) != agent]
        self.assertEqual(len(guards), 1, children)
        os.kill(guards[0], signal.SIGKILL)
        process.send_signal(signal.SIGKILL)
        process.wait()
        self.assertTrue(alive(agent))  # nothing has stopped it: this is the case under test
        self.cli("clean", run, "--verdict", "fail", "--note", "its dispatcher died")
        self.assertFalse(alive(agent))
        meta = self.meta()
        self.assertEqual((meta["status"], meta["verdict"], worktree.exists()), ("stopped", "fail", False))
        kept = (self.out / meta["kept"]["patch"]).read_text()
        self.assertIn("step1.txt", kept)
        self.assertNotIn("step2.txt", kept)  # the agent never got to write it: nothing was written after the patch
        self.assertEqual(list(self.out.glob(".proc-*")), [])

    def test_a_child_that_ignores_the_first_signal_and_holds_no_marker_is_stopped_too(self):
        # The agent ends at the first signal and the marker comes free; its child, started the way Python
        # starts one (inherited files closed) and deaf to that signal, would go on writing.
        child = ("import os, signal, time\nfrom pathlib import Path\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                 "Path(os.environ['AGENT_PID_FILE']).with_suffix('.child').write_text(str(os.getpid()))\n"
                 "time.sleep(30)\n")
        spawn = f"import subprocess\nsubprocess.Popen([sys.executable, '-c', {child!r}])"
        (self.root / "bin" / "claude").write_text(
            f"#!{sys.executable}\n" + SLOW_AGENT.replace("sys.stdin.read()", "sys.stdin.read()\n" + spawn))
        child_file = self.pid_file.with_suffix(".child")
        process, agent = self.run_in_background("deaf-child", sleep=30)
        self.wait(child_file.exists, "the agent's child")
        child_pid = int(child_file.read_text())
        self.addCleanup(lambda: alive(child_pid) and os.kill(child_pid, signal.SIGKILL))
        self.addCleanup(lambda: alive(agent) and os.kill(agent, signal.SIGKILL))
        guards = [int(pid) for pid in subprocess.run(["pgrep", "-P", str(process.pid)], capture_output=True,
                                                     text=True).stdout.split() if int(pid) != agent]
        os.kill(guards[0], signal.SIGKILL)
        process.send_signal(signal.SIGKILL)
        process.wait()
        self.cli("list")
        self.assertEqual(self.meta()["status"], "stopped")
        self.wait(lambda: not alive(agent) and not alive(child_pid), "the agent and its child to be gone", seconds=2)

    def test_only_what_holds_a_marker_is_stopped_and_a_round_is_not_closed_before_it_is(self):
        meta = self.start("claude", name="held-open")
        stale = json.dumps({**meta, "status": "running", "pid": 12345678})
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        marker = self.out / ".proc-test"
        supervise = self.dispatch["supervise"]

        def nothing_done():
            self.cli("list")
            self.assertEqual((self.out / "meta.json").read_text(), stale)
            self.assertIn("could not be stopped", self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x",
                                                           expected=1))
            self.assertTrue(Path(meta["worktree"]).is_dir())

        # Held, but not the way a round's process holds it (someone reading the file): nobody is
        # signalled, whatever the file says.
        (self.out / "meta.json").write_text(stale)
        marker.write_text(str(bystander.pid))
        reader = subprocess.Popen(
            [sys.executable, "-c", "import fcntl, sys, time\nf = open(sys.argv[1])\nfcntl.flock(f, fcntl.LOCK_SH)\n"
                                   "print('held', flush=True)\ntime.sleep(30)", marker],
            stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(reader.wait)
        self.addCleanup(reader.kill)
        self.addCleanup(reader.stdout.close)
        self.assertEqual(reader.stdout.readline(), "held\n")
        nothing_done()
        self.assertEqual((reader.poll(), bystander.poll()), (None, None))
        reader.kill()
        reader.wait()
        marker.unlink()
        # Held by a process of the round, on a system that cannot say which process that is.
        holder = self.holder(marker, str(bystander.pid))
        with patch.object(supervise, "holders", return_value=None):
            nothing_done()
        self.assertIsNone(holder.poll())
        # Found: it is stopped, the round is closed, and the process the file happens to name is not touched.
        self.cli("list")
        self.assertEqual((self.meta()["status"], marker.exists()), ("stopped", False))
        self.assertEqual(holder.wait(2), -signal.SIGTERM)
        self.assertIsNone(bystander.poll())

    def test_an_interrupted_dispatcher_stops_what_its_round_started_before_it_closes_the_round(self):
        # Interrupted between starting a process and watching it: nothing else would stop that process.
        meta = self.start("claude", name="cut-early")
        (self.out / "meta.json").write_text(json.dumps({**meta, "status": "running"}))
        holder = self.holder(self.out / ".proc-test")
        with self.assertRaises(KeyboardInterrupt), self.dispatch["supervise"].owned(self.out):
            raise KeyboardInterrupt
        self.assertIsNotNone(holder.poll())
        self.assertEqual(self.meta()["status"], "stopped")

    def test_what_a_finished_check_leaves_running_does_not_outlive_the_worktree(self):
        meta = self.start("claude", name="left-behind")
        writer = ("import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\n"
                  "while True:\n    try:\n        open('late.txt', 'a').write('x')\n    except OSError:\n        pass\n"
                  "    time.sleep(.05)\n")  # it goes on whatever becomes of the worktree: only a signal ends it
        # A parent that starts a child and ends: the child closes inherited files or keeps them (Python
        # closes them unless told otherwise), and stays in the parent's process group or leaves it.
        parent = ("import subprocess, sys, time\nfrom pathlib import Path\n"
                  "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]], close_fds=sys.argv[3] == 'closes',"
                  " start_new_session=sys.argv[4] == 'leaves')\n"
                  "while not Path(sys.argv[2]).exists():\n    time.sleep(.02)\n")

        def leave(fds, group):
            pid_file = self.root / f"{fds}-{group}.pid"
            self.cli("check", meta["id"], "--cmd", shlex.join([sys.executable, "-c", parent, writer, str(pid_file),
                                                               fds, group]))
            left = int(pid_file.read_text())
            self.addCleanup(lambda: alive(left) and os.kill(left, signal.SIGKILL))
            return left

        # In the group: it ends with the check, whether or not it holds the marker.
        for fds in ("closes", "keeps"):
            left = leave(fds, "stays")
            self.wait(lambda: not alive(left), f"the child that {fds} the marker to end with its check", seconds=2)
        self.assertEqual(list(self.out.glob(".proc-*")), [])
        # Out of the group but holding the marker: later rounds leave it alone, `clean` stops it first.
        left = leave("keeps", "leaves")
        self.cli("check", meta["id"], "--cmd", "true")
        self.assertEqual((alive(left), len(list(self.out.glob(".proc-*")))), (True, 1))
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        self.wait(lambda: not alive(left), "the child that left the group to be stopped", seconds=2)
        self.assertEqual((Path(meta["worktree"]).exists(), list(self.out.glob(".proc-*"))), (False, []))

    def test_a_round_that_died_during_setup_ends_when_setup_last_wrote(self):
        meta = self.start("claude", "--setup", "echo made > generated", name="in-setup")
        for name, age in (("brief.md", 60), ("events.jsonl", 60), ("stderr.log", 60), ("setup.log", 20)):
            if (self.out / name).exists():
                os.utime(self.out / name, (time.time() - age,) * 2)
        (self.out / "meta.json").write_text(json.dumps({**meta, "status": "running", "pid": 12345678}))
        self.cli("list")
        stamp = self.dispatch["supervise"].stamp
        self.assertEqual((self.meta()["status"], self.meta()["ended"]), ("stopped", stamp(self.out / "setup.log")))
        self.assertNotEqual(stamp(self.out / "setup.log"), stamp(self.out / "brief.md"))

    def test_a_round_whose_events_cannot_be_read_is_still_closed(self):
        (self.root / "bin" / "codex").write_text((self.root / "bin" / "claude").read_text())
        meta = self.start("claude", name="damaged")
        (self.out / "events.jsonl").write_text("null\n[1]\n\"text\"\n" + (self.out / "events.jsonl").read_text())
        for engine in ("claude", "codex"):
            (self.out / "meta.json").write_text(json.dumps({**meta, "engine": engine, "status": "running",
                                                            "pid": 12345678}))
            self.assertNotIn("could not close", self.cli("list"))
            self.assertEqual(self.meta()["status"], "stopped", engine)
        # Whatever an adapter (a plugin's too) does with such a file, the round is closed.
        (self.out / "meta.json").write_text(json.dumps({**meta, "status": "running", "pid": 12345678}))
        with patch.object(self.dispatch["adapters"].get("claude"), "session", side_effect=AttributeError("get")):
            self.assertNotIn("could not close", self.cli("list"))
        self.assertEqual(self.meta()["status"], "stopped")

    def test_a_round_that_started_and_died_while_a_command_waited_is_closed_before_the_command_acts(self):
        meta = self.start("claude", name="gap")
        supervise = self.dispatch["supervise"]
        real = supervise.run_lock

        def lock_after_a_dead_followup(out):
            # Between the command's first look and its lock: a follow-up started and its dispatcher died.
            (out / "meta.json").write_text(json.dumps({**meta, "status": "running", "pid": 12345678}))
            return real(out)

        with patch.object(supervise, "run_lock", lock_after_a_dead_followup):
            self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        self.assertEqual((self.meta()["status"], self.meta()["verdict"]), ("stopped", "fail"))

    def test_a_dispatcher_killed_during_setup_or_a_baseline_check_stops_it(self):
        command = "echo started > first; sleep 5; echo late > second"
        for flag in ("--setup", "--check"):
            with self.subTest(flag=flag):
                name = flag.strip("-")
                process = subprocess.Popen(
                    [sys.executable, str(SCRIPT), "run", "--repo", str(self.repo), "--engine", "claude", "--kind",
                     "code", "--why", "fixture", "--brief", str(self.brief), "--name", name, flag, command],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.addCleanup(process.wait)
                self.addCleanup(lambda: process.poll() is None and process.kill())
                self.wait(lambda: any((self.state / "worktrees").glob(f"*-{name}/first")), f"{name} to start")
                self.out, = (self.state / "runs").glob(f"*-{name}")
                marker, = self.out.glob(".proc-*")
                group = int(marker.read_text().split()[0])
                process.send_signal(signal.SIGKILL)
                process.wait()
                self.wait(lambda: not alive(group), f"{name} to be stopped")
                self.wait(lambda: self.meta()["status"] == "stopped", "the guard to close the round")
                self.assertFalse((Path(self.meta()["worktree"]) / "second").exists())

    def test_a_followup_cut_before_its_agent_started_keeps_what_it_was_started_with(self):
        meta = self.start("claude", name="early")
        adapter = self.dispatch["adapters"].get("claude")
        with patch.object(adapter, "begin", side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            self.cli("followup", meta["id"], "--brief", self.brief, "--timeout", "42", "--clarification")
        cut = self.meta()["followups"][-1]
        self.assertEqual((cut["status"], cut["clarification"], cut["timeout_seconds"]), ("stopped", True, 42))

    def test_a_dispatcher_that_cannot_print_closes_its_round(self):
        # Its reader went away (a closed terminal, a consumer that stopped reading): the first print fails.
        process = subprocess.Popen([sys.executable, str(SCRIPT), "run", "--repo", str(self.repo), "--engine", "claude",
                                    "--kind", "code", "--why", "fixture", "--brief", str(self.brief), "--name",
                                    "deaf"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        process.stdout.close()
        self.assertIn(b"BrokenPipeError", process.stderr.read())
        process.stderr.close()
        process.wait()
        self.out, = (self.state / "runs").glob("*-deaf")
        self.assertEqual(self.meta()["status"], "stopped")

    def test_a_cut_resume_round_is_still_a_resume(self):
        os.environ["AGENT_SLEEP"] = "4"
        meta = self.start("claude", "--timeout", "1", name="resumed", expected=124)
        os.environ["AGENT_SLEEP"] = "0"
        for _ in range(2):
            process, agent = self.background("followup", meta["id"], "--resume", sleep=5)
            process.send_signal(signal.SIGINT)
            process.wait()
        meta = self.meta()
        self.assertEqual([(item["status"], item.get("resume"), item["timeout_seconds"]) for item in meta["followups"]],
                         [("stopped", True, 3600)] * 2)
        self.assertEqual(contract.validate_run_record(meta), [])
        # Two rounds that only resumed are not two fixes that failed: the first correction needs no premise.
        self.cli("followup", meta["id"], "--brief", self.brief)

    def test_a_round_of_an_adapter_that_cannot_name_its_session_is_closed_without_one(self):
        registry = self.dispatch["adapters"]

        class Older(type(registry.get("claude"))):  # a plugin's adapter from before session() existed
            name = "older"
            session = None

        registry.register(Older())
        self.addCleanup(registry.ADAPTERS.pop, "older", None)
        (self.root / "bin" / "older").symlink_to(self.root / "bin" / "claude")
        meta = self.start("older", name="old-adapter")
        (self.out / "meta.json").write_text(json.dumps({**meta, "status": "running", "pid": 12345678, "session": None}))
        self.cli("list")
        self.assertEqual((self.meta()["status"], self.meta()["session"]), ("stopped", None))

    def test_one_round_that_cannot_be_closed_does_not_stop_other_commands(self):
        healthy = self.start("claude", name="healthy")
        broken = self.start("claude", name="broken")
        damaged = json.dumps({**broken, "status": "running", "pid": 12345678, "followups": 5})
        (self.out / "meta.json").write_text(damaged)
        self.assertIn('"status": "finished"', self.cli("status", healthy["id"]))
        self.assertIn(f"could not close the dead round of {broken['id']}", self.stderr)
        self.assertEqual((self.out / "meta.json").read_text(), damaged)

    def test_retro_also_closes_dead_rounds(self):
        meta = self.start("claude", name="before-retro")
        (self.out / "meta.json").write_text(json.dumps({**meta, "status": "running", "pid": 12345678}))
        session = self.root / "session.jsonl"
        session.write_text(json.dumps(dict(type="assistant", timestamp="2026-12-04T16:00:00Z",
                                           message=dict(id="a", model="m", usage={}, content=[]))) + "\n")
        self.cli("retro", "--session", session, "--json")
        self.assertEqual(self.meta()["status"], "stopped")

    def test_a_run_in_flight_is_left_alone_until_its_round_ends(self):
        process, agent = self.run_in_background("live", sleep=3)
        run = self.meta()["id"]
        worktree = Path(self.meta()["worktree"])

        self.cli("list")
        self.cli("status", run)
        self.assertEqual(self.meta()["status"], "running")
        for command in (("clean", run, "--verdict", "fail", "--note", "wrong run"), ("apply", run),
                        ("check", run, "--cmd", "true"), ("followup", run, "--resume")):
            self.assertIn("running", self.cli(*command, expected=1), command[0])
        self.assertTrue(alive(agent))
        self.assertTrue(worktree.is_dir())
        self.assertFalse((self.repo / "step1.txt").exists())

        self.assertEqual(process.wait(timeout=20), 0)
        meta = self.meta()
        self.assertEqual((meta["status"], meta.get("verdict"), meta.get("applied"), meta.get("cleaned")),
                         ("finished", None, None, None))
        self.assertEqual((worktree / "step2.txt").read_text(), "two\n")
        self.assertFalse((self.state / "routing-log.md").exists())
        # Once the round is over the same commands work.
        self.cli("apply", run)
        self.cli("clean", run, "--verdict", "pass", "--note", "ok")
        self.assertEqual((self.repo / "step2.txt").read_text(), "two\n")

    def test_a_record_from_before_the_lock_is_judged_by_its_pid(self):
        meta = self.start("claude", name="older")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        for pid, expected in ((os.getpid(), "running"), (gone.pid, "stopped")):
            (self.out / ".lock").unlink(missing_ok=True)
            (self.out / "meta.json").write_text(json.dumps({**meta, "status": "running", "pid": pid}))
            self.cli("list")
            self.assertEqual(self.meta()["status"], expected, pid)

    def test_a_reader_that_cannot_write_the_state_still_reads_it(self):
        # An agent in a sandbox may ask for `list` or `status`: closing someone's dead round is not its job.
        meta = self.start("claude", name="readonly")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        stale = json.dumps({**meta, "status": "running", "pid": gone.pid})
        for lock in (False, True):
            with self.subTest(lock=lock):
                (self.out / ".lock").unlink(missing_ok=True)
                if lock:
                    (self.out / ".lock").touch()
                (self.out / "meta.json").write_text(stale)
                os.chmod(self.out, 0o555)
                try:
                    self.assertIn(meta["id"], self.cli("list"))
                    self.assertEqual(self.stderr, "")  # and is not told about it on every command
                    self.assertIn('"status": "running"', self.cli("status", meta["id"]))
                finally:
                    os.chmod(self.out, 0o755)
                self.assertEqual((self.out / "meta.json").read_text(), stale)
        self.cli("list")  # and whoever can write closes it
        self.assertEqual(self.meta()["status"], "stopped")

    def test_a_command_leaves_a_live_round_from_before_the_lock_as_it_found_it(self):
        # Its dispatcher holds no lock. A command that made the lock file would turn it, for every later
        # command, into a round whose dispatcher has died.
        meta = self.start("claude", name="older-live")
        (self.out / ".lock").unlink()
        live = json.dumps({**meta, "status": "running", "pid": os.getpid()})
        (self.out / "meta.json").write_text(live)
        for command in (("clean", meta["id"], "--verdict", "pass", "--note", "ok"), ("apply", meta["id"]),
                        ("check", meta["id"], "--cmd", "true"), ("followup", meta["id"], "--resume")):
            self.assertIn("is still running", self.cli(*command, expected=1), command[0])
            self.assertFalse((self.out / ".lock").exists(), command[0])
        self.cli("list")
        self.assertEqual((self.out / "meta.json").read_text(), live)

    def test_a_command_that_changes_a_run_waits_its_turn(self):
        meta = self.start("claude", name="held")
        with open(self.out / ".lock", "a") as held:  # another agent-dispatch command is working on this run
            fcntl.flock(held, fcntl.LOCK_EX)
            for command in (("clean", meta["id"], "--verdict", "pass", "--note", "ok"), ("apply", meta["id"]),
                            ("check", meta["id"], "--cmd", "true"), ("followup", meta["id"], "--resume")):
                self.assertIn("another agent-dispatch command", self.cli(*command, expected=1), command[0])
            self.assertEqual(self.meta(), meta)
            self.assertFalse((self.repo / "step1.txt").exists())
            # Reading is never held up.
            self.cli("status", meta["id"])
            self.cli("diff", meta["id"])
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")

    def test_clean_with_a_verdict_keeps_the_change(self):
        for verdict in ("rework", "pass", "fail", "unavailable"):
            with self.subTest(verdict=verdict):
                meta = self.start("claude", name=f"kept-{verdict}")
                before = self.cli("diff", meta["id"])
                self.assertIn("step2.txt", before)
                self.cli("clean", meta["id"], "--verdict", verdict, "--note", "judged")
                kept = self.meta()["kept"]
                self.assertTrue((self.out / kept["patch"]).is_file())
                self.assertFalse(Path(meta["worktree"]).exists())
                self.assertEqual(self.cli("diff", meta["id"]), before)
                # The saved patch rebuilds the change on the source checkout.
                subprocess.run(["git", "-C", self.repo, "apply", "--check", self.out / kept["patch"]], check=True)

    def test_clean_keeps_an_edit_to_a_file_git_was_told_not_to_look_at(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                meta = self.start("claude", name=flag.strip("-"))
                worktree = Path(meta["worktree"])
                self.git(worktree, "update-index", flag, "tracked")
                (worktree / "tracked").write_text("edited\n")
                self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
                elsewhere = self.root / flag.strip("-")
                subprocess.run(["git", "clone", "-q", self.repo, elsewhere], check=True)
                subprocess.run(["git", "-C", elsewhere, "apply", self.out / self.meta()["kept"]["patch"]], check=True)
                self.assertEqual(((elsewhere / "tracked").read_text(), (elsewhere / "step2.txt").read_text()),
                                 ("edited\n", "two\n"))

    def test_clean_of_a_sparse_run_keeps_edits_outside_its_directories_and_deletes_nothing_absent(self):
        for name in ("docs/guide.md", "docs/other.md", "src/code.py"):
            (self.repo / name).parent.mkdir(exist_ok=True)
            (self.repo / name).write_text("before\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "folders")
        meta = self.start("claude", "--sparse", "src", name="sparse")
        worktree = Path(meta["worktree"])
        self.assertFalse((worktree / "docs").exists())
        (worktree / "docs").mkdir()
        (worktree / "docs" / "guide.md").write_text("edited\n")  # tracked, outside the directories
        (worktree / "docs" / "new.md").write_text("new\n")
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        elsewhere = self.root / "sparse-copy"
        subprocess.run(["git", "clone", "-q", self.repo, elsewhere], check=True)
        subprocess.run(["git", "-C", elsewhere, "apply", self.out / self.meta()["kept"]["patch"]], check=True)
        self.assertEqual([(elsewhere / f).read_text() for f in ("docs/guide.md", "docs/new.md", "docs/other.md",
                                                                "step2.txt")],
                         ["edited\n", "new\n", "before\n", "two\n"])

    def test_clean_refuses_a_change_that_holds_a_repository_of_its_own(self):
        meta = self.start("claude", name="nested")
        nested = Path(meta["worktree"]) / "vendor" / "lib"
        nested.mkdir(parents=True)
        self.git(nested, "init", "-q")
        (nested / "only").write_text("unique\n")
        self.git(nested, "add", "only")
        self.git(nested, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "inner")
        refusal = self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x", expected=1)
        self.assertIn("a Git repository of its own at vendor/lib", refusal)
        self.assertEqual(self.meta(), meta)  # no verdict, nothing kept on record
        self.assertEqual((nested / "only").read_text(), "unique\n")
        shutil.rmtree(nested / ".git")  # what the refusal says to do
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        self.assertIn("vendor/lib/only", (self.out / self.meta()["kept"]["patch"]).read_text())

    def test_clean_refuses_a_repository_inside_the_tree_that_holds_more_than_the_tree_says(self):
        make = ("git init -q made && echo unique > made/only && git -C made add only && "
                "git -C made -c user.name=t -c user.email=t@localhost commit -qm inner")
        meta = self.start("claude", "--setup", make, name="setup-nested")
        self.assertIn("a Git repository of its own at made",
                      self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x", expected=1))
        self.assertTrue((Path(meta["worktree"]) / "made" / "only").exists())

        # One the source already has is named in the tree by its commit and nothing else. Anything more
        # in it is in no tree and no patch, so the run is cleaned only when there is nothing more.
        inner = self.root / "inner"
        inner.mkdir()
        self.git(inner, "init", "-q")
        (inner / "lib.txt").write_text("lib\n")
        self.git(inner, "add", "lib.txt")
        self.git(inner, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "lib")
        subprocess.run(["git", "clone", "-q", inner, self.repo / "dep"], check=True)
        self.git(self.repo, "-c", "advice.addEmbeddedRepo=false", "add", "dep")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "dep")
        meta = self.start("claude", name="submodule")
        dep = Path(meta["worktree"]) / "dep"

        def refused(why):
            self.assertIn("dep is a Git repository inside the run's tree",
                          self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x", expected=1), why)
            self.assertTrue(dep.is_dir(), why)

        (dep / "loose.txt").write_text("in no repository\n")
        refused("a file where the repository is not checked out")
        (dep / "loose.txt").unlink()
        subprocess.run(["git", "clone", "-q", inner, dep], check=True)
        (dep / "work.txt").write_text("not committed\n")
        refused("an untracked file inside")
        (dep / "work.txt").unlink()
        self.git(dep, "update-index", "--assume-unchanged", "lib.txt")
        (dep / "lib.txt").write_text("edited where git was told not to look\n")
        refused("an edit inside that its own status does not show")
        shutil.rmtree(dep / ".git")
        refused("the same files with the repository taken away")
        (dep / "lib.txt").unlink()
        subprocess.run(["git", "clone", "-q", inner, dep], check=True)
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")  # checked out, exactly as the tree says

    def test_clean_keeps_what_the_run_started_from_beside_the_change(self):
        # Whatever lies between the source repository's commit and the run's base (the source checkout's
        # uncommitted state, what setup made, what setup committed itself) is on a branch `clean`
        # deletes. The change can only be rebuilt from the source commit with it.
        make = "printf 'a\\nb\\nc\\n' > generated"
        commit = make + " && git add generated && git -c user.name=t -c user.email=t@localhost commit -qm mine"
        for name, setup, dirty in (("setup-only", make, False), ("setup-commits", commit, False),
                                   ("nothing-dirty", None, True), ("dirty-setup", make, True)):
            with self.subTest(name=name):
                if name == "dirty-setup":
                    (self.repo / "tracked").write_text("uncommitted\n")
                meta = self.start("claude", *(["--setup", setup] if setup else []),
                                  *(["--with-dirty"] if dirty else []), name=name)
                expected = {"step2.txt": "two\n", "tracked": "uncommitted\n" if name == "dirty-setup" else "original\n"}
                if setup:
                    (Path(meta["worktree"]) / "generated").write_text("a\nB\nc\n")
                    expected["generated"] = "a\nB\nc\n"
                source = self.git(self.repo, "rev-parse", "HEAD")
                self.assertEqual(meta["source_sha"], source)
                self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
                kept = self.meta()["kept"]
                self.assertEqual(kept["source_sha"], source)
                self.assertEqual("base_patch" in kept, name != "nothing-dirty")
                elsewhere = self.root / name  # a clone has only what is reachable: not the run's deleted base
                subprocess.run(["git", "clone", "-q", "--no-local", self.repo, elsewhere], check=True)
                self.assertNotEqual(subprocess.run(["git", "-C", elsewhere, "cat-file", "-e", meta["base_sha"]],
                                                   capture_output=True).returncode, 0)
                for patch_name in filter(None, (kept.get("base_patch"), kept["patch"])):
                    subprocess.run(["git", "-C", elsewhere, "apply", self.out / patch_name], check=True)
                self.assertEqual({f: (elsewhere / f).read_text() for f in expected}, expected)

    def test_a_run_that_continues_another_is_rebuilt_from_the_first_runs_source(self):
        first = self.start("claude", "--setup", "echo made > generated", name="first")
        source = self.git(self.repo, "rev-parse", "HEAD")
        self.cli("run", "--continue", first["id"], "--engine", "claude", "--name", "second", "--kind", "code",
                 "--why", "fixture")
        self.out, = (self.state / "runs").glob("*-second")
        second = self.meta()
        self.assertEqual((second["source_sha"], second["base_sha"]), (source, first["base_sha"]))
        (Path(second["worktree"]) / "more.txt").write_text("more\n")
        self.cli("clean", second["id"], "--verdict", "fail", "--note", "x")
        kept = self.meta()["kept"]
        self.cli("clean", first["id"], "--verdict", "fail", "--note", "x")
        elsewhere = self.root / "continued"
        subprocess.run(["git", "clone", "-q", "--no-local", self.repo, elsewhere], check=True)
        for patch_name in (kept["base_patch"], kept["patch"]):
            subprocess.run(["git", "-C", elsewhere, "apply", self.out.parent / second["id"] / patch_name], check=True)
        self.assertEqual([(elsewhere / f).read_text() for f in ("generated", "step2.txt", "more.txt")],
                         ["made\n", "two\n", "more\n"])

    def test_clean_keeps_the_change_whatever_git_is_set_to_show(self):
        # A file whose middle line changes (no context left to place it by when diff.context is 0) and
        # whose lines end in spaces (which apply.whitespace=fix would strip from the rebuilt tree).
        (self.repo / "tracked").write_text("one  \ntwo  \nthree  \n")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qam", "three lines")
        for setting in ("diff.noprefix=true", "color.ui=always", "diff.mnemonicPrefix=true", "diff.submodule=log",
                        "diff.context=0", "apply.whitespace=fix"):
            with self.subTest(setting=setting):
                key, value = setting.split("=")
                self.git(self.repo, "config", key, value)
                meta = self.start("claude", name=key.replace(".", "-").lower())
                (Path(meta["worktree"]) / "tracked").write_text("one  \nedited  \nthree  \n")
                self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
                kept = (self.out / self.meta()["kept"]["patch"]).read_text()
                self.assertIn("diff --git a/tracked b/tracked", kept)
                self.assertNotIn("\x1b[", kept)
                self.git(self.repo, "config", "--unset", key)

    def test_diff_of_a_cleaned_run_prints_the_kept_patch_byte_for_byte(self):
        # Carriage returns are content: a patch printed without them no longer applies.
        (self.repo / "tracked").write_bytes(b"one\r\ntwo\r\nthree\r\n")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qam", "crlf")
        meta = self.start("claude", name="crlf")
        (Path(meta["worktree"]) / "tracked").write_bytes(b"one\r\nedited\r\nthree\r\n")
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        printed = subprocess.run([sys.executable, str(SCRIPT), "diff", meta["id"]], capture_output=True, check=True,
                                 env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).stdout
        self.assertEqual(printed, (self.out / self.meta()["kept"]["patch"]).read_bytes())
        subprocess.run(["git", "-C", self.repo, "apply", "--check", "-"], input=printed, check=True)

    def test_a_plugin_that_wraps_the_patch_with_its_two_arguments_still_works(self):
        # The patch function is one plugins replace (to audit or filter a patch). The one under the
        # run's base must not come through it with an argument such a wrapper does not take.
        (self.repo / "uncommitted").write_text("dirty\n")
        meta = self.start("claude", "--with-dirty", name="wrapped")
        module = self.dispatch["archive"].__globals__
        real, seen = module["patch_bytes"], []
        with patch.dict(module, patch_bytes=lambda meta, tree: seen.append(tree) or real(meta, tree)):
            self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        kept = self.meta()["kept"]
        self.assertEqual((seen, bool(kept.get("base_patch"))), ([kept["tree"]], True))

    def test_clean_after_the_checkout_was_removed_by_hand_keeps_what_the_branch_holds(self):
        meta = self.start("claude", "--setup", "echo made > generated", name="no-checkout")
        self.git(Path(meta["worktree"]), "add", "step2.txt")
        self.git(Path(meta["worktree"]), "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "work")
        self.git(self.repo, "worktree", "remove", "--force", meta["worktree"])
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        kept = self.meta()["kept"]
        elsewhere = self.root / "no-checkout-copy"
        subprocess.run(["git", "clone", "-q", "--no-local", self.repo, elsewhere], check=True)
        for patch_name in (kept["base_patch"], kept["patch"]):
            subprocess.run(["git", "-C", elsewhere, "apply", self.out / patch_name], check=True)
        self.assertEqual([(elsewhere / f).read_text() for f in ("generated", "step2.txt")], ["made\n", "two\n"])

    def test_a_run_with_nothing_left_to_keep_still_gets_its_verdict(self):
        # An older record (no source commit recorded) whose checkout and branch are both gone, and whose
        # base the repository no longer has: there is nothing to save, and that must not stop the verdict.
        meta = self.start("claude", name="all-gone")
        self.git(self.repo, "worktree", "remove", "--force", meta["worktree"])
        self.git(self.repo, "branch", "-D", meta["branch"])
        del meta["source_sha"]
        (self.out / "meta.json").write_text(json.dumps({**meta, "base_sha": "1" * 40}))
        self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x")
        self.assertEqual((self.meta()["verdict"], "kept" in self.meta()), ("fail", False))

    def test_a_repository_inside_is_found_whatever_bytes_its_path_holds(self):
        inner = self.root / "inner"
        inner.mkdir()
        self.git(inner, "init", "-q")
        (inner / "lib.txt").write_text("lib\n")
        self.git(inner, "add", "lib.txt")
        self.git(inner, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "lib")
        subprocess.run(["git", "clone", "-q", inner, self.repo / "dep\rdir"], check=True)
        self.git(self.repo, "-c", "advice.addEmbeddedRepo=false", "add", "dep\rdir")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "dep")
        meta = self.start("claude", name="odd-path")
        loose = Path(meta["worktree"]) / "dep\rdir" / "loose.txt"
        loose.write_text("in no repository\n")
        self.assertIn("is a Git repository inside the run's tree",
                      self.cli("clean", meta["id"], "--verdict", "fail", "--note", "x", expected=1))
        self.assertTrue(loose.exists())

    def test_clean_of_a_run_that_changed_nothing_keeps_an_empty_change(self):
        os.environ["REPLY"] = "{}"
        (self.root / "bin" / "claude").write_text(
            f"#!{sys.executable}\nimport json, sys\nsys.stdin.read()\n"
            "print(json.dumps({'type': 'result', 'is_error': False, 'result': 'nothing to do', 'session_id': 's'}))\n")
        meta = self.start("claude", name="empty")
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "nothing needed")
        self.assertIsNone(self.meta()["kept"]["patch"])
        self.assertEqual(self.cli("diff", meta["id"]), "")

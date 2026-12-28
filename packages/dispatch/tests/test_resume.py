"""A round an engine could not finish: what is kept, how the same session is resumed, how another
engine takes the work over, and what a usage window that is nearly or fully used does to the next round."""
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

import support
from test_engine import DispatchBase

LIMIT_TEXT = "You've hit your 5-hour limit · resets 10:50am (UTC)"


def windows(used, resets, status="allowed"):
    return {"type": "rate_limit_event", "rate_limit_info": {
        "status": status, "rateLimitType": "five_hour", "resetsAt": resets, "overageStatus": "rejected",
        "unifiedWindows": {"five_hour": {"utilization": used, "resetsAt": resets, "status": status},
                           "seven_day": {"utilization": 0.13, "resetsAt": resets + 400000, "status": "allowed"}}}}


def limit_hit(resets, session="lim-1", said="Half way: the parser is done, the tests are next."):
    """Shape captured from Claude Code 2.1 runs that hit their 5-hour limit on 2026-12-22: the limit
    arrives as a rejected window, a synthetic assistant message and a result marked as an error."""
    return [{"type": "system", "subtype": "init", "session_id": session, "model": "claude-test"},
            {"type": "assistant", "session_id": session,
             "message": {"model": "claude-test", "content": [{"type": "text", "text": said}]}},
            windows(1.01, resets, "rejected"),
            {"type": "assistant", "session_id": session, "error": "rate_limit",
             "message": {"model": "<synthetic>", "content": [{"type": "text", "text": LIMIT_TEXT}]}},
            {"type": "result", "subtype": "success", "is_error": True, "terminal_reason": "api_error",
             "api_error_status": 429, "result": LIMIT_TEXT, "session_id": session}]


def worked(used, resets, session="lim-1", said="Finished."):
    return [{"type": "system", "subtype": "init", "session_id": session, "model": "claude-test"},
            windows(used, resets),
            {"type": "assistant", "session_id": session,
             "message": {"model": "claude-test", "content": [{"type": "text", "text": said}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": said, "session_id": session}]


def clock(epoch):
    return time.strftime("%H:%M", time.localtime(epoch))


class Base(DispatchBase):
    def setUp(self):
        super().setUp()
        self.soon = int(time.time()) + 3600  # a window that resets in an hour
        self.gone = int(time.time()) - 60    # a window that has reset since

    def runs(self):
        return sorted(p.name for p in (self.state / "runs").iterdir())

    def engine_calls(self):
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0

    def record(self, run_id):
        return json.loads((self.state / "runs" / run_id / "meta.json").read_text())

    def cut(self, resets, *args, name="cut"):
        self.reply(events=limit_hit(resets), edit="half\n", exit=1)
        return self.start("claude", *args, name=name, expected=75)


class LimitTest(Base):
    def test_a_limit_keeps_the_work_and_says_how_to_go_on(self):
        meta = self.cut(self.soon)
        self.assertEqual(meta["status"], "rate_limited")
        self.assertEqual(meta["errors"], [LIMIT_TEXT])
        self.assertEqual(meta["limits"]["five_hour"], {"used": 1.01, "resets_at": self.soon, "status": "rejected"})
        self.assertEqual(meta["limits"]["seven_day"]["status"], "allowed")
        self.assertEqual(meta["session"], "lim-1")
        self.assertEqual((Path(meta["worktree"]) / "engine.txt").read_text(), "half\n")
        advice = self.output.split("---- next ----")[1]
        self.assertIn("1 changed file", advice)
        self.assertIn("session lim-1", advice)
        self.assertIn(f"followup {meta['id']} --resume", advice)
        self.assertIn(f"run --continue {meta['id']} --engine", advice)
        self.assertIn(f"can work again: its 5-hour window resets at {clock(self.soon)}", advice)
        self.assertNotIn("--timeout", advice)
        self.assertNotIn("don't retry", advice)
        # Nothing started, nothing to resume: the earlier advice stands.
        self.reply(events=[{"type": "turn.failed", "error": {"message": "503"}}], exit=1)
        self.start("codex", name="never", expected=75)
        advice = self.output.split("---- next ----")[1]
        self.assertIn("don't retry it", advice)
        self.assertNotIn("--resume", advice)
        self.assertNotIn("--continue", advice)

    def test_resume_carries_on_in_the_same_session_without_a_brief_and_is_not_a_correction(self):
        meta = self.cut(self.gone)
        self.reply(events=worked(0.2, self.soon, said="Finished the tests."))
        self.assertIn("Finished the tests.", self.cli("followup", meta["id"], "--resume"))
        call = self.last_call()
        self.assertEqual(call["argv"][call["argv"].index("--resume") + 1], "lim-1")
        self.assertIn("cut off", call["stdin"])
        self.assertIn(LIMIT_TEXT, call["stdin"])
        self.assertIn(meta["worktree"], call["stdin"])
        record, = self.meta()["followups"]
        self.assertEqual((record["status"], record["resume"]), ("finished", True))
        metrics = self.meta()["metrics"]
        self.assertEqual((metrics["interventions"], metrics["rework"]["followup_corrections"],
                          metrics["rework"]["recorded"]), (1, 0, False))
        # A round that finished has nothing to resume, and a follow-up needs one of the two.
        self.assertIn("finished", self.cli("followup", meta["id"], "--resume", expected=1))
        self.assertIn("--brief", self.cli("followup", meta["id"], expected=1))
        self.assertEqual(len(self.meta()["followups"]), 1)
        self.assertEqual(self.engine_calls(), 2)
        # The neighbor: an ordinary follow-up is still a correction.
        self.brief.write_text("Fix the boundary.\n")
        self.cli("followup", meta["id"], "--brief", self.brief)
        metrics = self.meta()["metrics"]
        self.assertEqual((metrics["interventions"], metrics["rework"]["followup_corrections"]), (2, 1))
        self.assertNotIn("resume", self.meta()["followups"][1])

    def test_a_round_that_ran_out_of_time_is_resumed_the_same_way(self):
        started = [{"type": "system", "subtype": "init", "session_id": "slow-1", "model": "claude-test"}]
        self.reply(events=started, edit="half\n", delay=5)
        meta = self.start("claude", "--timeout", "1", name="slow", expected=124)
        advice = self.output.split("---- next ----")[1]
        self.assertIn(f"followup {meta['id']} --resume", advice)
        self.assertIn("--timeout SECONDS", advice)
        self.assertNotIn("can work again", advice)
        self.reply(events=worked(0.2, self.soon, session="slow-1"))
        self.cli("followup", meta["id"], "--resume", "--timeout", "30")
        call = self.last_call()
        self.assertEqual(call["argv"][call["argv"].index("--resume") + 1], "slow-1")
        self.assertIn("cut off before it finished (timeout", call["stdin"])
        record, = self.meta()["followups"]
        self.assertEqual((record["resume"], record["status"], record["timeout_seconds"]), (True, "finished", 30))
        # A round that timed out before the engine said anything has no session to resume.
        self.reply(events=[], delay=5)
        self.start("claude", "--timeout", "1", name="silent", expected=124)
        self.assertNotIn("---- next ----", self.output)

    def test_resumed_rounds_do_not_count_as_failed_fixes(self):
        meta = self.cut(self.gone)
        for _ in range(3):  # cut off again each time: none of these is a fix that failed
            self.reply(events=limit_hit(self.gone), exit=1)
            self.cli("followup", meta["id"], "--resume", expected=75)
        self.brief.write_text("Also cover the empty case.\n")
        self.reply(events=worked(0.2, self.soon))
        self.cli("followup", meta["id"], "--resume", "--brief", self.brief)
        self.assertIn("cut off", self.last_call()["stdin"])
        self.assertTrue(self.last_call()["stdin"].endswith("Also cover the empty case.\n"))
        self.assertEqual([f.get("resume") for f in self.meta()["followups"]], [True] * 4)
        for _ in range(2):
            self.cli("followup", meta["id"], "--brief", self.brief)
        self.assertIn("needs --premise", self.cli("followup", meta["id"], "--brief", self.brief, expected=1))
        self.assertEqual(len(self.meta()["followups"]), 6)

    def test_a_window_known_to_be_used_up_refuses_new_rounds_until_it_resets(self):
        meta = self.cut(self.soon)
        refused = self.cli("run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief,
                           "--name", "second", expected=75)
        self.assertIn("status unavailable", refused)
        self.assertIn(f"5-hour usage window is used up until {clock(self.soon)}", refused)
        refused = self.cli("followup", meta["id"], "--resume", expected=75)
        self.assertIn(f"used up until {clock(self.soon)}", refused)
        self.assertEqual((self.runs(), self.engine_calls()), ([meta["id"]], 1))
        self.assertNotIn("followups", self.meta())
        self.assertEqual(self.git(self.repo, "branch", "--list", "dispatch/*", "--format=%(refname:short)").split(), [f"dispatch/{meta['id']}"])
        # The neighbor: another engine's windows are its own.
        self.reply(events=[{"type": "thread.started", "thread_id": "cx"}], report="ok")
        self.assertEqual(self.start("codex", name="other")["status"], "finished")
        # Told to look past the reading, the round starts; what it reports replaces the reading.
        self.out = self.state / "runs" / meta["id"]
        self.reply(events=worked(0.1, self.soon + 18000))
        with patch.dict(os.environ, AARON_DISPATCH_IGNORE_LIMITS="1"):
            self.cli("followup", meta["id"], "--resume")
        self.assertEqual(self.start("claude", name="third")["status"], "finished")

    def test_a_reading_that_has_reset_refuses_nothing(self):
        self.cut(self.gone)
        self.reply(events=worked(0.1, self.soon, session="new"))
        self.assertEqual(self.start("claude", name="after")["status"], "finished")
        self.assertNotIn("usage window", self.output.split("run ")[0])

    def test_a_window_nearly_used_warns_before_the_next_run(self):
        self.reply(events=worked(0.86, self.soon))
        self.start("claude", name="first")
        self.assertIn(f"usage: 5-hour 86% used (resets {clock(self.soon)})", self.output)
        self.assertNotIn("warning: claude", self.output)
        self.reply(events=worked(0.5, self.soon))
        meta = self.start("claude", name="second")
        warning = f"claude's 5-hour usage window was 86% used"
        self.assertIn("warning: " + warning, self.output)
        self.assertIn(f"resets at {clock(self.soon)}", self.output)
        self.assertTrue(any(warning in w for w in meta["preflight"]["warnings"]), meta["preflight"])
        # Below the line there is nothing to say: the second run read 50%.
        third = self.start("claude", name="third")
        self.assertNotIn("usage window", self.output)
        self.assertFalse(any("usage window" in w for w in (third.get("preflight") or {}).get("warnings", [])))
        # The line is the supervisor's to move.
        with patch.dict(os.environ, AARON_DISPATCH_LIMIT_WARN="0.4"):
            self.start("claude", name="fourth")
        self.assertIn("usage window was 50% used", self.output)

    def test_a_run_counts_the_runs_already_working_on_the_same_window(self):
        self.reply(events=worked(0.9, self.soon))
        meta = self.start("claude", name="first")
        with self.in_flight():
            self.start("claude", name="second")
        self.assertIn("1 other run is working on it now", self.output)

    def test_codex_reads_its_window_from_its_session_log(self):
        rows = [{"timestamp": "2026-12-19T12:00:00.000Z", "type": "session_meta", "payload": {"id": "q1"}},
                {"timestamp": "2026-12-19T12:05:00.000Z", "type": "event_msg", "payload": {
                    "type": "token_count", "info": {}, "rate_limits": {"limit_id": "codex", "primary": {
                        "used_percent": 91.0, "window_minutes": 10080, "resets_at": self.soon}}}}]
        log = str(self.root / ".codex" / "sessions" / "2026" / "12" / "19" / "rollout-2026-12-19T08-00-00-q1.jsonl")
        self.reply(events=[{"type": "thread.started", "thread_id": "q1"}], report="ok",
                   files={log: "".join(json.dumps(row) + "\n" for row in rows)})
        meta = self.start("codex", name="metered")
        self.assertEqual(meta["limits"], {"weekly": {"used": 0.91, "resets_at": self.soon, "status": "allowed"}})
        self.start("codex", name="next")
        self.assertIn("warning: codex's weekly usage window was 91% used", self.output)
        # The other side of the boundary: Claude is not warned about Codex's window.
        self.reply(events=worked(0.1, self.soon))
        self.start("claude", name="neighbor")
        self.assertNotIn("usage window", self.output)


class HandoffTest(Base):
    def takeover(self, previous, *args, engine="codex", name="takeover", expected=0):
        self.output = self.cli("run", "--continue", previous["id"], "--engine", engine, "--name", name, *args,
                               expected=expected)
        self.out, = (self.state / "runs").glob(f"*-{name}")
        return self.meta()

    def test_another_engine_takes_over_the_worktree_and_the_task(self):
        previous = self.cut(self.gone, "--task", "T-9", "--check", "true")
        self.reply(events=[{"type": "thread.started", "thread_id": "cx-1"}], report="Finished.",
                   files={"second.txt": "more\n"})
        meta = self.takeover(previous)
        call = self.last_call()
        self.assertEqual(call["cwd"], meta["worktree"])
        self.assertNotEqual(meta["worktree"], previous["worktree"])
        self.assertNotIn("resume", call["argv"])
        self.assertEqual((Path(meta["worktree"]) / "engine.txt").read_text(), "half\n")
        for carried in ("Implement the request.", "Half way: the parser is done, the tests are next.",
                        previous["id"], "engine.txt", "rate_limited", LIMIT_TEXT, "may be half done"):
            self.assertIn(carried, call["stdin"])
        self.assertEqual(call["stdin"].count(LIMIT_TEXT), 1)  # as the reason, not as something the engine wrote
        self.assertTrue(call["stdin"].startswith(self.dispatch["contract"](meta)))
        self.assertNotIn(previous["worktree"], call["stdin"])  # the first engine's contract stays behind
        self.assertEqual(call["stdin"].count("Finish with a short report"), 1)
        self.assertEqual(call["stdin"].count("Baseline checks"), 1)  # its own, not the first run's as well
        self.assertEqual((meta["continues_run"], meta["task"], meta["kind"], meta["base_sha"]),
                         (previous["id"], "T-9", "code", previous["base_sha"]))
        self.assertEqual([c["command"] for c in meta["checks"]], ["true"])
        self.assertEqual(self.record(previous["id"])["continued_by"], [{"run": meta["id"], "engine": "codex"}])
        # The second run holds the whole change: both engines' work reaches the source checkout.
        change = self.cli("diff", meta["id"])
        self.assertIn("engine.txt", change)
        self.assertIn("second.txt", change)
        self.cli("apply", meta["id"])
        self.assertEqual(((self.repo / "engine.txt").read_text(), (self.repo / "second.txt").read_text()),
                         ("half\n", "more\n"))
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")
        self.assertIn(f"continues={previous['id']}", (self.state / "routing-log.md").read_text())
        # The first run is still there to be given its own verdict.
        self.assertTrue(Path(previous["worktree"]).is_dir())
        self.cli("clean", previous["id"], "--verdict", "unavailable", "--note", "limit; continued")

    def test_a_handoff_carries_the_later_instructions_and_the_supervisors_note(self):
        self.reply(events=[{"type": "thread.started", "thread_id": "cx-1"},
                           {"type": "item.completed", "item": {"type": "agent_message", "text": "Parser written."}}],
                   report="Parser written.", edit="one\n")
        previous = self.start("codex", name="first")
        self.brief.write_text("Rename the flag to --strict.\n")
        self.reply(events=[{"type": "item.completed", "item": {"type": "agent_message", "text": "Renaming now."}},
                           {"type": "turn.failed", "error": {"message": "503 service unavailable"}}], exit=1)
        self.cli("followup", previous["id"], "--brief", self.brief, expected=75)
        self.assertIn(f"run --continue {previous['id']} --engine", self.stdout)
        self.brief.write_text("Keep the old flag as an alias.\n")
        (self.state / "runs" / previous["id"] / "task.md").unlink()  # a run from before task.md was kept
        self.reply(events=worked(0.1, self.soon, session="c-9"))
        self.takeover(previous, "--brief", self.brief, engine="claude")
        prompt = self.last_call()["stdin"]
        for carried in ("Implement the request.", "Rename the flag to --strict.", "Parser written.",
                        "Renaming now.", "unavailable", "503 service unavailable"):
            self.assertIn(carried, prompt)
        self.assertTrue(prompt.endswith("Keep the old flag as an alias.\n"))
        self.assertNotIn(previous["worktree"], prompt)
        self.assertLess(prompt.index("Implement the request."), prompt.index("Rename the flag to --strict."))
        self.assertLess(prompt.index("Parser written."), prompt.index("Renaming now."))
        self.assertEqual((Path(self.meta()["worktree"]) / "engine.txt").read_text(), "one\n")

    def test_a_handoff_is_refused_when_there_is_nothing_sound_to_take_over(self):
        previous = self.cut(self.gone)
        calls = self.engine_calls()

        def refuse(*args, **changed):
            (self.state / "runs" / previous["id"] / "meta.json").write_text(json.dumps({**previous, **changed}))
            said = self.cli("run", "--continue", previous["id"], "--engine", "codex", *args, expected=1)
            self.assertEqual((self.runs(), self.engine_calls()), ([previous["id"]], calls), said)
            return said

        self.assertIn("--repo", refuse("--repo", self.repo))
        self.assertIn("--with-dirty", refuse("--with-dirty"))
        self.assertIn("kind", refuse("--kind", "draft"))
        with self.in_flight(self.state / "runs" / previous["id"]):
            self.assertIn("still running", refuse(status="running"))
        self.assertIn("applied", refuse(applied="2026-12-22T10:00:00+00:00"))
        self.assertIn("review", refuse("--kind", "review", kind="review"))
        self.assertIn("worktree is missing", refuse(worktree=str(self.root / "missing")))
        self.assertIn("no unique run", self.cli("run", "--continue", "nothing-like-it", "--engine", "codex",
                                                expected=1))
        self.assertIn("--brief", self.cli("run", "--repo", self.repo, "--engine", "codex", expected=1))
        self.assertEqual(self.git(self.repo, "branch", "--list", "dispatch/*", "--format=%(refname:short)").split(),
                         [f"dispatch/{previous['id']}"])


# A plugin with two seats on one engine: each seat has its own usage windows, and a follow-up may
# move a run to the other seat.
SEATS = '''
import sys
from aaron_dispatch import adapters
from aaron_dispatch.adapters.claude import Claude

class Seated(Claude):
    name = "seated"
    def limit_key(self, meta):
        return "seated:" + str(meta.get("seat"))

adapters.register(Seated())

@adapters.hook("run_options")
def run_seat(run):
    run.add_argument("--seat", default="a")

@adapters.hook("before_run")
def choose(args):
    return {"seat": args.seat} if args.engine == "seated" else {}

@adapters.hook("followup_options")
def followup_seat(followup):
    followup.add_argument("--seat")

@adapters.hook("before_followup")
def move(args, meta):
    if args.seat == "broken":
        sys.exit("agent-dispatch: seat broken is closed")
    return {"seat": args.seat} if args.seat else {}

@adapters.hook("next_hint")
def hint(meta, status):
    return "\\n  or move it to the other seat"
'''


class SeatTest(Base):
    def setUp(self):
        super().setUp()
        plugins = self.root / "plugins"
        plugins.mkdir()
        (plugins / "seats.py").write_text(SEATS)
        os.environ["AARON_DISPATCH_PLUGINS"] = str(plugins)
        self.dispatch = support.load_engine()

    def test_a_follow_up_can_move_a_run_to_a_seat_whose_window_is_open(self):
        self.reply(events=limit_hit(self.soon), edit="half\n", exit=1)
        meta = self.start("seated", name="cut", expected=75)
        self.assertTrue(self.stdout.rstrip().endswith("or move it to the other seat"), self.stdout)
        self.assertIn("used up until", self.cli("followup", meta["id"], "--resume", expected=75))
        self.assertIn("seat broken is closed", self.cli("followup", meta["id"], "--resume", "--seat", "broken",
                                                        expected=1))
        # A seat that is shut refuses the move, and the run stays where it was.
        store = json.loads((self.state / "limits.json").read_text())
        store["seated:c"] = store["seated:a"]
        (self.state / "limits.json").write_text(json.dumps(store))
        self.assertIn("used up until", self.cli("followup", meta["id"], "--resume", "--seat", "c", expected=75))
        self.assertEqual((self.meta().get("followups"), self.meta()["seat"], self.engine_calls()), (None, "a", 1))
        self.reply(events=worked(0.3, self.soon))
        self.cli("followup", meta["id"], "--resume", "--seat", "b")
        record, = self.meta()["followups"]
        self.assertEqual((record["seat"], record["status"], self.meta()["seat"]), ("b", "finished", "b"))
        self.assertEqual(self.last_call()["argv"][self.last_call()["argv"].index("--resume") + 1], "lim-1")
        store = json.loads((self.state / "limits.json").read_text())
        self.assertEqual((store["seated:a"]["windows"]["five_hour"]["status"],
                          store["seated:b"]["windows"]["five_hour"]["used"]), ("rejected", 0.3))
        # Each seat keeps its own reading: a is still shut for a new run, b is open.
        self.cli("run", "--repo", self.repo, "--engine", "seated", "--brief", self.brief, "--name", "again",
                 expected=75)
        self.reply(events=worked(0.3, self.soon, session="b-2"))
        self.assertEqual(self.start("seated", "--seat", "b", name="open")["status"], "finished")


# The two seats again, with a plugin that says a run cut off on one seat can go on at once on the
# other, for the statuses CARRY_ON lists. It notes each time it is asked, and whether the run's lock
# is held between the two rounds: when it is asked, and when the resumed round is about to be created.
CARRY = SEATS + '''
import fcntl, os
from aaron_dispatch.state import RUNS

def note_lock(point, meta):
    fd = os.open(RUNS / meta["id"] / ".lock", os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = "free"
    except BlockingIOError:
        held = "held"
    finally:
        os.close(fd)
    with open(os.environ["ASKED"] + ".locks", "a") as log:
        log.write(point + " " + held + "\\n")

@adapters.hook("carry_on")
def other_seat(meta, status):
    note_lock("asked", meta)
    with open(os.environ["ASKED"], "a") as log:
        log.write(status + " " + str(meta.get("seat")) + "\\n")
    if status in os.environ.get("CARRY_ON", "").split(","):
        return {"seat": "b" if meta.get("seat") == "a" else "a"}

@adapters.hook("before_followup")
def before_round(args, meta):
    if args.resume:
        note_lock("resuming", meta)
'''
OUTAGE = [{"type": "system", "subtype": "init", "session_id": "lim-1", "model": "claude-test"},
          {"type": "result", "is_error": True, "result": "503 service unavailable", "session_id": "lim-1"}]


class CarryOnTest(Base):
    def setUp(self):
        super().setUp()
        plugins = self.root / "plugins"
        plugins.mkdir()
        (plugins / "seats.py").write_text(CARRY)
        self.asked_log = self.root / "asked.txt"
        os.environ.update(AARON_DISPATCH_PLUGINS=str(plugins), ASKED=str(self.asked_log), CARRY_ON="rate_limited")
        self.addCleanup(os.environ.pop, "CARRY_ON", None)
        self.addCleanup(os.environ.pop, "ASKED", None)
        self.dispatch = support.load_engine()
        self.cut_reply = dict(events=limit_hit(self.gone), edit="half\n", exit=1)
        self.done_reply = dict(events=worked(0.3, self.soon, said="Finished the tests."))

    def asked(self):
        return self.asked_log.read_text().splitlines() if self.asked_log.exists() else []

    def locks(self):
        return Path(str(self.asked_log) + ".locks").read_text().splitlines()

    def all_calls(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def test_a_run_cut_off_at_a_limit_finishes_in_the_same_command_when_a_plugin_says_it_can_go_on(self):
        self.replies(self.cut_reply, self.done_reply)
        meta = self.start("seated", "--timeout", "30", name="cut")
        first, second = self.all_calls()
        self.assertNotIn("--resume", first["argv"])
        self.assertEqual(second["argv"][second["argv"].index("--resume") + 1], "lim-1")
        self.assertIn("cut off", second["stdin"])
        self.assertIn(LIMIT_TEXT, second["stdin"])
        self.assertEqual(self.asked(), ["rate_limited a"])
        self.assertEqual(self.locks(), ["asked held", "resuming held"])  # `run` kept the run between the rounds
        # The record: the first round as it ended, then an ordinary resumed round on the other seat.
        self.assertEqual((meta["status"], meta["seat"], meta["session"], meta["engine_exit"], meta["errors"]),
                         ("finished", "b", "lim-1", 1, [LIMIT_TEXT]))
        record, = meta["followups"]
        self.assertEqual((record["n"], record["resume"], record["seat"], record["status"], record["timeout_seconds"]),
                         (1, True, "b", "finished", 30))
        self.assertEqual((self.out / "followup-1.final.md").read_text(), "Finished the tests.\n")
        self.assertEqual(json.loads((self.state / "limits.json").read_text())["seated:b"]["windows"]["five_hour"]["used"], 0.3)
        # One line says what happened, and the advice for a round nobody carried on is not printed.
        line, = [text for text in self.stdout.splitlines() if "carrying on by itself" in text]
        self.assertIn("seat=b", line)
        self.assertIn("rate_limited", line)
        self.assertNotIn("---- next ----", self.stdout)
        self.assertLess(self.stdout.index("status rate_limited"), self.stdout.index(line))
        self.assertLess(self.stdout.index(line), self.stdout.index("status finished"))
        self.assertIn("Finished the tests.", self.stdout)
        # Nobody corrected anything, and the round is not one of the two fixes --premise counts.
        self.assertEqual(meta["metrics"]["rework"], {"followup_corrections": 0, "recorded": False})
        self.brief.write_text("Fix the boundary.\n")
        self.reply(events=worked(0.3, self.soon))
        for _ in range(2):  # the run is free again: the command let go of it
            self.cli("followup", meta["id"], "--brief", self.brief)
        self.assertIn("needs --premise", self.cli("followup", meta["id"], "--brief", self.brief, expected=1))
        self.assertEqual([item.get("resume") for item in self.meta()["followups"]], [True, None, None])

    def test_without_an_answer_from_a_plugin_a_cut_off_round_ends_the_command_as_before(self):
        self.replies(self.cut_reply, self.done_reply)
        with patch.dict(os.environ, CARRY_ON=""):
            meta = self.start("seated", name="cut", expected=75)
        self.assertEqual((self.engine_calls(), meta["status"], meta["seat"]), (1, "rate_limited", "a"))
        self.assertNotIn("followups", meta)
        self.assertEqual(self.asked(), ["rate_limited a"])
        self.assertNotIn("carrying on", self.stdout)
        advice = self.stdout.split("---- next ----")[1]
        self.assertIn(f"followup {meta['id']} --resume", advice)
        self.assertTrue(advice.rstrip().endswith("or move it to the other seat"), advice)
        # The neighbors: a round with no session, and one that ran out of time, are not a plugin's to carry on.
        self.replies(dict(events=[{"type": "result", "is_error": True, "result": LIMIT_TEXT}], exit=1))
        self.start("seated", name="never", expected=75)
        self.replies(dict(events=limit_hit(self.gone)[:1], delay=5))
        with patch.dict(os.environ, CARRY_ON="rate_limited,timeout"):
            self.start("seated", "--timeout", "1", name="slow", expected=124)
        self.assertEqual((self.asked(), self.engine_calls()), (["rate_limited a"], 3))

    def test_a_second_limit_in_the_round_that_carried_on_ends_the_command(self):
        # Both seats are out, and the plugin would send the run back and forth for ever.
        self.replies(self.cut_reply, dict(events=limit_hit(self.gone), exit=1), self.done_reply)
        meta = self.start("seated", name="both", expected=75)
        self.assertEqual((self.engine_calls(), self.asked()), (2, ["rate_limited a"]))
        record, = meta["followups"]
        self.assertEqual((meta["status"], meta["seat"], record["resume"], record["status"]),
                         ("rate_limited", "b", True, "rate_limited"))
        self.assertEqual(self.stdout.count("carrying on by itself"), 1)
        self.assertEqual(self.stdout.count("---- next ----"), 1)
        self.assertIn(f"followup {meta['id']} --resume", self.stdout.split("---- next ----")[1])
        # The next command is a new one: asked to resume, it gets the reply that was waiting.
        self.cli("followup", meta["id"], "--resume")
        self.assertEqual((self.meta()["status"], self.engine_calls()), ("finished", 3))

    def test_a_follow_up_cut_off_by_an_outage_carries_on_the_same_way(self):
        self.reply(events=worked(0.2, self.soon))
        meta = self.start("seated", name="first")
        self.assertEqual(self.asked(), [])  # a round that finished asks nobody
        self.brief.write_text("Rename the flag.\n")
        self.replies(dict(events=OUTAGE, exit=1), self.done_reply)
        with patch.dict(os.environ, CARRY_ON="unavailable"):
            output = self.cli("followup", meta["id"], "--brief", self.brief, "--timeout", "40")
        self.assertIn("carrying on by itself", output)
        self.assertEqual((self.asked(), self.engine_calls()), (["unavailable a"], 3))
        self.assertEqual(self.locks(), ["asked held", "resuming held"])  # and so did `followup`
        asked, resumed = self.meta()["followups"]
        self.assertEqual((asked["status"], asked.get("resume"), asked.get("seat")), ("unavailable", None, None))
        self.assertEqual((resumed["n"], resumed["status"], resumed["resume"], resumed["seat"], resumed["timeout_seconds"]),
                         (2, "finished", True, "b", 40))
        self.assertIn("503 service unavailable", self.last_call()["stdin"])
        self.assertNotIn("Rename the flag.", self.last_call()["stdin"])  # the session already has the brief
        self.assertEqual(self.meta()["metrics"]["rework"]["followup_corrections"], 1)

    def test_json_output_is_one_document_that_reports_the_round_that_carried_on(self):
        self.replies(self.cut_reply, self.done_reply)
        self.start("seated", "--json", name="machine")
        self.assertEqual(json.loads(self.stdout), {"id": self.meta()["id"], "status": "finished"})
        self.assertIn("carrying on by itself", self.stderr)
        self.assertEqual(self.engine_calls(), 2)

    def test_an_answer_the_engine_cannot_act_on_now_is_no_answer(self):
        shut = {"read_at": int(time.time()), "windows": {"five_hour": {"used": 1.01, "resets_at": self.soon,
                                                                       "status": "rejected"}}}
        self.state.mkdir(exist_ok=True)
        (self.state / "limits.json").write_text(json.dumps({"seated:b": shut}))
        self.replies(self.cut_reply)
        meta = self.start("seated", name="shut", expected=75)
        self.assertEqual((self.engine_calls(), meta["seat"], meta.get("followups")), (1, "a", None))
        self.assertNotIn("carrying on", self.stdout)
        self.assertIn(f"followup {meta['id']} --resume", self.stdout.split("---- next ----")[1])
        # Told to look past the readings, the same answer starts the round.
        self.replies(self.cut_reply, self.done_reply)
        with patch.dict(os.environ, AARON_DISPATCH_IGNORE_LIMITS="1"):
            meta = self.start("seated", name="past")
        self.assertEqual((self.engine_calls(), meta["status"], meta["seat"]), (3, "finished", "b"))

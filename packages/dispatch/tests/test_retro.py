"""Windowed effort report over throwaway Claude transcripts and dispatch runs."""
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import support


SCRIPT = support.LAUNCHER
MOD = support.load_retro()
UTC = dt.timezone.utc


def assistant(message_id, timestamp, model="claude-opus-5-5", usage=None, content=None, **extra):
    if usage is None:
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0, "output_tokens": 1}
    if content is None:
        content = [{"type": "text", "text": "ok"}]
    body = {
        "type": "assistant",
        "timestamp": timestamp,
        "message": {"id": message_id, "model": model, "usage": usage, "content": content},
    }
    body.update(extra)
    return json.dumps(body)


def usage(input_tokens=1, cache_write=0, cache_read=0, output_tokens=1, thinking=0):
    return {
        "input_tokens": input_tokens,
        "cache_creation_input_tokens": cache_write,
        "cache_read_input_tokens": cache_read,
        "output_tokens": output_tokens,
        "output_tokens_details": {"thinking_tokens": thinking},
    }


def tool(name, tool_input=None, tool_id=None):
    block = {"type": "tool_use", "name": name, "input": {} if tool_input is None else tool_input}
    if tool_id is not None:
        block["id"] = tool_id
    return block


def clock(minute):
    """A moment on 2026-12-04: `minute` minutes after 16:00Z (negative for earlier)."""
    return dt.datetime(2026, 12, 4, 16, tzinfo=UTC) + dt.timedelta(minutes=minute)


class RetroTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.projects = self.root / "projects"
        self.dispatch = self.root / "dispatch"
        self.projects.mkdir()
        self.dispatch.mkdir()
        env = patch.dict(os.environ, {
            "CLAUDE_PROJECTS_DIR": str(self.projects),
            "AGENT_DISPATCH_HOME": str(self.dispatch),
        })
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AARON_DISPATCH_HOME", None)  # it would win over AGENT_DISPATCH_HOME above
        # The loader returns a copy of the namespace; functions keep the original dict.
        self.live = MOD["main"].__globals__
        self._now = self.live["now"]
        self.addCleanup(lambda: self.live.__setitem__("now", self._now))

    def freeze(self, moment):
        self.live["now"] = lambda: moment

    def cli(self, *args, expected=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [str(SCRIPT), *map(str, args)]), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = MOD["main"]()
            except SystemExit as exc:
                code = exc.code
                if isinstance(code, str):
                    print(code, file=stderr)
                    code = 1
        output = stdout.getvalue() + stderr.getvalue()
        self.assertEqual(code, expected, output)
        return stdout.getvalue(), stderr.getvalue()

    def report(self, *args):
        stdout, _ = self.cli("--json", *args)
        return json.loads(stdout)

    def write_session(self, session_id, lines, project="proj"):
        directory = self.projects / project
        directory.mkdir(exist_ok=True)
        path = directory / f"{session_id}.jsonl"
        path.write_text("\n".join(lines) + ("\n" if lines else ""))
        return path

    def write_run(self, run_id, meta, events="", followups=None):
        directory = self.dispatch / "runs" / run_id
        directory.mkdir(parents=True)
        body = {"id": run_id, "engine": "codex", "model": None, "effort": None,
                "network": False, "full_access": False, "status": "finished"}
        body.update(meta)
        (directory / "meta.json").write_text(json.dumps(body))
        (directory / "events.jsonl").write_text(events)
        for name, text in (followups or {}).items():
            (directory / name).write_text(text)
        return directory

    def touch_sessions(self, **modified):
        """Write each named session and set when its file was last modified, as Claude Code leaves it."""
        for name, moment in modified.items():
            path = self.write_session(name, [assistant(f"{name}-1", "2026-12-04T16:05:00Z", usage=usage(1))])
            os.utime(path, (moment.timestamp(), moment.timestamp()))

    def test_token_dedup_counts_every_tool_block(self):
        big = usage(12_300_000, cache_write=450_000, cache_read=1500, output_tokens=20, thinking=7)
        lines = [
            assistant("m1", "2026-12-04T16:00:00Z", usage=big,
                      content=[{"type": "thinking", "thinking": "..."}]),
            assistant("m1", "2026-12-04T16:00:01Z", usage=big, content=[
                tool("Read", {"file_path": "a"}),
                tool("Bash", {"command": "sleep 1", "run_in_background": True}),
            ]),
            assistant("m1", "2026-12-04T16:00:02Z", usage=big, content=[
                tool("Bash", {"command": "echo", "run_in_background": "true"}),
                tool("mcp__atlassian__search"),
            ]),
            assistant("m2", "2026-12-04T16:00:03Z", usage=usage(5, output_tokens=1, thinking=2), content=[
                tool("mcp__atlassian__getIssue"),
                tool("mcp__Claude_Browser__click"),
            ]),
        ]
        self.write_session("dedup", lines)
        report = self.report("--session", "dedup")
        self.assertEqual(report["main"]["total"]["calls"], 2)
        self.assertEqual(report["main"]["total"]["input"], 12_300_005)
        self.assertEqual(report["main"]["total"]["cache_write"], 450_000)
        self.assertEqual(report["main"]["total"]["cache_read"], 1500)
        self.assertEqual(report["main"]["total"]["output"], 21)
        self.assertEqual(report["main"]["total"]["thinking"], 9)
        counts = {tool["name"]: tool["count"] for tool in report["main"]["tools"]}
        self.assertEqual(counts["Read"], 1)
        self.assertEqual(counts["Bash"], 2)
        self.assertEqual(counts["mcp:atlassian"], 2)
        self.assertEqual(counts["mcp:Claude_Browser"], 1)
        self.assertNotIn("mcp__atlassian__search", counts)
        self.assertEqual(report["main"]["bash_background"], 1)
        stdout, _ = self.cli("--session", "dedup")
        self.assertIn("12.3M", stdout)
        self.assertIn("450K", stdout)
        self.assertIn("1.5K", stdout)

    def test_subagent_match_and_inherited_warning(self):
        lines = [
            assistant("main-early", "2026-12-04T12:00:00Z", usage=usage(999_999), content=[tool("Bash")]),
            assistant("main-1", "2026-12-04T16:00:00Z", usage=usage(3), content=[
                tool("Agent", {"description": "Dev check", "prompt": "go", "subagent_type": "general-purpose"},
                     "toolu_inherit"),
            ]),
            assistant("main-2", "2026-12-04T16:01:00Z", usage=usage(3), content=[
                tool("Agent", {"description": "Map calls", "prompt": "go", "subagent_type": "Explore",
                               "model": "opus"}, "toolu_opus"),
            ]),
            assistant("main-3", "2026-12-04T16:02:00Z", usage=usage(3), content=[
                tool("Agent", {"description": "Idle look", "prompt": "go", "subagent_type": "Explore"},
                     "toolu_idle"),
            ]),
        ]
        path = self.write_session("subs", lines)
        directory = path.with_suffix("") / "subagents"
        directory.mkdir(parents=True)
        (directory / "agent-inherit.meta.json").write_text(json.dumps({
            "agentType": "general-purpose",
            "description": "Dev check for CMW-1439",
            "toolUseId": "toolu_inherit",
            "finished": True,
        }))
        (directory / "agent-opus.meta.json").write_text(json.dumps({
            "agentType": "general-purpose",
            "description": "Map calls",
            "toolUseId": "toolu_opus",
            "model": "opus",
        }))
        (directory / "agent-bad.prefix.json").write_text("{not json")
        big = usage(999_999)
        (directory / "agent-inherit.jsonl").write_text("\n".join([
            "not json",
            assistant("old", "2026-12-04T12:00:00Z", usage=big),
            assistant("sub-a", "2026-12-04T16:10:00Z", model="claude-opus-5-5", usage=usage(10, output_tokens=1),
                      content=[tool("Bash", {"command": "ls"})]),
            assistant("sub-a", "2026-12-04T16:10:01Z", model="claude-opus-5-5", usage=usage(10, output_tokens=1),
                      content=[tool("Read")]),
            assistant("sub-b", "2026-12-04T16:20:00Z", model="claude-haiku-5-5", usage=usage(4, output_tokens=1)),
        ]) + "\n")
        (directory / "agent-opus.jsonl").write_text(assistant(
            "sub-c", "2026-12-04T16:30:00Z", model="claude-opus-5-5", usage=usage(7, output_tokens=1),
            content=[tool("mcp__ccd_session__list")],
        ) + "\n")
        report = self.report("--session", "subs",
                             "--since", "2026-12-04T15:00:00Z", "--until", "2026-12-04T18:00:00Z")
        by_id = {agent["id"]: agent for agent in report["subagents"]["agents"]}
        self.assertEqual(set(by_id), {"inherit", "opus"})
        inherited = by_id["inherit"]
        self.assertEqual(inherited["description"], "Dev check for CMW-1439")
        self.assertEqual(inherited["type"], "general-purpose")
        self.assertEqual(inherited["requested_model"], "inherited")
        self.assertEqual(inherited["models_used"], ["claude-haiku-5-5", "claude-opus-5-5"])
        self.assertEqual(inherited["calls"], 2)
        self.assertEqual(inherited["tokens"], 16)
        self.assertEqual(inherited["first"], "2026-12-04T16:10:00Z")
        self.assertEqual(inherited["last"], "2026-12-04T16:20:00Z")
        self.assertEqual(by_id["opus"]["requested_model"], "opus")
        self.assertEqual(by_id["opus"]["type"], "general-purpose")
        self.assertEqual(by_id["opus"]["calls"], 1)
        self.assertEqual(by_id["opus"]["tokens"], 8)
        self.assertEqual([call["id"] for call in report["subagents"]["inherited_calls"]],
                         ["toolu_inherit", "toolu_idle"])
        models = {row["model"]: row for row in report["subagents"]["models"]}
        self.assertEqual(models["claude-opus-5-5"]["calls"], 2)
        self.assertEqual(models["claude-opus-5-5"]["input"], 17)
        self.assertEqual(models["claude-haiku-5-5"]["calls"], 1)
        self.assertEqual(models["claude-haiku-5-5"]["input"], 4)
        self.assertNotIn(999_999, (report["main"]["total"]["input"], report["subagents"]["total"]["input"]))
        tool_names = {item["name"] for item in report["subagents"]["tools"]}
        self.assertIn("mcp:ccd_session", tool_names)
        self.assertNotIn("Agent", tool_names)
        self.assertEqual(report["main"]["tools"][0]["name"], "Agent")
        stdout, _ = self.cli("--session", "subs",
                             "--since", "2026-12-04T15:00:00Z", "--until", "2026-12-04T18:00:00Z")
        warning = next(line for line in stdout.splitlines() if line.startswith("Warning:"))
        self.assertIn("Dev check (toolu_inherit)", warning)
        self.assertIn("Idle look (toolu_idle)", warning)
        self.assertNotIn("CMW-1439", warning)
        self.assertNotIn("opus", warning)
        self.assertIn("1 subagent inherited the session model", report["signals"])

    def test_top_tool_rows_are_capped(self):
        lines = []
        for index in range(1, 17):
            name = f"tool-{index:02d}"
            for _ in range(index):
                lines.append(assistant("same", "2026-12-04T16:00:00Z", usage=usage(1),
                                       content=[tool(name)]))
        self.write_session("tools", lines)
        report = self.report("--session", "tools")
        names = [item["name"] for item in report["main"]["tools"]]
        self.assertEqual(len(names), 15)
        self.assertNotIn("tool-01", names)
        self.assertEqual(report["main"]["tools"][0], {"name": "tool-16", "count": 16})
        self.assertEqual(report["main"]["total"]["calls"], 1)
        self.assertEqual(report["main"]["total"]["input"], 1)

    def test_since_relative_and_time_forms(self):
        fixed = dt.datetime(2026, 12, 4, 18, 0, tzinfo=UTC)
        self.assertEqual(MOD["parse_when"]("90m", fixed), fixed - dt.timedelta(minutes=90))
        self.assertEqual(MOD["parse_when"]("3h", fixed), fixed - dt.timedelta(hours=3))
        zoned = MOD["parse_when"]("2026-12-04T10:00:00-06:00")
        self.assertEqual(zoned, dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=-6))))
        aware = MOD["parse_when"]("2026-12-04T16:00:00Z")
        self.assertEqual(aware, dt.datetime(2026, 12, 4, 16, 0, tzinfo=UTC))
        naive = MOD["parse_when"]("2026-12-04T10:00:00")
        self.assertEqual(naive.replace(tzinfo=None), dt.datetime(2026, 12, 4, 10, 0))
        self.assertIsNotNone(naive.tzinfo)
        self.freeze(fixed)
        self.write_session("relative", [
            assistant("old", "2026-12-04T15:00:00Z", usage=usage(9)),
            assistant("new", "2026-12-04T17:00:00Z", usage=usage(4)),
            assistant("edge", "2026-12-04T16:30:00Z", usage=usage(2)),
        ])
        report = self.report("--session", "relative", "--since", "90m")
        self.assertEqual(report["main"]["total"]["input"], 6)
        self.assertEqual(report["main"]["total"]["calls"], 2)
        self.assertTrue(report["window"].startswith("2026-12-04T16:30:00+00:00"))

    def test_malformed_lines_are_skipped(self):
        good = usage(5, output_tokens=1)
        lines = [
            "not json",
            "",
            "[1, 2, 3]",
            json.dumps({"type": "assistant", "timestamp": "2026-12-04T16:00:00Z",
                        "message": {"id": "missing-usage", "model": "claude-opus-5-5", "content": []}}),
            json.dumps({"type": "assistant", "timestamp": "2026-12-04T16:00:00Z", "message": {
                "id": "missing-content", "model": "claude-opus-5-5", "usage": usage(80)}}),
            assistant("synth", "2026-12-04T16:00:00Z", model="<synthetic>", usage=usage(80_000),
                      content=[tool("Bash", {"command": "rm"})]),
            json.dumps({"type": "user", "timestamp": "2026-12-04T16:00:00Z", "message": {"id": "user"}}),
            assistant("kept", "2026-12-04T16:00:00Z", usage=good, content=[tool("Read")]),
            assistant("kept", "2026-12-04T16:00:01Z", usage=good, content=[tool("Bash")]),
        ]
        self.write_session("messy", lines)
        before = (self.projects / "proj" / "messy.jsonl").read_bytes()
        report = self.report("--session", "messy")
        self.assertEqual((self.projects / "proj" / "messy.jsonl").read_bytes(), before)
        self.assertEqual(report["main"]["total"]["calls"], 1)
        self.assertEqual(report["main"]["total"]["input"], 5)
        self.assertEqual(sorted(item["name"] for item in report["main"]["tools"]), ["Bash", "Read"])
        self.assertEqual(report["main"]["bash_background"], 0)
        self.assertFalse((self.dispatch / "retros.md").exists())

    def test_log_records_causes_and_rejects_unknown(self):
        self.write_session("causes", [assistant("m", "2026-12-04T16:00:00Z", usage=usage(1))])
        _, stderr = self.cli("--session", "causes", "--log", "--causes", "brief,nope", expected=1)
        self.assertIn("--causes", stderr)
        self.assertIn("review-only", stderr)
        self.assertFalse((self.dispatch / "retros.md").exists())
        _, stderr = self.cli("--session", "causes", "--repaired-by", "followup,wizard", expected=1)
        self.assertIn("--repaired-by", stderr)
        self.assertFalse((self.dispatch / "retros.md").exists())
        self.cli("--session", "causes", "--causes", "brief,", expected=1)
        self.cli("--session", "causes", "--causes", "executor, brief", "--repaired-by", "claude,followup",
                 "--log", "--verdict", "Reworked", "--lessons", "Name the task")
        text = (self.dispatch / "retros.md").read_text()
        self.assertIn("**Verdict:** Reworked", text)
        self.assertIn("**Lessons:** Name the task", text)
        self.assertIn("**Causes:** executor, brief", text)
        self.assertIn("**Repaired by:** claude, followup", text)
        self.cli("--session", "causes", "--log", "--title", "bare")
        text = (self.dispatch / "retros.md").read_text()
        self.assertIn("**Causes:** —", text)
        self.assertIn("**Repaired by:** —", text)
        self.cli("--session", "causes", "--log", "--title", "tagged",
                 "--causes", "review-only, none", "--repaired-by", "none")
        text = (self.dispatch / "retros.md").read_text()
        self.assertIn("**Causes:** review-only, none", text)
        self.assertIn("**Repaired by:** none", text)

    def test_without_session_it_refuses_when_several_sessions_were_active_in_the_window(self):
        # 2026-12-09: a retro was logged for the newest session file, and it was another session's.
        self.touch_sessions(idle=clock(-180), alpha=clock(10), bravo=clock(20))
        window = ("--since", clock(0).isoformat())
        _, stderr = self.cli(*window, "--log", "--title", "retro", expected=1)
        self.assertIn("alpha", stderr)
        self.assertIn("bravo", stderr)
        self.assertNotIn("idle", stderr)
        self.assertIn("--session", stderr)
        self.assertFalse((self.dispatch / "retros.md").exists())
        self.cli(*window, expected=1)
        # --session is the way out, and it reports the session named, not the newest file.
        self.assertEqual(self.report(*window, "--session", "alpha")["session_id"], "alpha")
        self.cli(*window, "--session", "alpha", "--log", "--title", "retro")
        self.assertIn("Session: `alpha`", (self.dispatch / "retros.md").read_text())

    def test_without_session_the_only_session_modified_in_the_window_is_used(self):
        self.touch_sessions(idle=clock(-180), alpha=clock(10))
        self.assertEqual(self.report("--since", clock(0).isoformat())["session_id"], "alpha")
        # One modified after the window closed did not work in it, so it is not a candidate.
        self.touch_sessions(later=clock(120))
        closed = self.report("--since", clock(0).isoformat(), "--until", clock(30).isoformat())
        self.assertEqual(closed["session_id"], "alpha")

    def test_without_session_the_window_is_the_last_hour_when_since_is_omitted(self):
        self.freeze(clock(100))
        self.touch_sessions(idle=clock(-180), alpha=clock(95), bravo=clock(50))
        _, stderr = self.cli(expected=1)
        self.assertIn("alpha", stderr)
        self.assertIn("bravo", stderr)
        self.assertNotIn("idle", stderr)
        self.touch_sessions(bravo=clock(30))
        self.assertEqual(self.report()["session_id"], "alpha")

    def engine_tokens(self, engine, *events, followup=()):
        """What the retro reports for one run whose rounds wrote these events."""
        self.touch_sessions(alpha=clock(10))
        lines = lambda items: "".join(json.dumps(item) + "\n" for item in items)  # noqa: E731
        run_id = f"run-{len(list((self.dispatch / 'runs').glob('*')))}"
        self.write_run(run_id, {"engine": engine, "task": run_id, "started": "2026-12-04T16:10:00Z", "ended": "2026-12-04T16:11:00Z"},
                       events=lines(events), followups={"followup-1.events.jsonl": lines(followup)} if followup else None)
        row, = self.report("--session", "alpha", "--task", run_id)["engines"]
        return row["tokens"]

    def test_a_claude_style_round_counts_each_call_once(self):
        def said(message, uncached, cached, out):  # one event per content block, each repeating the message's usage
            return {"type": "assistant", "message": {"id": message, "usage": {"input_tokens": uncached, "cache_read_input_tokens": cached, "output_tokens": out}}}

        def done(uncached, cached, out):
            total = {"input_tokens": uncached, "cache_read_input_tokens": cached, "output_tokens": out}
            named = {"inputTokens": uncached, "cacheReadInputTokens": cached, "outputTokens": out}
            return {"type": "result", "usage": total, "modelUsage": {"m": named}, "model_usage_since_last_result": {"m": named}}

        one = [said("a", 10, 90, 5), said("a", 10, 90, 5), said("b", 20, 180, 7), done(30, 270, 12)]
        for engine in ("claude", "deepseek"):
            self.assertEqual(self.engine_tokens(engine, *one), {"input": 300, "cached": 270, "output": 12})
        # A session that goes on after its first result reports each turn by itself; a follow-up is one more file.
        two = [*one, said("c", 1, 9, 2), done(1, 9, 2)]
        self.assertEqual(self.engine_tokens("claude", *two, followup=[said("d", 4, 6, 3), done(4, 6, 3)]),
                         {"input": 320, "cached": 285, "output": 17})
        # A round that was cut off has no result for its last turn: its messages count, once each.
        self.assertEqual(self.engine_tokens("claude", *one, said("c", 1, 9, 2), said("c", 1, 9, 4), said("d", 5, 5, 1)),
                         {"input": 320, "cached": 284, "output": 17})
        self.assertIsNone(self.engine_tokens("claude", {"type": "system"}))

    def test_agy_grok_and_qwen_rounds_are_counted_once_with_their_cached_input(self):
        step = {"input_tokens": 10, "cache_read_tokens": 90, "output_tokens": 5}
        self.assertEqual(self.engine_tokens("agy", {"event": "step_update", "step_update": {"usage": step}}, {"event": "step_update", "step_update": {"usage": step}},
                                            {"event": "result", "result": {"usage": {"input_tokens": 20, "cache_read_tokens": 180, "output_tokens": 10}}}),
                         {"input": 200, "cached": 180, "output": 10})
        self.assertEqual(self.engine_tokens("agy", {"event": "step_update", "step_update": {"usage": step}}, {"event": "step_update", "step_update": {"usage": step}}),
                         {"input": 200, "cached": 180, "output": 10})
        self.assertEqual(self.engine_tokens("grok", {"type": "result", "usage": {"inputTokens": 7, "cacheReadTokens": 3, "outputTokens": 2}}),
                         {"input": 10, "cached": 3, "output": 2})
        # qwen's input already holds the cache hits.
        self.assertEqual(self.engine_tokens("qwen", {"type": "result", "usage": {"input_tokens": 100, "cache_read_input_tokens": 90, "output_tokens": 5, "total_tokens": 105}}),
                         {"input": 100, "cached": 90, "output": 5})
        self.assertEqual(self.engine_tokens("codex", {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 90, "output_tokens": 5}}),
                         {"input": 100, "cached": 90, "output": 5})

    def test_a_task_another_session_dispatched_is_warned_about_and_not_logged(self):
        self.touch_sessions(alpha=clock(10), bravo=clock(20))

        def run_by(run_id, session):
            self.write_run(run_id, {"engine": "codex", "task": "T-1", "orchestrator_session": session,
                                    "started": "2026-12-04T16:10:00Z", "ended": "2026-12-04T16:11:00Z"})

        run_by("t1-by-alpha", "alpha")
        wrong = ("--session", "bravo", "--task", "T-1")
        _, stderr = self.cli(*wrong, "--log", "--title", "wrong", expected=1)
        self.assertIn("alpha", stderr)
        self.assertIn("bravo", stderr)
        self.assertFalse((self.dispatch / "retros.md").exists())
        # Without --log nothing is written anyway: the report is shown and the warning goes to stderr.
        stdout, stderr = self.cli(*wrong)
        self.assertIn("No dispatch runs for task T-1.", stdout)
        self.assertIn("alpha", stderr)
        # The session that dispatched it logs without a word.
        stdout, stderr = self.cli("--session", "alpha", "--task", "T-1", "--log", "--title", "right")
        self.assertIn("| t1-by-alpha |", stdout)
        self.assertEqual(stderr, "")
        # A task two sessions worked on is no mismatch for either of them.
        run_by("t1-by-bravo", "bravo")
        _, stderr = self.cli(*wrong, "--log", "--title", "shared")
        self.assertEqual(stderr, "")
        self.assertIn("shared", (self.dispatch / "retros.md").read_text())

    def test_help_documents_the_call_with_session(self):
        stdout, _ = self.cli("--help")
        self.assertIn("run-retro --session", stdout)

    def test_default_session_and_help(self):
        older = self.write_session("older", [assistant("a", "2026-12-04T16:00:00Z")], project="one")
        newer = self.write_session("newer", [assistant("b", "2026-12-04T16:00:00Z")], project="two")
        os.utime(older, (1_000, 1_000))
        os.utime(newer, (2_000, 2_000))
        self.assertEqual(self.report()["session_id"], "newer")
        chosen = self.report("--session", "older", "--project-dir", str(self.projects / "one"))
        self.assertEqual(chosen["session_id"], "older")
        stdout, _ = self.cli("--help")
        for option in ("--session", "--project-dir", "--since", "--until", "--task", "--json",
                       "--log", "--title", "--verdict", "--lessons", "--causes", "--repaired-by"):
            self.assertIn(option, stdout)
        self.assertIn("90m", stdout)
        self.assertIn("3h", stdout)
        self.assertIn("review-only", stdout)
        self.assertIn("followup", stdout)


if __name__ == "__main__":
    unittest.main()

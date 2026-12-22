"""The engine without plugins, and what a plugin directory can add: a synthetic plugin uses every
point of the interface, and the launcher answers to its other names."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import support
from test_engine import DispatchBase

DONE = [{"type": "system", "subtype": "init", "model": "stand-in-1", "session_id": "s-1"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}},
        {"type": "result", "is_error": False, "result": "Done.", "session_id": "s-1"}]

# A plugin as a stranger would write one: an engine built on the Claude Code adapter (the stand-in
# `claude` on PATH plays it) and one function for every hook, each leaving a trace the tests read.
PLUGIN = '''
import os, sys
from pathlib import Path
from aaron_dispatch import adapters
from aaron_dispatch.adapters.claude import Claude
from _shared import TRACE_VARIABLE

def trace(text):
    with open(os.environ[TRACE_VARIABLE], "a") as log:
        log.write(text + "\\n")

class Spare(Claude):
    name = "spare"
    summary = "spare is a second seat"
    default_model = "spare-large"
    outage_pattern = r"seat is taken"
    def prepare(self, args):
        if args.model == "tiny":
            sys.exit("agent-dispatch: spare has no tiny model")
    def unavailable(self, model, meta=None):
        return "the spare seat is closed" if os.environ.get("SPARE_CLOSED") else None
    def begin(self, rnd):
        rnd.default_timeout = 77
        rnd.record["seat"] = 3
        rnd.held = Path(os.environ[TRACE_VARIABLE] + ".held")
        rnd.held.touch()
    def end(self, rnd):
        rnd.held.unlink()
        trace("end")
    def finalize(self, rnd, code):
        rnd.notes.append("seat 3 was used")
        return super().finalize(rnd, code)
    def effort(self, model):
        return "steady", "seat setting"
    def header(self, meta):
        return "\\nseat 3"
    def log_fields(self, meta):
        return ", seat=3", ", ticket=" + str(meta.get("ticket"))

adapters.register(Spare())

@adapters.hook("run_options")
def options(run):
    run.add_argument("--ticket")

@adapters.hook("before_run")
def check_ticket(args):
    trace("before_run")
    if args.ticket == "BAD":
        sys.exit("agent-dispatch: ticket BAD is not open")
    if args.ticket == "SELF":
        args.allow_self_dispatch = True
    return {"ticket": args.ticket} if args.ticket else {}

@adapters.hook("dispatch_start")
def started():
    trace("dispatch_start")

@adapters.hook("before_create")
def check_brief(args, repo, brief):
    trace("before_create " + Path(repo).name)
    if "FORBIDDEN" in brief:
        sys.exit("agent-dispatch: this brief may not be dispatched")
    return {"brief_words": len(brief.split())}

@adapters.hook("round_end")
def ended(meta, status, diagnostics, ended):
    trace("round_end " + meta["engine"] + " " + status + " " + str("seat is taken" in diagnostics))

@adapters.hook("next_hint")
def hint(meta, status):
    return " The spare seat frees up at noon."

@adapters.hook("review_section")
def section(home, since):
    return ["## Seats", "", "3 seats under " + Path(home).name, ""]
'''


class NoPluginsTest(DispatchBase):
    def test_another_engine_is_refused_with_the_engines_there_are_and_where_plugins_go(self):
        output = self.cli("run", "--repo", self.repo, "--engine", "spare", "--brief", self.brief, expected=2)
        self.assertIn("invalid choice: 'spare' (choose from 'codex', 'claude')", output)
        self.assertIn(str(self.root / "no-plugins"), output)
        self.assertFalse((self.state / "runs").exists())
        # Without the variable the directory is the one under the user's configuration.
        del os.environ["AARON_DISPATCH_PLUGINS"]
        self.dispatch = support.load_engine()
        output = self.cli("run", "--repo", self.repo, "--engine", "spare", "--brief", self.brief, expected=2)
        self.assertIn(str(self.root / ".config" / "aaron-skills" / "dispatch" / "plugins"), output)

    def test_an_orchestrator_is_refused_its_own_kind_without_a_word_about_accounts(self):
        for env, engine in (({"CLAUDECODE": "1"}, "claude"), ({"CODEX_THREAD_ID": "t"}, "codex")):
            with self.subTest(engine), patch.dict(os.environ, env):
                output = self.cli("run", "--repo", self.repo, "--engine", engine, "--brief", self.brief, expected=1)
                self.assertIn(f"you are {engine}; do this work yourself", output)
                self.assertNotIn("account", output)
                self.assertNotIn("keychain", output)
        self.assertFalse((self.state / "runs").exists())
        self.assertFalse(self.calls.exists())

    def test_the_state_directory_is_the_aaron_variable_before_the_agent_one(self):
        self.reply(events=DONE)
        other = self.root / "other-state"
        with patch.dict(os.environ, AARON_DISPATCH_HOME=str(other)):
            self.dispatch = support.load_engine()
            self.cli("run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief, "--name", "there")
        self.assertEqual([path.name.split("-", 2)[2] for path in (other / "runs").iterdir()], ["there"])
        self.assertFalse((self.state / "runs").exists())

    def test_the_brief_carries_the_shipped_rules_or_the_file_the_variable_names(self):
        self.reply(events=DONE)
        self.start("claude", name="shipped")
        shipped = (support.PACKAGE / "aaron_dispatch" / "worker-rules.md").read_text().strip()
        self.assertIn("\n" + shipped + "\n- If the brief conflicts", (self.out / "brief.md").read_text())
        own = self.root / "rules.md"
        own.write_text("- Ship only on Tuesdays.\n\n")
        with patch.dict(os.environ, AARON_DISPATCH_WORKER_RULES=str(own)):
            self.start("claude", name="own")
            sent = (self.out / "brief.md").read_text()
            self.assertIn("\n- Ship only on Tuesdays.\n- If the brief conflicts", sent)
            self.assertNotIn(shipped.splitlines()[0], sent)
            # Research and drafts carry their own rules and not the working rules for code.
            self.start("claude", "--kind", "draft", name="draft")
            self.assertNotIn("Tuesdays", (self.out / "brief.md").read_text())

    def test_the_launcher_answers_to_its_other_names(self):
        self.reply(events=DONE)
        meta = self.start("claude", name="named")
        links = self.root / "links"
        links.mkdir()
        for name in ("agent-dispatch", "run-retro"):
            (links / name).symlink_to(support.LAUNCHER)

        def launch(*args):
            return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True)

        listed = launch(links / "agent-dispatch", "list")
        self.assertEqual((listed.returncode, listed.stderr), (0, ""))
        self.assertIn(meta["id"], listed.stdout)
        self.assertIn("usage: agent-dispatch run", launch(links / "agent-dispatch", "run", "--help").stdout)
        self.assertIn("usage: aaron-dispatch run", launch(support.LAUNCHER, "run", "--help").stdout)
        for retro in ((links / "run-retro",), (support.LAUNCHER, "retro"), (links / "agent-dispatch", "retro")):
            shown = launch(*retro, "--help")
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertIn("usage: run-retro", shown.stdout)
            self.assertIn("--repaired-by", shown.stdout)
            self.assertNotIn("--engine", shown.stdout)


class PluginTest(DispatchBase):
    def setUp(self):
        super().setUp()
        self.plugins = self.root / "plugins"
        self.plugins.mkdir()
        self.trace_file = self.root / "trace.txt"
        os.environ["SPARE_TRACE"] = str(self.trace_file)
        (self.plugins / "_shared.py").write_text("TRACE_VARIABLE = 'SPARE_TRACE'\n")  # a helper, not a plugin
        (self.plugins / "spare.py").write_text(PLUGIN)
        self.use(self.plugins)

    def use(self, *directories):
        os.environ["AARON_DISPATCH_PLUGINS"] = os.pathsep.join(map(str, directories))
        self.dispatch = support.load_engine()

    def trace(self):
        return self.trace_file.read_text().splitlines() if self.trace_file.exists() else []

    def test_a_plugin_engine_runs_and_every_hook_reaches_the_record_the_output_and_the_log(self):
        self.reply(events=DONE)
        meta = self.start("spare", "--ticket", "T-7", name="seat")
        self.assertEqual(self.trace(), ["before_run", "dispatch_start", "before_create source", "end",
                                        "round_end spare finished False"])
        self.assertFalse(Path(str(self.trace_file) + ".held").exists())
        self.assertEqual((meta["engine"], meta["ticket"], meta["brief_words"], meta["seat"], meta["timeout_seconds"]),
                         ("spare", "T-7", 3, 3, 77))
        self.assertEqual(meta["ran_with"], {"model": "stand-in-1", "model_source": "events",
                                            "effort": "steady", "effort_source": "seat setting"})
        self.assertIn(f"log {self.out}\nseat 3\n", self.output)
        self.assertIn("effort=steady (seat setting)\nseat 3 was used\n---- final report ----\nDone.", self.output)
        self.assertEqual(self.last_call()["argv"][5:7], ["--model", "spare-large"])
        self.cli("followup", meta["id"], "--brief", self.brief)
        record, = self.meta()["followups"]
        self.assertEqual((record["seat"], record["timeout_seconds"]), (3, 77))
        running = {**self.meta(), "status": "running"}
        (self.out / "meta.json").write_text(json.dumps(running))
        self.assertIn("1 tool calls · last tool: Bash", self.cli("status", meta["id"]))
        self.cli("clean", meta["id"], "--verdict", "pass", "--note", "ok")
        line, = (self.state / "routing-log.md").read_text().splitlines()
        self.assertIn("supervisor_fix=False, seat=3, model=stand-in-1, effort=steady, ticket=T-7 | why: fixture", line)
        report = self.cli("review", "--print")
        self.assertLess(report.index("## Dispatched runs"), report.index("## Seats\n\n3 seats under dispatch\n"))
        self.assertLess(report.index("## Seats"), report.index("## Orchestrator sessions"))
        self.assertIn("spare is a second seat", " ".join(self.cli("run", "--help").split()))
        # A built-in engine beside it is untouched by the adapter's own fields, and still gets the hooks.
        claude = self.start("claude", name="neighbor")
        self.assertNotIn("seat", claude)
        self.assertNotIn("seat 3", self.output)
        self.assertEqual((claude["timeout_seconds"], claude["brief_words"]), (3600, 3))
        self.assertEqual(self.trace()[-1], "round_end claude finished False")

    def test_a_refusal_at_either_point_creates_nothing(self):
        self.reply(events=DONE)
        refused = self.cli("run", "--repo", self.repo, "--engine", "spare", "--brief", self.brief, "--ticket", "BAD",
                           expected=1)
        self.assertIn("ticket BAD is not open", refused)
        self.assertEqual(self.trace(), ["before_run"])
        self.assertIn("no tiny model", self.cli("run", "--repo", self.repo, "--engine", "spare", "--brief", self.brief,
                                                "--model", "tiny", expected=1))
        with patch.dict(os.environ, SPARE_CLOSED="1"):
            closed = self.cli("run", "--repo", self.repo, "--engine", "spare", "--brief", self.brief, expected=75)
        self.assertIn("status unavailable\n---- errors ----\nthe spare seat is closed", closed)
        self.assertNotIn("dispatch_start", self.trace())
        self.brief.write_text("FORBIDDEN work\n")
        refused = self.cli("run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief, expected=1)
        self.assertIn("may not be dispatched", refused)
        self.assertEqual(self.trace()[-2:], ["dispatch_start", "before_create source"])
        self.assertFalse((self.state / "runs").exists())
        self.assertFalse((self.state / "worktrees").exists())
        self.assertEqual(self.git(self.repo, "branch", "--list", "dispatch/*"), "")
        self.assertFalse(self.calls.exists())

    def test_an_adapters_own_outage_sends_the_orchestrator_elsewhere_with_the_plugins_hint(self):
        failed = [{"type": "result", "is_error": True, "result": "Sorry, the seat is taken.", "session_id": "s"}]
        self.reply(events=failed, exit=1)
        meta = self.start("spare", name="taken", expected=75)
        self.assertEqual(meta["status"], "unavailable")
        said = "\n".join(line for line in self.output.splitlines() if not line.startswith("warning: "))
        self.assertIn(f"followup {meta['id']} --resume", said)
        self.assertTrue(said.rstrip().endswith("worth keeping The spare seat frees up at noon."), self.output)
        self.assertEqual(self.trace()[-1], "round_end spare unavailable True")
        # The same words from a built-in engine are an ordinary failure: the pattern is the adapter's own.
        self.assertEqual(self.start("claude", name="plain", expected=1)["status"], "failed")
        with patch.dict(os.environ, SPARE_CLOSED="1"):
            waiting = self.cli("followup", meta["id"], "--brief", self.brief, expected=75)
        self.assertIn("the spare seat is closed", waiting)
        self.assertNotIn("followups", self.meta())

    def test_a_plugin_can_let_an_orchestrator_dispatch_to_its_own_kind(self):
        self.reply(events=DONE)
        with patch.dict(os.environ, CLAUDECODE="1"):
            refused = self.cli("run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief,
                               "--ticket", "T-1", expected=1)
            self.assertIn("do this work yourself", refused)
            self.assertFalse(self.calls.exists())
            meta = self.start("claude", "--ticket", "SELF", name="own-kind")
        self.assertEqual((meta["orchestrator"], meta["engine"], meta["status"]), ("claude", "claude", "finished"))

    def test_every_named_directory_is_loaded_helpers_are_not_and_a_broken_plugin_stops_the_command(self):
        self.assertNotIn("_shared", [module.__name__.rsplit("_plugin_", 1)[-1]
                                     for module in self.dispatch["PLUGINS"]])
        second = self.root / "more-plugins"
        second.mkdir()
        (second / "extra.py").write_text(
            "from aaron_dispatch import adapters\nfrom aaron_dispatch.adapters.codex import Codex\n\n"
            "class Extra(Codex):\n    name = 'extra'\n\nadapters.register(Extra())\n")
        self.use(self.plugins, second)
        self.assertEqual(list(self.dispatch["ADAPTERS"]), ["codex", "claude", "spare", "extra"])
        self.use(second)
        self.assertEqual(list(self.dispatch["ADAPTERS"]), ["codex", "claude", "extra"])
        self.assertIn("unrecognized arguments: --ticket", self.cli(
            "run", "--repo", self.repo, "--engine", "claude", "--brief", self.brief, "--ticket", "T-1", expected=2))
        (second / "broken.py").write_text("raise RuntimeError('half written')\n")
        os.environ["AARON_DISPATCH_PLUGINS"] = str(second)
        with self.assertRaises(SystemExit) as stopped:
            support.load_engine()
        self.assertIn(f"plugin {second / 'broken.py'} did not load: RuntimeError('half written')", str(stopped.exception))

"""Engines and plugins: the whole interface between the dispatch core and the agents it drives.

An adapter tells the core how to drive one coding agent: subclass Adapter, set `name`, override what the
agent needs and call register() with an instance. `claude` and `codex` ship here. Registering a name
again replaces its adapter, so a plugin can also extend a built-in one by subclassing it.

A plugin is a Python file in a plugin directory, imported once when the command starts. The
directories are the ones AARON_DISPATCH_PLUGINS names (os.pathsep separated), otherwise
~/.config/aaron-skills/dispatch/plugins. A file whose name starts with "_" is a helper the others may
import and is not loaded itself. A plugin registers adapters, and functions for the points in HOOKS:

    run_options(parser)               add options to `run`
    before_run(args) -> dict          refuse (sys.exit) or adjust a run before anything is created;
                                      set args.allow_self_dispatch to let an orchestrator dispatch to
                                      its own kind; the dict is added to the run record
    dispatch_start()                  a run is about to be created: the engine is known and available
    before_create(args, repo, brief)  as before_run, once the repository and the brief text are known
    followup_options(parser)          add options to `followup`
    before_followup(args, meta) -> dict   refuse (sys.exit) or adjust a follow-up before its round is
                                      created; the dict is added to the run record and to the round's own
    round_end(meta, status, diagnostics, ended)   a round of any engine ended
    carry_on(meta, status) -> dict    a limit or an outage cut a round off (status rate_limited or
                                      unavailable) and the run has a session: return the fields to change
                                      on the run record (another account, say) if it can work again at
                                      once with them, else nothing. The first answer is used: the command
                                      then resumes the session itself, once, as `followup RUN --resume`
                                      would, and before_followup sees the run as it was cut off
    next_hint(meta, status) -> str    text added to the "---- next ----" hint of an unavailable engine
    review_section(home, since) -> list[str]      lines for the review report, after its runs section
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace


class Round(SimpleNamespace):
    """One round of a run as its adapter sees it: meta (the run record), followup (None or its number),
    prompt, final and events (paths), session (the id to resume, or None) and timeout (seconds, set once
    begin returned). The adapter may set default_timeout and prompt in begin, and add to record (fields
    stored with the round: on the run record in the first round, on the follow-up's record after) and
    notes (lines printed under the status line). A `limits` field in record is the round's reading of
    the engine's usage windows (see limits.py). It may keep attributes of its own here."""


class Adapter:
    name = ""

    @property
    def vendor(self):
        """Override on a plugin class when two engines share a vendor."""
        return {"claude": "anthropic", "codex": "openai"}.get(self.name, self.name)

    summary = ""          # a clause for the --engine help
    model_help = ""       # a clause for the --model help
    default_model = None  # the model dispatch passes when --model is absent (None: the agent's own default)
    outage_pattern = ""   # a regular expression for diagnostics that mean "cannot work right now"

    def prepare(self, args) -> None:
        """Refuse (sys.exit) or adjust a run's arguments before anything is created."""

    def unavailable(self, model: str | None, meta: dict | None = None) -> str | None:
        """Why a round cannot start now, or None. meta is the run record on a follow-up."""
        return None

    def profile(self, meta: dict) -> str:
        """The agent's sandbox profile for the run's access flags and test needs (see access())."""
        return "host"

    def begin(self, rnd: Round) -> None:
        """Before the round's process starts."""

    def command(self, rnd: Round) -> tuple[list[str], str | None]:
        """The command line and the text for its stdin (None: nothing is sent)."""
        sys.exit(f"agent-dispatch: engine {rnd.meta['engine']!r} is not wired up yet")

    def env(self, rnd: Round) -> dict[str, str] | None:
        """The process environment (None: the dispatcher's own)."""
        return None

    def end(self, rnd: Round) -> None:
        """The process ended or was stopped, however that happened: remove what begin made."""

    def finalize(self, rnd: Round, code: int | None) -> tuple[list[str], str | None]:
        """Read rnd.events and write the report to rnd.final. Returns the errors the agent reported and
        its session id."""
        return [], None

    def session(self, events: Path) -> str | None:
        """The session id in an events file, for a round whose dispatcher died before finalize could
        read it. None when the engine had not named one yet: the run can then only be taken over."""
        return None

    def tool_names(self, item: dict) -> list:
        """The tool calls one event starts, for the activity line. A (key, name) pair counts once per key."""
        return []

    def effort(self, model: str | None) -> tuple[str | None, str]:
        """The effort a round ran with when --effort was absent, and where that was read."""
        return None, "cli default, not reported"

    def header(self, meta: dict) -> str:
        """Text added under the "run / worktree / log" lines a run prints when it starts."""
        return ""

    def log_fields(self, meta: dict) -> tuple[str, str]:
        """Text for the routing-log line: after the measurements, and after the model and effort."""
        return "", ""

    def limit_key(self, meta: dict) -> str:
        """What the usage windows a round reports belong to (see limits.py): the engine, unless runs of
        one engine draw on separate allowances, such as two accounts."""
        return meta["engine"]

    def said(self, events: Path) -> list[str]:
        """What the agent wrote to its supervisor during one round, oldest first. A handoff to another
        engine quotes the last of it."""
        return []


ADAPTERS: dict[str, Adapter] = {}
HOOKS: dict[str, list] = {name: [] for name in (
    "run_options", "before_run", "dispatch_start", "before_create", "followup_options", "before_followup",
    "round_end", "carry_on", "next_hint", "review_section")}
PLUGINS: list = []  # the plugin modules that were loaded


def register(adapter: Adapter) -> Adapter:
    ADAPTERS[adapter.name] = adapter
    return adapter


def get(name: str) -> Adapter:
    """The adapter for an engine. A run whose engine is no longer here can still be read, logged and cleaned."""
    return ADAPTERS.get(name) or Adapter()


def hook(name: str):
    """Decorator: register a function for one of HOOKS."""
    def add(function):
        HOOKS[name].append(function)
        return function
    return add


def call(name: str, *args) -> list:
    return [function(*args) for function in HOOKS[name]]


def access(meta: dict) -> tuple[bool, bool]:
    """(host, network): whether the run's flags and test needs ask for the whole machine, or the network."""
    needs = meta.get("test_needs", [])
    return (bool(meta.get("full_access") or "host" in needs),
            bool(meta.get("network") or "network" in needs or "loopback" in needs))


def plugin_dirs() -> list[Path]:
    named = os.environ.get("AARON_DISPATCH_PLUGINS")
    if named is not None:
        return [Path(part).expanduser() for part in named.split(os.pathsep) if part]
    return [Path.home() / ".config" / "aaron-skills" / "dispatch" / "plugins"]


def load_plugins() -> None:
    for directory in plugin_dirs():
        files = sorted(path for path in directory.glob("*.py") if not path.name.startswith("_"))
        if files and str(directory) not in sys.path:
            sys.path.insert(0, str(directory))  # so a plugin can import a helper beside it
        for path in files:
            spec = importlib.util.spec_from_file_location(f"aaron_dispatch_plugin_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(module)
            except Exception as exc:  # a plugin that half loads would silently change how runs are routed
                sys.exit(f"agent-dispatch: plugin {path} did not load: {exc!r}")
            PLUGINS.append(module)

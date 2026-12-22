"""How the suites load the engine.

The engine reads its state directory and its plugins when it is imported, and each test has its own,
so load_engine() imports the package afresh and returns its names as one dict: `names["main"]()`
runs a command in-process, and a function's `__globals__` is the module it lives in. The commands,
run_engine and main share one module, so a test that swaps `now` or `git` there reaches all of them.
"""
import importlib
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
LAUNCHER = PACKAGE / "bin" / "aaron-dispatch"
ENGINE_MODULES = ("state", "brief", "worktree", "adapters", "adapters.claude", "adapters.codex", "rounds",
                  "metrics", "cli")
RETRO_MODULES = ("retro_claude", "retro_engines", "retro")
# On the path as soon as this module is imported, so a suite started from any folder finds the
# package and contract.py beside it.
if str(PACKAGE) not in sys.path:
    sys.path.insert(0, str(PACKAGE))


def _import(name: str):
    if str(PACKAGE) not in sys.path:
        sys.path.insert(0, str(PACKAGE))
    return importlib.import_module(name)


def _names(modules) -> dict:
    names = {}
    for name in modules:
        names.update(vars(sys.modules[f"aaron_dispatch.{name}"]))
    return names


def load_engine() -> dict:
    """The engine's names, and those of the plugins it loaded, from a fresh import."""
    for name in [n for n in sys.modules if n == "aaron_dispatch" or n.startswith("aaron_dispatch.")]:
        del sys.modules[name]
    _import("aaron_dispatch.cli")
    names = {}
    for plugin in sys.modules["aaron_dispatch.adapters"].PLUGINS:
        names.update(vars(plugin))
    return {**names, **_names(ENGINE_MODULES)}


def load_retro() -> dict:
    """The retro command's names; `names["main"].__globals__` holds its clock, `now`."""
    _import("aaron_dispatch.retro")
    return _names(RETRO_MODULES)


def load_review():
    """The review module, with whatever plugins the engine loaded last (none if it was never loaded)."""
    return _import("aaron_dispatch.review")

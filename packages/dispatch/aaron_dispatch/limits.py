"""What each engine last said about its usage windows, kept between runs.

An engine reports how much of each usage window is used: Claude Code with every turn, Codex in its
session log. Its adapter puts that reading on the round (`limits` in the round's record) and the newest
reading per key is kept in limits.json. The next round on that key is refused while a window is used
up, and warned when one is nearly used, before a worktree is made or hours of work begin. A key is
the engine's name unless its adapter names something narrower (Adapter.limit_key), such as one of
several accounts.

A reading maps a window's name to {"used": share used (1.0 is all of it) or None, "resets_at": epoch
seconds or None, "status": "allowed" or "rejected"}. A reading stops counting once its window has
reset; one that names no reset time counts for STALE_AFTER seconds.
"""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time

from .state import HOME

STORE = HOME / "limits.json"
WARN_AT = 0.8
STALE_AFTER = 5 * 3600
LABELS = {"five_hour": "5-hour", "seven_day": "7-day"}


def label(window: str) -> str:
    return LABELS.get(window, window.replace("_", " "))


def clock(epoch: float) -> str:
    """A reset time as the supervisor reads it: local time, with the date when it is not today."""
    when = time.localtime(epoch)
    return time.strftime("%H:%M" if when[:3] == time.localtime()[:3] else "%H:%M on %b %d", when)


def line(windows: dict) -> str:
    parts = []
    for name, window in windows.items():
        used = window.get("used")
        text = label(name) + (f" {used:.0%} used" if used is not None else f" {window.get('status')}")
        parts.append(text + (f" (resets {clock(window['resets_at'])})" if window.get("resets_at") else ""))
    return ", ".join(parts)


def ignored() -> bool:
    return bool(os.environ.get("AARON_DISPATCH_IGNORE_LIMITS"))


def keep(key: str, windows: dict) -> None:
    """Replace the reading kept for key. Rounds of several runs end at once, so the file is locked."""
    HOME.mkdir(parents=True, exist_ok=True)
    with open(STORE.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        store = _load()
        store[key] = {"read_at": int(time.time()), "windows": windows}
        with tempfile.NamedTemporaryFile(mode="w", dir=HOME, delete=False) as tmp:
            tmp.write(json.dumps(store, indent=2) + "\n")
        os.replace(tmp.name, STORE)


def _load() -> dict:
    try:
        store = json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {}
    return store if isinstance(store, dict) else {}


def current(key: str) -> tuple[dict, int | None]:
    """The windows of key's reading that still count, and when the reading was taken."""
    reading = _load().get(key)
    if not isinstance(reading, dict) or not isinstance(reading.get("windows"), dict):
        return {}, None
    now, read_at = time.time(), reading.get("read_at") or 0
    return {name: window for name, window in reading["windows"].items()
            if isinstance(window, dict) and (window["resets_at"] > now if window.get("resets_at")
                                             else now - read_at < STALE_AFTER)}, read_at


def used_up(key: str) -> tuple[str, dict] | None:
    """The window of key that is used up right now, if its engine said so."""
    return next(((name, window) for name, window in current(key)[0].items()
                 if window.get("status") == "rejected"), None)


def refusal(key: str, engine: str) -> str | None:
    """Why no round can start on key now, or None. AARON_DISPATCH_IGNORE_LIMITS lifts it, for a reading
    that is known to be wrong (a plan change, say)."""
    hit = None if ignored() else used_up(key)
    if not hit:
        return None
    name, window = hit
    until = f" until {clock(window['resets_at'])}" if window.get("resets_at") else ""
    return (f"{engine}'s {label(name)} usage window is used up{until}: it said so at "
            f"{clock(current(key)[1])}. A round started now would stop at once. "
            "(AARON_DISPATCH_IGNORE_LIMITS=1 starts one anyway.)")


def warnings(key: str, engine: str, working: int) -> list[str]:
    """One warning per window of key that is nearly used: a long piece started now may be cut off."""
    if ignored():
        return []
    try:
        line_at = float(os.environ.get("AARON_DISPATCH_LIMIT_WARN", WARN_AT))
    except ValueError:
        line_at = WARN_AT
    windows, read_at = current(key)
    others = (f", and {working} other run{' is' if working == 1 else 's are'} working on it now"
              if working else "")
    return [f"{engine}'s {label(name)} usage window was {window['used']:.0%} used at {clock(read_at)}"
            + (f" and resets at {clock(window['resets_at'])}" if window.get("resets_at") else "") + others
            + ": a long piece may be cut off. A cut-off round can be resumed, but consider another "
            "engine or waiting"
            for name, window in windows.items()
            if window.get("status") != "rejected" and (window.get("used") or 0) >= line_at]

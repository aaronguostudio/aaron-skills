"""How a run's time splits into the agent's work and waiting, read from its record alone.

One definition for whoever reports run times. A run's `elapsed_seconds` goes from the start to the
last round's return, so it also holds the time a returned round sat before the next one was sent.
This module imports nothing from the engine: the monitor uses it, and no plugin may stop the monitor.
"""
from __future__ import annotations

import datetime as dt


def when(value) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.astimezone()


def rounds(meta: dict) -> list[dict]:
    """The run's finished or running rounds in order: the first one, then each recorded follow-up."""
    followups = meta.get("followups")
    return [meta] + [f for f in (followups if isinstance(followups, list) else []) if isinstance(f, dict)]


def between_seconds(meta: dict) -> float:
    """Time in which no round ran, from the first round's start to the last recorded round's end.
    A gap whose times were not recorded counts as nothing, so it stays in the work as before."""
    total, returned = 0.0, None
    for item in rounds(meta):
        started, ended = when(item.get("started")), when(item.get("ended"))
        if returned and started and started > returned:
            total += (started - returned).total_seconds()
        if ended and (returned is None or ended > returned):
            returned = ended
    return total

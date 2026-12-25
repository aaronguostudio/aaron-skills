"""Read the dispatch runs of one task for the retro: which runs belong to it and the tokens each used."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from .retro_claude import as_int, in_window, load_events, parse_when, text_or_blank
from .state import state_home as dispatch_home

# Engine columns are one meaning: input (total), of which cached, output.
# JSON tokens.input is that total, tokens.cached is the subset, tokens.output is output.
#
# Codex turn.completed usage: input_tokens already includes cached_input_tokens (one real run reported
# input_tokens 828556, cached_input_tokens 794752). output_tokens is output. reasoning_output_tokens is
# not a column.
#   total = input_tokens; cached = cached_input_tokens.
#
# Every other engine reports usage on the event that closes a turn, and parts of it on the events before:
#   input_tokens / inputTokens                     uncached input (excludes cache)
#   cache_read_input_tokens / cacheReadTokens / cache_read_tokens (agy)
#                                                  cache hits, the "of which cached" column
#   cache_creation_input_tokens / cacheWriteTokens cache writes (not a column)
#   output_tokens / outputTokens                   output
#   reasoning_tokens / reasoningTokens             not a column
#   total = uncached input + cache read; cached = cache read.
# qwen is the exception: its input_tokens already includes the cache hits (total_tokens was input +
# output on 17 of 17 real runs, with cache hits never above input).
# Cache writes stay out of both columns. prompt_tokens and completion_tokens are read as the same fields.
CODEX_INPUT_KEYS = ("input_tokens", "inputTokens")
CODEX_CACHED_KEYS = ("cached_input_tokens", "cachedInputTokens")
STREAM_INPUT_KEYS = ("input_tokens", "inputTokens", "prompt_tokens", "promptTokens")
STREAM_CACHED_KEYS = ("cache_read_input_tokens", "cacheReadInputTokens", "cacheReadTokens", "cache_read_tokens")
OUTPUT_KEYS = ("output_tokens", "outputTokens", "completion_tokens", "completionTokens")


def pick_token(usage: dict, keys: tuple[str, ...]) -> int | None:
    for key in keys:
        number = as_int(usage.get(key))
        if number is not None:
            return number
    return None


def picked_usage(usage: object, input_keys: tuple[str, ...], cached_keys: tuple[str, ...]):
    if not isinstance(usage, dict):
        return None
    incoming = pick_token(usage, input_keys)
    cached = pick_token(usage, cached_keys)
    outgoing = pick_token(usage, OUTPUT_KEYS)
    if incoming is None and cached is None and outgoing is None:
        return None
    return incoming or 0, cached or 0, outgoing or 0


def codex_usage(usage: object) -> dict | None:
    picked = picked_usage(usage, CODEX_INPUT_KEYS, CODEX_CACHED_KEYS)
    if picked is None:
        return None
    incoming, cached, outgoing = picked
    return {"input": incoming, "cached": cached, "output": outgoing}


def stream_usage(usage: object, cached_included: bool = False) -> dict | None:
    picked = picked_usage(usage, STREAM_INPUT_KEYS, STREAM_CACHED_KEYS)
    if picked is None:
        return None
    uncached, cached, outgoing = picked
    return {"input": uncached if cached_included else uncached + cached, "cached": cached, "output": outgoing}


def add_tokens(total: dict, part: dict) -> None:
    for key in ("input", "cached", "output"):
        total[key] += part[key]


def blank_tokens() -> dict:
    return {"input": 0, "cached": 0, "output": 0}


def sum_codex(events: list[dict]) -> dict | None:
    """Turn totals live on turn.completed. Other events can repeat usage and are ignored."""
    total = blank_tokens()
    found = False
    for event in events:
        if event.get("type") != "turn.completed":
            continue
        part = codex_usage(event.get("usage"))
        if part is None:
            continue
        add_tokens(total, part)
        found = True
    return total if found else None


def result_usage(event: dict) -> object:
    """The usage of the event that closes a turn: `type: result`, or agy's `event: result`."""
    if event.get("type") == "result":
        return event.get("usage")
    if event.get("event") == "result" and isinstance(event.get("result"), dict):
        return event["result"].get("usage")
    return None


def step_usage(event: dict) -> tuple[object, object]:
    """(message id or None, usage) of an event inside a turn."""
    if isinstance(event.get("message"), dict):
        return event["message"].get("id"), event["message"].get("usage")
    step = event.get("step_update")
    return None, step.get("usage") if isinstance(step, dict) else event.get("usage")


def sum_stream(events: list[dict], cached_included: bool = False) -> dict | None:
    """Each closing event totals its own turn, so those are added up. The events inside a turn repeat
    parts of that total; they count only after the last closing event, for a turn that was cut off.
    There, one message is written once per content block with its usage repeated, so its last one counts."""
    closed: list[dict] = []
    open_messages: dict[object, dict] = {}
    for n, event in enumerate(events):
        part = stream_usage(result_usage(event), cached_included)
        if part is not None:
            closed.append(part)
            open_messages = {}
            continue
        message, usage = step_usage(event)
        part = stream_usage(usage, cached_included)
        if part is not None:
            open_messages[message or n] = part
    parts = closed + list(open_messages.values())
    if not parts:
        return None
    total = blank_tokens()
    for part in parts:
        add_tokens(total, part)
    return total


def followup_index(path: Path) -> int:
    prefix = path.name.split(".", 1)[0]
    try:
        return int(prefix.split("-", 1)[1])
    except (IndexError, ValueError):
        return 0


def event_files(run: Path) -> list[Path]:
    files = []
    primary = run / "events.jsonl"
    if primary.is_file():
        files.append(primary)
    followups = sorted(run.glob("followup-*.events.jsonl"), key=followup_index)
    return files + followups


def engine_tokens(run: Path, engine: object) -> dict | None:
    combined = None
    for path in event_files(run):
        events = load_events(path)
        part = sum_codex(events) if engine == "codex" else sum_stream(events, cached_included=engine == "qwen")
        if part is None:
            continue
        if combined is None:
            combined = blank_tokens()
        add_tokens(combined, part)
    return combined


def ran_setting(meta: dict, key: str) -> str:
    """What the run ran with (agent-dispatch's ran_with), else what was asked for."""
    ran = meta.get("ran_with") if isinstance(meta.get("ran_with"), dict) else {}
    return text_or_blank(ran.get(key)) or text_or_blank(meta.get(key))


def format_model_effort(meta: dict) -> str:
    model = ran_setting(meta, "model")
    effort = ran_setting(meta, "effort")
    if model and effort:
        return f"{model}/{effort}"
    return model or effort or "default"


def load_meta(path: Path) -> dict | None:
    try:
        data = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def recorded_task(meta: dict) -> str | None:
    task = meta.get("task")
    return task if isinstance(task, str) and task else None


def recorded_session(meta: dict) -> str | None:
    """The orchestrator session that dispatched the run, when agent-dispatch recorded it."""
    session = meta.get("orchestrator_session")
    return session if isinstance(session, str) and session else None


def dispatching_sessions(task: str) -> set[str]:
    """The sessions that recorded dispatching runs of this task."""
    runs = dispatch_home() / "runs"
    metas = [load_meta(path) for path in runs.iterdir()] if runs.is_dir() else []
    return {recorded_session(meta) for meta in metas if meta and meta.get("task") == task} - {None}


def load_engines(since: dt.datetime | None, until: dt.datetime | None,
                 task: str | None = None, session_id: str | None = None) -> list[dict]:
    runs = dispatch_home() / "runs"
    if not runs.is_dir():
        return []
    rows = []
    for path in runs.iterdir():
        if not path.is_dir():
            continue
        meta = load_meta(path)
        if meta is None or not isinstance(meta.get("started"), str):
            continue
        try:
            started = parse_when(meta["started"])
        except ValueError:
            continue
        # Another session's run never belongs here, whatever its time or task.
        owner = recorded_session(meta)
        if owner is not None and owner != session_id:
            continue
        # A task id selects its runs whatever their started time. The window applies otherwise.
        if task is not None:
            if meta.get("task") != task:
                continue
        elif not in_window(started, since, until):
            continue
        ended = None
        if isinstance(meta.get("ended"), str):
            try:
                ended = parse_when(meta["ended"])
            except ValueError:
                ended = None
        followups = []
        for item in meta.get("followups") or []:
            if isinstance(item, dict):
                followups.append({"n": item.get("n"), "status": item.get("status") or "unknown"})
        setup = meta.get("setup_seconds")
        if isinstance(setup, bool) or not isinstance(setup, (int, float)):
            setup = None
        access = "full" if meta.get("full_access") else "network" if meta.get("network") else "sandboxed"
        rows.append({
            "id": meta.get("id") or path.name,
            "engine": meta.get("engine") or "unknown",
            "model": ran_setting(meta, "model") or None,
            "effort": ran_setting(meta, "effort") or None,
            "model_effort": format_model_effort(meta),
            "access": access,
            "status": meta.get("status") or "unknown",
            "started": meta["started"],
            "_sort": started,
            "duration_seconds": None if ended is None else (ended - started).total_seconds(),
            "setup_seconds": setup,
            "followups": followups,
            "applied": bool(meta.get("applied")),
            "task": recorded_task(meta),
            "tokens": engine_tokens(path, meta.get("engine")),
            "matched_by": "session" if owner else "task" if task is not None else "time",
        })
    rows.sort(key=lambda row: (row["_sort"], str(row["id"])))
    for row in rows:
        del row["_sort"]
    return rows

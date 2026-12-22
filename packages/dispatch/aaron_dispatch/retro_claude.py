"""Read one Claude Code session for the retro: its API calls, tools and subagents inside a time window."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

TOKEN_FIELDS = ("input", "cache_write", "cache_read", "output", "thinking")
RELATIVE_TIME = re.compile(r"(\d+)([mh])")


def now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def projects_root() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECTS_DIR", Path.home() / ".claude" / "projects"))


def parse_when(value: str, now_value: dt.datetime | None = None) -> dt.datetime:
    """Parse an ISO 8601 time or a relative duration (90m, 3h) measured back from now."""
    text = value.strip()
    match = RELATIVE_TIME.fullmatch(text)
    if match:
        amount = int(match.group(1))
        current = now_value or now()
        unit = dt.timedelta(minutes=amount) if match.group(2) == "m" else dt.timedelta(hours=amount)
        return current - unit
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"could not parse time {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat(timespec="seconds")


def in_window(moment: dt.datetime, since: dt.datetime | None, until: dt.datetime | None) -> bool:
    if since is not None and moment < since:
        return False
    if until is not None and moment > until:
        return False
    return True


def as_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def token_total(row: dict) -> int:
    return row["input"] + row["cache_write"] + row["cache_read"] + row["output"]


def format_tokens(value: int) -> str:
    number = int(value)
    sign = "-" if number < 0 else ""
    magnitude = abs(number)
    if magnitude < 1000:
        return f"{sign}{magnitude}"
    for scale, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if magnitude >= scale:
            scaled = magnitude / scale
            text = f"{scaled:.1f}".rstrip("0").rstrip(".")
            return f"{sign}{text}{suffix}"
    return f"{sign}{magnitude}"


def format_pct_counts(part: int, whole: int) -> str:
    if whole <= 0:
        return "0%"
    tenths = (part * 1000 + whole // 2) // whole
    whole_pct, frac = divmod(tenths, 10)
    if frac == 0:
        return f"{whole_pct}%"
    return f"{whole_pct}.{frac}%"


def format_window(since: dt.datetime | None, until: dt.datetime | None) -> str:
    if since is None and until is None:
        return "whole session"
    left = iso(since) if since else "start"
    right = iso(until) if until else "end"
    return f"{left} .. {right}"


def read_jsonl(path: Path) -> list[object]:
    if not path.is_file():
        return []
    items = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            items.append(json.loads(text))
        except json.JSONDecodeError:
            continue
    return items


def load_events(path: Path) -> list[dict]:
    """Read JSONL, or one JSON value (object or list) when the file is pretty-printed."""
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return []
    lines = text.splitlines()
    if len(lines) > 1:
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            value = None
        else:
            if isinstance(value, dict):
                return [value]
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    items: list[dict] = []
    for line in lines:
        piece = line.strip()
        if not piece:
            continue
        try:
            value = json.loads(piece)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            items.append(value)
        elif isinstance(value, list):
            items.extend(item for item in value if isinstance(item, dict))
    return items


def parse_assistant(obj: object) -> dict | None:
    if not isinstance(obj, dict) or obj.get("type") != "assistant":
        return None
    message = obj.get("message")
    timestamp = obj.get("timestamp")
    if not isinstance(message, dict) or not isinstance(timestamp, str):
        return None
    message_id = message.get("id")
    model = message.get("model")
    usage = message.get("usage")
    content = message.get("content")
    if not isinstance(message_id, str) or not message_id:
        return None
    if not isinstance(model, str) or not model or model == "<synthetic>":
        return None
    if not isinstance(usage, dict) or not isinstance(content, list):
        return None
    try:
        parsed = parse_when(timestamp)
    except ValueError:
        return None
    details = usage.get("output_tokens_details")
    thinking = as_int(details.get("thinking_tokens")) if isinstance(details, dict) else 0
    tools = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        name = block.get("name")
        if not isinstance(name, str) or not name:
            continue
        raw_input = block.get("input")
        tools.append({
            "name": name,
            "input": raw_input if isinstance(raw_input, dict) else {},
            "id": block.get("id") if isinstance(block.get("id"), str) else None,
        })
    return {
        "id": message_id,
        "model": model,
        "timestamp": parsed,
        "timestamp_raw": timestamp,
        "last": parsed,
        "last_raw": timestamp,
        "input": as_int(usage.get("input_tokens")) or 0,
        "cache_write": as_int(usage.get("cache_creation_input_tokens")) or 0,
        "cache_read": as_int(usage.get("cache_read_input_tokens")) or 0,
        "output": as_int(usage.get("output_tokens")) or 0,
        "thinking": thinking or 0,
        "tools": tools,
    }


def collect_calls(path: Path, since: dt.datetime | None, until: dt.datetime | None) -> dict[str, dict]:
    """One API response is several lines sharing message.id. Count its tokens once.

    Tool blocks are still taken from every line of that response.
    """
    calls: dict[str, dict] = {}
    for obj in read_jsonl(path):
        record = parse_assistant(obj)
        if record is None or not in_window(record["timestamp"], since, until):
            continue
        current = calls.get(record["id"])
        if current is None:
            record["tools"] = list(record["tools"])
            calls[record["id"]] = record
            continue
        current["tools"].extend(record["tools"])
        if record["timestamp"] < current["timestamp"]:
            current["timestamp"] = record["timestamp"]
            current["timestamp_raw"] = record["timestamp_raw"]
        if record["last"] > current["last"]:
            current["last"] = record["last"]
            current["last_raw"] = record["last_raw"]
    return calls


def summarize_models(calls: dict[str, dict]) -> tuple[list[dict], dict]:
    grouped: dict[str, dict] = {}
    for call in calls.values():
        row = grouped.get(call["model"])
        if row is None:
            row = {"model": call["model"], "calls": 0, **{field: 0 for field in TOKEN_FIELDS}}
            grouped[call["model"]] = row
        row["calls"] += 1
        for field in TOKEN_FIELDS:
            row[field] += call[field]
    rows = sorted(grouped.values(), key=lambda row: (-token_total(row), row["model"]))
    whole = sum(token_total(row) for row in rows)
    for row in rows:
        row["share"] = (token_total(row) / whole) if whole else 0.0
    total = {"calls": sum(row["calls"] for row in rows),
             **{field: sum(row[field] for row in rows) for field in TOKEN_FIELDS}}
    return rows, total


def tool_label(name: str) -> str:
    marker = "mcp__"
    if not name.startswith(marker):
        return name
    server = name[len(marker):].split("__", 1)[0]
    return f"mcp:{server}" if server else name


def summarize_tools(calls: dict[str, dict]) -> tuple[list[dict], int]:
    counts: dict[str, int] = {}
    background = 0
    for call in calls.values():
        for tool in call["tools"]:
            label = tool_label(tool["name"])
            counts[label] = counts.get(label, 0) + 1
            if tool["name"] == "Bash" and tool["input"].get("run_in_background") is True:
                background += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:15]
    return [{"name": name, "count": count} for name, count in ranked], background


def agent_tool_calls(calls: dict[str, dict]) -> list[dict]:
    found = []
    for call in calls.values():
        for tool in call["tools"]:
            if tool["name"] != "Agent":
                continue
            raw = tool["input"].get("model")
            model = raw.strip() if isinstance(raw, str) and raw.strip() else None
            description = tool["input"].get("description")
            kind = tool["input"].get("subagent_type")
            found.append({
                "id": tool["id"],
                "description": description if isinstance(description, str) else "",
                "subagent_type": kind if isinstance(kind, str) else "",
                "model": model,
                "timestamp": call["timestamp"],
            })
    found.sort(key=lambda item: (item["timestamp"], item["id"] or ""))
    return found


def subagent_dir(session: Path) -> Path:
    return session.with_suffix("") / "subagents"


def load_subagent_index(session: Path) -> tuple[dict[str, dict], dict[str, Path]]:
    directory = subagent_dir(session)
    metas: dict[str, dict] = {}
    transcripts: dict[str, Path] = {}
    if not directory.is_dir():
        return metas, transcripts
    for path in directory.glob("agent-*.meta.json"):
        agent_id = path.name[len("agent-"):-len(".meta.json")]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            metas[agent_id] = data
    for path in directory.glob("agent-*.jsonl"):
        transcripts[path.name[len("agent-"):-len(".jsonl")]] = path
    return metas, transcripts


def text_or_blank(value: object) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def build_agents(metas: dict[str, dict], transcripts: dict[str, Path],
                 since: dt.datetime | None, until: dt.datetime | None,
                 calls_by_tool: dict[str, dict]) -> tuple[list[dict], dict[str, dict]]:
    rows = []
    grouped: dict[str, dict] = {}
    for agent_id, path in transcripts.items():
        calls = collect_calls(path, since, until)
        if not calls:
            continue
        grouped[agent_id] = calls
        meta = metas.get(agent_id, {})
        tool_id = meta.get("toolUseId")
        matched = calls_by_tool.get(tool_id) if isinstance(tool_id, str) else None
        if matched is not None:
            requested = matched["model"] or "inherited"
        else:
            requested = text_or_blank(meta.get("model")) or "inherited"
        description = (text_or_blank(meta.get("description"))
                       or (matched or {}).get("description")
                       or "—")
        kind = text_or_blank(meta.get("agentType")) or (matched or {}).get("subagent_type") or "—"
        first = min(calls.values(), key=lambda call: call["timestamp"])
        last = max(calls.values(), key=lambda call: call["last"])
        rows.append((first["timestamp"], {
            "id": agent_id,
            "description": description,
            "type": kind,
            "requested_model": requested,
            "models_used": sorted({call["model"] for call in calls.values()}),
            "calls": len(calls),
            "tokens": sum(token_total(call) for call in calls.values()),
            "first": first["timestamp_raw"],
            "last": last["last_raw"],
        }))
    rows.sort(key=lambda item: (item[0], item[1]["id"]))
    return [row for _, row in rows], grouped

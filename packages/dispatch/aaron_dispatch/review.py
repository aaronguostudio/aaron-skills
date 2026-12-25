"""Evidence for the periodic review of how work is routed (the `review` command).

Nothing here judges: it gathers, for a time window, every dispatched run (engine, why it was chosen,
verdict, time, interventions) and every interactive Claude and Codex session that edited code or
dispatched, so the reviewer can compare work handed off with work the orchestrator did itself.
A plugin can add sections of its own after the runs (the `review_section` hook).

Session sources (override for tests): CLAUDE_PROJECTS_DIR (default ~/.claude/projects) and
CODEX_SESSIONS_DIR (default ~/.codex/sessions). Dispatched engine sessions are left out: their cwd
is an agent-dispatch worktree, or Codex marks them codex_exec.
Only entries timestamped inside the window count, so a long session contributes only that
window's work; a session's prompt is the first one asked inside the window.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from . import adapters

CLAUDE_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
CLAUDE_SUBAGENT_TOOLS = {"Agent", "Task"}
DISPATCH_RE = re.compile(r"agent-dispatch\s+run\b")
CODEX_EDIT_RE = re.compile(r"apply_patch|\*\*\* Begin Patch")
WORKTREE_MARK = "/.agent-dispatch/worktrees/"
SESSION_LIST_CAP = 40

def parse_since(text: str) -> dt.datetime:
    match = re.fullmatch(r"(\d+)d", text.strip())
    if match:
        return dt.datetime.now().astimezone() - dt.timedelta(days=int(match.group(1)))
    try:
        return dt.datetime.fromisoformat(text).astimezone()
    except ValueError:
        raise SystemExit(f"agent-dispatch: --since takes 7d or a date YYYY-MM-DD, got {text!r}")


def stamp(text) -> dt.datetime | None:
    if not isinstance(text, str):
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def json_lines(path: Path):
    try:
        with path.open(errors="replace") as handle:
            for line in handle:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def spread(values: list) -> str:
    values = [v for v in values if isinstance(v, (int, float))]
    if not values:
        return "—"
    if len(values) == 1:
        return f"{values[0]:.0f}s (n=1)"
    return f"{statistics.median(values):.0f}s [{min(values):.0f}–{max(values):.0f}] (n={len(values)})"


def count(n: float) -> str:
    if n >= 1_000_000:
        return f"{n / 1e6:.1f}M"
    if n >= 10_000:
        return f"{n / 1e3:.0f}k"
    return f"{n / 1e3:.1f}k" if n >= 1000 else f"{n:g}"


def spread_of(values: list, shown) -> str:
    """Median [min–max] (n) of the numbers given, each written by `shown`; — when there are none."""
    values = [v for v in values if isinstance(v, (int, float))]
    if not values:
        return "—"
    if len(values) == 1:
        return f"{shown(values[0])} (n=1)"
    return f"{shown(statistics.median(values))} [{shown(min(values))}–{shown(max(values))}] (n={len(values)})"


def run_usage(meta: dict) -> tuple[int, int, float | None] | None:
    """Tokens in and out over a run's rounds, and the Codex quota points they used: None for the points when
    a round's reading is missing, the window reset or the reading went down. None for a run with no usage."""
    rounds = [meta.get("usage")] + [f.get("usage") for f in meta.get("followups") or [] if isinstance(f, dict)]
    rounds = [u for u in rounds if isinstance(u, dict)]
    if not rounds:
        return None
    points = []
    for u in rounds:
        before, after = u.get("quota_before"), u.get("quota_after")
        ok = not u.get("quota_reset") and before is not None and after is not None and after >= before
        points.append(after - before if ok else None)
    return (sum(u.get("input_tokens") or 0 for u in rounds), sum(u.get("output_tokens") or 0 for u in rounds),
            None if None in points else sum(points))


def usage_cells(items: list[dict]) -> str:
    used = [u for u in map(run_usage, items) if u]
    if not used:
        return "— | —"
    return (f"{spread_of([u[0] for u in used], count).removesuffix(f' (n={len(used)})')} / "
            f"{spread_of([u[1] for u in used], count)} | {spread_of([u[2] for u in used], lambda v: f'{v:g}')}")


def clip(text: str, width: int = 90) -> str:
    text = " ".join((text or "").split()).replace("|", "/")
    return text if len(text) <= width else text[: width - 1] + "…"


# ---- runs -------------------------------------------------------------------------------------

def routing_notes(home: Path) -> dict[str, dict]:
    """Run id -> orchestrator, verdict and note from the routing log, for runs cleaned before
    those were stored on the run."""
    notes = {}
    log = home / "routing-log.md"
    if log.is_file():
        for line in log.read_text(errors="replace").splitlines():
            parts = line.split(" | ")
            match = re.search(r"\((\d{8}-\d{6}-[^)]+)\)", line)
            if match and len(parts) >= 5:
                notes[match.group(1)] = {"orchestrator": parts[1].split("→")[0].strip(),
                                         "verdict": parts[3].strip(),
                                         "note": parts[4].rsplit(" (", 1)[0]}
    return notes


def load_runs(home: Path, since: dt.datetime) -> list[dict]:
    notes, runs = routing_notes(home), []
    for meta_path in sorted((home / "runs").glob("*/meta.json")):
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            continue
        started = stamp(meta.get("started"))
        if started and started >= since:
            logged = notes.get(meta.get("id"), {})
            for key in ("orchestrator", "verdict", "note"):
                if not meta.get(key) or meta.get(key) == "unknown":
                    meta[key] = logged.get(key)
            runs.append(meta)
    return runs


def settings(meta: dict) -> str:
    """`model / effort` a run ran with (agent-dispatch records it as ran_with); `?` where an older run
    left it unrecorded, so runs whose engine changed its default are not counted as one."""
    ran = meta.get("ran_with") if isinstance(meta.get("ran_with"), dict) else {}

    def shown(key: str) -> str:
        source = ran.get(f"{key}_source") or ""
        if ran.get(key) or meta.get(key):
            return ran.get(key) or meta[key]
        if source == "not applicable":
            return "n/a"
        return "cli-default" if ran and not source.startswith("not recorded") else "?"
    return f"{shown('model')} / {shown('effort')}"


def runs_table(who: str, runs: list[dict]) -> list[str]:
    judged = [m for m in runs if m.get("verdict") in ("pass", "rework", "fail")]
    missed = sum(m["verdict"] != "pass" for m in judged)
    share = f", {100 * missed / len(judged):.0f}%" if judged else ""
    out = [f"### Handed out by {who}: {len(runs)} runs, {missed} of {len(judged)} judged runs missed (rework or fail{share})", "",
           "| engine | model / effort | kind | runs | pass | rework | fail | unavailable | unreviewed | "
           "engine time | time to review | interventions | rework recorded | tokens in / out | quota pts |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    by_engine = defaultdict(list)
    for meta in runs:
        by_engine[(meta.get("engine", "?"), settings(meta), meta.get("kind") or "code")].append(meta)
    for (engine, ran, kind), items in sorted(by_engine.items()):
        verdicts = Counter(m.get("verdict") or "unreviewed" for m in items)
        metrics = [m.get("metrics") or {} for m in items]
        out.append(
            f"| {engine} | {ran} | {kind} | {len(items)} | {verdicts['pass']} | {verdicts['rework']} | {verdicts['fail']} | "
            f"{verdicts['unavailable']} | {verdicts['unreviewed']} | "
            f"{spread([x.get('elapsed_seconds') for x in metrics])} | "
            f"{spread([x.get('delivery_seconds') for x in metrics])} | "
            f"{sum(x.get('interventions') or 0 for x in metrics)} | "
            f"{sum(bool((x.get('rework') or {}).get('recorded')) for x in metrics)} | {usage_cells(items)} |")
    return out + [""]


def runs_section(home: Path, runs: list[dict]) -> list[str]:
    out = ["## Dispatched runs", ""]
    if not runs:
        return out + ["No runs in this window.", ""]
    by_orchestrator = defaultdict(list)
    for meta in runs:
        by_orchestrator[str(meta.get("orchestrator") or "unknown").lower()].append(meta)
    out += ["One table per orchestrator, because each gives its own verdicts: one may call a run it corrected "
            "`pass` where the other calls it `rework`. Compare engines inside one table, never across them.", ""]
    for who, items in sorted(by_orchestrator.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        out += runs_table(who, items)
    out += ["Each run (orchestrator→engine, task, verdict, why it was chosen, what the review said):", ""]
    for meta in runs:
        note = meta.get("note") or ""
        out.append(f"- `{meta.get('id')}` {meta.get('orchestrator') or '?'}→{meta.get('engine')} "
                   f"({settings(meta)}) | {meta.get('task') or '—'} | **{meta.get('verdict') or 'unreviewed'}** "
                   f"| why: {clip(meta.get('why') or 'not recorded')} | review: {clip(note) or '—'}")
    open_runs = [m for m in runs if not m.get("verdict") and m.get("status") != "running"]
    for label, ids in (("Not cleaned with a verdict yet", [m["id"] for m in open_runs if not m.get("cleaned")]),
                       ("Removed without a review (patch saved)", [m["id"] for m in open_runs if m.get("cleaned")])):
        if ids:
            out += ["", f"{label}: {', '.join(f'`{r}`' for r in ids)}"]
    return out + [""]


# ---- sessions ---------------------------------------------------------------------------------

def user_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(item.get("text", "") for item in content
                        if isinstance(item, dict) and item.get("type") in ("text", "input_text"))
    return ""


def is_prompt(text: str) -> bool:
    text = text.strip()
    return bool(text) and not text.startswith(("<", "#", "Caveat:", "[Request interrupted"))


def claude_session(path: Path, since: dt.datetime) -> dict | None:
    info = {"orchestrator": "claude", "path": str(path), "edits": 0, "dispatches": 0,
            "subagents": 0, "prompt": "", "cwd": "", "started": None, "active": False}
    for entry in json_lines(path):
        cwd = entry.get("cwd")
        if cwd and not info["cwd"]:
            info["cwd"] = cwd
        if not info["started"]:
            info["started"] = stamp(entry.get("timestamp"))
        when = stamp(entry.get("timestamp"))
        if entry.get("isSidechain") or entry.get("isMeta") or not when or when < since:
            continue
        info["active"] = True
        message = entry.get("message") or {}
        if entry.get("type") == "user" and not info["prompt"]:
            text = user_text(message.get("content"))
            if is_prompt(text):
                info["prompt"] = text
        if entry.get("type") != "assistant" or not isinstance(message.get("content"), list):
            continue
        for item in message["content"]:
            if not isinstance(item, dict) or item.get("type") != "tool_use":
                continue
            name = item.get("name", "")
            if name in CLAUDE_EDIT_TOOLS:
                info["edits"] += 1
            elif name in CLAUDE_SUBAGENT_TOOLS:
                info["subagents"] += 1
            elif name == "Bash" and DISPATCH_RE.search(str((item.get("input") or {}).get("command", ""))):
                info["dispatches"] += 1
    if WORKTREE_MARK in info["cwd"] + "/" or not info["active"]:
        return None
    return info


def codex_session(path: Path, since: dt.datetime) -> dict | None:
    info = {"orchestrator": "codex", "path": str(path), "edits": 0, "dispatches": 0,
            "subagents": 0, "prompt": "", "cwd": "", "started": None, "active": False}
    for entry in json_lines(path):
        payload = entry.get("payload") or {}
        kind = payload.get("type")
        if entry.get("type") == "session_meta":
            if payload.get("originator") == "codex_exec":
                return None
            info["cwd"] = payload.get("cwd") or ""
            info["started"] = stamp(payload.get("timestamp") or entry.get("timestamp"))
            continue
        when = stamp(entry.get("timestamp"))
        if not when or when < since:
            continue
        info["active"] = True
        if kind == "message" and payload.get("role") == "user" and not info["prompt"]:
            text = user_text(payload.get("content"))
            if is_prompt(text):
                info["prompt"] = text
        if kind in ("custom_tool_call", "function_call"):
            body = str(payload.get("input") or "") + str(payload.get("arguments") or "")
            if payload.get("name") == "spawn_agent":
                info["subagents"] += 1
            if CODEX_EDIT_RE.search(body):
                info["edits"] += 1
            if DISPATCH_RE.search(body):
                info["dispatches"] += 1
    if WORKTREE_MARK in info["cwd"] + "/" or not info["active"]:
        return None
    return info


def load_sessions(since: dt.datetime) -> list[dict]:
    claude_dir = Path(os.environ.get("CLAUDE_PROJECTS_DIR") or Path.home() / ".claude" / "projects")
    codex_dir = Path(os.environ.get("CODEX_SESSIONS_DIR") or Path.home() / ".codex" / "sessions")
    cutoff = since.timestamp()
    sessions = []
    for reader, paths in ((claude_session, claude_dir.glob("*/*.jsonl")),
                          (codex_session, codex_dir.glob("**/*.jsonl"))):
        for path in paths:
            try:
                if path.stat().st_mtime < cutoff:
                    continue
            except OSError:
                continue
            info = reader(path, since)
            if info:
                sessions.append(info)
    return sessions


def sessions_section(sessions: list[dict]) -> list[str]:
    out = ["## Orchestrator sessions (interactive Claude and Codex)", ""]
    if not sessions:
        return out + ["No interactive sessions in this window.", ""]
    out += ["| orchestrator | sessions | coded itself only | dispatched only | both | neither | "
            "edits | dispatches | subagent calls |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    by_orch = defaultdict(list)
    for item in sessions:
        by_orch[item["orchestrator"]].append(item)
    for orch, items in sorted(by_orch.items()):
        kinds = Counter((s["edits"] > 0, s["dispatches"] > 0) for s in items)
        out.append(f"| {orch} | {len(items)} | {kinds[(True, False)]} | {kinds[(False, True)]} | "
                   f"{kinds[(True, True)]} | {kinds[(False, False)]} | {sum(s['edits'] for s in items)} | "
                   f"{sum(s['dispatches'] for s in items)} | {sum(s['subagents'] for s in items)} |")
    active = [s for s in sessions if s["edits"] or s["dispatches"]]
    active.sort(key=lambda s: s["edits"] + 5 * s["dispatches"], reverse=True)
    out += ["", f"Sessions that coded or dispatched (top {min(len(active), SESSION_LIST_CAP)} of "
            f"{len(active)}; open the transcript to see what was done and how it went):", ""]
    for s in active[:SESSION_LIST_CAP]:
        day = f"started {s['started']:%Y-%m-%d}" if s["started"] else "started ?"
        out.append(f"- {day} {s['orchestrator']} `{Path(s['cwd']).name or '?'}` edits={s['edits']} "
                   f"dispatches={s['dispatches']} subagents={s['subagents']} — {clip(s['prompt'], 80) or '—'}"
                   f"  \n  `{s['path']}`")
    return out + [""]


# ---- retros -----------------------------------------------------------------------------------

def retros_section(home: Path, since: dt.datetime) -> list[str]:
    path = home / "retros.md"
    out = ["## Retros in this window", ""]
    if not path.is_file():
        return out + ["None.", ""]
    keep, current = [], None
    for line in path.read_text(errors="replace").splitlines():
        match = re.match(r"## (\d{4}-\d{2}-\d{2}) (.*)", line)
        if match:
            day = dt.datetime.fromisoformat(match.group(1)).astimezone()
            current = day >= since.replace(hour=0, minute=0, second=0, microsecond=0)
            if current:
                keep.append(f"- {match.group(1)} {match.group(2)}")
        elif current and line.startswith(("**Verdict:**", "**Lessons:**")):
            keep.append(f"  {line}")
    return out + (keep or ["None."]) + [""]


def build(home: Path, since: dt.datetime) -> str:
    today = dt.datetime.now().astimezone()
    head = [f"# Routing review evidence {since:%Y-%m-%d} .. {today:%Y-%m-%d}", "",
            "Gathered by `agent-dispatch review`; no judgments. Counts are small: report each number "
            "with its run count and range, and treat a gap within run-to-run variation as no "
            "measurable difference.", ""]
    added = [line for section in adapters.call("review_section", home, since) for line in section]
    return "\n".join(head + runs_section(home, load_runs(home, since)) + added
                     + sessions_section(load_sessions(since)) + retros_section(home, since))

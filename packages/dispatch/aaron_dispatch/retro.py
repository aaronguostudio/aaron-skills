"""Report where one task's effort went: Claude (main thread and subagents) and dispatched engines.

A task is a time window inside one Claude Code session. Run this after the task, then record
a verdict with --log so the split across models, subagents, tools and engines can be compared.

    run-retro --session ID_OR_PATH [--project-dir DIR]
              [--since TIME] [--until TIME] [--task ID] [--json] [--log]
              [--title TEXT] [--verdict TEXT] [--lessons TEXT]
              [--causes LIST] [--repaired-by LIST]

--since and --until accept ISO 8601 (Z, a numeric offset, or a naive time read as local time)
and a relative duration such as 90m or 3h. Omitting a bound leaves that side open. With neither
flag the whole session is included, and a dispatch run counts only when its started time falls
between the first assistant message and the session file's last modification. A dispatch run
belongs to an explicit window when its started time is inside it. --task replaces that time
test for the Engines section only: a run is listed when meta["task"] equals the id, whatever
its started time. Claude sections still use the window.

A run that records the session that dispatched it (meta["orchestrator_session"], written by
agent-dispatch since 2026-12-06) is listed only when that is the session reported, even if it
started inside the window or carries the task id; the window or --task then picks the task's
runs among the session's own. Older runs record none: they are matched by time (or --task)
alone and marked "time only" (or "task only"), since another session may have dispatched them.

Always pass --session (in Claude Code, "$CLAUDE_CODE_SESSION_ID"): sessions work at the same time
and the newest file may be another's. Without it, run-retro uses the newest session file only when
no other was modified in the window (in the last hour when --since is omitted); with two or more it
lists their ids and exits before it prints or logs anything. With --task it also warns when the
task's runs record another dispatching session, and refuses --log, since none would be listed.

--causes and --repaired-by are comma-separated tags written into the --log entry.
Causes: brief, executor, env, review-only, none. Repaired by: followup, claude, none.

Sessions are read from CLAUDE_PROJECTS_DIR (default ~/.claude/projects). Dispatch runs and the
retro log are read from AARON_DISPATCH_HOME, else AGENT_DISPATCH_HOME (default ~/.agent-dispatch).
Inputs are not modified.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from .retro_claude import (agent_tool_calls, build_agents, collect_calls, format_pct_counts, format_tokens,
                           format_window, in_window, iso, load_subagent_index, now, parse_when, projects_root,
                           summarize_models, summarize_tools, token_total)
from .retro_engines import dispatch_home, dispatching_sessions, load_engines

CAUSES = ("brief", "executor", "env", "review-only", "none")
REPAIRED_BY = ("followup", "claude", "none")


def merge_calls(groups: dict[str, dict]) -> dict[str, dict]:
    merged = {}
    for agent_id, calls in groups.items():
        for message_id, call in calls.items():
            merged[f"{agent_id}:{message_id}"] = call
    return merged


def build_signals(report: dict) -> list[str]:
    notes = []
    main_calls = report["main"]["total"]["calls"]
    if main_calls > 150:
        notes.append(f"Main thread made {main_calls} API calls")
    notes.extend(fable_signals(report["main"]["models"], report["main"]["total"], "main-thread"))
    notes.extend(fable_signals(report["subagents"]["models"], report["subagents"]["total"], "subagent"))
    inherited = [agent for agent in report["subagents"]["agents"] if agent["requested_model"] == "inherited"]
    if inherited:
        noun = "subagent" if len(inherited) == 1 else "subagents"
        notes.append(f"{len(inherited)} {noun} inherited the session model")
    failed, timed_out, retried = [], [], []
    for run in report["engines"]:
        status = run["status"]
        if status in {"failed", "setup_failed"}:
            failed.append(f"Dispatch run {run['id']} failed")
        elif status == "timeout":
            timed_out.append(f"Dispatch run {run['id']} timed out")
        if len(run["followups"]) >= 2:
            retried.append(f"Dispatch run {run['id']} needed {len(run['followups'])} follow-ups")
    notes.extend(failed)
    notes.extend(timed_out)
    notes.extend(retried)
    if not report["engines"] and main_calls > 100:
        notes.append(
            f"No dispatch run while the main thread made {main_calls} API calls; "
            "execution may have stayed on Claude"
        )
    return notes


def fable_signals(models: list[dict], total: dict, scope: str) -> list[str]:
    whole = token_total(total)
    notes = []
    for row in models:
        part = token_total(row)
        if row["model"].startswith("claude-fable-") and whole > 0 and part * 100 > whole * 60:
            notes.append(f"{row['model']} took {format_pct_counts(part, whole)} of {scope} tokens")
    return notes


def call_moments(main_calls: dict, sub_groups: dict) -> list[dt.datetime]:
    moments = []
    for call in main_calls.values():
        moments.append(call["timestamp"])
        moments.append(call["last"])
    for group in sub_groups.values():
        for call in group.values():
            moments.append(call["timestamp"])
            moments.append(call["last"])
    return moments


def engine_window(session: Path, since: dt.datetime | None, until: dt.datetime | None,
                  main_calls: dict, sub_groups: dict) -> tuple[dt.datetime | None, dt.datetime | None]:
    """Explicit bounds win. With neither bound, keep runs that started during the session."""
    if since is not None or until is not None:
        return since, until
    moments = call_moments(main_calls, sub_groups)
    if not moments:
        return None, None
    end = max(moments)
    modified = dt.datetime.fromtimestamp(session.stat().st_mtime).astimezone()
    return min(moments), max(end, modified)


def build_report(session: Path, since: dt.datetime | None, until: dt.datetime | None,
                 task: str | None = None) -> dict:
    session = session.resolve()
    main_calls = collect_calls(session, since, until)
    spawned = agent_tool_calls(main_calls)
    metas, transcripts = load_subagent_index(session)
    by_tool = {call["id"]: call for call in spawned if call["id"]}
    agents, sub_groups = build_agents(metas, transcripts, since, until, by_tool)
    sub_calls = merge_calls(sub_groups)
    main_models, main_total = summarize_models(main_calls)
    sub_models, sub_total = summarize_models(sub_calls)
    main_tools, main_background = summarize_tools(main_calls)
    sub_tools, sub_background = summarize_tools(sub_calls)
    report = {
        "session_id": session.stem,
        "session_path": str(session),
        "since": iso(since),
        "until": iso(until),
        "window": format_window(since, until),
        "task": task,
        "main": {
            "models": main_models,
            "total": main_total,
            "tools": main_tools,
            "bash_background": main_background,
        },
        "subagents": {
            "models": sub_models,
            "total": sub_total,
            "agents": agents,
            "inherited_calls": [
                {"id": call["id"], "description": call["description"], "subagent_type": call["subagent_type"]}
                for call in spawned if not call["model"]
            ],
            "tools": sub_tools,
            "bash_background": sub_background,
        },
        "engines": load_engines(None, None, task, session_id=session.stem) if task is not None else load_engines(
            *engine_window(session, since, until, main_calls, sub_groups), session_id=session.stem),
        "signals": [],
    }
    report["signals"] = build_signals(report)
    return report


def md_cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(md_cell(cell) for cell in row) + " |")
    return "\n".join(lines)


def model_lines(scope: dict) -> str:
    rows = scope["models"]
    if not rows:
        return "No API calls in the window."
    total = scope["total"]
    whole = token_total(total)
    body = []
    for row in rows:
        body.append([
            row["model"], row["calls"], format_tokens(row["input"]), format_tokens(row["cache_write"]),
            format_tokens(row["cache_read"]), format_tokens(row["output"]), format_tokens(row["thinking"]),
            format_pct_counts(token_total(row), whole),
        ])
    body.append([
        "total", total["calls"], format_tokens(total["input"]), format_tokens(total["cache_write"]),
        format_tokens(total["cache_read"]), format_tokens(total["output"]), format_tokens(total["thinking"]),
        format_pct_counts(whole, whole),
    ])
    headers = ["model", "calls", "input", "cache write", "cache read", "output", "thinking", "share"]
    return md_table(headers, body)


def agent_lines(scope: dict) -> str:
    parts = []
    if not scope["agents"]:
        parts.append("No subagent activity in the window.")
    else:
        body = [[
            agent["description"], agent["type"], agent["requested_model"],
            ", ".join(agent["models_used"]), agent["calls"], format_tokens(agent["tokens"]),
            agent["first"], agent["last"],
        ] for agent in scope["agents"]]
        headers = ["description", "type", "requested", "models used", "calls", "tokens", "first", "last"]
        parts.append(md_table(headers, body))
    if scope["inherited_calls"]:
        bits = []
        for call in scope["inherited_calls"]:
            label = call["description"] or call["subagent_type"] or "Agent"
            bits.append(f"{label} ({call['id'] or '?'})")
        parts.append("Warning: Agent calls with no model inherited the session model: " + "; ".join(bits))
    return "\n\n".join(parts)


def tool_lines(scope: dict) -> str:
    if scope["tools"]:
        table = md_table(["tool", "count"], [[tool["name"], tool["count"]] for tool in scope["tools"]])
    else:
        table = "No tool calls in the window."
    return f"{table}\n\nBackground Bash: {scope['bash_background']}"


def format_duration(run: dict) -> str:
    seconds = run["duration_seconds"]
    if seconds is None:
        return "running" if run["status"] == "running" else "—"
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def format_setup(value: float) -> str:
    if isinstance(value, float) and not value.is_integer():
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        return text
    return str(int(value))


def format_followups(items: list[dict]) -> str:
    if not items:
        return "0"
    statuses = ", ".join(str(item.get("status") or "unknown") for item in items)
    return f"{len(items)} ({statuses})"


def token_cells(tokens: dict | None) -> list[str]:
    if tokens is None:
        return ["unknown", "unknown", "unknown"]
    return [format_tokens(tokens["input"]), format_tokens(tokens["cached"]),
            format_tokens(tokens["output"])]


def engine_lines(engines: list[dict], task: str | None = None) -> str:
    if not engines:
        if task:
            return f"No dispatch runs for task {task}."
        return "No dispatch runs in the window."
    body = []
    for run in engines:
        setup = "—" if run["setup_seconds"] is None else format_setup(run["setup_seconds"])
        body.append([
            run["id"], run["task"] or "—", run["engine"], run["model_effort"], run["access"],
            run["status"], format_duration(run), setup, format_followups(run["followups"]),
            "yes" if run["applied"] else "no", *token_cells(run["tokens"]), MATCHED[run["matched_by"]],
        ])
    headers = ["id", "task", "engine", "model", "access", "status", "duration", "setup",
               "follow-ups", "applied", "input (total)", "of which cached", "output", "matched"]
    table = md_table(headers, body)
    if any(run["matched_by"] != "session" for run in engines):
        table += ("\n\nA run marked time only (or task only) records no dispatching session, so another "
                  "session working at the same time may have dispatched it.")
    return table


MATCHED = {"session": "session", "time": "time only", "task": "task only"}


def engine_count(engines: list[dict]) -> str:
    loose = [run["matched_by"] for run in engines if run["matched_by"] != "session"]
    notes = [f"{loose.count(kind)} by {kind} only" for kind in ("time", "task") if kind in loose]
    return f"{len(engines)} ({', '.join(notes)})" if notes else str(len(engines))


def signal_lines(signals: list[str]) -> str:
    if not signals:
        return "None."
    return "\n".join(f"- {note}" for note in signals)


def render_markdown(report: dict) -> str:
    parts = [
        "# Run retro",
        "",
        f"Session: `{report['session_id']}`",
        f"Window: {report['window']}",
        "",
        "## Claude by model",
        "",
        "### Main thread",
        "",
        model_lines(report["main"]),
        "",
        "### Subagents",
        "",
        model_lines(report["subagents"]),
        "",
        "## Subagents",
        "",
        agent_lines(report["subagents"]),
        "",
        "## Tools",
        "",
        "### Main thread",
        "",
        tool_lines(report["main"]),
        "",
        "### Subagents",
        "",
        tool_lines(report["subagents"]),
        "",
        "## Engines",
        "",
        engine_lines(report["engines"], report.get("task")),
        "",
        "## Signals",
        "",
        signal_lines(report["signals"]),
        "",
    ]
    return "\n".join(parts)


def engine_headline(engines: list[dict]) -> str:
    if not engines:
        return "—"
    known = [run["tokens"] for run in engines if run["tokens"]]
    unknown = len(engines) - len(known)
    if not known:
        return "unknown"
    text = f"{format_tokens(sum(tokens['input'] for tokens in known))} in"
    if unknown:
        text += f", {unknown} unknown"
    return text


def log_date(report: dict) -> str:
    if report["since"]:
        return parse_when(report["since"]).astimezone().date().isoformat()
    return now().date().isoformat()


def format_tags(tags: list[str] | None) -> str:
    return ", ".join(tags) if tags else "—"


def render_log(report: dict, title: str | None, verdict: str | None, lessons: str | None,
               causes: list[str] | None = None, repaired_by: list[str] | None = None) -> str:
    heading = " ".join((title or "").split()) or report["session_id"]
    main = report["main"]["total"]
    sub = report["subagents"]["total"]
    table = md_table(
        ["", "count", "tokens"],
        [
            ["main", main["calls"], format_tokens(token_total(main))],
            ["subagents", sub["calls"], format_tokens(token_total(sub))],
            ["engines", engine_count(report["engines"]), engine_headline(report["engines"])],
        ],
    )
    lines = [
        f"## {log_date(report)} {heading}",
        "",
        f"Window: {report['window']}",
        f"Session: `{report['session_id']}`",
        "",
        table,
        "",
        f"**Verdict:** {verdict or '—'}",
        "",
        f"**Lessons:** {lessons or '—'}",
        "",
        f"**Causes:** {format_tags(causes)}",
        "",
        f"**Repaired by:** {format_tags(repaired_by)}",
        "",
    ]
    return "\n".join(lines)


def append_retro(report: dict, title: str | None, verdict: str | None, lessons: str | None,
                 causes: list[str] | None = None, repaired_by: list[str] | None = None) -> None:
    path = dispatch_home() / "retros.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    entry = render_log(report, title, verdict, lessons, causes, repaired_by)
    with path.open("a", encoding="utf-8") as handle:
        if not existing:
            handle.write("# Retros\n")
        elif not existing.endswith("\n"):
            handle.write("\n")
        if existing:
            handle.write("\n")
        handle.write(entry)
        if not entry.endswith("\n"):
            handle.write("\n")


def resolve_project(project_dir: str) -> Path:
    path = Path(project_dir).expanduser()
    if path.is_dir():
        return path
    candidate = projects_root() / project_dir
    if candidate.is_dir():
        return candidate
    sys.exit(f"run-retro: project directory not found: {project_dir}")


def newest(files: list[Path]) -> Path:
    return max(files, key=lambda path: path.stat().st_mtime)


def mtime(path: Path) -> dt.datetime:
    return dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone()


def resolve_session(session: str | None, project_dir: str | None,
                    since: dt.datetime | None = None, until: dt.datetime | None = None) -> Path:
    root = projects_root()
    if session:
        candidate = Path(session).expanduser()
        looks_like_path = session.endswith(".jsonl") or "/" in session or candidate.exists()
        if looks_like_path:
            if not candidate.is_file():
                sys.exit(f"run-retro: session file not found: {session}")
            return candidate
        if project_dir:
            path = resolve_project(project_dir) / f"{session}.jsonl"
            if not path.is_file():
                sys.exit(f"run-retro: no session {session} in {path.parent}")
            return path
        if not root.is_dir():
            sys.exit(f"run-retro: no Claude projects directory at {root}")
        matches = [path for path in root.glob(f"*/{session}.jsonl") if path.is_file()]
        if not matches:
            sys.exit(f"run-retro: no session named {session}")
        return newest(matches)
    if project_dir:
        files = [path for path in resolve_project(project_dir).glob("*.jsonl") if path.is_file()]
    else:
        if not root.is_dir():
            sys.exit(f"run-retro: no Claude projects directory at {root}")
        files = [path for path in root.glob("*/*.jsonl") if path.is_file()]
    if not files:
        sys.exit("run-retro: no Claude session found")
    # Sessions work at the same time and nothing says which one is calling: refuse to guess.
    start = since or now() - dt.timedelta(hours=1)
    active = sorted((path for path in files if in_window(mtime(path), start, until)),
                    key=mtime, reverse=True)
    if len(active) > 1:
        ids = "\n".join(f"  {path.stem}" for path in active)
        sys.exit(f"run-retro: {len(active)} Claude sessions were modified in {format_window(start, until)} "
                 f"(newest first):\n{ids}\nrun-retro: pass --session <id> for the one that did the task "
                 '(in Claude Code: --session "$CLAUDE_CODE_SESSION_ID")')
    return active[0] if active else newest(files)


def parse_tags(value: str | None, allowed: tuple[str, ...], flag: str) -> list[str] | None:
    if value is None:
        return None
    parts = [piece.strip() for piece in value.split(",")]
    if any(piece not in allowed for piece in parts):
        sys.exit(f"run-retro: {flag} must be comma-separated values from: {', '.join(allowed)}")
    return parts


def require_time(value: str | None) -> dt.datetime | None:
    if value is None:
        return None
    try:
        return parse_when(value, now())  # this module's clock, so a relative time is measured from it
    except ValueError as exc:
        sys.exit(f"run-retro: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="run-retro",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--session", help=(
        'Claude session id ("$CLAUDE_CODE_SESSION_ID" in Claude Code), or a path to its .jsonl. '
        "Without it the newest *.jsonl under CLAUDE_PROJECTS_DIR is used only when no other "
        "session was modified in the window; otherwise run-retro lists them and stops"))
    parser.add_argument("--project-dir", help="Claude project directory that holds the session file; "
                        "a name is resolved under CLAUDE_PROJECTS_DIR")
    parser.add_argument("--since", help="window start: ISO 8601 (Z, offset, or naive local time) "
                        "or a relative duration such as 90m or 3h (default: open)")
    parser.add_argument("--until", help="window end, same forms as --since (default: open)")
    parser.add_argument("--task", help="Engines section lists only runs whose meta task equals "
                        "this id, ignoring the time window (Claude sections still use it)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--log", action="store_true",
                        help="append an entry to AGENT_DISPATCH_HOME/retros.md (create it if missing)")
    parser.add_argument("--title", help="heading recorded with --log (default: the session id)")
    parser.add_argument("--verdict", help="verdict recorded with --log")
    parser.add_argument("--lessons", help="lessons recorded with --log")
    parser.add_argument("--causes", help="comma-separated rework causes recorded with --log: "
                        + ", ".join(CAUSES))
    parser.add_argument("--repaired-by", help="comma-separated repair sources recorded with --log: "
                        + ", ".join(REPAIRED_BY))
    args = parser.parse_args(argv)
    causes = parse_tags(args.causes, CAUSES, "--causes")
    repaired_by = parse_tags(args.repaired_by, REPAIRED_BY, "--repaired-by")
    since = require_time(args.since)
    until = require_time(args.until)
    if since is not None and until is not None and since > until:
        sys.exit("run-retro: --since is after --until")
    session = resolve_session(args.session, args.project_dir, since, until)
    report = build_report(session, since, until, args.task)
    owners = dispatching_sessions(args.task) if args.task else set()
    if owners and report["session_id"] not in owners:
        problem = (f"task {args.task} was dispatched from session {', '.join(sorted(owners))}, "
                   f"not {report['session_id']}, so this report lists none of its runs")
        advice = "Pass --session with the dispatching session."
        if args.log:
            sys.exit(f"run-retro: {problem}; nothing was logged. {advice}")
        print(f"run-retro: warning: {problem}. {advice}", file=sys.stderr)
    if args.json:
        json.dump(report, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_markdown(report))
    if args.log:
        append_retro(report, args.title, args.verdict, args.lessons, causes, repaired_by)
    return 0


if __name__ == "__main__":
    sys.exit(main())

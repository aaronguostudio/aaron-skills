#!/usr/bin/env python3
"""Dispatch contract v2: what a run record, a run directory and a routing-log line must look like.

The contract is written down in docs/dispatch-contract.md. This module is its executable half: a
product or a skill that reads a run can check what it reads, and an engine can be held to it.

    python3 packages/dispatch/contract.py check-runs DIR [--level core|v1|v2]

`core` is what every record ever written satisfies. Versions 1 and 2 share required fields.
Version 2 checks optional additions when present. Unknown extensions are never an error.
Standard library only.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import re
import sys
from pathlib import Path

CONTRACT_VERSION = 2

EXIT_FINISHED = 0
EXIT_FAILED = 1
EXIT_UNAVAILABLE = 75
EXIT_TIMEOUT = 124

KINDS = ("code", "review", "research", "draft")
VERDICTS = ("pass", "rework", "fail", "unavailable")
TEST_NEEDS = ("loopback", "network", "host")
# The status a round ends with, and the exit code its `run` or `followup` process returns.
STATUS_EXIT = {
    "finished": EXIT_FINISHED,
    "failed": EXIT_FAILED,
    "setup_failed": EXIT_FAILED,
    "rate_limited": EXIT_UNAVAILABLE,
    "unavailable": EXIT_UNAVAILABLE,
    "timeout": EXIT_TIMEOUT,
}
# Preserve the complete v1 mapping for clients that enumerate it.
STATUS_EXIT_V2 = {**STATUS_EXIT, "stopped": EXIT_FAILED}
STATUSES = ("running", *STATUS_EXIT_V2)

RUN_ID = re.compile(r"^\d{8}-\d{6}-[a-z0-9][a-z0-9._-]*$")
SHA = re.compile(r"^[0-9a-f]{40}$")
ROUTING_LINE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \| [^|→]+→[^|→]+ \| [^|]+ \| (?P<verdict>" + "|".join(VERDICTS) + r") \| "
    r"[^|]*\((?P<run>\d{8}-\d{6}-[^)\s]+)\)(?: \| .*)?$")

OPTIONAL = object()  # marks "the key may hold None"
STR, INT, BOOL, NUM, DICT, LIST = str, int, bool, (int, float), dict, list


def _is(value, kind) -> bool:
    if kind is INT or kind is NUM:
        return isinstance(value, kind) and not isinstance(value, bool)
    return isinstance(value, kind)


def _stamp(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        dt.datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


# key -> (type, nullable). Present in every record.
CORE_REQUIRED = {
    "id": (STR, False), "engine": (STR, False), "model": (STR, True), "effort": (STR, True),
    "repo": (STR, False), "worktree": (STR, False), "branch": (STR, False),
    "base_ref": (STR, False), "base_sha": (STR, False), "with_dirty": (BOOL, False),
    "sparse": (LIST, False), "network": (BOOL, False), "started": (STR, False),
    "status": (STR, False), "pid": (INT, False),
}
# Checked whenever present. A record still running may leave the round's own keys out.
TYPED = {
    "profile": (STR, False), "key": (STR, False), "clean_env": (BOOL, False),
    "preflight": (DICT, False), "reviews_run": (STR, False), "reviews": (LIST, False),
    "checks": (LIST, False), "baseline": (LIST, False), "check_runs": (LIST, False),
    "engine_exit": (INT, True), "ended": (STR, True), "session": (STR, True),
    "kind": (STR, False), "why": (STR, False), "orchestrator": (STR, False),
    "orchestrator_session": (STR, True), "task": (STR, True), "full_access": (BOOL, False),
    "test_needs": (LIST, False), "test_environment": (STR, False), "timeout_seconds": (INT, False),
    "ran_with": (DICT, False), "metrics": (DICT, False), "followups": (LIST, False),
    "errors": (LIST, False), "usage": (DICT, False), "verdict": (STR, False), "note": (STR, False),
    "reviewed_at": (STR, False), "cleaned": (STR, False), "applied": (STR, False),
    "applied_to": (STR, False), "fixed_by_orchestrator": (BOOL, False),
    "setup": (STR, False), "setup_seconds": (NUM, False), "setup_exit": (INT, False),
    "limits": (DICT, False), "continues_run": (STR, False), "continued_by": (LIST, False),
    "kept": (DICT, False), "source_sha": (STR, False),
}
STAMPS = ("started", "ended", "reviewed_at", "cleaned", "applied")
V1_REQUIRED = ("kind", "why", "orchestrator", "full_access", "test_needs", "test_environment",
               "timeout_seconds")
V1_ENDED = ("ended", "ran_with", "metrics")  # required once the first round is over
FOLLOWUP = {"n": (INT, False), "started": (STR, False), "ended": (STR, False), "status": (STR, False),
            "errors": (LIST, False)}
RAN_WITH = {"model": (STR, True), "model_source": (STR, False), "effort": (STR, True),
            "effort_source": (STR, False)}
USAGE = {"input_tokens": (INT, False), "cached_input_tokens": (INT, False), "output_tokens": (INT, False)}
METRICS = {"elapsed_seconds": (INT, False), "interventions": (INT, False), "rework": (DICT, False)}


def _typed(where: str, data: dict, spec: dict, required: bool, problems: list[str]) -> None:
    for key, (kind, nullable) in spec.items():
        if key not in data:
            if required:
                problems.append(f"{where}{key}: missing")
            continue
        value = data[key]
        if value is None:
            if not nullable:
                problems.append(f"{where}{key}: null")
        elif not _is(value, kind):
            problems.append(f"{where}{key}: {type(value).__name__}")


def _extensions(meta, problems):
    def entries(obj, key, spec, prefix=""):
        valid = []
        if isinstance(obj.get(key), list):
            for n, item in enumerate(obj[key], 1):
                where = f"{prefix}{key}[{n}]."
                if isinstance(item, dict):
                    _typed(where, item, spec, True, problems)
                    valid.append((where, item))
                else:
                    problems.append(f"{where[:-1]}: not an object")

        return valid

    command = {"name": (STR, False), "command": (STR, False)}
    result = dict(command, exit=(INT, False), seconds=(NUM, False), tail=(STR, False))
    review = {"run": (STR, False), "engine": (STR, False), "model": (STR, True), "vendor": (STR, False)}
    for key, spec in (("reviews", review), ("checks", dict(command, timeout=(INT, False))), ("baseline", result)):
        entries(meta, key, spec)
    for where, item in entries(meta, "check_runs", {"at": (STR, False), "results": (LIST, False)}):
        if not _stamp(item.get("at")):
            problems.append(where + "at: not a timestamp")
        entries(item, "results", result, where)
    if isinstance(meta.get("preflight"), dict):
        warnings = meta["preflight"].get("warnings")
        if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
            problems.append("preflight.warnings: expected a list of strings")


def validate_run_record(meta: object, level: str = "v2") -> list[str]:
    """Problems that stop `meta` from being a contract run record at `level`; empty when it is one."""
    if level not in ("core", "v1", "v2"):
        raise ValueError(f"unknown level {level}")
    if not isinstance(meta, dict):
        return ["record: not an object"]
    problems: list[str] = []
    _typed("", meta, CORE_REQUIRED, True, problems)
    _typed("", meta, TYPED, False, problems)
    _extensions(meta, problems)
    if isinstance(meta.get("id"), str) and not RUN_ID.match(meta["id"]):
        problems.append("id: not a run id")
    if isinstance(meta.get("base_sha"), str) and not SHA.match(meta["base_sha"]):
        problems.append("base_sha: not a commit")
    status = meta.get("status")
    if isinstance(status, str) and status not in STATUSES:
        problems.append(f"status: {status}")
    if isinstance(meta.get("kind"), str) and meta["kind"] not in KINDS:
        problems.append(f"kind: {meta['kind']}")
    if isinstance(meta.get("verdict"), str) and meta["verdict"] not in VERDICTS:
        problems.append(f"verdict: {meta['verdict']}")
    for key in STAMPS:
        if isinstance(meta.get(key), str) and not _stamp(meta[key]):
            problems.append(f"{key}: not a timestamp")
    for key in ("sparse", "errors", "test_needs"):
        if isinstance(meta.get(key), list) and not all(isinstance(item, str) for item in meta[key]):
            problems.append(f"{key}: not all strings")
    if isinstance(meta.get("test_needs"), list):
        problems += [f"test_needs: {need}" for need in meta["test_needs"]
                     if isinstance(need, str) and need not in TEST_NEEDS]
    if isinstance(meta.get("ran_with"), dict):
        _typed("ran_with.", meta["ran_with"], RAN_WITH, True, problems)
    if isinstance(meta.get("usage"), dict):
        _typed("usage.", meta["usage"], USAGE, True, problems)
    if isinstance(meta.get("metrics"), dict):
        _typed("metrics.", meta["metrics"], METRICS, True, problems)
    if isinstance(meta.get("followups"), list):
        for index, item in enumerate(meta["followups"], 1):
            where = f"followups[{index}]."
            if not isinstance(item, dict):
                problems.append(f"{where[:-1]}: not an object")
                continue
            _typed(where, item, FOLLOWUP, True, problems)
            if isinstance(item.get("status"), str) and item["status"] not in STATUSES:
                problems.append(f"{where}status: {item['status']}")
            if "engine_exit" in item and item["engine_exit"] is not None and not _is(item["engine_exit"], INT):
                problems.append(f"{where}engine_exit: {type(item['engine_exit']).__name__}")
            if level != "core" and _is(item.get("n"), INT) and item["n"] != index:
                problems.append(f"{where}n: {item['n']}, expected {index}")
    if level == "core":
        return problems
    for key in V1_REQUIRED:
        if key not in meta:
            problems.append(f"{key}: missing")
    if isinstance(meta.get("why"), str) and not meta["why"].strip():
        problems.append("why: empty")
    if status in STATUS_EXIT_V2:
        problems += [f"{key}: missing" for key in V1_ENDED if meta.get(key) is None]
        if "engine_exit" not in meta:
            problems.append("engine_exit: missing")
        # `status` is the latest round's; `engine_exit` stays the first round's.
        rounds = [item for item in meta.get("followups") or [] if isinstance(item, dict)]
        if rounds and rounds[-1].get("status") != status:
            problems.append(f"status: {status}, but the last follow-up ended {rounds[-1].get('status')}")
        for where, item in ([("", meta)] if not rounds else []) + [
                (f"followups[{n}].", item) for n, item in enumerate(rounds, 1)]:
            if "engine_exit" not in item:
                continue
            if item.get("status") == "finished" and item["engine_exit"] != 0:
                problems.append(f"{where}engine_exit: {item['engine_exit']} on a finished round")
            elif item.get("status") == "timeout" and item["engine_exit"] is not None:
                problems.append(f"{where}engine_exit: {item['engine_exit']} on a timed-out round")
    if "verdict" in meta:
        for key in ("note", "reviewed_at"):
            if not meta.get(key):
                problems.append(f"{key}: missing on a reviewed run")
        metrics = meta.get("metrics")
        if isinstance(metrics, dict) and not _is(metrics.get("delivery_seconds"), INT):
            problems.append("metrics.delivery_seconds: missing on a reviewed run")
    return problems


def exit_code_for(status: str) -> int:
    """The exit code a `run` or `followup` process returns for the status its round ended with."""
    return STATUS_EXIT_V2[status]


def routing_line_run(line: str) -> tuple[str, str] | None:
    """(run id, verdict) when `line` is a routing-log entry written by `clean`, else None."""
    match = ROUTING_LINE.match(line.rstrip("\n"))
    return (match["run"], match["verdict"]) if match else None


def run_dir_problems(path: Path, level: str = "v2") -> list[str]:
    """Problems with a run directory: its record, and the files the record's state promises."""
    try:
        meta = json.loads((path / "meta.json").read_text())
    except (OSError, ValueError) as exc:
        return [f"meta.json: {type(exc).__name__}"]
    problems = validate_run_record(meta, level)
    if isinstance(meta, dict):
        if meta.get("id") != path.name:
            problems.append("id: differs from the directory name")
        if not (path / "brief.md").is_file():
            problems.append("brief.md: missing")
        if level != "core":
            for index, _ in enumerate(meta.get("followups") or [], 1):
                if not (path / f"followup-{index}.md").is_file():
                    problems.append(f"followup-{index}.md: missing")
            if meta.get("applied") and not (path / "applied.patch").is_file():
                problems.append("applied.patch: missing")
    return problems


def check_runs(root: Path, level: str) -> tuple[int, collections.Counter]:
    """How many run directories under `root` were read, and each problem with how many runs have it.
    Reports problem names only, never a record's contents."""
    seen, counts = 0, collections.Counter()
    for path in sorted(root.iterdir()):
        if not (path / "meta.json").is_file():
            continue
        seen += 1
        counts.update(set(re.sub(r"\[\d+\]", "[]", p.split(": ")[0]) + ": " + p.split(": ", 1)[1].split(",")[0]
                          for p in run_dir_problems(path, level)))
    return seen, counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    runs = sub.add_parser("check-runs", help="check every run directory under DIR")
    runs.add_argument("dir", type=Path)
    runs.add_argument("--level", choices=("core", "v1", "v2"), default="core")
    args = parser.parse_args()
    seen, counts = check_runs(args.dir, args.level)
    bad = sum(1 for _ in counts)
    print(f"{seen} run directories checked at level {args.level}; {bad} distinct problems")
    for problem, count in counts.most_common():
        print(f"  {count:4}  {problem}")
    return 1 if counts else 0


if __name__ == "__main__":
    sys.exit(main())

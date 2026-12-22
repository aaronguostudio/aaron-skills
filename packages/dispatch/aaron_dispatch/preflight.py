"""Small, read-only checks on the author's brief, before adding worker instructions."""
import re
import sys
from pathlib import Path

from . import profiles
from .state import RUNS, git, records

CREDENTIALS = {
    "private key": r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    "AKIA": r"AKIA[A-Z0-9]{16}",
    "sk-": r"sk-[\w-]{16,}",
    "ghp_": r"ghp_[\w-]{20,}",
    "Bearer": r"Bearer\s+[\w.+/=-]{20,}",
}
SOURCE = re.compile(r"\.(py|pyi|js|jsx|mjs|cjs|ts|tsx|java|rs|go|c|cpp|h|cs|rb|php|swift|kt|sh|sql|css|html|vue|json|md|ya?ml)$")
ACTION = re.compile(r"(?:^|[.:;!]\s*|\b(?:please|then|and|must|should|run)\s+)[\s>*#\d.\-`]*(?:git\s+)?(commit|push)\b", re.I)


def secrets(line):
    return [kind for kind, pattern in CREDENTIALS.items() if re.search(pattern, line, re.I)]


def paths(line):
    for raw in re.findall(r"`([^`\s*?\[\]{}]+)`", line):
        if ("/" in raw or SOURCE.search(raw)) and not raw.startswith(("/", "~", "-")) and ":" not in raw:
            if ".." not in Path(raw).parts and not secrets(raw):
                yield str(Path(raw))


def warnings(repo, base, brief, code_without_checks):
    named = set()
    for n, line in enumerate(brief.splitlines(), 1):
        for kind in secrets(line):
            yield f"line {n}: possible {kind} credential"
        for clause in re.split(r"[.;!]\s+", line):
            action = ACTION.search(clause)
            if action and not re.search(r"\b(no|not|never|don't|avoid|without)\b", clause[:action.start(1)], re.I):
                yield f"line {n}: instruction to {action[1].lower()} conflicts with dispatch rules"
                break
        for path in paths(line):
            named.add(path)
            if not re.search(r"\b(create|new|add|introduce|write)\b", line, re.I):
                if not git(repo, "rev-parse", "--verify", "--quiet", f"{base}:{path}", check=False).strip():
                    yield f"line {n}: {path} does not exist at base"
    if code_without_checks:
        yield "code run: no check declared (use --check or a project profile)"
    if named:
        for m in records():
            if m.get("status") != "running" or m.get("repo") != str(repo):
                continue
            try:
                other = (RUNS / m["id"] / "brief.md").read_text().partition("\nTask:\n")
            except (OSError, ValueError):
                continue
            shared = named.intersection(paths(other[2] if other[1] else other[0]))
            if shared:
                yield f"running run {m['id']} also names {', '.join(sorted(shared))}"


def cmd_brief(args):
    repo = Path(git(Path(args.repo), "rev-parse", "--show-toplevel").strip())
    missing = args.kind == "code" and not args.check and not profiles.select(repo).get("checks")
    findings = list(warnings(repo, "HEAD", Path(args.brief).read_text(), missing))
    for finding in findings:
        print(finding, file=sys.stderr)
    return int(args.strict and bool(findings))

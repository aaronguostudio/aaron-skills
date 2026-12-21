"""Local project defaults and admission rules. Resolve these before allocating a run."""
import datetime as dt
import json
import os
import sys
from pathlib import Path

from . import adapters, checks
from .state import git, load_meta, orchestrator, records, run_dir, save_meta


def validate(data):
    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    def text(s):
        return isinstance(s, str) and s.strip()

    require(isinstance(data, dict) and text(data.get("name")), "expected an object with a name")
    match = data.get("match")
    require(isinstance(match, dict) and ("path" in match or "remote" in match), "match needs path or remote")
    if "path" in match:
        require(text(match["path"]) and Path(match["path"]).is_absolute(), "match.path must be absolute")
    if "remote" in match:
        require(text(match["remote"]), "match.remote must be a nonempty string")
    require("setup" not in data or text(data["setup"]), "setup must be a command")
    require(isinstance(data.get("full_access", False), bool), "full_access must be boolean")
    needs = data.get("test_needs", [])
    require(isinstance(needs, list) and all(n in ("loopback", "network", "host") for n in needs),
            "test_needs must be a list of loopback, network or host")
    require(isinstance(data.get("checks", []), list), "checks must be a list")
    for i, check in enumerate(data.get("checks", [])):
        require(isinstance(check, dict) and text(check.get("name")) and text(check.get("command")),
                f"checks[{i}] needs a name and command")
        require(type(check.get("timeout")) is int and check["timeout"] > 0,
                f"checks[{i}].timeout must be a positive integer")
        require(isinstance(check.get("baseline", True), bool), f"checks[{i}].baseline must be boolean")


def select(repo):
    directory = Path(os.environ.get("AARON_DISPATCH_PROJECTS",
                                    "~/.config/aaron-skills/dispatch/projects")).expanduser()
    if not directory.exists():
        return {}
    if not directory.is_dir():
        sys.exit(f"agent-dispatch: {directory} is not a directory")
    origin = git(repo, "config", "--get", "remote.origin.url", check=False).strip()
    matches = []
    for file in sorted(directory.glob("*.json")):
        try:
            profile = json.loads(file.read_text())
            validate(profile)
        except (OSError, ValueError) as exc:
            sys.exit(f"agent-dispatch: {file}: {exc}")
        match = profile["match"]
        if ("remote" in match and match["remote"] in origin or
                "path" in match and Path(match["path"]).resolve() == repo):
            matches.append(profile)
    if len(matches) > 1:
        sys.exit("agent-dispatch: multiple profiles match: " + ", ".join(p["name"] for p in matches))
    return matches[0] if matches else {}


def configure(args, repo):
    profile = {} if args.no_profile else select(repo)
    fields = {}
    if profile:
        fields["profile"] = profile["name"]
        if args.setup is None:
            args.setup = profile.get("setup")
        args.test_needs = args.test_needs or profile.get("test_needs", [])
        args.full_access = args.full_access or profile.get("full_access", False)
    if declared := checks.declarations(profile.get("checks", []), args.check):
        fields["checks"] = declared
    if args.key is not None:
        fields["key"] = args.key
    if args.clean_env:
        if args.full_access or "host" in args.test_needs:
            sys.exit("agent-dispatch: --clean-env conflicts with --full-access or --test-needs host")
        fields["clean_env"] = True
    return fields


def hygiene():
    limit = os.environ.get("AARON_DISPATCH_MAX_UNREVIEWED")
    if limit is None:
        return
    try:
        maximum = int(limit)
    except ValueError:
        sys.exit("agent-dispatch: AARON_DISPATCH_MAX_UNREVIEWED must be an integer")
    owner = orchestrator()
    cutoff = dt.datetime.now().astimezone() - dt.timedelta(hours=24)
    old = []
    for m in records():
        if m.get("orchestrator") != owner or m.get("verdict") or m.get("status") == "running":
            continue
        ended = (m.get("followups") or [m])[-1].get("ended")
        if ended and (when := dt.datetime.fromisoformat(ended)) < cutoff and Path(m["worktree"]).is_dir():
            old.append((when, m["id"]))
    if len(old) > maximum:
        ids = ", ".join(run for _, run in sorted(old)[:5])
        sys.exit(f"agent-dispatch: {len(old)} unreviewed runs: {ids}; review each with clean RUN --verdict ... --note ...")


def review_target(args):
    if args.kind != "review" or args.repo is not None or args.base is not None or args.with_dirty:
        sys.exit("agent-dispatch: --of requires --kind review and excludes --repo, --base and --with-dirty")
    out = run_dir(args.of)
    builder = load_meta(out)
    engine = builder["engine"]
    vendor = adapters.get(engine).vendor or engine
    if not args.same_vendor and adapters.get(args.engine).vendor == vendor:
        others = ", ".join(a.name for a in adapters.ADAPTERS.values() if a.vendor != vendor)
        sys.exit(f"agent-dispatch: {args.engine} ({vendor}) cannot review {engine} ({vendor}); "
                 f"choose {others or 'another vendor'} or use --same-vendor")
    if not Path(builder["worktree"]).is_dir():
        sys.exit("agent-dispatch: builder worktree is missing")
    args.repo, args.base = builder["repo"], builder["base_sha"]
    args.sparse = args.sparse or builder["sparse"]
    return builder


def review_brief(builder, meta, brief):
    source = run_dir(builder["id"])
    current = load_meta(source)
    current.setdefault("reviews", []).append(dict(run=meta["id"], engine=meta["engine"], model=meta["model"],
                                                  vendor=adapters.get(meta["engine"]).vendor))
    save_meta(source, current)
    model = builder.get("ran_with", {}).get("model") or builder.get("model") or "default"
    return (f"Review {builder['id']} built by {builder['engine']} (model {model}). "
             f"Original brief: {source / 'brief.md'}. Do not change files.\n\n" + brief)

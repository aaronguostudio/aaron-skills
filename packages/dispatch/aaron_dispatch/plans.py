"""Optional local plans. Dependencies point backwards. Only the coordinator starts work."""
import json
import os
from pathlib import Path
import re
import tempfile

from .state import HOME, now

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")


def require(ok, message):
    if not ok:
        raise SystemExit("agent-dispatch: " + message)


def split(ref):
    plan, _, step = ref.partition("/")
    require(NAME.fullmatch(plan) and NAME.fullmatch(step), "use plan/step with lowercase names, digits, - or _")
    return plan, step


def read(file):
    with file.open(encoding="utf-8") as stream:
        return json.load(stream)


def save(plan, steps):
    folder = HOME / "plans"
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as f:
        json.dump(steps, f, indent=2)
    os.replace(f.name, folder / (plan + ".json"))


def load(plan, new=False):
    require(NAME.fullmatch(plan), "invalid plan name")
    file = HOME / "plans" / (plan + ".json")
    require(not file.with_suffix(".closed").exists(), f"{plan} is closed. Use another plan name")
    if not file.exists():
        require(new, f"unknown plan {plan}")
        return {}
    return read(file)


def attempt(home, ref, run):
    """A broken pointer can never authorize work or a fresh attempt."""
    try:
        if re.fullmatch(r"[a-zA-Z0-9_-]+", run):
            m = read(home / "runs" / run / "meta.json")
            if m["id"] == run and m.get("step") == ref:
                return m
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def status(home, ref, step, prior):
    if not all(prior.get(p) == "done" for p in step["after"]):
        return "waiting"
    if step.get("answer") or step.get("note"):
        return "done"
    if step.get("question"):
        return "needs"
    run = step.get("run")
    if not run:
        return "ready"
    m = attempt(home, ref, run)
    if m.get("cleaned"):
        return "done" if m.get("verdict") == "pass" and m.get("status") == "finished" else "blocked"
    return {"running": "running", "finished": "review"}.get(m.get("status"), "blocked")


def project(home, plan, steps, redact=None):
    states, rows = {}, []
    for name, step in steps.items():
        state = states[name] = status(home, f"{plan}/{name}", step, states)
        row = dict(id=name, state=state, title=step["title"], after=step["after"], run=step.get("run"))
        for key in ("question", "suggestion", "impact"):
            row[key] = step.get(key, "") if state == "needs" else ""
        if redact:
            row = {k: redact(v) if isinstance(v, str) else v for k, v in row.items()}
            row["after"] = [redact(p) for p in row["after"]]
        else:
            row.update(step)
        rows.append(row)
    return dict(id=redact(plan) if redact else plan, steps=rows)


def active(home, redact):
    """Used only by the monitor. Never expose answers, local notes or previous attempts."""
    home = Path(home)
    result = []
    for file in sorted((home / "plans").glob("*.json")):
        try:
            plan = project(home, file.stem, read(file), redact)
            if any(s["state"] != "done" for s in plan["steps"]):
                result.append(plan)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return result


def lookup(ref):
    plan, name = split(ref)
    steps = load(plan)
    require(name in steps, f"unknown step {ref}")
    row = next(s for s in project(HOME, plan, steps)["steps"] if s["id"] == name)
    return plan, steps, steps[name], row["state"]


def prepare(args, previous):
    """Called under the same lock as --key, before creating a worktree."""
    inherited = previous.get("step") if previous else None
    require(not inherited or args.step in (None, inherited), "continue the original step")
    ref = args.step or inherited
    if not ref:
        return None
    plan, steps, step, state = lookup(ref)
    if inherited:
        require(previous["id"] == step.get("run") and state in ("blocked", "review"),
                f"{ref} no longer accepts this handoff")
    else:
        require(state == "ready", f"{ref} is {state}. See plan show {plan}")
    return ref, plan, steps, step


def bind(prepared, run):
    _, plan, steps, step = prepared
    if step.get("run"):
        step.setdefault("attempts", []).append(step["run"])
    step["run"] = run
    save(plan, steps)


def summary(data):
    for row in data["steps"]:
        ref = data["id"] + "/" + row["id"]
        info = row.get("answer") or row.get("note") or row.get("question") or row["title"]
        if row["state"] == "waiting":
            info += " (after " + ", ".join(row["after"]) + ")"
        print(f"{row['state']:8} {ref}  {info}", row.get("run") or "")


def command(args):
    from .cli import refuse_nested
    from .machine import key_lock
    op = args.action
    if op == "show":
        if not args.plan:
            data = active(HOME, None)
            if args.json:
                print(json.dumps(data))
            else:
                for item in data:
                    summary(item)
            return 0
        require(NAME.fullmatch(args.plan), "invalid plan name")
        archived = HOME / "plans" / (args.plan + ".closed")
        data = project(HOME, args.plan, read(archived) if archived.exists() else load(args.plan))
        if archived.exists():
            data["closed"] = True
            if not args.json:
                print("Closed plan. Historical steps only.")
        if args.json:
            print(json.dumps(data))
        else:
            summary(data)
        return 0
    refuse_nested()
    if op == "close":
        with key_lock(args.plan):
            steps = load(args.plan)
            for name, step in steps.items():
                runs = step.get("attempts", []) + ([step["run"]] if step.get("run") else [])
                for run in runs:
                    require(attempt(HOME, f"{args.plan}/{name}", run).get("cleaned"),
                            "settle the active runs first")
            file = HOME / "plans" / (args.plan + ".json")
            file.rename(file.with_suffix(".closed"))
        return 0
    plan, name = split(args.ref)
    with key_lock(plan):
        if op in ("add", "ask"):
            steps = load(plan, new=True)
            require(name not in steps, f"{args.ref} already exists")
            require(all(p in steps for p in args.after), "each --after must name an earlier step in this plan")
            step = steps[name] = dict(title=args.title.strip(), after=list(dict.fromkeys(args.after)))
            require(step["title"], "a step needs a title")
            if op == "ask":
                require(args.question.strip(), "a decision needs a question")
                step.update(question=args.question.strip(), suggestion=args.suggestion, impact=args.impact)
        else:
            _, steps, step, state = lookup(args.ref)
            if op == "retry":
                run = step.get("run")
                require(state == "blocked" and run and attempt(HOME, args.ref, run).get("cleaned"),
                        "retry only a closed unsuccessful run")
                step.setdefault("attempts", []).append(step.pop("run"))
            else:
                require(state == ("needs" if op == "answer" else "ready"), f"{args.ref} is {state}")
                require(args.text.strip(), "record a nonempty answer or verification note")
                step["answer" if op == "answer" else "note"] = args.text.strip()
                step["resolved"] = now()
        save(plan, steps)
    summary(project(HOME, plan, steps))
    return 0


def register(sub):
    parser = sub.add_parser("plan", help="track dependent work and decisions without a scheduler")
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest="action", required=True)
    show = actions.add_parser("show")
    show.add_argument("plan", nargs="?", help="omit to list all active plans")
    actions.add_parser("close", help="retire a plan without releasing its steps").add_argument("plan")
    show.add_argument("--json", action="store_true")
    for op in ("add", "ask", "answer", "done", "retry"):
        p = actions.add_parser(op)
        p.add_argument("ref", metavar="PLAN/STEP")
        if op in ("add", "ask"):
            p.add_argument("--after", action="append", default=[], metavar="STEP")
            p.add_argument("--title", required=op == "add", default="Decision")
        if op == "ask":
            p.add_argument("--question", required=True)
            p.add_argument("--suggestion", default="")
            p.add_argument("--impact", default="")
        if op in ("answer", "done"):
            p.add_argument("text", metavar="ANSWER" if op == "answer" else "VERIFICATION")

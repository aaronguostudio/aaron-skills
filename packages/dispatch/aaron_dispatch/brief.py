"""The preamble every brief is sent with: the worker's role, rules and report for its kind of task."""
from __future__ import annotations

import os
from pathlib import Path

ROLES = {"code": "You are a coding agent", "review": "You are a reviewer",
         "research": "You are a researcher", "draft": "You are a writer"}
PROOF = ("Mark each claim with how far it\n   is proven: [said] stated only, [read] points at file:line, [traced] failure path reasoned\n"
         "   through, [ran] a command exercised the real code, [observed] reproduced in the running app.")
KIND_RULES = {
    "code": """- Run the tests or checks that cover your change and fix what fails. Report the command and the
  tail of its output.""",
    "review": """- Do not change any file: your report is the deliverable, and a review that changes files fails.
- Check the material itself (run it, play it, open it), not a description of it.
- Give each finding its location (file:line, timestamp or page), its severity (must fix, should fix
  or optional) and the evidence.""",
    "research": """- Cite a source for every claim: its URL and publication date. Prefer primary sources, and say
  where sources disagree.
- Mark each claim [source] when a source states it, or [inferred] when it is your own reading.
- Do not present anything as checked that you did not open.
- Write the findings to the file the brief names, if it names one; otherwise put them in the report.""",
    "draft": """- Write the deliverable to the paths the brief names, following the style guides it points to.
- Do not invent facts, quotes, numbers or personal experience; mark anything you could not verify.
- Run the checks the brief lists and fix what fails. Report the command and the tail of its output.""",
}
REPORTS = {
    "code": f"""1. What you changed, file by file.
2. How you verified it: the commands you ran and their results. {PROOF}
3. Anything unfinished, uncertain, or that you chose not to do.""",
    "review": f"""1. Your findings, most severe first, each with location, severity and evidence. {PROOF}
2. What you checked and how.
3. What you could not check.""",
    "research": """1. The answer to the brief's question in a few lines.
2. The findings with their sources, or the file you wrote them to.
3. Open questions, and what you could not verify.""",
    "draft": """1. The files you wrote.
2. The checks you ran and their results.
3. Open questions, unverified facts, and choices the supervisor should confirm.""",
}

CONTRACT = """{role} working for a supervising agent, which will review your work.

Rules:
{scope}
- Do not commit, push, create branches, or touch any git remote.
{outward}
- Follow the repository's own instructions (AGENTS.md and the like) where they apply.
{kind_rules}
- If the brief conflicts with the code or the material, or following it would produce something
  wrong, stop and report the conflict instead of working around it. Treat stated details as
  assumptions you may challenge.
- The standards in this brief are the whole standard. Do not add your own gates, review rounds
  or scope. Stop early only for a check that fails on the current state or a bug a user would hit;
  mention problems that already existed before your work in one line and leave them.

Finish with a short report:
{report}

Task:
"""


def scope_line(meta: dict) -> str:
    if meta.get("full_access"):
        return (f"Make your code changes in {meta['worktree']} (an isolated git worktree). You have "
                "full access to this machine: read, run or use anything else the task needs.")
    if meta.get("test_needs"):
        return (f"Make your changes only in {meta['worktree']}, the isolated worktree. "
                f"The verification command may use {', '.join(meta['test_needs'])} "
                f"with the {meta['test_environment']} profile.")
    return f"Work only inside this directory: {meta['worktree']}. It is an isolated git worktree."


def worker_rules() -> str:
    """The working rules a code or review brief carries: the file AARON_DISPATCH_WORKER_RULES names, else
    the neutral set shipped beside this module. An engine may have no access to the supervisor's own
    instruction files, so the brief carries them."""
    path = os.environ.get("AARON_DISPATCH_WORKER_RULES") or Path(__file__).with_name("worker-rules.md")
    return Path(path).read_text().strip()


def contract(meta: dict) -> str:
    outward = ("- Do not publish, deploy or send messages." if meta.get("full_access") else
               "- Do not publish, deploy, send messages, or change anything outside this directory.")
    kind = meta.get("kind") or "code"
    rules = KIND_RULES[kind]
    if kind in ("code", "review"):
        rules += "\n" + worker_rules()
    return CONTRACT.format(role=ROLES[kind], scope="- " + scope_line(meta), outward=outward,
                           kind_rules=rules, report=REPORTS[kind])

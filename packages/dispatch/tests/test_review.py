"""Exercise the runs table of the review report review.build() produces."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import support

dispatch_review = support.load_review()

NOW = dt.datetime.now().astimezone()
RECENT = (NOW - dt.timedelta(hours=1)).isoformat()
OLD = (NOW - dt.timedelta(days=30)).isoformat()


class ReviewReportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        for name in ("runs", "claude-projects", "codex-sessions"):
            (self.home / name).mkdir()
        env = patch.dict(os.environ, {"CLAUDE_PROJECTS_DIR": str(self.home / "claude-projects"),
                                      "CODEX_SESSIONS_DIR": str(self.home / "codex-sessions")})
        env.start()
        self.addCleanup(env.stop)
        self.since = NOW - dt.timedelta(days=7)

    def report(self):
        return dispatch_review.build(self.home, self.since)


class RunsTableUsageTest(ReviewReportTest):
    """The runs table shows what each model cost, so the weekly review can weigh a cheaper tier's
    rework against the tokens and Codex quota it saved."""

    def write_run(self, run_id, model, rounds):
        meta = {"id": run_id, "engine": "codex", "kind": "code", "started": RECENT, "verdict": "pass",
                "ran_with": {"model": model, "model_source": "flag", "effort": "high", "effort_source": "flag"},
                "usage": rounds[0], "followups": [{"n": i + 1, "usage": r} for i, r in enumerate(rounds[1:])]}
        (self.home / "runs" / run_id).mkdir()
        (self.home / "runs" / run_id / "meta.json").write_text(json.dumps(meta))

    @staticmethod
    def usage(tokens_in, tokens_out, before, after, resets=100):
        return {"input_tokens": tokens_in, "cached_input_tokens": 0, "output_tokens": tokens_out,
                "reasoning_output_tokens": 0, "quota_before": before, "quota_after": after, "quota_resets_at": resets,
                "quota_reset": False}

    def test_each_row_shows_tokens_and_quota_points_summed_over_a_runs_rounds(self):
        self.write_run("r1", "gpt-6.2-sol", [self.usage(600000, 3000, 40, 43), self.usage(100000, 1000, 43, 44)])
        self.write_run("r2", "gpt-6.2-sol", [self.usage(200000, 2000, 50, 50)])
        self.write_run("r3", "gpt-6.3-astra", [self.usage(900000, 9000, 60, 66)])
        report = self.report()
        self.assertIn("| tokens in / out | quota pts |", report)
        sol, = [line for line in report.splitlines() if line.startswith("| codex | gpt-6.2-sol / high |")]
        self.assertTrue(sol.endswith("| 450k [200k–700k] / 3.0k [2.0k–4.0k] (n=2) | 2 [0–4] (n=2) |"), sol)
        astra, = [line for line in report.splitlines() if line.startswith("| codex | gpt-6.3-astra / high |")]
        self.assertTrue(astra.endswith("| 900k / 9.0k (n=1) | 6 (n=1) |"), astra)

    def test_a_reset_or_missing_reading_is_left_out_of_the_quota_but_not_the_tokens(self):
        self.write_run("r1", "gpt-6.2-sol", [self.usage(1000, 10, 97, 1, resets=200)])
        self.write_run("r2", "gpt-6.2-sol", [self.usage(3000, 30, None, None)])
        row, = [line for line in self.report().splitlines() if line.startswith("| codex | gpt-6.2-sol / high |")]
        self.assertTrue(row.endswith("| 2.0k [1.0k–3.0k] / 20 [10–30] (n=2) | — |"), row)


class OrchestratorTablesTest(ReviewReportTest):
    """Each orchestrator gives its own verdicts, so their runs of one engine never share a row."""

    def write_run(self, run_id, verdict, **extra):
        (self.home / "runs" / run_id).mkdir()
        (self.home / "runs" / run_id / "meta.json").write_text(json.dumps(
            {"id": run_id, "engine": "grok", "kind": "code", "started": RECENT, "status": "finished", "verdict": verdict, **extra}))

    def test_runs_are_counted_under_the_orchestrator_that_judged_them(self):
        for n, (who, verdict) in enumerate([("claude", "pass")] * 3 + [("claude", "unavailable"), ("codex", "pass"), ("codex", "rework"), ("codex", "fail")]):
            self.write_run(f"r{n}", verdict, orchestrator=who)
        self.write_run("r8", "pass")
        self.write_run("20261222-101010-logged", "pass")  # an older record: only the routing log names who ran it
        (self.home / "routing-log.md").write_text("2026-12-22 | codex→grok | t | pass | fine (20261222-101010-logged) | kind=code\n")
        tables, current = {}, None
        for line in self.report().split("Each run (")[0].splitlines():
            if line.startswith("### "):
                current = tables.setdefault(line, [])
            elif line.startswith("| grok |"):
                current.append([cell.strip() for cell in line.split("|")[4:10]])
        self.assertEqual(tables, {
            "### Handed out by claude: 4 runs, 0 of 3 judged runs missed (rework or fail, 0%)": [["4", "3", "0", "0", "1", "0"]],
            "### Handed out by codex: 4 runs, 2 of 4 judged runs missed (rework or fail, 50%)": [["4", "2", "1", "1", "0", "0"]],
            "### Handed out by unknown: 1 runs, 0 of 1 judged runs missed (rework or fail, 0%)": [["1", "1", "0", "0", "0", "0"]]})


class UnreviewedRunsTest(ReviewReportTest):
    """A run still waiting for its review is named apart from one removed without a review."""

    def test_a_run_removed_without_a_review_is_listed_apart_from_one_still_waiting(self):
        for run_id, extra in (("waiting", {}), ("abandoned", {"cleaned": RECENT, "archived": {"note": "superseded"}}),
                              ("reviewed", {"verdict": "pass", "cleaned": RECENT})):
            (self.home / "runs" / run_id).mkdir()
            (self.home / "runs" / run_id / "meta.json").write_text(json.dumps(
                {"id": run_id, "engine": "codex", "kind": "code", "started": RECENT, "status": "finished", **extra}))
        lines = self.report().splitlines()
        waiting, = [line for line in lines if line.startswith("Not cleaned with a verdict yet:")]
        removed, = [line for line in lines if line.startswith("Removed without a review")]
        self.assertEqual((waiting.count("`"), "`waiting`" in waiting), (2, True))
        self.assertEqual((removed.count("`"), "`abandoned`" in removed), (2, True))


if __name__ == "__main__":
    unittest.main()

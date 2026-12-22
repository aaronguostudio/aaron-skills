"""Regression probes for the v2 run options, using only disposable checkouts and stand-ins."""
import datetime as dt
import json
import os
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  puts packages/dispatch on the path: contract.py lives there
import contract
from test_engine import DispatchBase
from test_plugins import DONE


class Features(DispatchBase):
    def setUp(self):
        super().setUp()
        self.reply(events=DONE)
        self.projects = self.root / ".config/aaron-skills/dispatch/projects"
        self.profile = dict(name="shop", match=dict(path=str(self.repo)), setup="touch ready",
                            test_needs=["loopback"], full_access=False,
                            checks=[dict(name="gate", command="test -f ready", timeout=5)])

    def configure(self, **changes):
        self.projects.mkdir(exist_ok=True, parents=True)
        (self.projects / "shop.json").write_text(json.dumps({**self.profile, **changes}))

    def inventory(self):
        return (sorted((self.state / "runs").glob("*")), sorted((self.state / "worktrees").glob("*")),
                self.git(self.repo, "branch", "--list", "dispatch/*"))

    def refused(self, *options):
        before = self.inventory()
        text = self.cli("run", "--engine", "claude", "--brief", self.brief, "--name", "refused",
                        *options, expected=1)
        self.assertEqual(self.inventory(), before)
        return text

    def test_profile_and_override(self):
        self.configure()
        m = self.start("claude", name="default")
        self.assertEqual(m.get("profile"), "shop")
        self.assertEqual((m["test_needs"], m["baseline"][0]["exit"]), (["loopback"], 0))
        m = self.start("claude", "--setup", "true", "--test-needs", "network", "--full-access",
                       "--check", "test -f ready", "--check", "true", name="explicit")
        self.assertEqual((m["test_needs"], m["full_access"]), (["network"], True))
        self.assertEqual([c["command"] for c in m["checks"]], ["test -f ready", "true"])
        self.assertEqual([c["exit"] for c in m["baseline"]], [1, 0])
        self.assertEqual(m["checks"][0], self.profile["checks"][0])
        self.assertNotIn("profile", self.start("claude", "--no-profile", name="off"))

    def test_a_profile_check_can_skip_the_baseline_and_still_be_rerun(self):
        # A heavy project gate is declared for `check RUN` without running before every agent start.
        self.configure(checks=[dict(name="gate", command="test -f ready", timeout=5),
                               dict(name="heavy", command="test -f heavy-ran || touch heavy-ran", timeout=5,
                                    baseline=False)])
        m = self.start("claude", name="heavy")
        self.assertEqual([c["name"] for c in m["checks"]], ["gate", "heavy"])
        self.assertEqual([r["name"] for r in m["baseline"]], ["gate"])
        self.assertFalse((Path(m["worktree"]) / "heavy-ran").exists())
        self.assertIn("heavy: pass (exit 0, no baseline)", self.cli("check", m["id"]))
        self.assertEqual([r["name"] for r in self.meta()["check_runs"][-1]["results"]], ["gate", "heavy"])
        self.configure(checks=[dict(name="bad", command="true", timeout=5, baseline="no")])
        self.assertIn("checks[0].baseline must be boolean", self.refused("--repo", self.repo))

    def test_origin_match_and_ambiguity(self):
        # Supply a process-local config value. No remote is created.
        os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="remote.origin.url",
                          GIT_CONFIG_VALUE_0="https://example.invalid/org/demo.git")
        self.configure(match={"remote": "org/demo"})
        self.assertEqual(self.start("claude").get("profile"), "shop")
        (self.projects / "other.json").write_text(json.dumps(dict(self.profile, name="other")))
        text = self.refused("--repo", self.repo)
        for name in ("shop", "other"):
            self.assertIn(name, text)

    def test_invalid_profile_even_if_unmatched(self):
        self.configure(match={"remote": "elsewhere"}, checks=[dict(name="bad", command="true", timeout=False)])
        self.assertIn("shop.json", self.refused("--repo", self.repo))
        self.assertIn("timeout", self.stderr)

    def test_unrunnable_check_stops_before_agent(self):
        for code in (126, 127):
            with self.subTest(code=code):
                m = self.start("claude", "--check", f"exit {code}", expected=1, name=str(code))
                self.assertEqual(m["status"], "setup_failed")
                self.assertIn(f"exit {code}", self.output)
                self.assertFalse(self.calls.exists())

    def test_checks_scope_timeout_and_log(self):
        self.configure(checks=[dict(name="slow", command="sleep 6", timeout=1)])
        m = self.start("claude", "--no-baseline", "--check", "touch proof")
        self.assertNotIn("baseline", m)
        self.assertIn("fail", self.cli("check", m["id"], "--cmd", "true", expected=1).lower())
        self.assertEqual([r["exit"] for r in self.meta()["check_runs"][0]["results"]], [124, 0, 0])
        self.assertTrue((Path(m["worktree"]) / "proof").exists())
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.assertIn("warning", self.cli("clean", m["id"], "--verdict", "pass", "--note", "seen").lower())
        self.assertIn("checks=1/2", (self.state / "routing-log.md").read_text())

    def test_clean_distinguishes_current_stale_and_unrun(self):
        for name in ("stale", "current", "unrun"):
            with self.subTest(name=name):
                m = self.start("claude", "--check", "true", name=name)
                if name != "unrun":
                    self.cli("check", m["id"])
                if name == "stale":
                    self.cli("followup", m["id"], "--brief", self.brief)
                text = self.cli("clean", m["id"], "--verdict", "pass", "--note", "ok")
                self.assertEqual("warning" in text.lower(), name != "current")
                log = (self.state / "routing-log.md").read_text().splitlines()[-1]
                self.assertIn("checks=unrun" if name == "unrun" else "checks=1/1", log)

    def test_a_plain_run_gains_only_what_its_brief_earns(self):
        # A code run without a check is told so and the record keeps the finding; nothing else is new.
        m = self.start("claude")
        self.assertEqual(m["preflight"], {"warnings": ["code run: no check declared (use --check or a project profile)"]})
        self.assertFalse(set(m) & {"key", "profile", "checks", "baseline", "clean_env", "reviews_run"})
        self.assertEqual(self.output.lower().count("warning"), 1, self.output)
        # A brief with nothing to report leaves no trace: no warning, no key.
        quiet = self.start("claude", "--kind", "research", name="quiet")
        self.assertNotIn("preflight", quiet)
        self.assertNotIn("warning", self.output.lower())
        self.assertIn("no checks", self.cli("check", m["id"], expected=2).lower())
        self.cli("check", m["id"], "--cmd", "true")
        self.cli("clean", m["id"], "--verdict", "pass", "--note", "ok")
        self.assertNotIn("checks=", (self.state / "routing-log.md").read_text())

    def test_preflight_paths_secrets_and_source_index(self):
        secret = "x" * 40
        self.brief.write_text("Read `src/missing.py` and `tracked`.\nCreate `src/new.py`.\n"
                              "Skip `lib/*`, `a b/c`, `https://example.invalid`.\n"
                              "Do not commit or push.\nThen commit and push.\n"
                              "-----BEGIN " "PRIVATE KEY-----\n" +
                              "".join(f"`{s}{secret}`\n" for s in ["AKIA", "sk-", "ghp_", "Bearer "]))
        (self.repo / "src").mkdir()
        (self.repo / "src/missing.py").touch()
        before = self.git(self.repo, "status", "--porcelain")
        index = self.repo / ".git/index"
        stamp = index.stat().st_mtime_ns
        args = ("brief", "check", "--brief", self.brief, "--repo", self.repo)
        text = self.cli(*args)
        self.assertEqual(text, self.cli(*args, "--strict", expected=1))
        self.assertEqual(stamp, index.stat().st_mtime_ns)
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), before)
        self.assertNotIn(secret, text)
        self.assertEqual(len(text.splitlines()), 7, text)
        for word in ("src/missing.py", "commit", "private key", "akia", "sk-", "ghp_", "bearer"):
            self.assertIn(word, text.lower())
        self.brief.write_text("Read `.gitignore`. Do not push.")
        self.cli(*args, "--strict")

    def test_preflight_overlap_and_code_check(self):
        self.brief.write_text("Edit `src/file.py`.")
        first = self.start("claude", name="first")
        (self.out / "meta.json").write_text(json.dumps(dict(first, status="running")))
        second = self.start("claude", "--key", "next", name="second")
        warnings = second["preflight"]["warnings"]
        self.assertTrue(any(first["id"] in w and "src/file.py" in w for w in warnings))
        self.assertIn("no check", self.output.lower())
        self.assertTrue(all(w in self.output for w in warnings))
        third = self.start("claude", "--check", "true", name="third")
        self.assertNotIn("no check", self.output.lower())
        self.assertNotIn(second["id"], str(third["preflight"]))

    def test_vendor_and_review_isolation(self):
        self.reply(events=DONE, edit="added\n", files={"tracked": "changed\n"})
        m = self.start("claude", "--model", "builder")
        opts = ("--kind", "review", "--of", m["id"])
        refusal = self.refused(*opts)
        for label in ("anthropic", "claude", "codex"):
            self.assertIn(label, refusal)
        self.assertIn("--repo", self.refused(*opts, "--repo", self.repo))
        self.reply(events=DONE)
        self.cli("run", "--engine", "claude", "--brief", self.brief, *opts, "--same-vendor", "--name", "peer")
        self.reply(report="Reviewed")
        self.cli("run", "--engine", "codex", "--brief", self.brief, *opts, "--name", "independent")
        self.assertEqual([r["vendor"] for r in self.meta()["reviews"]], ["anthropic", "openai"])
        rid = self.meta()["reviews"][-1]["run"]
        review = self.dispatch["load_meta"](self.state / "runs" / rid)
        self.assertEqual((review["reviews_run"], review["base_sha"]), (m["id"], m["base_sha"]))
        diff = self.git(review["worktree"], "diff")
        for content in ("+changed", "+added"):
            self.assertIn(content, diff)
        for label in (str(self.out / "brief.md"), "claude", "builder", m["id"]):
            self.assertIn(label, self.last_call()["stdin"])
        self.reply(report="Oops", edit="changed again")
        self.assertIn("must not change", self.cli("run", "--engine", "codex", "--brief", self.brief,
                                                *opts, "--name", "bad", expected=1))
        self.assertEqual((Path(m["worktree"]) / "engine.txt").read_text(), "added\n")

    def test_hygiene_age_owner_and_limit(self):
        m = self.start("claude", name="old")
        os.environ["AARON_DISPATCH_MAX_UNREVIEWED"] = "0"
        self.start("claude", name="recent")
        old = dict(m, ended=(dt.datetime.now().astimezone() - dt.timedelta(hours=25)).isoformat())
        path = self.state / "runs" / m["id"] / "meta.json"
        for name, changes in [("other", dict(orchestrator="different")), ("done", dict(verdict="pass")),
                              ("gone", dict(worktree=str(self.root / "gone")))]:
            path.write_text(json.dumps(dict(old, **changes)))
            self.start("claude", name=name)
        path.write_text(json.dumps(old))
        text = self.refused("--repo", self.repo)
        self.assertIn(m["id"], text)
        self.assertIn("clean RUN --verdict", text)
        self.start("claude", "--allow-unreviewed", name="override")
        os.environ["AARON_DISPATCH_MAX_UNREVIEWED"] = "1"
        self.start("claude", name="boundary")

    def changed_run(self, name):
        m = self.start("claude", name=name)
        worktree = Path(m["worktree"])
        (worktree / "tracked").write_text("changed by the agent\n")
        (worktree / "new.bin").write_bytes(bytes(range(256)))
        return m, worktree

    def test_an_unreviewed_clean_keeps_the_work_as_a_patch_and_records_no_verdict(self):
        m, worktree = self.changed_run("abandoned")
        for options in (("--unreviewed",), ("--unreviewed", "--note", " "),
                        ("--unreviewed", "--note", "why", "--verdict", "pass"),
                        ("--unreviewed", "--note", "why", "--fixed-by-orchestrator")):
            with self.subTest(options=options):
                self.cli("clean", m["id"], *options, expected=1)
                self.assertTrue(worktree.is_dir())
                self.assertEqual(list(self.out.glob("*.patch")), [])
        self.cli("clean", m["id"], "--unreviewed", "--note", "superseded by a  later run")
        meta = self.meta()
        self.assertFalse(worktree.exists())
        self.assertEqual(self.git(self.repo, "branch", "--list", "dispatch/*"), "")
        self.assertNotIn("verdict", meta)
        self.assertTrue(meta["cleaned"])
        self.assertEqual(meta["archived"]["note"], "superseded by a later run")
        self.assertFalse((self.state / "routing-log.md").exists())
        patch_file = self.out / meta["archived"]["patch"]
        self.git(self.repo, "apply", patch_file)  # the source checkout still sits on the run's base
        self.assertEqual((self.repo / "tracked").read_text(), "changed by the agent\n")
        self.assertEqual((self.repo / "new.bin").read_bytes(), bytes(range(256)))
        self.assertIn("+changed by the agent", self.cli("diff", m["id"]))
        self.assertEqual(contract.validate_run_record(meta), [])

    def test_an_unreviewed_clean_removes_nothing_when_the_patch_cannot_rebuild_the_work(self):
        m, worktree = self.changed_run("unsafe")
        module = self.dispatch["archive"].__globals__
        real = module["patch_bytes"]
        with patch.dict(module, patch_bytes=lambda meta, tree: real(meta, tree).replace(b"+changed by", b"+altered by")):
            text = self.cli("clean", m["id"], "--unreviewed", "--note", "why", expected=1)
        self.assertIn("nothing removed", text)
        self.assertTrue(worktree.is_dir())
        self.assertEqual((worktree / "tracked").read_text(), "changed by the agent\n")
        self.assertEqual(list(self.out.glob("*.patch")), [])
        self.assertNotIn("cleaned", self.meta())
        self.assertIn("dispatch/", self.git(self.repo, "branch", "--list", "dispatch/*"))

    def test_an_unreviewed_clean_of_an_untouched_run_saves_no_patch_and_refuses_a_reviewed_one(self):
        m = self.start("claude", name="empty")
        self.cli("clean", m["id"], "--unreviewed", "--note", "report only")
        self.assertIsNone(self.meta()["archived"]["patch"])
        self.assertEqual(list(self.out.glob("*.patch")), [])
        m = self.start("claude", name="reviewed")
        self.cli("clean", m["id"], "--verdict", "pass", "--note", "ok")
        self.assertIn("already has a verdict", self.cli("clean", m["id"], "--unreviewed", "--note", "why", expected=1))

    def test_clean_env_and_conflicts(self):
        for opts in [("--full-access",), ("--test-needs", "host")]:
            self.assertIn("--clean-env", self.refused("--repo", self.repo, "--clean-env", *opts))
        os.environ["UNRELATED_SECRET"] = "hidden"
        agent = self.root / "bin/claude"
        agent.write_text("#!/bin/sh\nenv > seen\necho '{\"type\":\"result\",\"result\":\"ok\"}'\n")
        m = self.start("claude", "--clean-env")
        seen = (Path(m["worktree"]) / "seen").read_text()
        self.assertIn("AGENT_DISPATCH_RUN=" + m["id"], seen)
        self.assertIn("HOME=" + str(self.root), seen)
        self.assertNotIn("UNRELATED_SECRET", seen)

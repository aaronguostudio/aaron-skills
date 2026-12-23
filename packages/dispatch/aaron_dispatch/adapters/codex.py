"""Codex CLI, headless (`codex exec`), with the tokens and weekly quota each round used."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import Adapter, Round, access, register
from ..metrics import USAGE_TOKENS, token_count
from ..state import json_events, toml_setting

# Codex has no default model here: each run names a tier for its piece. Sol costs less of Codex's weekly
# quota; Astra is its strongest. Each run records the tokens and quota it used, so a tier's rework can be
# weighed against them. Effort stays a per-piece choice: without --effort Codex uses
# model_reasoning_effort from ~/.codex/config.toml.
CODEX_TIERS = {"sol": "gpt-6.2-sol", "astra": "gpt-6.3-astra"}
CODEX_TIER_HELP = (f"--model sol ({CODEX_TIERS['sol']}, less quota: mechanical edits, batch edits, implementing a "
                   f"written plan, test-and-fix loops, first drafts) or --model astra ({CODEX_TIERS['astra']}, its "
                   "strongest: hard design, debugging, review, work whose rework would cost more than the quota "
                   "saved); any other Codex model slug also works")


def codex_thread_id(events: Path) -> str | None:
    for line in events.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "thread.started":
            return event.get("thread_id")
    return None


def codex_errors(events: Path) -> list[str]:
    found: list[str] = []
    for line in events.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = None
        if event.get("type") == "error":
            message = event.get("message")
        elif event.get("type") == "turn.failed":
            message = (event.get("error") or {}).get("message")
        if message and message not in found:
            found.append(message)
    return found


def codex_quota_now() -> tuple[float | None, int | None]:
    """Codex's weekly quota as its newest session log last reported it: (percent used, when the window
    resets). Codex writes it into every token_count event of ~/.codex/sessions; (None, None) when none does."""
    days = sorted((Path.home() / ".codex" / "sessions").glob("*/*/*"))[-3:]
    logs = sorted((f for day in days for f in day.glob("rollout-*.jsonl")),
                  key=lambda f: f.stat().st_mtime, reverse=True)
    for log in logs[:20]:
        last = None
        for line in log.read_text(errors="replace").splitlines():
            if '"rate_limits"' not in line:
                continue
            try:
                payload = json.loads(line).get("payload") or {}
            except (json.JSONDecodeError, AttributeError):
                continue
            primary = (payload.get("rate_limits") or {}).get("primary") if isinstance(payload, dict) else None
            if isinstance(primary, dict) and isinstance(primary.get("used_percent"), (int, float)):
                last = (float(primary["used_percent"]), primary.get("resets_at"))
        if last:
            return last
    return None, None


def codex_usage(events: Path, before: tuple[float | None, int | None]) -> dict:
    """The tokens a Codex round's turns reported, and its weekly quota before and after the round. Other
    Codex sessions running meanwhile also move the quota; the tokens are this round's alone."""
    usage = dict.fromkeys(USAGE_TOKENS, 0)
    for event in json_events(events) if events.exists() else []:
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            for key in USAGE_TOKENS:
                if isinstance(event["usage"].get(key), int):
                    usage[key] += event["usage"][key]
    after, resets = codex_quota_now()
    reset = before[0] is not None and after is not None and before[1] != resets
    return {**usage, "quota_before": before[0], "quota_after": after, "quota_resets_at": resets,
            "quota_reset": reset}


class Codex(Adapter):
    name = "codex"
    model_help = f"required for codex: {CODEX_TIER_HELP}"

    def prepare(self, args) -> None:
        if not args.model:
            sys.exit(f"agent-dispatch: codex needs a model chosen for this piece: {CODEX_TIER_HELP}. "
                     "Say why in --why; the routing log records the tokens and quota each run used.")
        args.model = CODEX_TIERS.get(args.model, args.model)

    def profile(self, meta: dict) -> str:
        host, network = access(meta)
        if host:
            return "danger-full-access"
        return "workspace-network" if network else "workspace-write"

    def begin(self, rnd: Round) -> None:
        rnd.quota_before = codex_quota_now()

    def command(self, rnd: Round) -> tuple[list[str], str | None]:
        meta = rnd.meta
        profile = meta.get("test_environment") or self.profile(meta)
        mode = "workspace-write" if profile == "workspace-network" else profile
        cmd = ["codex", "exec"]
        if rnd.session:
            cmd += ["resume", rnd.session, "-c", f'sandbox_mode="{mode}"']
        else:
            cmd += ["-C", meta["worktree"], "-s", mode]
        cmd += ["--json", "-o", str(rnd.final), "--skip-git-repo-check", "-m", meta["model"]]
        if meta.get("effort"):
            cmd += ["-c", f'model_reasoning_effort="{meta["effort"]}"']
        if profile == "workspace-network":
            cmd += ["-c", "sandbox_workspace_write.network_access=true"]
        return cmd + ["-"], rnd.prompt.read_text()

    def finalize(self, rnd: Round, code: int | None) -> tuple[list[str], str | None]:
        usage = rnd.record["usage"] = codex_usage(rnd.events, rnd.quota_before)
        quota = (f"weekly quota {usage['quota_before']:g}% -> {usage['quota_after']:g}%"
                 + (" (the window reset)" if usage["quota_reset"] else "")
                 if usage["quota_before"] is not None and usage["quota_after"] is not None else "weekly quota not read")
        rnd.notes.append(f"used {token_count(usage['input_tokens'])} tokens in ({token_count(usage['cached_input_tokens'])} "
                         f"cached), {token_count(usage['output_tokens'])} out; {quota}")
        if usage["quota_after"] is not None:
            rnd.record["limits"] = {"weekly": {
                "used": usage["quota_after"] / 100, "resets_at": usage["quota_resets_at"],
                "status": "rejected" if usage["quota_after"] >= 100 else "allowed"}}
        return codex_errors(rnd.events), codex_thread_id(rnd.events)

    def session(self, events: Path) -> str | None:
        return codex_thread_id(events)

    def said(self, events: Path) -> list[str]:
        return [item["text"].strip() for item in
                (event.get("item") or {} for event in json_events(events) if event.get("type") == "item.completed")
                if item.get("type") == "agent_message" and (item.get("text") or "").strip()]

    def tool_names(self, item: dict) -> list:
        if item.get("type") != "item.started":
            return []
        return [(item.get("item") or {}).get("type") or "?"]

    def effort(self, model: str | None) -> tuple[str | None, str]:
        effort = toml_setting(Path.home() / ".codex" / "config.toml", "model_reasoning_effort")
        return (effort, "~/.codex/config.toml") if effort else (None, "cli default, not reported")


register(Codex())

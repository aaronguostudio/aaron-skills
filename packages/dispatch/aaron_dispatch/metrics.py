"""What a run cost and how it went: elapsed time, rework, tokens, and the routing-log line."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import adapters
from .checks import suffix as checks_suffix
from .state import ROUTING_LOG, orchestrator, stamp_delta

# The token counts a round's `usage` record holds, when its adapter reports one.
USAGE_TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")


def token_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1e6:.1f}M"
    if n >= 10_000:
        return f"{n / 1e3:.0f}k"
    return f"{n / 1e3:.1f}k" if n >= 1000 else str(n)


def round_usages(meta: dict) -> list[dict]:
    rounds = [meta.get("usage")] + [f.get("usage") for f in meta.get("followups") or [] if isinstance(f, dict)]
    return [u for u in rounds if isinstance(u, dict)]


def quota_points(usage: dict) -> float | None:
    """Quota points a round used, or None when a reading is missing, the window reset or it went down."""
    before, after = usage.get("quota_before"), usage.get("quota_after")
    if usage.get("quota_reset") or before is None or after is None or after < before:
        return None
    return after - before


def usage_suffix(meta: dict) -> str:
    rounds = round_usages(meta)
    if not rounds:
        return ""
    total = {key: sum(u.get(key) or 0 for u in rounds) for key in USAGE_TOKENS}
    text = (f", tokens_in={token_count(total['input_tokens'])}, cached={token_count(total['cached_input_tokens'])}, "
            f"tokens_out={token_count(total['output_tokens'])}")
    if any(u.get("quota_reset") for u in rounds):
        return text + ", quota=reset"
    points = [quota_points(u) for u in rounds]
    return text + (f", quota=+{sum(points):g}" if None not in points else "")


def refresh_metrics(out: Path, meta: dict) -> None:
    """Persist elapsed time and rework facts. Verdict rework is included only after clean records it."""
    raw = meta.get("followups")
    followups = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    ended = meta.get("ended")
    for item in followups:
        if item.get("ended"):
            ended = item["ended"]
    fixed = bool(meta.get("fixed_by_orchestrator"))
    # A round that only resumed a cut-off one is an intervention, not a correction of the engine's work.
    corrections = sum(not item.get("clarification") and not item.get("resume") for item in followups)
    meta["metrics"] = {
        "elapsed_seconds": stamp_delta(meta.get("started"), ended),
        "interventions": len(followups) + (1 if fixed else 0),
        "rework": {
            "followup_corrections": corrections,
            "recorded": bool(corrections or fixed or meta.get("verdict") == "rework"),
        },
    }


def metrics_suffix(meta: dict) -> str:
    metrics = meta["metrics"]
    adapter = adapters.get(meta["engine"])
    measured, ran_as = adapter.log_fields(meta)
    rework = metrics["rework"]
    elapsed = metrics["elapsed_seconds"]
    delivery = metrics["delivery_seconds"]
    elapsed_label = f"{elapsed}s" if elapsed is not None else "unknown"
    delivery_label = f"{delivery}s" if delivery is not None else "unknown"
    mark = "yes" if rework["recorded"] else "no"
    return (f" | kind={meta.get('kind') or 'code'}, env={meta.get('test_environment') or adapter.profile(meta)}, "
            f"elapsed={elapsed_label}, delivery={delivery_label}, interventions={metrics['interventions']}, "
            f"rework={mark}, corrections={rework['followup_corrections']}, "
            f"supervisor_fix={bool(meta.get('fixed_by_orchestrator'))}"
            + measured + usage_suffix(meta) + settings_suffix(meta) + ran_as + checks_suffix(meta)
            + (f", continues={meta['continues_run']}" if meta.get("continues_run") else ""))


def settings_values(settings: dict) -> tuple[str, str]:
    """Model and effort as the log shows them: a value, or which default stood in for one."""
    effort = settings.get("effort") or ("n/a" if settings.get("effort_source") == "not applicable" else "cli-default")
    return settings.get("model") or "cli-default", effort


def settings_label(settings: dict) -> str:
    model, effort = settings_values(settings)
    return (f"model={model} ({settings.get('model_source')}), "
            f"effort={effort} ({settings.get('effort_source')})")


def settings_suffix(meta: dict) -> str:
    """`, model=…, effort=…` over every round; a follow-up that ran with other settings shows as a→b."""
    rounds = [meta.get("ran_with")] + [f.get("ran_with") for f in meta.get("followups") or [] if isinstance(f, dict)]
    seen: dict[str, list[str]] = {"model": [], "effort": []}
    for settings in rounds:
        if isinstance(settings, dict):
            for key, value in zip(("model", "effort"), settings_values(settings)):
                if value not in seen[key]:
                    seen[key].append(value)
    if not seen["model"]:
        return ""
    return f", model={'→'.join(seen['model'])}, effort={'→'.join(seen['effort'])}"


def log_verdict(meta: dict, verdict: str, note: str) -> None:
    task = meta.get("task") or meta["id"].split("-", 2)[-1]
    note = " ".join(note.split()).replace("|", "/")
    who = meta.get("orchestrator") or orchestrator()
    why = " | why: " + meta["why"].replace("|", "/") if meta.get("why") else ""
    with ROUTING_LOG.open("a") as log:
        log.write(f"{dt.date.today():%Y-%m-%d} | {who}→{meta['engine']} | {task} | "
                  f"{verdict} | {note} ({meta['id']}){metrics_suffix(meta)}{why}\n")

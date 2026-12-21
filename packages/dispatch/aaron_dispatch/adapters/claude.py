"""Claude Code, headless (`claude -p`)."""
from __future__ import annotations

from pathlib import Path

from . import Adapter, Round, register
from ..state import json_events


def stream_finalize(events: Path, final: Path, engine: str = "claude") -> tuple[list[str], str | None]:
    """Claude Code with stream-json: system, assistant and user events, then a result event
    (result, is_error, session_id), sometimes followed by more system events. Older runs printed
    only the result object. An agent that writes the same stream reuses this under its own name."""
    items = json_events(events)
    session = next((i["session_id"] for i in items if i.get("session_id")), None)
    results = [i for i in items if i.get("type") == "result" or ("result" in i and "type" not in i)]
    if not results:
        return [f"{engine} printed no JSON result"], session
    item = results[-1]
    text = item.get("result") if isinstance(item.get("result"), str) else ""
    session = item.get("session_id") or session
    if item.get("is_error"):
        return [text.strip() or str(item.get("terminal_reason") or f"{engine} reported an error")], session
    if text.strip():
        final.write_text(text.strip() + "\n")
    return [], session


class Claude(Adapter):
    name = "claude"

    def command(self, rnd: Round) -> tuple[list[str], str | None]:
        # Claude Code has no sandbox mode of its own here, so --full-access changes nothing.
        # stream-json (needs --verbose in print mode) writes each event as it happens.
        meta = rnd.meta
        cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--dangerously-skip-permissions"]
        if rnd.session:
            cmd += ["--resume", rnd.session]
        model = meta.get("model") or self.default_model
        if model:
            cmd += ["--model", model]
        if meta.get("effort"):
            cmd += ["--effort", meta["effort"]]
        cmd += ["--disallowedTools", "Bash(git commit:*)", "Bash(git push:*)", "Bash(git remote:*)",
                "Bash(gh:*)"]
        return cmd, rnd.prompt.read_text()

    def finalize(self, rnd: Round, code: int | None) -> tuple[list[str], str | None]:
        return stream_finalize(rnd.events, rnd.final, self.name)

    def tool_names(self, item: dict) -> list:
        if item.get("type") != "assistant":
            return []
        content = (item.get("message") or {}).get("content")
        return [part.get("name") or "?" for part in content or []
                if isinstance(part, dict) and part.get("type") == "tool_use"]


register(Claude())

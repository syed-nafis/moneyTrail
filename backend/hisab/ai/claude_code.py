"""Claude Code CLI adapter, for the testing phase only.

Runs `claude -p` headless, logged in with the developer's own Claude subscription. A subscription is
for one person's use: never let this serve real users. It is refused unless HISAB_DEV_CLAUDE_CODE=1,
and the settings screen labels it as dev-only.

Each call starts a CLI process (a few seconds of overhead). The reply is checked by the CLI against the
JSON schema (--json-schema) and validated again here. Images go in as content blocks over stream-json.
There is no per-call bill, so cost is recorded as unknown; tokens are still recorded.
"""
import base64
import json
import os
import shutil
import subprocess
import tempfile
import time

from pydantic import BaseModel, ValidationError

from .base import Image, LLMResult

DEFAULT_MODEL = "claude-haiku-5-5"
TIMEOUT_SECONDS = 120
ENABLE_FLAG = "HISAB_DEV_CLAUDE_CODE"


def enabled() -> bool:
    return os.environ.get(ENABLE_FLAG) == "1" and shutil.which(os.environ.get("HISAB_CLAUDE_BIN", "claude")) is not None


def command(model: str, system: str, schema: type[BaseModel]) -> list[str]:
    return [os.environ.get("HISAB_CLAUDE_BIN", "claude"), "-p",
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--safe-mode", "--strict-mcp-config",        # no CLAUDE.md, plugins, hooks or MCP servers in the prompt
            "--tools", "", "--no-session-persistence",   # no tools: the model only reads and answers
            "--model", model, "--system-prompt", system,
            "--json-schema", json.dumps(schema.model_json_schema())]


def parse_stream(stdout: str) -> dict | None:
    """The final `result` event of a stream-json run, or None."""
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "result":
            return event
    return None


class ClaudeCodeLLM:
    provider = "claude-code"

    def __init__(self, model: str | None = None, run=subprocess.run):
        self.model = model or os.environ.get("HISAB_CLAUDE_CODE_MODEL") or DEFAULT_MODEL
        self._run = run

    def extract(self, system: str, text: str | None, images: list[Image], schema: type[BaseModel]) -> LLMResult:
        content: list[dict] = [
            {"type": "image", "source": {"type": "base64", "media_type": im.mime,
                                         "data": base64.standard_b64encode(im.data).decode()}}
            for im in images]
        content.append({"type": "text", "text": text or "Read the attached image."})
        message = json.dumps({"type": "user", "message": {"role": "user", "content": content}}, ensure_ascii=False)
        started = time.perf_counter()
        ms = lambda: round((time.perf_counter() - started) * 1000)
        fail = lambda why, **kw: LLMResult(self.provider, self.model, ms=ms(), error=why[:500], **kw)
        try:
            # Run outside the repository so no project settings or CLAUDE.md are picked up.
            with tempfile.TemporaryDirectory(prefix="hisab-cc-") as cwd:
                p = self._run(command(self.model, system, schema), input=message + "\n", capture_output=True,
                              text=True, timeout=TIMEOUT_SECONDS, cwd=cwd)
        except subprocess.TimeoutExpired:
            return fail(f"claude CLI timed out after {TIMEOUT_SECONDS}s")
        except OSError as e:
            return fail(f"claude CLI could not start: {e}")
        result = parse_stream(p.stdout)
        if result is None:
            return fail(f"claude CLI exit {p.returncode}, no result: {(p.stderr or p.stdout)[-300:]}")
        u = result.get("usage") or {}
        usage = {"input_tokens": (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                 + (u.get("cache_read_input_tokens") or 0) or None,
                 "output_tokens": u.get("output_tokens")}
        if result.get("is_error") or result.get("subtype") != "success":
            return fail(f"claude CLI {result.get('subtype')}: {str(result.get('result'))[:300]}", **usage)
        output = result.get("structured_output")
        if output is None:
            return fail("claude CLI returned no structured output", **usage)
        try:
            parsed = schema.model_validate(output)
        except ValidationError as e:
            return fail(f"reply does not match the schema: {e}", **usage)
        return LLMResult(self.provider, self.model, parsed=parsed, ms=ms(), **usage)

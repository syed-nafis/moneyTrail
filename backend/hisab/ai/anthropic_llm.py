"""Anthropic Claude adapter. Model: HISAB_ANTHROPIC_MODEL (falls back to HISAB_LLM_MODEL)."""
import base64
import os
import time

from pydantic import BaseModel

from .base import Image, LLMResult

DEFAULT_MODEL = "claude-opus-5-5"
TIMEOUT_SECONDS = 60.0


class AnthropicLLM:
    provider = "anthropic"

    def __init__(self, model: str | None = None):
        self.model = model or os.environ.get("HISAB_ANTHROPIC_MODEL") or os.environ.get("HISAB_LLM_MODEL") or DEFAULT_MODEL

    def extract(self, system: str, text: str | None, images: list[Image], schema: type[BaseModel]) -> LLMResult:
        import anthropic    # imported here so the app runs without the package when another provider is used

        content: list[dict] = [
            {"type": "image", "source": {"type": "base64", "media_type": im.mime,
                                         "data": base64.standard_b64encode(im.data).decode()}}
            for im in images]
        content.append({"type": "text", "text": text or "Read the attached image."})
        started = time.perf_counter()
        ms = lambda: round((time.perf_counter() - started) * 1000)
        try:
            client = anthropic.Anthropic(timeout=TIMEOUT_SECONDS, max_retries=2)
            resp = client.messages.parse(model=self.model, max_tokens=8000, system=system,
                                         messages=[{"role": "user", "content": content}], output_format=schema)
        except anthropic.APIError as e:
            return LLMResult(self.provider, self.model, ms=ms(), error=f"{type(e).__name__}: {str(e)[:300]}")
        except Exception as e:      # schema validation of the reply, or a transport failure
            return LLMResult(self.provider, self.model, ms=ms(), error=f"{type(e).__name__}: {str(e)[:300]}")
        usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        if resp.stop_reason in ("refusal", "max_tokens") or resp.parsed_output is None:
            return LLMResult(self.provider, self.model, ms=ms(), error=f"no output (stop_reason={resp.stop_reason})", **usage)
        return LLMResult(self.provider, self.model, parsed=resp.parsed_output, ms=ms(), **usage)

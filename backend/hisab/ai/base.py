"""Provider-neutral interfaces, the provider registry, the price table and the call log."""
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel

from .. import log
from ..log import event


@dataclass
class Image:
    data: bytes
    mime: str


@dataclass
class LLMResult:
    provider: str
    model: str
    parsed: BaseModel | None = None     # validated against the requested schema, or None
    input_tokens: int | None = None
    output_tokens: int | None = None
    ms: int = 0
    error: str | None = None            # why parsed is None

    @property
    def ok(self) -> bool:
        return self.parsed is not None


@dataclass
class Transcript:
    provider: str
    model: str
    text: str | None = None
    audio_seconds: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    ms: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.text)


class LLMClient(Protocol):
    provider: str
    model: str

    def extract(self, system: str, text: str | None, images: list[Image], schema: type[BaseModel]) -> LLMResult:
        """One structured-extraction call. Never raises for provider failures: returns error instead."""


class SpeechToText(Protocol):
    provider: str
    model: str

    def transcribe(self, audio: bytes, mime: str, language: str = "bn") -> Transcript:
        """Transcribe one clip. Never raises for provider failures: returns error instead."""


# USD. LLM: (input, output) per million tokens. STT: per audio hour.
# Anthropic: published price list (2026-11). Gemini and Soniox: from public pricing pages and
# third-party summaries, not verified against an invoice. Unknown models cost NULL, never a guess.
LLM_PRICES: dict[str, tuple[str, str]] = {
    "anthropic:claude-opus-5-5": ("4.00", "20.00"),
    "anthropic:claude-sonnet-5-5": ("2.00", "10.00"),
    "anthropic:claude-haiku-5-5": ("0.10", "0.50"),
    "gemini:gemini-2.5-flash": ("0.30", "2.50"),
    "gemini:gemini-2.5-flash-lite": ("0.10", "0.40"),
}
STT_PRICES_PER_HOUR: dict[str, str] = {
    "soniox:stt-async-v6": "0.10",
}
GEMINI_AUDIO_INPUT_PER_M = {"gemini:gemini-2.5-flash": "1.00"}


def cost_usd(provider: str, model: str, input_tokens: int | None = None, output_tokens: int | None = None,
             audio_seconds: float | None = None, audio_input: bool = False) -> Decimal | None:
    key = f"{provider}:{model}"
    if key in STT_PRICES_PER_HOUR and audio_seconds is not None:
        return (Decimal(STT_PRICES_PER_HOUR[key]) * Decimal(str(audio_seconds)) / 3600).quantize(Decimal("0.000001"))
    if key in LLM_PRICES and input_tokens is not None:
        pin, pout = LLM_PRICES[key]
        if audio_input:
            if key not in GEMINI_AUDIO_INPUT_PER_M:
                return None
            pin = GEMINI_AUDIO_INPUT_PER_M[key]
        total = Decimal(pin) * input_tokens + Decimal(pout) * (output_tokens or 0)
        return (total / 1_000_000).quantize(Decimal("0.000001"))
    return None


def _has(*names: str) -> bool:
    return any(os.environ.get(n) for n in names)


def llm(name: str | None = None) -> LLMClient | None:
    """The configured LLM adapter, or None when no provider is set up or HISAB_LLM=off."""
    if os.environ.get("HISAB_LLM", "on") == "off":
        return None
    name = name or os.environ.get("HISAB_LLM_PROVIDER")
    if not name:
        name = "anthropic" if _has("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") else \
            "gemini" if _has("GEMINI_API_KEY") else None
    if name == "anthropic" and _has("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        from .anthropic_llm import AnthropicLLM
        return AnthropicLLM()
    if name == "gemini" and _has("GEMINI_API_KEY"):
        from .gemini import GeminiLLM
        return GeminiLLM()
    return None


def stt(name: str | None = None) -> SpeechToText | None:
    """The configured speech-to-text adapter, or None."""
    name = name or os.environ.get("HISAB_STT_PROVIDER")
    if not name:
        name = "soniox" if _has("SONIOX_API_KEY") else "gemini" if _has("GEMINI_API_KEY") else None
    if name == "soniox" and _has("SONIOX_API_KEY"):
        from .soniox import SonioxSTT
        return SonioxSTT()
    if name == "gemini" and _has("GEMINI_API_KEY"):
        from .gemini import GeminiSTT
        return GeminiSTT()
    return None


def record(conn, org_id, source_id, task: str, result: LLMResult | Transcript) -> None:
    """Write one row to llm_calls and one log line. Never fails the caller."""
    audio = getattr(result, "audio_seconds", None)
    cost = cost_usd(result.provider, result.model, result.input_tokens, result.output_tokens, audio,
                    audio_input=(task == "stt"))
    event(f"ai.{task}", provider=result.provider, model=result.model, ok=result.ok, ms=result.ms,
          input_tokens=result.input_tokens, output_tokens=result.output_tokens, audio_seconds=audio,
          cost_usd=cost, error=result.error, org_id=org_id, source_id=source_id)
    try:
        conn.execute(
            """INSERT INTO llm_calls (organization_id, source_id, task, provider, model, input_tokens, output_tokens,
                                      audio_seconds, cost_usd, ms, ok, error, request_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (org_id, source_id, task, result.provider, result.model, result.input_tokens, result.output_tokens,
             audio, cost, result.ms, result.ok, result.error and result.error[:1000], log.request_id.get()))
    except Exception:   # the call log must never break a capture
        event("ai.record_failed", 40, task=task, exc_info=True)

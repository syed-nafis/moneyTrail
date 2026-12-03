"""Outside AI services behind two small interfaces: LLMClient and SpeechToText.

Nothing outside this package imports a provider SDK. Pick providers with
HISAB_LLM_PROVIDER (anthropic | gemini | claude-code) and HISAB_STT_PROVIDER (soniox | gemini),
or on the Settings screen (ai_settings table), which wins over the environment.
"""
from . import settings
from .base import (LLM_PRICES, LLM_PROVIDERS, STT_PRICES_PER_HOUR, STT_PROVIDERS, Image, LLMClient, LLMResult,
                   SpeechToText, Transcript, cost_usd, llm, llm_available, record, stt, stt_available)

__all__ = ["LLM_PRICES", "LLM_PROVIDERS", "STT_PRICES_PER_HOUR", "STT_PROVIDERS", "Image", "LLMClient", "LLMResult",
           "SpeechToText", "Transcript", "cost_usd", "llm", "llm_available", "record", "settings", "stt",
           "stt_available"]

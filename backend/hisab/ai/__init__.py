"""Outside AI services behind two small interfaces: LLMClient and SpeechToText.

Nothing outside this package imports a provider SDK. Pick providers with
HISAB_LLM_PROVIDER (anthropic | gemini) and HISAB_STT_PROVIDER (soniox | gemini).
"""
from .base import Image, LLMClient, LLMResult, SpeechToText, Transcript, cost_usd, llm, record, stt

__all__ = ["Image", "LLMClient", "LLMResult", "SpeechToText", "Transcript", "cost_usd", "llm", "record", "stt"]

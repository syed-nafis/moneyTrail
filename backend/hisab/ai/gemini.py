"""Google Gemini adapter over plain HTTP (no SDK). Used for extraction, vision and speech-to-text.

Model: HISAB_GEMINI_MODEL. The reply is requested as JSON and validated here against the schema,
so a provider-side schema dialect difference cannot let a malformed draft through.
"""
import base64
import json
import os
import time

import httpx
from pydantic import BaseModel, ValidationError

from .base import Image, LLMResult, Transcript

DEFAULT_MODEL = "gemini-2.5-flash"
BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
TIMEOUT_SECONDS = 60.0


def _call(model: str, body: dict, transport: httpx.BaseTransport | None = None) -> dict:
    with httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport) as client:
        r = client.post(f"{BASE_URL}/models/{model}:generateContent", json=body,
                        headers={"x-goog-api-key": os.environ.get("GEMINI_API_KEY", "")})
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def _text(data: dict) -> str:
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _usage(data: dict) -> dict:
    u = data.get("usageMetadata") or {}
    out = (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0)
    return {"input_tokens": u.get("promptTokenCount"), "output_tokens": out or None}


def _inline(data: bytes, mime: str) -> dict:
    return {"inline_data": {"mime_type": mime, "data": base64.standard_b64encode(data).decode()}}


class GeminiLLM:
    provider = "gemini"

    def __init__(self, model: str | None = None, transport: httpx.BaseTransport | None = None):
        self.model = model or os.environ.get("HISAB_GEMINI_MODEL") or DEFAULT_MODEL
        self.transport = transport

    def extract(self, system: str, text: str | None, images: list[Image], schema: type[BaseModel]) -> LLMResult:
        instructions = (f"{system}\n\nReply with one JSON object only, matching this JSON Schema:\n"
                        f"{json.dumps(schema.model_json_schema(), ensure_ascii=False)}")
        parts = [_inline(im.data, im.mime) for im in images] + [{"text": text or "Read the attached image."}]
        body = {"system_instruction": {"parts": [{"text": instructions}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseMimeType": "application/json"}}
        started = time.perf_counter()
        ms = lambda: round((time.perf_counter() - started) * 1000)
        try:
            data = _call(self.model, body, self.transport)
        except Exception as e:
            return LLMResult(self.provider, self.model, ms=ms(), error=f"{type(e).__name__}: {str(e)[:300]}")
        usage = _usage(data)
        raw = _text(data)
        try:
            parsed = schema.model_validate_json(raw)
        except ValidationError as e:
            return LLMResult(self.provider, self.model, ms=ms(), error=f"reply did not match the schema: {str(e)[:300]}", **usage)
        return LLMResult(self.provider, self.model, parsed=parsed, ms=ms(), **usage)


STT_PROMPT = ("Transcribe this audio exactly as spoken. The speaker is a Bangladeshi shop owner talking about money. "
              "Write Bangla in Bangla script and English words as spoken. Keep every number, name and self-correction. "
              "Output only the transcript, no commentary. If there is no speech, output nothing.")


class GeminiSTT:
    provider = "gemini"

    def __init__(self, model: str | None = None, transport: httpx.BaseTransport | None = None):
        self.model = model or os.environ.get("HISAB_GEMINI_STT_MODEL") or os.environ.get("HISAB_GEMINI_MODEL") or DEFAULT_MODEL
        self.transport = transport

    def transcribe(self, audio: bytes, mime: str, language: str = "bn") -> Transcript:
        body = {"contents": [{"role": "user", "parts": [_inline(audio, mime), {"text": STT_PROMPT}]}]}
        started = time.perf_counter()
        ms = lambda: round((time.perf_counter() - started) * 1000)
        try:
            data = _call(self.model, body, self.transport)
        except Exception as e:
            return Transcript(self.provider, self.model, ms=ms(), error=f"{type(e).__name__}: {str(e)[:300]}")
        text = _text(data).strip()
        return Transcript(self.provider, self.model, text=text or None, ms=ms(),
                          error=None if text else "no speech recognised", **_usage(data))

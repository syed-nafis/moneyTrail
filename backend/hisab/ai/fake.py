"""Scripted adapters for tests and offline demos. No network."""
from pydantic import BaseModel

from .base import Image, LLMResult, Transcript


class FakeLLM:
    provider, model = "fake", "fake-1"

    def __init__(self, *replies):
        """Each reply is a schema instance, a dict to validate, or a string error."""
        self.replies = list(replies)
        self.calls: list[dict] = []

    def extract(self, system: str, text: str | None, images: list[Image], schema: type[BaseModel]) -> LLMResult:
        self.calls.append({"system": system, "text": text, "images": images, "schema": schema})
        reply = self.replies.pop(0) if self.replies else "no scripted reply"
        if isinstance(reply, str):
            return LLMResult(self.provider, self.model, error=reply, ms=1)
        parsed = reply if isinstance(reply, BaseModel) else schema.model_validate(reply)
        return LLMResult(self.provider, self.model, parsed=parsed, input_tokens=1000, output_tokens=200, ms=1)


class FakeSTT:
    provider, model = "fake", "fake-stt"

    def __init__(self, text: str | None, error: str | None = None):
        self.text, self.error = text, error

    def transcribe(self, audio: bytes, mime: str, language: str = "bn") -> Transcript:
        return Transcript(self.provider, self.model, text=self.text, audio_seconds=5.0, ms=1, error=self.error)

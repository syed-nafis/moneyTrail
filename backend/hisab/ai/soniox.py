"""Soniox speech-to-text adapter (async file API) over plain HTTP.

Flow: upload file -> create transcription -> poll -> fetch transcript -> delete both.
Model: HISAB_SONIOX_MODEL. Endpoints follow docs.soniox.com (read 2026-11); not yet run against a live key.
"""
import os
import time

import httpx

from .base import Transcript

DEFAULT_MODEL = "stt-async-v6"
BASE_URL = "https://api.soniox.com/v1"
DONE, FAILED = {"completed"}, {"error", "failed"}
POLL_SECONDS, MAX_WAIT_SECONDS = 0.7, 90.0


class SonioxSTT:
    provider = "soniox"

    def __init__(self, model: str | None = None, transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        self.model = model or os.environ.get("HISAB_SONIOX_MODEL") or DEFAULT_MODEL
        self.transport, self.sleep = transport, sleep

    def transcribe(self, audio: bytes, mime: str, language: str = "bn") -> Transcript:
        started = time.perf_counter()
        ms = lambda: round((time.perf_counter() - started) * 1000)
        headers = {"Authorization": f"Bearer {os.environ.get('SONIOX_API_KEY', '')}"}
        file_id = job_id = None
        try:
            with httpx.Client(base_url=BASE_URL, headers=headers, timeout=60.0, transport=self.transport) as c:
                try:
                    r = c.post("/files", files={"file": ("clip", audio, mime)})
                    r.raise_for_status()
                    file_id = r.json()["id"]
                    # English hint too: shop talk mixes in English words and numbers.
                    r = c.post("/transcriptions", json={"model": self.model, "file_id": file_id,
                                                        "language_hints": [language, "en"]})
                    r.raise_for_status()
                    job = r.json()
                    job_id = job["id"]
                    waited = 0.0
                    while job.get("status") not in DONE | FAILED:
                        if waited >= MAX_WAIT_SECONDS:
                            return Transcript(self.provider, self.model, ms=ms(), error="timed out waiting for the transcript")
                        self.sleep(POLL_SECONDS)
                        waited += POLL_SECONDS
                        r = c.get(f"/transcriptions/{job_id}")
                        r.raise_for_status()
                        job = r.json()
                    seconds = job["audio_duration_ms"] / 1000 if job.get("audio_duration_ms") else None
                    if job["status"] in FAILED:
                        return Transcript(self.provider, self.model, audio_seconds=seconds, ms=ms(),
                                          error=f"{job.get('error_type')}: {job.get('error_message')}")
                    r = c.get(f"/transcriptions/{job_id}/transcript")
                    r.raise_for_status()
                    text = (r.json().get("text") or "").strip()
                    return Transcript(self.provider, self.model, text=text or None, audio_seconds=seconds, ms=ms(),
                                      error=None if text else "no speech recognised")
                finally:    # our copy on disk is the record; do not leave audio with the provider
                    for url in ([f"/transcriptions/{job_id}"] if job_id else []) + ([f"/files/{file_id}"] if file_id else []):
                        try:
                            c.delete(url)
                        except Exception:
                            pass
        except Exception as e:
            return Transcript(self.provider, self.model, ms=ms(), error=f"{type(e).__name__}: {str(e)[:300]}")

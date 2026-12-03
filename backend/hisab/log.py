"""Structured event log: one JSON object per line.

Every business and system event goes through `event()`. Output goes to stderr and,
unless HISAB_LOG_FILE is set to an empty string, to a rotating file (default logs/hisab.log).

    from .log import event
    event("draft.captured", org_id=org, draft_id=row["id"], parser="rules")

This is the operational log. The `audit_log` table stays the business record of who
changed what; the two complement each other.
"""
import contextvars
import json
import logging
import os
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = "hisab"
DEFAULT_FILE = Path(__file__).resolve().parents[2] / "logs" / "hisab.log"
# Keys whose values must never reach the log.
SECRET_KEYS = {"api_key", "authorization", "password", "token", "secret"}

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


class JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(r.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": r.levelname.lower(),
            "event": r.getMessage(),
            "logger": r.name,
        }
        if rid := request_id.get():
            out["request_id"] = rid
        out.update(getattr(r, "fields", {}))
        if r.exc_info:
            out["exc"] = self.formatException(r.exc_info)
        return json.dumps(out, default=str, ensure_ascii=False)


def setup() -> logging.Logger:
    """Configure the `hisab` logger once. Safe to call many times."""
    log = logging.getLogger(ROOT)
    if getattr(log, "_hisab_ready", False):
        return log
    log.setLevel(os.environ.get("HISAB_LOG_LEVEL", "INFO").upper())
    fmt = JsonFormatter()
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    log.addHandler(stream)
    path = os.environ.get("HISAB_LOG_FILE", str(DEFAULT_FILE))
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        file = RotatingFileHandler(path, maxBytes=10_000_000, backupCount=5, encoding="utf-8")
        file.setFormatter(fmt)
        log.addHandler(file)
    log.propagate = os.environ.get("HISAB_LOG_PROPAGATE") == "1"
    log._hisab_ready = True
    return log


def _clean(fields: dict) -> dict:
    return {k: ("[redacted]" if k.lower() in SECRET_KEYS else v) for k, v in fields.items()}


def event(name: str, level: int = logging.INFO, /, *, logger: str = ROOT, exc_info=None, **fields) -> None:
    """Log one named event with structured fields."""
    logging.getLogger(logger).log(level, name, extra={"fields": _clean(fields)}, exc_info=exc_info)


def short(text: str | None, n: int = 200) -> str | None:
    """Trim free text (transaction sentences) so log lines stay small."""
    if text is None:
        return None
    return text if len(text) <= n else text[:n] + "…"

"""AI settings: provider and model switching, spending caps, and the dev-only Claude Code adapter."""
import json
import subprocess
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from hisab import ai
from hisab.ai.claude_code import ClaudeCodeLLM
from hisab.ai.extract import Extraction
from hisab.ai.settings import SettingsError


@pytest.fixture
def settings(conn, monkeypatch):
    """Clean settings row and no recent AI calls; restored afterwards."""
    monkeypatch.setenv("HISAB_LLM", "on")
    conn.execute("UPDATE ai_settings SET llm_provider=NULL, llm_model=NULL, stt_provider=NULL, stt_model=NULL, "
                 "daily_cap_usd=NULL, monthly_cap_usd=NULL")
    conn.execute("DELETE FROM llm_calls")
    yield conn
    conn.execute("UPDATE ai_settings SET llm_provider=NULL, llm_model=NULL, stt_provider=NULL, stt_model=NULL, "
                 "daily_cap_usd=NULL, monthly_cap_usd=NULL")
    conn.execute("DELETE FROM llm_calls")


def spend(conn, usd: str, provider="anthropic"):
    conn.execute("INSERT INTO llm_calls (task, provider, model, cost_usd, ms, ok) VALUES ('extract', %s, 'm', %s, 1, true)",
                 (provider, Decimal(usd) if usd else None))


def test_saved_settings_win_over_environment(settings, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert ai.llm(conn=settings).provider == "anthropic"
    ai.settings.save(settings, {"llm_provider": "gemini", "llm_model": "gemini-2.5-flash-lite",
                                "stt_provider": "gemini", "stt_model": "gemini-2.5-flash-lite"})
    assert (ai.llm(conn=settings).provider, ai.llm(conn=settings).model) == ("gemini", "gemini-2.5-flash-lite")
    assert ai.stt(conn=settings).model == "gemini-2.5-flash-lite"
    assert ai.llm().provider == "anthropic"     # without a connection (eval, CLI) the environment decides
    ai.settings.save(settings, {"llm_provider": "off", "stt_provider": "browser"})
    assert ai.llm(conn=settings) is None and ai.stt(conn=settings) is None
    ai.settings.save(settings, {"llm_provider": None, "llm_model": None})
    assert ai.llm(conn=settings).provider == "anthropic"


def test_unavailable_providers_and_bad_caps_are_refused(settings, monkeypatch):
    monkeypatch.delenv("HISAB_DEV_CLAUDE_CODE", raising=False)
    for bad in ({"llm_provider": "anthropic"}, {"llm_provider": "claude-code"}, {"llm_provider": "nonsense"},
                {"stt_provider": "soniox"}, {"daily_cap_usd": -1}, {"monthly_cap_usd": "lots"}):
        with pytest.raises(SettingsError):
            ai.settings.save(settings, bad)


def test_spending_cap_stops_ai_calls(settings, monkeypatch, org):
    from hisab import capture
    org = org["organization"]["id"]
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    ai.settings.save(settings, {"daily_cap_usd": "0.05", "monthly_cap_usd": "1.00"})
    spend(settings, "0.03")
    spend(settings, "")                       # unknown price: not counted
    assert ai.llm(conn=settings) is not None
    spend(settings, "0.02")
    s = ai.settings.load(settings)
    assert s["cap_reached"] == "daily" and s["spend"]["today_usd"] == Decimal("0.05")
    assert s["spend"]["month_unpriced_calls"] == 1
    assert ai.llm(conn=settings) is None and ai.stt(conn=settings) is None
    # Typed notes still work with the rule parser; a photo is refused with the reason.
    assert capture.capture(settings, org, "দোকান ভাড়া ১৫ হাজার টাকা ক্যাশে দিলাম")["parser"] == "rules"
    with pytest.raises(capture.CaptureError, match="সীমা"):
        capture.capture_image(settings, org, b"\x89PNG\r\n\x1a\n" + b"0" * 100, "image/png")
    ai.settings.save(settings, {"daily_cap_usd": None})
    assert ai.llm(conn=settings) is not None


def test_settings_api(settings, monkeypatch):
    from hisab.api import app
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("DATABASE_URL", settings.info.dsn)     # the test database, never the dev one
    ai.settings.save(settings, {"llm_model": "claude-haiku-5-5"})   # left over from another provider
    with TestClient(app) as client:
        view = client.get("/api/settings/ai").json()
        names = {p["name"]: p["available"] for p in view["llm_providers"]}
        assert names["gemini"] is True and names["anthropic"] is False
        r = client.put("/api/settings/ai", json={"llm_provider": "gemini", "monthly_cap_usd": "20"})
        assert r.status_code == 200 and r.json()["active"]["llm"] == "gemini:gemini-2.5-flash"
        assert r.json()["settings"]["monthly_cap_usd"] == 20
        assert client.put("/api/settings/ai", json={"llm_provider": "anthropic"}).status_code == 400
        assert client.get("/api/health").json()["llm_model"] == "gemini:gemini-2.5-flash"
        assert client.get("/api/ai-usage/daily").status_code == 200


def fake_cli(result: dict | None, *, rc=0, seen: list | None = None):
    def run(cmd, **kw):
        if seen is not None:
            seen.append((cmd, kw))
        out = "\n".join([json.dumps({"type": "system", "subtype": "init"}),
                         *([json.dumps({"type": "result", **result})] if result else [])])
        return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="boom" if rc else "")
    return run


def test_claude_code_adapter(monkeypatch):
    reply = {"transcript": None, "transactions": [], "ignored": ["greeting"]}
    seen: list = []
    llm = ClaudeCodeLLM("claude-haiku-5-5", run=fake_cli(
        {"subtype": "success", "is_error": False, "structured_output": reply,
         "usage": {"input_tokens": 2, "cache_creation_input_tokens": 1000, "output_tokens": 40}}, seen=seen))
    r = llm.extract("system", "hello", [ai.Image(b"img", "image/png")], Extraction)
    assert r.ok and r.parsed.ignored == ["greeting"] and (r.input_tokens, r.output_tokens) == (1002, 40)
    cmd, kw = seen[0]
    assert cmd[cmd.index("--tools") + 1] == "" and "--safe-mode" in cmd and cmd[cmd.index("--model") + 1] == "claude-haiku-5-5"
    message = json.loads(kw["input"])
    assert [c["type"] for c in message["message"]["content"]] == ["image", "text"]
    assert ai.cost_usd(r.provider, r.model, r.input_tokens, r.output_tokens) is None   # subscription: no per-call price

    bad = ClaudeCodeLLM(run=fake_cli({"subtype": "success", "is_error": False, "structured_output": {"nope": 1}}))
    assert "schema" in bad.extract("s", "t", [], Extraction).error
    assert "no result" in ClaudeCodeLLM(run=fake_cli(None, rc=1)).extract("s", "t", [], Extraction).error
    assert "error_max_turns" in ClaudeCodeLLM(run=fake_cli({"subtype": "error_max_turns", "is_error": True})).extract(
        "s", "t", [], Extraction).error

    def timeout(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    assert "timed out" in ClaudeCodeLLM(run=timeout).extract("s", "t", [], Extraction).error


def test_claude_code_needs_the_dev_flag(monkeypatch):
    monkeypatch.setenv("HISAB_LLM", "on")
    monkeypatch.setenv("HISAB_CLAUDE_BIN", "sh")        # any binary on PATH
    monkeypatch.delenv("HISAB_DEV_CLAUDE_CODE", raising=False)
    assert ai.llm("claude-code") is None
    monkeypatch.setenv("HISAB_DEV_CLAUDE_CODE", "1")
    assert ai.llm("claude-code").provider == "claude-code"
    monkeypatch.setenv("HISAB_CLAUDE_BIN", "no-such-binary-hisab")
    assert ai.llm("claude-code") is None

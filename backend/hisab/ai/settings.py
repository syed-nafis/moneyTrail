"""AI settings chosen on the Settings screen: which provider and model, and spending caps.

One row for the whole installation (the AI bill is the developer's, not one shop's). An empty field
means "use the environment variable or the built-in default". Caps count only calls with a known price;
calls whose price is unknown (for example the Claude Code CLI, which runs on a subscription) are not counted.
"""
from decimal import Decimal

from ..log import event

FIELDS = ("llm_provider", "llm_model", "stt_provider", "stt_model", "daily_cap_usd", "monthly_cap_usd")


class SettingsError(ValueError):
    pass


def spend(conn) -> dict:
    """USD spent today and this calendar month (Dhaka time), with how many calls had no known price."""
    return conn.execute(
        """WITH bounds AS (
               SELECT (date_trunc('day', now() AT TIME ZONE 'Asia/Dhaka') AT TIME ZONE 'Asia/Dhaka') AS day0,
                      (date_trunc('month', now() AT TIME ZONE 'Asia/Dhaka') AT TIME ZONE 'Asia/Dhaka') AS month0)
           SELECT coalesce(sum(cost_usd) FILTER (WHERE at >= day0), 0) AS today_usd,
                  coalesce(sum(cost_usd), 0) AS month_usd,
                  count(*) FILTER (WHERE cost_usd IS NULL) AS month_unpriced_calls,
                  count(*) AS month_calls
             FROM llm_calls, bounds WHERE at >= month0""").fetchone()


def load(conn) -> dict:
    row = conn.execute(f"SELECT {', '.join(FIELDS)}, updated_at, updated_by FROM ai_settings").fetchone() or {}
    out = dict(row)
    s = spend(conn)
    out["spend"] = s
    daily, monthly = row.get("daily_cap_usd"), row.get("monthly_cap_usd")
    out["cap_reached"] = ("daily" if daily is not None and s["today_usd"] >= daily else
                          "monthly" if monthly is not None and s["month_usd"] >= monthly else None)
    return out


def save(conn, changes: dict, user: str | None = None) -> dict:
    """Validate and store new settings. Unknown or unavailable providers are refused."""
    from .base import LLM_PROVIDERS, STT_PROVIDERS, llm_available, stt_available

    values = {k: changes[k] for k in FIELDS if k in changes}
    for k in ("llm_provider", "llm_model", "stt_provider", "stt_model"):
        if k in values:
            values[k] = (values[k] or "").strip() or None
    # A model belongs to its provider: switching provider without naming a model goes back to its default.
    current = conn.execute("SELECT llm_provider, stt_provider FROM ai_settings").fetchone() or {}
    for kind in ("llm", "stt"):
        if f"{kind}_provider" in values and f"{kind}_model" not in values \
                and values[f"{kind}_provider"] != current.get(f"{kind}_provider"):
            values[f"{kind}_model"] = None
    p = values.get("llm_provider")
    if p and p != "off" and (p not in LLM_PROVIDERS or not llm_available(p)):
        raise SettingsError(f"LLM provider {p!r} is not available (unknown, no API key, or not enabled)")
    p = values.get("stt_provider")
    if p and p != "browser" and (p not in STT_PROVIDERS or not stt_available(p)):
        raise SettingsError(f"speech-to-text provider {p!r} is not available (unknown or no API key)")
    for k in ("daily_cap_usd", "monthly_cap_usd"):
        if k in values and values[k] is not None:
            try:
                values[k] = Decimal(str(values[k]))
            except Exception:
                raise SettingsError(f"{k} must be a number") from None
            if values[k] < 0 or values[k] > 100000:
                raise SettingsError(f"{k} must be between 0 and 100000")
    if values:
        before = conn.execute(f"SELECT {', '.join(FIELDS)} FROM ai_settings").fetchone()
        sets = ", ".join(f"{k} = %s" for k in values)
        conn.execute(f"UPDATE ai_settings SET {sets}, updated_at = now(), updated_by = %s",
                     (*values.values(), user))
        event("ai.settings_changed", before=before, after=values, user=user)
    return load(conn)

-- AI provider choice and spending caps, set on the Settings screen. One row for the installation.
CREATE TABLE ai_settings (
    id              boolean PRIMARY KEY DEFAULT true CHECK (id),
    llm_provider    text,              -- NULL: environment default; 'off': rule parser only
    llm_model       text,
    stt_provider    text,              -- NULL: environment default; 'browser': browser recognition only
    stt_model       text,
    daily_cap_usd   numeric(12,2) CHECK (daily_cap_usd >= 0),
    monthly_cap_usd numeric(12,2) CHECK (monthly_cap_usd >= 0),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    updated_by      text
);
INSERT INTO ai_settings DEFAULT VALUES;

CREATE INDEX llm_calls_at ON llm_calls (at);

-- Hisab AI core schema. Money is NUMERIC(18,2) BDT.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'BDT',
    fiscal_year_start_month SMALLINT NOT NULL DEFAULT 7 CHECK (fiscal_year_start_month BETWEEN 1 AND 12),
    owner_can_post BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    phone TEXT UNIQUE,
    email TEXT UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE memberships (
    organization_id UUID NOT NULL REFERENCES organizations(id),
    user_id UUID NOT NULL REFERENCES users(id),
    role TEXT NOT NULL CHECK (role IN ('owner', 'accountant', 'viewer')),
    PRIMARY KEY (organization_id, user_id)
);

CREATE TABLE accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    name_bn TEXT,
    type TEXT NOT NULL CHECK (type IN ('asset', 'liability', 'equity', 'income', 'expense')),
    parent_id UUID REFERENCES accounts(id),
    role TEXT,                -- template tag: cash, bank, bkash, sales, ar, ap, purchases, expense:rent ...
    is_group BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (organization_id, code),
    UNIQUE (organization_id, role)
);

CREATE TABLE parties (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('customer', 'supplier', 'both')),
    phone TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name)
);

CREATE TABLE fiscal_periods (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    starts_on DATE NOT NULL,
    ends_on DATE NOT NULL CHECK (ends_on >= starts_on),
    is_closed BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (organization_id, starts_on)
);

CREATE TABLE drafts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    source TEXT NOT NULL CHECK (source IN ('voice', 'text', 'manual')),
    source_text TEXT NOT NULL,
    audio_path TEXT,
    parsed JSONB NOT NULL,
    parser TEXT NOT NULL,     -- rules | llm:<model>
    confidence NUMERIC(4,3),
    status TEXT NOT NULL CHECK (status IN ('needs_clarification', 'ready_for_review', 'posted', 'rejected')),
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX drafts_queue ON drafts (organization_id, status, created_at);

CREATE SEQUENCE journal_number_seq;

CREATE TABLE journal_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    number BIGINT NOT NULL DEFAULT nextval('journal_number_seq'),
    entry_date DATE NOT NULL,
    memo TEXT,
    transaction_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'posted' CHECK (status IN ('posted')),
    source_draft_id UUID REFERENCES drafts(id),
    reverses_id UUID REFERENCES journal_entries(id),
    posted_by UUID REFERENCES users(id),
    posted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, number),
    UNIQUE (source_draft_id),           -- a draft posts at most once
    UNIQUE (reverses_id)                -- an entry is reversed at most once
);
CREATE INDEX journal_entries_date ON journal_entries (organization_id, entry_date);

CREATE TABLE journal_lines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    journal_entry_id UUID NOT NULL REFERENCES journal_entries(id),
    account_id UUID NOT NULL REFERENCES accounts(id),
    party_id UUID REFERENCES parties(id),
    debit NUMERIC(18,2) NOT NULL DEFAULT 0 CHECK (debit >= 0),
    credit NUMERIC(18,2) NOT NULL DEFAULT 0 CHECK (credit >= 0),
    memo TEXT,
    CHECK ((debit > 0) <> (credit > 0))
);
CREATE INDEX journal_lines_account ON journal_lines (account_id);
CREATE INDEX journal_lines_party ON journal_lines (party_id) WHERE party_id IS NOT NULL;

CREATE TABLE audit_log (
    id BIGSERIAL PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    actor_id UUID REFERENCES users(id),
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id UUID,
    detail JSONB,
    at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Guard 1: every journal entry balances, checked at commit.
CREATE FUNCTION check_entry_balanced() RETURNS trigger AS $$
DECLARE
    eid UUID := COALESCE(NEW.journal_entry_id, OLD.journal_entry_id);
    d NUMERIC; c NUMERIC; n INT;
BEGIN
    SELECT COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0), COUNT(*)
      INTO d, c, n FROM journal_lines WHERE journal_entry_id = eid;
    IF n < 2 OR d <> c OR d = 0 THEN
        RAISE EXCEPTION 'journal entry % unbalanced (debit %, credit %, lines %)', eid, d, c, n;
    END IF;
    RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER journal_lines_balanced
    AFTER INSERT ON journal_lines
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_entry_balanced();

-- Guard 2: posted entries and their lines are immutable. Corrections are reversals.
CREATE FUNCTION forbid_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'posted journal data is immutable; post a reversal instead';
END $$ LANGUAGE plpgsql;

CREATE TRIGGER journal_entries_immutable BEFORE UPDATE OR DELETE ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER journal_lines_immutable BEFORE UPDATE OR DELETE ON journal_lines
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

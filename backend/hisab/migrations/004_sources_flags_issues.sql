-- Evidence, AI call log, issue log, and extra ledger guards.

-- Original input of every capture: the voice clip, the receipt photo, or the typed text.
-- One source can produce many drafts (one per transaction found in it).
CREATE TABLE sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    kind TEXT NOT NULL CHECK (kind IN ('voice', 'image', 'text', 'report')),
    file_path TEXT,                 -- relative to the storage root; NULL for typed text
    sha256 TEXT,
    mime TEXT,
    bytes INTEGER,
    text TEXT,                      -- what the user typed (kind = text)
    transcript TEXT,                -- speech-to-text output, or what the model read off the image
    transcript_by TEXT,             -- provider:model that produced the transcript, or 'browser'
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX sources_org ON sources (organization_id, created_at);
CREATE INDEX sources_sha ON sources (organization_id, sha256) WHERE sha256 IS NOT NULL;

-- Evidence is never deleted or rewritten. The transcript may be filled in once.
CREATE FUNCTION sources_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sources are evidence and cannot be deleted';
    END IF;
    IF OLD.transcript IS NOT NULL AND NEW.transcript IS DISTINCT FROM OLD.transcript THEN
        RAISE EXCEPTION 'a source transcript cannot be changed once set';
    END IF;
    IF (NEW.organization_id, NEW.kind, NEW.file_path, NEW.sha256, NEW.mime, NEW.bytes, NEW.text, NEW.created_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.organization_id, OLD.kind, OLD.file_path, OLD.sha256, OLD.mime, OLD.bytes, OLD.text, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'sources are evidence and cannot be changed';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER sources_immutable BEFORE UPDATE OR DELETE ON sources
    FOR EACH ROW EXECUTE FUNCTION sources_guard();

-- Drafts: link to the source, position within it, and the untouched first proposal.
ALTER TABLE drafts ADD COLUMN source_id UUID REFERENCES sources(id);
ALTER TABLE drafts ADD COLUMN segment_index INTEGER NOT NULL DEFAULT 0;
ALTER TABLE drafts ADD COLUMN proposal JSONB;
ALTER TABLE drafts DROP CONSTRAINT drafts_source_check;
ALTER TABLE drafts ADD CONSTRAINT drafts_source_check CHECK (source IN ('voice', 'text', 'manual', 'image'));
CREATE INDEX drafts_source ON drafts (source_id);

CREATE FUNCTION drafts_guard() RETURNS trigger AS $$
BEGIN
    IF (NEW.proposal, NEW.source_id, NEW.source_text, NEW.segment_index, NEW.organization_id)
       IS DISTINCT FROM (OLD.proposal, OLD.source_id, OLD.source_text, OLD.segment_index, OLD.organization_id) THEN
        RAISE EXCEPTION 'the original proposal and source of a draft cannot be changed';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER drafts_origin_immutable BEFORE UPDATE ON drafts
    FOR EACH ROW EXECUTE FUNCTION drafts_guard();

-- Every call to an outside AI service, for cost and latency comparison between providers.
CREATE TABLE llm_calls (
    id BIGSERIAL PRIMARY KEY,
    organization_id UUID REFERENCES organizations(id),
    source_id UUID REFERENCES sources(id),
    task TEXT NOT NULL CHECK (task IN ('stt', 'extract', 'vision')),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    audio_seconds NUMERIC(10,2),
    cost_usd NUMERIC(12,6),         -- estimate from the price table; NULL when the price is unknown
    ms INTEGER,
    ok BOOLEAN NOT NULL,
    error TEXT,
    request_id TEXT,
    at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX llm_calls_org ON llm_calls (organization_id, at);

-- Problems to diagnose: reported by a user (typed or spoken) or raised by the system.
CREATE TABLE issues (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID REFERENCES organizations(id),
    kind TEXT NOT NULL CHECK (kind IN ('user_report', 'system_error')),
    stage TEXT NOT NULL,            -- stt | extract | vision | capture | post | http | ui | other
    message TEXT NOT NULL,
    report_source_id UUID REFERENCES sources(id),   -- the voice clip of a spoken report
    source_id UUID REFERENCES sources(id),          -- the capture the problem is about
    draft_id UUID REFERENCES drafts(id),
    entry_id UUID REFERENCES journal_entries(id),
    context JSONB NOT NULL DEFAULT '{}',            -- snapshot taken when the issue was logged
    request_id TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    resolution TEXT,
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ
);
CREATE INDEX issues_open ON issues (status, created_at);

-- Guard 3: an entry cannot exist without lines (the balance trigger only fires on line inserts,
-- so it never sees an entry that has none).
CREATE FUNCTION check_entry_has_lines() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM journal_lines WHERE journal_entry_id = NEW.id) THEN
        RAISE EXCEPTION 'journal entry % has no lines', NEW.id;
    END IF;
    RETURN NULL;
END $$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER journal_entries_have_lines
    AFTER INSERT ON journal_entries
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_entry_has_lines();

-- Guard 4: a line's account and party belong to the entry's organization.
CREATE FUNCTION check_line_org() RETURNS trigger AS $$
DECLARE
    org UUID;
BEGIN
    SELECT organization_id INTO org FROM journal_entries WHERE id = NEW.journal_entry_id;
    IF (SELECT organization_id FROM accounts WHERE id = NEW.account_id) IS DISTINCT FROM org THEN
        RAISE EXCEPTION 'journal line account belongs to another organization';
    END IF;
    IF NEW.party_id IS NOT NULL
       AND (SELECT organization_id FROM parties WHERE id = NEW.party_id) IS DISTINCT FROM org THEN
        RAISE EXCEPTION 'journal line party belongs to another organization';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER journal_lines_same_org BEFORE INSERT ON journal_lines
    FOR EACH ROW EXECUTE FUNCTION check_line_org();

-- Guard 5: a reversal is dated on or after the entry it reverses.
CREATE FUNCTION check_reversal_date() RETURNS trigger AS $$
BEGIN
    IF NEW.reverses_id IS NOT NULL
       AND NEW.entry_date < (SELECT entry_date FROM journal_entries WHERE id = NEW.reverses_id) THEN
        RAISE EXCEPTION 'a reversal cannot be dated before the entry it reverses';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER journal_entries_reversal_date BEFORE INSERT ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION check_reversal_date();

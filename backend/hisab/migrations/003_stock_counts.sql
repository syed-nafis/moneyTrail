-- Every physical stock count, including ones that matched the books (and so posted no entry).
CREATE TABLE stock_counts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    counted_on DATE NOT NULL,
    value NUMERIC(18,2) NOT NULL CHECK (value >= 0),
    book_value NUMERIC(18,2) NOT NULL,
    journal_entry_id UUID REFERENCES journal_entries(id),
    counted_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX stock_counts_org ON stock_counts (organization_id, counted_on);

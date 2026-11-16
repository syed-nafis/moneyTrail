-- Accounts for returns, discounts, fixed assets, depreciation, interest and periodic stock,
-- added to every existing organization. New organizations get them from coa.TEMPLATE.
INSERT INTO accounts (organization_id, code, name, name_bn, type, role, parent_id)
SELECT o.id, v.code, v.name, v.name_bn, v.type, v.role,
       (SELECT id FROM accounts p WHERE p.organization_id = o.id AND p.code = v.parent)
  FROM organizations o
 CROSS JOIN (VALUES
    ('1600', 'Furniture & Equipment', 'আসবাব ও যন্ত্রপাতি', 'asset', 'fixed_assets', '1000'),
    ('1690', 'Accumulated Depreciation', 'পুঞ্জীভূত অবচয়', 'asset', 'accum_depreciation', '1000'),
    ('4150', 'Sales Returns', 'বিক্রয় ফেরত', 'income', 'sales_returns', '4000'),
    ('4950', 'Discount Received', 'প্রাপ্ত ছাড়', 'income', 'discount_received', '4000'),
    ('5100', 'Purchase Returns', 'ক্রয় ফেরত', 'expense', 'purchase_returns', NULL),
    ('5200', 'Stock Adjustment', 'মজুদ সমন্বয়', 'expense', 'stock_adjustment', NULL),
    ('6850', 'Interest Expense', 'সুদ খরচ', 'expense', 'expense:interest', '6000'),
    ('6860', 'Discount Allowed', 'প্রদত্ত ছাড়', 'expense', 'discount_allowed', '6000'),
    ('6950', 'Depreciation', 'অবচয়', 'expense', 'depreciation', '6000')
 ) AS v(code, name, name_bn, type, role, parent)
 WHERE NOT EXISTS (SELECT 1 FROM accounts a WHERE a.organization_id = o.id AND (a.code = v.code OR a.role = v.role));

UPDATE accounts SET name = 'Purchases', name_bn = 'ক্রয়' WHERE role = 'purchases' AND name = 'Purchases (COGS)';

-- Year-end close: which entry closed the period, and when.
ALTER TABLE fiscal_periods ADD COLUMN closed_at TIMESTAMPTZ;
ALTER TABLE fiscal_periods ADD COLUMN closing_entry_id UUID REFERENCES journal_entries(id);

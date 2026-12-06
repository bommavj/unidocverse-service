-- V77: Commission tables get their own tenant column.
-- V73 scoped them through document_id (statements) and policy_id (line items), but uploads
-- never set document_id and lines have no policy until reconciled, so a tenant could not see
-- its own statement or lines and reconciliation always found nothing. Each row now carries the
-- tenant of the request that wrote it.

ALTER TABLE commission_statements
    ADD COLUMN IF NOT EXISTS tenant_id UUID DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;
ALTER TABLE commission_line_items
    ADD COLUMN IF NOT EXISTS tenant_id UUID DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;
ALTER TABLE commission_reconciliation_runs
    ADD COLUMN IF NOT EXISTS tenant_id UUID DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;

-- Existing rows: take the tenant from what they were linked to
UPDATE commission_statements s SET tenant_id = d.tenant_id
  FROM documents d WHERE s.tenant_id IS NULL AND d.id::text = s.document_id::text;
UPDATE commission_line_items l SET tenant_id = p.tenant_id
  FROM policies p WHERE l.tenant_id IS NULL AND p.id::text = l.policy_id::text;
UPDATE commission_line_items l SET tenant_id = s.tenant_id
  FROM commission_statements s WHERE l.tenant_id IS NULL AND s.id::text = l.statement_id::text;
UPDATE commission_reconciliation_runs r SET tenant_id = s.tenant_id
  FROM commission_statements s WHERE r.tenant_id IS NULL AND s.id::text = r.statement_id::text;

CREATE INDEX IF NOT EXISTS idx_commission_statements_tenant ON commission_statements (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_commission_line_items_stmt ON commission_line_items (tenant_id, statement_id);

SELECT udv_apply_tenant_policy('commission_statements', 'udv_tenant_ok(tenant_id::text)');
SELECT udv_apply_tenant_policy('commission_line_items', 'udv_tenant_ok(tenant_id::text)');
SELECT udv_apply_tenant_policy('commission_reconciliation_runs', 'udv_tenant_ok(tenant_id::text)');

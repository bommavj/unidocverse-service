-- V78: Settings are per organisation.
-- The table held key/value rows with UNIQUE(key), so every organisation shared one SMTP account,
-- and a second unique index on tenant_id allowed one row per organisation. The Agency Settings
-- save wrote rows without a tenant, which the row-level security policy rejects: email could not
-- be configured at all. Rows are now unique per (tenant_id, key) and take the request's tenant.

DROP INDEX IF EXISTS idx_settings_tenant_unique;
ALTER TABLE settings DROP CONSTRAINT IF EXISTS settings_key_key;
DROP INDEX IF EXISTS settings_key_key;
CREATE UNIQUE INDEX IF NOT EXISTS idx_settings_tenant_key ON settings (tenant_id, key);
ALTER TABLE settings
    ALTER COLUMN tenant_id SET DEFAULT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;

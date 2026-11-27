-- V76: Long-term memory for the ReAct agent.
-- The harvest step writes what a finished run learned (outcome, failed tools); the next run in
-- the same organisation and sector reads the newest facts back into its prompt.

CREATE TABLE IF NOT EXISTS agent_memory (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL,
    sector         TEXT NOT NULL,
    task_name      TEXT,
    kind           TEXT NOT NULL DEFAULT 'outcome',   -- outcome | tool_error | rejection
    fact           TEXT NOT NULL,
    source_run_id  UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    created_at     TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agent_memory_scope
    ON agent_memory (tenant_id, sector, created_at DESC);

SELECT udv_apply_tenant_policy('agent_memory', 'udv_tenant_ok(tenant_id::text)');

-- Fact table + transactional outbox + idempotency keys.
-- jobs and outbox rows for one POST /jobs are written in ONE transaction
-- (see app.create_job), so a fact can never exist without its event,
-- and an event can never be published before its fact is committed.

CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    topic       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'ACCEPTED', -- ACCEPTED | DONE | FAILED
    result      TEXT,
    completed_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS outbox (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    aggregate_id TEXT NOT NULL,
    event_type   TEXT NOT NULL,          -- JobAccepted | JobCompleted | ...
    payload      JSONB NOT NULL,
    attempts     INT NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ             -- NULL = relay has not marked it yet
);

CREATE INDEX IF NOT EXISTS outbox_unpublished_idx
    ON outbox (created_at) WHERE published_at IS NULL;

CREATE TABLE IF NOT EXISTS processed_events (
    event_id     TEXT PRIMARY KEY,       -- idempotency key
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

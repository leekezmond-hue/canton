-- 002_idempotency_keys.sql
-- Stored results of state-changing requests, so that a retried request gets
-- the first answer again instead of a second ledger command (F5).
--
-- The table follows the in-memory store in backend/main.py, which it is meant
-- to replace (#51): one record per party and Idempotency-Key, holding a
-- fingerprint of the request and the response that was returned. The backend
-- stores a record only after the ledger result is known, and only for
-- requests that succeeded, so a failed request can be retried with the same
-- key. Until #51 the backend neither reads nor writes this table.

BEGIN;

CREATE TABLE idempotency_keys (
    party            TEXT NOT NULL,       -- full Canton party id of the caller, e.g. BankA::1220...
    idempotency_key  TEXT NOT NULL,       -- the Idempotency-Key header as sent
    action           TEXT NOT NULL,
    trade_id         TEXT,                -- trade the request created or acted on; no foreign key, as in audit_events
    request_hash     TEXT NOT NULL,       -- SHA-256 (hex) of the request fingerprint built by signature() in backend/main.py: action, trade id and body
    command_id       TEXT NOT NULL,       -- Canton commandId used for the request; matches transaction_log.command_id
    http_status      SMALLINT NOT NULL,   -- status of the stored response
    response         JSONB NOT NULL,      -- body returned the first time; a replay returns it with replayed set to true
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- The backend keys its store by party and key, so two banks can use the same key.
    CONSTRAINT idempotency_keys_pkey PRIMARY KEY (party, idempotency_key),
    -- The backend refuses a missing key or one longer than 255 characters (400 E_DUPLICATE_REQUEST).
    CONSTRAINT idempotency_keys_key_length
        CHECK (char_length(idempotency_key) BETWEEN 1 AND 255),
    CONSTRAINT idempotency_keys_action_check
        CHECK (action IN ('PROPOSE', 'APPROVE', 'REJECT', 'WITHDRAW')),
    CONSTRAINT idempotency_keys_request_hash_format
        CHECK (request_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT idempotency_keys_http_status_range
        CHECK (http_status BETWEEN 100 AND 599)
);

-- A stored result must not change, or a replay could return a different
-- answer from the first one. DELETE stays allowed, so old keys can be
-- cleared, and so does TRUNCATE, for the reset scripts.
CREATE FUNCTION idempotency_keys_write_once() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the result for idempotency key % of % is already stored and cannot change',
        OLD.idempotency_key, OLD.party
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

CREATE TRIGGER idempotency_keys_no_update
    BEFORE UPDATE ON idempotency_keys
    FOR EACH ROW EXECUTE FUNCTION idempotency_keys_write_once();

COMMIT;

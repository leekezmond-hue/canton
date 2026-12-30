-- 005_idempotency_processing.sql
-- Add durable reservation, completion and recovery state to idempotency keys.
-- Migration 002 is already merged and remains unchanged.

BEGIN;

ALTER TABLE idempotency_keys
    ADD COLUMN processing_state TEXT NOT NULL DEFAULT 'COMPLETED',
    ADD COLUMN processing_owner TEXT,
    ADD COLUMN lease_expires_at TIMESTAMPTZ,
    ADD COLUMN updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN error_code TEXT;

ALTER TABLE idempotency_keys
    ALTER COLUMN http_status DROP NOT NULL,
    ALTER COLUMN response DROP NOT NULL;

ALTER TABLE idempotency_keys
    ADD CONSTRAINT idempotency_keys_processing_state_check
        CHECK (processing_state IN ('PROCESSING', 'COMPLETED', 'FAILED', 'UNCERTAIN')),
    ADD CONSTRAINT idempotency_keys_processing_fields_check
        CHECK (
            (processing_state = 'PROCESSING' AND response IS NULL AND http_status IS NULL)
            OR (processing_state = 'UNCERTAIN' AND response IS NULL AND http_status IS NULL)
            OR (processing_state = 'COMPLETED' AND response IS NOT NULL AND http_status BETWEEN 100 AND 599 AND error_code IS NULL)
            OR (processing_state = 'FAILED' AND response IS NOT NULL AND http_status BETWEEN 100 AND 599 AND error_code ~ '^E_[A-Z_]+$')
        );

DROP TRIGGER idempotency_keys_no_update ON idempotency_keys;
DROP FUNCTION idempotency_keys_write_once();

CREATE FUNCTION idempotency_keys_validate_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.party <> NEW.party
       OR OLD.idempotency_key <> NEW.idempotency_key
       OR OLD.action <> NEW.action
       OR OLD.request_hash <> NEW.request_hash
       OR OLD.command_id <> NEW.command_id
       OR OLD.created_at <> NEW.created_at THEN
        RAISE EXCEPTION 'immutable idempotency fields cannot change'
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    IF OLD.processing_state IN ('COMPLETED', 'FAILED')
       AND (NEW.processing_state <> OLD.processing_state
            OR NEW.response IS DISTINCT FROM OLD.response
            OR NEW.http_status IS DISTINCT FROM OLD.http_status
            OR NEW.error_code IS DISTINCT FROM OLD.error_code) THEN
        RAISE EXCEPTION 'completed idempotency result cannot change'
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    IF OLD.processing_state = 'UNCERTAIN'
       AND NEW.processing_state NOT IN ('UNCERTAIN', 'COMPLETED', 'FAILED') THEN
        RAISE EXCEPTION 'invalid idempotency state transition % -> %', OLD.processing_state, NEW.processing_state
            USING ERRCODE = 'check_violation';
    END IF;

    IF OLD.processing_state = 'PROCESSING'
       AND NEW.processing_state NOT IN ('PROCESSING', 'UNCERTAIN', 'COMPLETED', 'FAILED') THEN
        RAISE EXCEPTION 'invalid idempotency state transition % -> %', OLD.processing_state, NEW.processing_state
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER idempotency_keys_validate_update
    BEFORE UPDATE ON idempotency_keys
    FOR EACH ROW EXECUTE FUNCTION idempotency_keys_validate_update();

CREATE INDEX idempotency_keys_recovery_idx
    ON idempotency_keys (processing_state, lease_expires_at)
    WHERE processing_state IN ('PROCESSING', 'UNCERTAIN');

COMMIT;

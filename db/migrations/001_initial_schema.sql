-- 001_initial_schema.sql
-- Trades, the audit trail and the transaction log.
--
-- Canton is the source of truth for holdings, so no table here stores a balance.
-- The backend writes a row only after the ledger command's result is known, and
-- logs rejected commands as well as committed ones.
-- Amounts use NUMERIC(28,10), the precision of a Daml Decimal, and never floats.
-- The idempotency_keys table is added separately (Phase 2, issue #31).

BEGIN;

-- ---------------------------------------------------------------------------
-- trades: one row per proposal that committed on the ledger.
-- A proposal the ledger rejects (F6, E_ASSET_LOCKED) never gets a row here;
-- the attempt is in audit_events and transaction_log instead.
-- ---------------------------------------------------------------------------
CREATE TABLE trades (
    trade_id          TEXT PRIMARY KEY,
    seller            TEXT NOT NULL,             -- party name, e.g. BankA, taken from the bearer token
    buyer             TEXT NOT NULL,
    bond_instrument   TEXT NOT NULL,             -- MOCK-BOND
    bond_issuer       TEXT NOT NULL,             -- BondIssuer
    quantity          NUMERIC(28,10) NOT NULL,   -- bonds delivered
    cash_instrument   TEXT NOT NULL,             -- MOCK-CASH
    cash_issuer       TEXT NOT NULL,             -- CashIssuer
    price             NUMERIC(28,10) NOT NULL,   -- total cash paid for the whole quantity
    status            TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
    proposal_cid      TEXT NOT NULL,             -- TradeProposal contract id
    settle_update_id  TEXT,                      -- ledger update id of the Accept transaction
    settled_at        TIMESTAMPTZ,               -- ledger time recorded in SettlementRecord
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT trades_status_check
        CHECK (status IN ('PENDING_APPROVAL', 'SETTLED', 'REJECTED', 'WITHDRAWN')),
    CONSTRAINT trades_parties_differ CHECK (seller <> buyer),
    CONSTRAINT trades_quantity_positive CHECK (quantity > 0),
    CONSTRAINT trades_price_positive CHECK (price > 0),
    -- A settled trade has its settlement recorded, and only a settled trade does.
    CONSTRAINT trades_settled_has_record
        CHECK (status <> 'SETTLED' OR (settle_update_id IS NOT NULL AND settled_at IS NOT NULL)),
    CONSTRAINT trades_unsettled_has_no_record
        CHECK (status = 'SETTLED' OR (settle_update_id IS NULL AND settled_at IS NULL))
);

CREATE INDEX trades_status_idx ON trades (status);
CREATE INDEX trades_seller_idx ON trades (seller);
CREATE INDEX trades_buyer_idx  ON trades (buyer);

-- Keeps updated_at current and stops a closed trade from changing status.
-- The backend also returns E_TRADE_NOT_PENDING; this guards against a bug there.
CREATE FUNCTION trades_before_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'PENDING_APPROVAL' AND NEW.status IS DISTINCT FROM OLD.status THEN
        RAISE EXCEPTION 'trade % is already %, so its status cannot change to %',
            OLD.trade_id, OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

CREATE TRIGGER trades_before_update
    BEFORE UPDATE ON trades
    FOR EACH ROW EXECUTE FUNCTION trades_before_update();

-- ---------------------------------------------------------------------------
-- audit_events: one row per API request that matters for the audit trail,
-- including requests the backend refuses (F4, F5) and ones that never reach
-- the ledger. Rows are never updated or deleted.
-- trade_id has no foreign key, so a request about a trade that does not exist
-- (or a proposal the ledger rejected) can still be logged.
-- ---------------------------------------------------------------------------
CREATE TABLE audit_events (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor            TEXT NOT NULL,   -- bank from the bearer token; 'system' for setup; 'anonymous' if no valid token
    action           TEXT NOT NULL,
    trade_id         TEXT,
    outcome          TEXT NOT NULL,   -- OK or an error code such as E_UNAUTHORIZED
    http_status      SMALLINT,
    idempotency_key  TEXT,
    detail           JSONB NOT NULL DEFAULT '{}'::jsonb,   -- request summary and error message; never the bearer token

    CONSTRAINT audit_events_action_check
        CHECK (action IN ('SETUP', 'PROPOSE', 'APPROVE', 'REJECT', 'WITHDRAW', 'VIEW')),
    -- Checks the shape of the code rather than a fixed list, so a new code from
    -- the contracts is still logged instead of making the insert fail.
    CONSTRAINT audit_events_outcome_format
        CHECK (outcome ~ '^(OK|E_[A-Z_]+)$'),
    CONSTRAINT audit_events_http_status_range
        CHECK (http_status BETWEEN 100 AND 599)
);

CREATE INDEX audit_events_trade_idx ON audit_events (trade_id, at);
CREATE INDEX audit_events_actor_idx ON audit_events (actor, at);

-- The audit trail is append-only. TRUNCATE is still allowed, so the reset
-- scripts can clear the tables between demo runs.
CREATE FUNCTION audit_events_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only (% refused)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

CREATE TRIGGER audit_events_no_update_or_delete
    BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_append_only();

-- ---------------------------------------------------------------------------
-- transaction_log: one row per command submitted to the ledger, committed or
-- rejected, with the estimated network fee. This is what the research side
-- exports as CSV. Fee figures are estimates from docs/fee-assumptions.md,
-- never measurements, unless calibrated is true.
-- ---------------------------------------------------------------------------
CREATE TABLE transaction_log (
    log_id                    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recorded_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    scenario                  TEXT,            -- happy-path, insufficient-cash, F1 to F6
    trade_id                  TEXT,            -- no foreign key, for the same reason as audit_events
    step                      TEXT NOT NULL,
    acting_party              TEXT NOT NULL,
    command_id                TEXT NOT NULL,   -- Canton commandId; the request's Idempotency-Key

    -- Ledger result
    outcome                   TEXT NOT NULL,
    error_code                TEXT,
    update_id                 TEXT UNIQUE,     -- unique, so the same ledger update cannot be logged twice
    ledger_offset             BIGINT,
    created_templates         TEXT[] NOT NULL DEFAULT '{}',
    archived_templates        TEXT[] NOT NULL DEFAULT '{}',
    stakeholders              TEXT[] NOT NULL DEFAULT '{}',   -- parties that see the transaction
    notional                  NUMERIC(28,10) NOT NULL DEFAULT 0,   -- cash value moved; 0 for steps that move nothing
    payload_bytes             INTEGER,         -- size of the JSON the Ledger API returned (measured, a proxy only)

    -- Fee model inputs: the assumptions each estimate used
    assumptions_version       TEXT,            -- date of the docs/fee-assumptions.md version used, e.g. 2026-12-11
    recipients                SMALLINT,        -- participant nodes the message is delivered to
    est_message_bytes         INTEGER,         -- assumed size of the submission before the delivery surcharge
    traffic_price_usd_per_mb  NUMERIC(28,10),
    cc_price_usd              NUMERIC(28,10),
    reward_ratio              NUMERIC(5,4),    -- share of the burn returned as app rewards; 0 unless featured
    calibrated                BOOLEAN NOT NULL DEFAULT false,

    -- Fee model outputs
    est_traffic_bytes         INTEGER,
    est_billable_bytes        INTEGER,         -- traffic beyond the free base rate
    est_fee_usd               NUMERIC(28,10),
    est_cc_burned             NUMERIC(28,10),
    est_cc_rewarded           NUMERIC(28,10),
    est_net_cc                NUMERIC(28,10) GENERATED ALWAYS AS (est_cc_burned - est_cc_rewarded) STORED,

    CONSTRAINT transaction_log_step_check
        CHECK (step IN ('SETUP', 'PROPOSE', 'APPROVE', 'REJECT', 'WITHDRAW')),
    CONSTRAINT transaction_log_outcome_check
        CHECK (outcome IN ('COMMITTED', 'REJECTED')),
    CONSTRAINT transaction_log_error_code_format
        CHECK (error_code ~ '^E_[A-Z_]+$'),
    -- A rejected command carries an error code; a committed one does not.
    CONSTRAINT transaction_log_rejected_has_code
        CHECK ((outcome = 'REJECTED') = (error_code IS NOT NULL)),
    -- Only a committed command has a ledger update.
    CONSTRAINT transaction_log_committed_has_update
        CHECK (outcome <> 'COMMITTED' OR (update_id IS NOT NULL AND ledger_offset IS NOT NULL)),
    CONSTRAINT transaction_log_rejected_has_no_update
        CHECK (outcome <> 'REJECTED' OR (update_id IS NULL AND ledger_offset IS NULL)),
    CONSTRAINT transaction_log_non_negative
        CHECK (notional >= 0
               AND payload_bytes >= 0
               AND recipients >= 0
               AND est_message_bytes >= 0
               AND est_traffic_bytes >= 0
               AND est_billable_bytes >= 0
               AND est_fee_usd >= 0
               AND est_cc_burned >= 0
               AND est_cc_rewarded >= 0),
    CONSTRAINT transaction_log_billable_within_traffic
        CHECK (est_billable_bytes <= est_traffic_bytes),
    CONSTRAINT transaction_log_cc_price_positive CHECK (cc_price_usd > 0),
    CONSTRAINT transaction_log_reward_ratio_range CHECK (reward_ratio BETWEEN 0 AND 1)
);

CREATE INDEX transaction_log_trade_idx    ON transaction_log (trade_id, recorded_at);
CREATE INDEX transaction_log_recorded_idx ON transaction_log (recorded_at);
CREATE INDEX transaction_log_command_idx  ON transaction_log (command_id);

COMMIT;

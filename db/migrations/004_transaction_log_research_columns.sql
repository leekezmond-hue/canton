-- 004_transaction_log_research_columns.sql
-- Adds two columns that Dex's data spec for the research exhibit asks for
-- (team master doc, Week 1 tab) and that the ledger or the trade can fill:
--   currency         the unit of notional, so MOCK-CASH is never read as USD
--   synchronizer_id  the synchronizer that sequenced the transaction, from
--                    the synchronizerId of the Ledger API's reply
-- The spec's other fields are not added. Created and archived counts come
-- from the template arrays, and measurement_source from calibrated. The
-- sandbox has no validator traffic balances, protocol message ids or network
-- tokenomics, so those would stay empty.

BEGIN;

ALTER TABLE transaction_log
    ADD COLUMN currency        TEXT,
    ADD COLUMN synchronizer_id TEXT;

COMMENT ON COLUMN transaction_log.currency IS
    'Unit of notional, the trade''s cash instrument, e.g. MOCK-CASH; simulated, not USD';
COMMENT ON COLUMN transaction_log.synchronizer_id IS
    'synchronizerId of the committed transaction; NULL for a rejected command';

COMMIT;

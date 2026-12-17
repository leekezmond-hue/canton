-- 003_column_comments.sql
-- Describes what some columns from 001 hold, now that the backend exists
-- (PR #79). The comments in 001 were written before it: they assume bearer
-- tokens, short party names such as BankA and a SettlementRecord template.
-- 001 stays as it was, because merged migrations are never edited. These
-- comments are stored in the database, so psql's \d+ shows them.

BEGIN;

COMMENT ON COLUMN trades.seller IS
    'Full Canton party id, e.g. BankA::1220...; taken from the X-Dev-Party header until bearer tokens land (#50)';
COMMENT ON COLUMN trades.buyer IS
    'Full Canton party id, e.g. BankB::1220...';
COMMENT ON COLUMN trades.bond_issuer IS
    'Full Canton party id of the bond issuer';
COMMENT ON COLUMN trades.cash_issuer IS
    'Full Canton party id of the cash issuer';
COMMENT ON COLUMN trades.settled_at IS
    'effectiveAt of the Accept transaction; the contracts have no SettlementRecord template';
COMMENT ON COLUMN audit_events.actor IS
    'Full Canton party id of the calling bank, ''system'' for setup, or ''anonymous'' when no party was given';
COMMENT ON COLUMN transaction_log.acting_party IS
    'Full Canton party id that submitted the command';
COMMENT ON COLUMN transaction_log.command_id IS
    'Canton commandId the backend derived from the Idempotency-Key (command_id() in backend/main.py), not the key itself';

COMMIT;

# Database

PostgreSQL 16 in Docker. It holds trades, the audit trail, idempotency keys and the transaction log. It never holds balances, because the Canton ledger is the source of truth for holdings.

## Quick start

Run these from the repository root with Docker running.

1. Create your local config, then open `.env` and change `POSTGRES_PASSWORD`:

   ```bash
   cp .env.example .env
   ```

   In PowerShell: `Copy-Item .env.example .env`. Git ignores `.env`, so the password stays on your machine.

2. Start PostgreSQL. The schema in `db/migrations/` is applied the first time it starts:

   ```bash
   docker compose up -d --wait db
   ```

3. Check that the tables exist. It should list `audit_events`, `idempotency_keys`, `trades` and `transaction_log`:

   ```bash
   docker compose exec db psql -U canton -d canton -c "\dt"
   ```

The database listens on `127.0.0.1:5432`, so other machines cannot reach it. If port 5432 is already in use, set `POSTGRES_PORT` in `.env`. Stop it with `docker compose stop db`; `docker compose down -v` also deletes the data.

## Connect

```bash
docker compose exec db psql -U canton -d canton
```

The commands on this page use the default user and database name from `.env.example`.

## Tables

| Table | One row per | Notes |
| --- | --- | --- |
| `trades` | proposal that committed on the ledger | Status moves only from `PENDING_APPROVAL` to `SETTLED`, `REJECTED` or `WITHDRAWN`. A trigger refuses any other change |
| `audit_events` | API request, including refused ones | Append-only: `UPDATE` and `DELETE` are refused, `TRUNCATE` is allowed for resets |
| `transaction_log` | command submitted to the ledger, committed or rejected | Fee columns are estimates from `docs/fee-assumptions.md` unless `calibrated` is true. `notional` is the cash moved, so only a committed `APPROVE` has one, in the unit named by `currency` |
| `idempotency_keys` | party and `Idempotency-Key` that got a successful response | Write-once: `UPDATE` is refused, `DELETE` and `TRUNCATE` are allowed. The backend still keeps these records in memory until #51 |

`audit_events` and `transaction_log` have no foreign key to `trades`, so a request about a trade that does not exist, or a proposal that was refused (F6), is still logged.

Party columns hold full Canton party ids such as `BankA::1220...`, and `trades.settled_at` is the `effectiveAt` of the `Accept` transaction. The comments in `001_initial_schema.sql` were written before the backend existed and assume short names and a `SettlementRecord` template. `003_column_comments.sql` stores the corrected descriptions in the database, so `\d+ trades` shows them.

## Use from Python

`backend/db_models.py` defines a Pydantic model for each table's rows: a `New...` model for what the backend writes, and a model for the stored row with the ids and timestamps the database adds. The models repeat the simple checks from the migrations, so a bad value fails in Python with a readable message; the database stays the final guard.

`backend/db.py` opens a psycopg connection pool from `DATABASE_URL` and has one function per read or write. Each write takes an open connection, so the writes that follow one ledger result commit together or not at all:

```python
from backend.db import Database, insert_audit_event, update_trade_status
from backend.db_models import NewAuditEvent

database = Database.from_env()   # reads DATABASE_URL
with database.transaction() as conn:
    update_trade_status(conn, trade_id, "SETTLED", settle_update_id=update_id, settled_at=effective_at)
    insert_audit_event(conn, NewAuditEvent(actor=buyer, action="APPROVE", trade_id=trade_id, outcome="OK", http_status=200))
```

`DATABASE_URL` uses the values from `.env`, for example `postgresql://canton:<password>@127.0.0.1:5432/canton`. The backend does not load `.env` itself, so set the variable in the shell. The API does not use this module yet; #43 connects it.

`backend/transaction_logger.py` builds and stores the `transaction_log` row for one ledger command, with its fee estimate from `backend/fee_model.py`. Call it once the ledger's answer is known: with the reply Canton returned, or with the error code the backend returns. A timeout is not a rejection, so it gets no row.

```python
from backend.transaction_logger import LedgerCommand, log_command

command = LedgerCommand(step="APPROVE", acting_party=buyer, command_id=command_id, trade_id=trade_id,
                        cash_amount=trade.cash_amount, cash_instrument="MOCK-CASH")
with database.transaction() as conn:
    log_command(conn, command, response=reply)                  # committed: reply is what Canton returned
    # log_command(conn, command, error_code="E_INSUFFICIENT_FUNDS")   # rejected by the ledger
```

The PostgreSQL tests in `backend/tests/test_db.py` run only when `TEST_DATABASE_URL` is set. Each run creates its own schema, applies every migration to it and drops it afterwards, so pointing it at the Compose database leaves your tables and data alone:

```bash
TEST_DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/pytest -q -m database
```

## Export for the research note

`backend/export.py` writes `transaction_log` as CSV or JSON, one record per ledger command, oldest first. Run it from the repository root with `DATABASE_URL` set:

```bash
backend/.venv/bin/python -m backend.export --out transaction_log.csv           # every command, as CSV
backend/.venv/bin/python -m backend.export --format json --trade-id trade-1   # one trade, as JSON
```

- Party ids are shortened to the name before `::`, such as `BankA`, because the rest changes whenever the sandbox restarts. Other ids are kept in full.
- Amounts are exact decimal strings with 10 decimal places, never floats, and times are UTC in ISO 8601.
- In CSV, lists such as `created_templates` are joined with `;` and a missing value is an empty cell. JSON keeps lists and `null`.
- Fee columns are estimates from `docs/fee-assumptions.md` unless `calibrated` is true.

The columns follow `transaction_log`, plus `created_count` and `archived_count`. Some fields in Dex's data spec (team master doc, Week 1 tab) have other names here:

| Data spec | Export column |
| --- | --- |
| `created_count`, `archived_count` | the same, counted from `created_templates` and `archived_templates` |
| `outcome` (`COMMITTED`, `FAILED`) | `outcome` (`COMMITTED`, `REJECTED`), with the code in `error_code` |
| `recipient_count` | `recipients` |
| `sequenced_bytes` | `est_message_bytes` (assumed, not measured) |
| `traffic_units` | `est_traffic_bytes` |
| `measurement_source` | `calibrated` (`false` means estimated) |
| `extraTrafficPrice`, `amuletPrice` | `traffic_price_usd_per_mb`, `cc_price_usd` |

## Migrations

Files in `db/migrations/` run in name order, once, when the `pgdata` volume is first created. A new migration does not run on a database that already exists. If your database was created before `002`, `003` or `004` were merged, either apply the missing ones by hand, in order:

```bash
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/002_idempotency_keys.sql
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/003_column_comments.sql
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/004_transaction_log_research_columns.sql
```

or start again from an empty database, which deletes all data:

```bash
docker compose down -v
docker compose up -d db
```

Name a new file with the next number, such as `005_what_it_changes.sql`, and never edit a migration that has already been merged.

## Clear the data between demo runs

```bash
docker compose exec -T db psql -U canton -d canton -c "TRUNCATE audit_events, transaction_log, trades, idempotency_keys"
```

The seed/reset scripts in Phase 3 (#46) will replace this.

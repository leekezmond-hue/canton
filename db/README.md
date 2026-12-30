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
| `idempotency_keys` | party and `Idempotency-Key` reservation/result | Migration `005` adds validated `PROCESSING`, `COMPLETED`, `FAILED` and `UNCERTAIN` states, leases and controlled finalisation. Original party, action, key, fingerprint and command ID remain immutable. |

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

`DATABASE_URL` uses the values from `.env`, for example `postgresql://canton:<password>@127.0.0.1:5432/canton`. The backend does not load `.env` itself, so set the variable in the shell.

`backend/transaction_logger.py` builds and stores the `transaction_log` row for one ledger command, with its fee estimate from `backend/fee_model.py`. Call it once the ledger's answer is known: with the reply Canton returned, or with the error code the backend returns. A timeout is not a rejection, so it gets no row.

```python
from backend.transaction_logger import LedgerCommand, log_command

command = LedgerCommand(step="APPROVE", acting_party=buyer, command_id=command_id, trade_id=trade_id,
                        cash_amount=trade.cash_amount, cash_instrument="MOCK-CASH")
with database.transaction() as conn:
    log_command(conn, command, response=reply)                  # committed: reply is what Canton returned
    # log_command(conn, command, error_code="E_INSUFFICIENT_FUNDS")   # rejected by the ledger
```

The PostgreSQL tests in `backend/tests/test_db.py` and `backend/tests/test_api_recording.py` run only when `TEST_DATABASE_URL` is set. Each test file gets its own schema with migrations `001` through `005` applied, and the schema is dropped afterwards. While the tests run, `DATABASE_URL` is unset, so the API under test cannot write to a separate application database:

```bash
TEST_DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/pytest -q -m database
```

### Disposable PostgreSQL test instance

For a safe local run on macOS, use a separate PostgreSQL 16 cluster and
database rather than the Compose `pgdata` volume or the team's development
database. The following example uses a temporary directory, port `55432` and
database `canton_idempotency_test`:

```bash
brew install postgresql@16                 # only if it is not installed
PG_BIN="$(brew --prefix postgresql@16)/bin"
PG_ROOT="$(mktemp -d /private/tmp/canton-pg-test.XXXXXX)"
mkdir -p "$PG_ROOT/socket"
"$PG_BIN/initdb" -D "$PG_ROOT/data" --no-locale --encoding=UTF8 -A trust
"$PG_BIN/pg_ctl" -D "$PG_ROOT/data" \
  -o "-p 55432 -h 127.0.0.1 -k $PG_ROOT/socket" \
  -l "$PG_ROOT/postgres.log" start
"$PG_BIN/createdb" -h "$PG_ROOT/socket" -p 55432 canton_idempotency_test

env -u DATABASE_URL \
  TEST_DATABASE_URL="postgresql:///canton_idempotency_test?host=$PG_ROOT/socket&port=55432" \
  backend/.venv/bin/pytest -q -m database
env -u DATABASE_URL \
  TEST_DATABASE_URL="postgresql:///canton_idempotency_test?host=$PG_ROOT/socket&port=55432" \
  backend/.venv/bin/pytest -q -m 'not database and not integration'

"$PG_BIN/pg_ctl" -D "$PG_ROOT/data" stop -m fast
rm -rf "$PG_ROOT"
```

The pytest fixture creates a unique `test_<uuid>` schema for each test module,
runs migrations `001`–`005` inside that schema, and drops it during teardown.
The application `DATABASE_URL` is deliberately removed from the test process.
Do not substitute the Compose database, its `pgdata` volume or port `5432` for
this disposable configuration.

`backend/tests/test_canton_recording.py` sends the demo cases through the API to a disposable Canton sandbox and checks the rows each one records from Canton's real replies (#44 and #45): the happy path, F1, F2 both ways, F3 withdrawal, F4, F5 and F6. These tests also need the sandbox on port 7576 and the integration variables in `backend/README.md`, and are skipped without them. A timeout or a 5xx cannot be produced on demand on the sandbox, so only the fake-ledger tests in `test_api_recording.py` cover those rows.

When `TEST_DATABASE_URL` is set, the shared Canton integration fixture uses the
same disposable PostgreSQL test schema for `DATABASE_URL`; it applies
migrations `001`–`005` and drops the schema during teardown. This is the
preferred mode for the five real-Canton scenario tests and the additional
bearer-authentication test. Without PostgreSQL, run only the five standalone
scenario tests with the explicit local setting
`CANTON_MEMORY_IDEMPOTENCY_FALLBACK=true`; that fallback is not restart-safe or
multi-worker-safe and must not be used in shared deployments.

## Recording from the API

When `DATABASE_URL` is set, the API opens the database at startup and records every `POST` to `/api/trades`, `/approve`, `/reject` and `/withdraw` (and their old `/settlements` paths) once its outcome is known. `backend/recording.py` writes the rows for one request in one transaction:

| What happened | `trades` | `transaction_log` | `audit_events` |
| --- | --- | --- | --- |
| A proposal commits | New row, `PENDING_APPROVAL` | `COMMITTED` row | `OK`, 200 |
| An approval commits | `SETTLED`, with the `Accept` transaction's update id and `effectiveAt` | `COMMITTED` row with the notional | `OK`, 200 |
| A rejection or withdrawal commits | `REJECTED` or `WITHDRAWN` | `COMMITTED` row | `OK`, 200 |
| Canton refuses the command (an HTTP 4xx, such as F2 with a named cash holding that is too small) | Unchanged | `REJECTED` row with the error code and no traffic | The error code and status |
| The backend refuses before submitting (F2 and F6 through the API, F4, F5, a missing key or party) | Unchanged | None | The error code and status |
| A timeout, a lost connection or a 5xx from Canton | Unchanged | None, because the command may still have committed | `E_LEDGER_ERROR`, 502 |
| A retry with the same key finds that the command committed after all | As for a reply that arrived | `COMMITTED` row, built from the transaction in Canton's update stream | `OK`, 200, with `"reconciled": true` in `detail` |
| An identical retry with the same key (F5) | Unchanged | None | `OK`, 200, with `"replayed": true` in `detail` |

- `audit_events.actor` is the calling bank's full party id, or `anonymous` when `X-Dev-Party` is missing or names no bank. In that case `detail.devParty` keeps the header's value.
- `audit_events.detail` holds the request body, the Canton `commandId` when a command was submitted, and the error message when the request was refused.
- An approval or rejection of a trade that has no row yet, because it was proposed while recording was off, adds the row with its final status.
- A ledger update gets one `transaction_log` row. A retry that reconciles a command does not log it again when the request that submitted it already did, which happens when that request got Canton's reply but failed afterwards.
- Reads (`GET`) are not recorded, and neither are requests that fail FastAPI's own validation (the `422 {"detail": [...]}` responses).

```bash
DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

- **No `DATABASE_URL`:** the API records nothing and logs a warning at startup. Since PR #92 it also keeps its idempotency keys here, so every `POST` returns `503` without the database, unless `CANTON_MEMORY_IDEMPOTENCY_FALLBACK=true` is set for local development. Reads still work.
- **PostgreSQL unreachable at startup:** if `DATABASE_URL` is set but PostgreSQL does not accept a connection within 10 seconds, the API stops with an error rather than running without its audit trail.
- **A write fails later:** the error is logged and the API still returns the ledger's result, because the ledger is the source of truth. None of that request's rows are stored, but its idempotency result still is, because it is written in a separate savepoint of the same transaction. A retry with the same key then replays the answer instead of getting `409 E_REQUEST_IN_PROGRESS`. When storing the idempotency result fails instead, the rows are kept.
- **Sandbox restarts:** clear the tables whenever you restart the sandbox, for example with `scripts/reset_demo.sh` (see below). Otherwise a trade id reused after the restart can meet the old trade's row. If that trade was already closed, the write fails and none of that request's rows are stored.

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

`samples/transaction_log.csv` is this export from one run of every demo case. `backend/sample_run.py` makes it, labels each trade's rows with its case in `scenario` (the API leaves the column empty) and checks the rows against the ledger. `samples/README.md` explains the run.

## Migrations

Files in `db/migrations/` run in name order, once, when the `pgdata` volume is first created. A new migration does not run on a database that already exists. If your database was created before `002`, `003`, `004` or `005` were merged, either apply the missing ones by hand, in order:

```bash
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/002_idempotency_keys.sql
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/003_column_comments.sql
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/004_transaction_log_research_columns.sql
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/005_idempotency_processing.sql
```

or start again from an empty database, which deletes all data:

```bash
docker compose down -v
docker compose up -d db
```

Name a new file with the next number, such as `006_what_it_changes.sql`, and never edit a migration that has already been merged.

## Reset the demo

`scripts/reset_demo.sh` puts the ledger and the database back to the demo's starting state. Restart the sandbox first (Ctrl+C in its terminal, then the same `dpm sandbox` command), because only a restart clears its contracts and trade history. Then, from the repository root:

```bash
bash scripts/reset_demo.sh        # happy path: BankA 100 MOCK-BOND, BankB 500 MOCK-CASH
bash scripts/reset_demo.sh f2     # F2 variant: BankB starts with 400 MOCK-CASH
```

- It refuses a sandbox that has already been set up, rather than issuing a second set of starting holdings.
- It then empties `audit_events`, `transaction_log`, `trades` and `idempotency_keys` if the docker compose database is running, and runs `scripts/setup_canton.sh`.
- Setup writes the new party ids to the state file. The API reads that file on every request, so it does not need a restart.
- Last, it runs `scripts/setup_demo_auth.py --force` and prints new `BankA_TOKEN` and `BankB_TOKEN` values. The old tokens name party ids that the restarted sandbox no longer has, so the API answers them with `503`. The API reads the credentials file on every request too.
- It needs bash, curl and jq, like the setup script, and Python 3 for the tokens. It uses `backend/.venv` if it exists and otherwise `python3` or `python`; set `PYTHON` to choose another. If no Python works, it says so and exits with code 1 after the ledger and database are reset, and the tokens can be made with `python3 scripts/setup_demo_auth.py --force`.

To empty the tables without touching the ledger:

```bash
docker compose exec -T db psql -U canton -d canton -c "TRUNCATE audit_events, transaction_log, trades, idempotency_keys"
```

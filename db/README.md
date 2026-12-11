# Database

PostgreSQL 16 in Docker. It holds trades, the audit trail and the transaction log. It never holds balances, because the Canton ledger is the source of truth for holdings.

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

3. Check that the tables exist. It should list `audit_events`, `trades` and `transaction_log`:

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
| `transaction_log` | command submitted to the ledger, committed or rejected | Fee columns are estimates from `docs/fee-assumptions.md` unless `calibrated` is true |

`audit_events` and `transaction_log` have no foreign key to `trades`, so a request about a trade that does not exist, or a proposal the ledger rejected (F6), is still logged. The `idempotency_keys` table arrives in Phase 2 (#31).

## Migrations

Files in `db/migrations/` run in name order, once, when the `pgdata` volume is first created. A new migration does not run on a database that already exists. Either apply it by hand:

```bash
docker compose exec -T db psql -U canton -d canton -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/002_example.sql
```

or start again from an empty database, which deletes all data:

```bash
docker compose down -v
docker compose up -d db
```

Name a new file with the next number, such as `002_idempotency_keys.sql`, and never edit a migration that has already been merged.

## Clear the data between demo runs

```bash
docker compose exec -T db psql -U canton -d canton -c "TRUNCATE audit_events, transaction_log, trades"
```

The seed/reset scripts in Phase 3 (#46) will replace this.

# AGENTS.md: Canton settlement demo

Context for coding agents (Codex, Claude Code, Cursor, GitHub Copilot and others) and for people working in this repository. Claude Code loads this file through `CLAUDE.md`. If your assistant cannot read the repository, such as the ChatGPT app, paste or upload this file at the start of the conversation. Keep it short and current: update it in the same PR whenever a decision below changes.

Last updated: 17 Dec 2026. The timeline and task split follow the team's master plan as of 17 Dec 2026, except that submission moved from 31 Dec to 6 Jan 2027. The code facts describe `main` after PR #79.

Frontend update in the tasks #25–28 branch: the mock dashboard starts at **Ready to propose** as Bank A. A form selects a whole owned, unlocked bond holding and a total cash payment, then creates a pending trade with a reservation. `Holding.owner`, `E_WRONG_ASSET` and `E_ASSET_LOCKED` are supported. The pending list filters by party and status, with per-trade detail and refresh. Buyer approval/rejection confirmations are tied to a trade ID, preserve errors and reuse keys for uncertain retries. A separate two-proposal fixture uses whole 60- and 40-bond holdings totalling the same 100 bonds. The holdings dashboard groups exact-owned holdings by asset and issuer, shows total/available/reserved amounts with BigInt arithmetic, and exposes individual owner/contract records. Balances reload after decisions; failed reads never display zero balances. Requests use nested legs, omit seller identity and keep amounts as decimal strings. It is still mock-backed; full party-ID mapping and HTTP wiring (#41) remain separate work. See `frontend/README.md` for checks and `docs/frontend-mock-api.md` for the adapter contract.

## What this project is

A team project for the NUS Fintech Society Blockchain Club, with two halves:

- **Build (this repo):** a small mock settlement app on the Canton Network. Two banks settle a bond-for-cash trade **atomically (delivery versus payment)** using Daml contracts on a local Canton node. It uses simulated assets only; no real funds or real network.
- **Research (outside this repo):** whether institutional use of Canton creates sustainable demand, and whether that demand turns into lasting value for its token, Canton Coin (CC).

The build must show:
1. the steps between the two parties
2. where a shared network is actually needed, and where a normal database would do
3. the link between a useful workflow, network demand and token value, **including where that link is weak**

**Deliverables (due 6 Jan 2027):** a runnable demo using simulated transactions, sample records, completed and rejected settlement examples with logs, and a setup guide.

## Team

| Role | Person | Owns |
| --- | --- | --- |
| Backend 1 and 2 | Kezmond and Tanmay | Daml templates and Daml Script tests, party allocation, FastAPI app, ledger client, party mapping and auth, idempotency, error handling |
| Frontend | Taehun | React + TypeScript dashboard, built on mock JSON first and then wired to the API |
| Data/Integration | Wei Feng | PostgreSQL schema and models, audit and transaction logging, idempotency schema, fee model and its unit tests, CSV export, seed/reset scripts, integration tests |
| Research | Dex | Research note (not in this repo); specifies the data the quantitative exhibit needs; consumes `transaction_log` exports |

The team plan gives every backend task to Kezmond and Tanmay together. Whenever Tanmay is not available, Kezmond takes on Tanmay's tasks. Beyond that, how they divide the work is up to the two of them.

## Project requirements

The official build plan is `docs/specifications/canton-settlement-build-plan.md`. Read the relevant sections before modifying project code:

- Section 3 defines the settlement scenarios and failure cases.
- Section 5 defines the system architecture and workflow.
- Section 6 defines the API, ledger, database and output requirements.

`docs/api-contract.md` documents the current API contract. `daml/README.md` and `backend/README.md` describe the contracts and the backend as they are.

If the implementation differs from the build plan, report the discrepancy before making breaking changes. Do not silently modify agreed frontend/backend interfaces.

### Where the code differs from the build plan

The build plan was written before the code. Where the two differ, the team follows the merged code (decided 17 Dec 2026). The differences known so far:

| Topic | Build plan | Code on `main` |
| --- | --- | --- |
| Holding signatories | Issuer and owner | Issuer only; the owner is an observer and controls the owner choices |
| Transfer choices | One `SettleTransfer` on each holding | `BondHolding.SettleBondTransfer` and `CashHolding.SettleCashTransfer` |
| Settlement record | `Accept` creates a `SettlementRecord` | No `SettlementRecord` template; the settlement time is the `Accept` transaction's `effectiveAt` |
| Identity | A bearer token per bank | Opaque bearer tokens map to BankA/BankB; `X-Dev-Party` is an explicitly enabled local bypass |
| F2 through the API | `Accept` fails on the ledger | The backend finds no cash holding large enough and returns `E_INSUFFICIENT_FUNDS` (422) without submitting anything |
| F6 through the API | `ProposeTrade` fails with `E_ASSET_LOCKED` (409) | The backend skips locked holdings and returns `E_WRONG_ASSET` (422) without submitting anything |
| HTTP statuses | One status per error code | Some codes have more than one status (see the table under Backend API) |
| Idempotency | An `idempotency_keys` table keyed by the key | PostgreSQL-backed reservations and replay results with `PROCESSING`, `COMPLETED`, `FAILED` and `UNCERTAIN` states; memory is an explicit local-only fallback |

## Settlement scenario

**BankA sells 100 `MOCK-BOND` to BankB for 500 `MOCK-CASH`.**

1. BankA proposes. This reserves its bonds and makes BankB an observer of them. Status: `PENDING_APPROVAL`.
2. BankB reviews and approves or rejects.
3. On approval, **one Canton transaction** moves the bonds to BankB and the cash to BankA, or nothing moves.
4. The backend records the result; the dashboard shows the updated holdings.

Parties: `BankA`, `BankB`, `BondIssuer`, `CashIssuer`. Two issuers is deliberate: with one issuer for both assets, that issuer could do the swap in its own database, which weakens the "is a blockchain needed" case.

Starting balances: happy path is BankA 100 BOND and BankB 500 CASH. In the F2 variant, BankB has 400 CASH. `scripts/reset_demo.sh` seeds either set on a freshly restarted sandbox (`f2` for the variant); the integration tests seed their own.

### Failure cases (each must be demonstrable and logged)

| ID | Trigger | Expected result | Code (HTTP) | On `main` |
| --- | --- | --- | --- | --- |
| F1 | BankB rejects | Proposal archived, bonds unlocked; `REJECTED` | None | Works |
| F2 | BankB has only 400 CASH | Nothing moves; trade stays `PENDING_APPROVAL` | `E_INSUFFICIENT_FUNDS` (422) | Works. The API refuses before submitting. The ledger rollback is shown by the Daml Script test, or through the API when the request names a `cashHoldingId` that is too small |
| F3 | BankA withdraws before approval | Proposal archived, bonds unlocked; `WITHDRAWN` | None | Works through the seller-only API route and the Daml choice |
| F4 | BankA tries to approve as BankB | Refused by the backend; the Daml controller check would also reject it | `E_UNAUTHORIZED` (403) | Works |
| F5 | Approve request sent twice with the same key | Stored result returned with `replayed: true`; no second settlement | `E_DUPLICATE_REQUEST` (409) only when the key is reused for a different request | Works, but records are in memory |
| F6 | Reserved bonds used in a second proposal | Proposal refused | `E_WRONG_ASSET` (422) through the API; `E_ASSET_LOCKED` inside Daml | Works. The API refuses before submitting |

Also demonstrated: **transaction privacy** (a bank that isn't party to the trade sees none of its contracts) and the **audit trail**: every state-changing request is recorded in `audit_events` when `DATABASE_URL` is set (#43). `backend/tests/test_canton_recording.py` checks the rows each case records against a real sandbox (#44 and #45), including seller withdrawal.

Statuses: `PENDING_APPROVAL` → `SETTLED` | `REJECTED` | `WITHDRAWN`. They are backend values, not Daml fields: the backend derives them from the ledger history of each `TradeProposal`. A failed approval is logged as an attempt and leaves the trade `PENDING_APPROVAL`.

## Tech stack

| Layer | Choice |
| --- | --- |
| Contracts | Daml SDK 3.8.0 via `dpm`, pinned in `daml/daml.yaml` (the `daml` assistant is deprecated; do not use it) |
| Ledger (dev) | `dpm sandbox`: one in-memory Canton node on JSON API port 7575 and Ledger API port 6865, no fees, no Canton Coin, wiped on restart |
| Ledger (fee calibration only) | cn-quickstart LocalNet; needs about 16 GB of RAM for Docker alone |
| Backend | Python 3.11+, FastAPI, synchronous `httpx` calling the **JSON Ledger API v2**, Pydantic |
| Database | PostgreSQL 16 in Docker; psycopg 3 with `psycopg-pool`, plain SQL and Pydantic row models (no ORM) |
| Frontend | React + TypeScript (Vite), Node 24 |
| Tests | `dpm test` (Daml Script), `pytest`, `npm test` |

Daml codegen does not support Python, so the backend reads contract fields by name from the Ledger API's JSON (`backend/main.py` and `backend/canton_client.py`). Any PR that renames or changes a template field must update the backend in the same PR.

## Architecture

```
React dashboard --HTTP--> FastAPI --JSON Ledger API v2--> Canton sandbox (participant + synchronizer)
                             |
                             +--> PostgreSQL (when DATABASE_URL is set): trades, audit_events, transaction_log; idempotency_keys from #51
                                       |
                                       +--> CSV export --> research
```

- **Canton is the source of truth for holdings.** PostgreSQL holds trades, `audit_events`, `idempotency_keys` and `transaction_log`, never balances.
- **Trade reads come from the ledger.** On each trade read the backend scans the party's update history (`POST /v2/updates`) and maps `Accept`, `Reject` and `Withdraw` to `SETTLED`, `REJECTED` and `WITHDRAWN`. This is fine for the demo; a production service would follow the stream and keep a cursor.
- **Identity:** live requests use opaque bearer tokens whose hashes, expiry timestamps and exact party IDs live outside the repository. `scripts/setup_demo_auth.py` generates them from the Canton state file. The seller and Canton `actAs` are always derived from the authenticated token. `X-Dev-Party` is an explicit local bypass only when `CANTON_DEV_MODE=true` (default false), and cannot override a bearer identity.
- **On the sandbox the backend can submit as any party,** so backend auth is the real gate. Per-bank Ledger API users are an extension.
- **Idempotency:** every state-changing `POST` needs an `Idempotency-Key`. PostgreSQL reserves one row per authenticated party and key before Canton submission, stores the action and SHA-256 request fingerprint, and records `PROCESSING`, `COMPLETED`, `FAILED` or `UNCERTAIN`. The Canton `commandId` is deterministic from party, operation and key. Identical completed retries return `replayed: true`; conflicting reuse returns `409 E_DUPLICATE_REQUEST`; concurrent retries return `409 E_REQUEST_IN_PROGRESS`. After a timeout the key stays `UNCERTAIN`, and a retry looks for the command ID in Canton's update stream: it answers from the transaction if the command committed, and otherwise submits the same command ID again, which Canton refuses as a duplicate if it already has it.
- **Party identifiers** are full Canton party ids such as `BankA::1220...`. The part before `::` is the name the setup script allocated, and the rest changes whenever the sandbox restarts. API responses use the full id, and the database will store it too.

## Daml contracts

The three templates are in `daml/daml/CantonSettlement.daml`; `daml/README.md` explains them in detail.

- `BondHolding` (signatory: issuer; observers: owner and `observers`; fields include `lockedFor : Optional Text`)
  - `ProposeTrade` (owner): consumes the holding, creates a locked copy (`lockedFor = Some tradeId`, buyer added as observer) and a `TradeProposal`. Fails with `E_ASSET_LOCKED` if the holding is already locked
  - `Unlock` (owner): creates an unlocked copy. `Reject` and `Withdraw` use it
  - `SettleBondTransfer` (owner): moves the locked holding to the new owner, unlocked
- `CashHolding` (signatory: issuer; observer: owner)
  - `SettleCashTransfer` (owner): pays `amount` to the new owner and returns any change to the owner as a new holding
- `TradeProposal` (signatory: seller; observer: buyer)
  - `Accept` (buyer, given a `cashHolding` contract id): checks the cash holding, then exercises both transfers in one transaction. This is the atomic step
  - `Reject` (buyer) and `Withdraw` (seller): unlock the bonds

Error codes are raised with `assertMsg` and use the exact strings above (`E_INSUFFICIENT_FUNDS` and so on), so the backend can find them in Canton's error message and map them to HTTP responses.

## Backend API (FastAPI)

| Endpoint | Caller | Ledger effect | On `main` |
| --- | --- | --- | --- |
| `GET /health` | Anyone | None | Implemented |
| `GET /api/holdings` | Selected bank | Reads the active holdings it owns | Implemented |
| `GET /api/trades?status=`, `GET /api/trades/{id}` | Selected bank | Reads trades from its ledger history | Implemented |
| `POST /api/trades` | Seller | `ProposeTrade` | Implemented |
| `POST /api/trades/{id}/approve` | Buyer | `Accept` | Implemented |
| `POST /api/trades/{id}/reject` | Buyer | `Reject` | Implemented |
| `POST /api/trades/{id}/withdraw` | Seller | `Withdraw` | Implemented |
| `POST /api/setup` | Dev only | Setup | Planned; use `scripts/setup_canton.sh` for now |
| `GET /api/me` | Authenticated bank | Read identity | Implemented; bearer auth, with explicit local bypass |
| `GET /api/audit`, `GET /api/logs?format=json\|csv`, `GET /api/metrics/fees` | Dev / research | Reads PostgreSQL | Planned |

The old `/holdings` and `/settlements` paths still work as hidden aliases. New code should use `/api/*`.

Errors use the body `{"status": "FAILED", "errorCode": "...", "message": "..."}`. FastAPI's own validation errors keep its standard `422 {"detail": [...]}` shape.

| Code | HTTP |
| --- | --- |
| `E_INSUFFICIENT_FUNDS` | 422 |
| `E_WRONG_ASSET` | 422 |
| `E_ASSET_LOCKED` | 409 |
| `E_DUPLICATE_REQUEST` | 400 (missing or overlong key) or 409 (key reused for a different request) |
| `E_TRADE_NOT_PENDING` | 404 (trade not found) or 409 (already closed) |
| `E_UNAUTHORIZED` | 401 (missing/invalid bearer or conflicting dev header), 403 (wrong party) or 422 (unknown party in the body) |
| `E_LEDGER_ERROR` | 502 |

**Amounts travel as strings** and are stored as `NUMERIC`, never floats.

JSON Ledger API v2 endpoints used:
- `GET /v2/state/ledger-end`
- `POST /v2/state/active-contracts`
- `POST /v2/updates`
- `POST /v2/commands/submit-and-wait-for-transaction`
- `GET` and `POST /v2/parties` (setup script only)

**Verify paths and payloads against `http://localhost:7575/docs/openapi`** before relying on them. The OpenAPI file is the authority, not this list.

## Database and logging (Data/Integration)

`db/migrations/` creates `trades`, `audit_events` and `transaction_log` (`001`), `idempotency_keys` (`002`) and its processing states and leases (`005`). `003` stores column comments that match the backend, because merged migrations are never edited, and `004` adds `currency` and `synchronizer_id` to `transaction_log` for the research export. `backend/db_models.py` has a Pydantic model for each table's rows and `backend/db.py` has one function per read or write; each write takes an open connection, so the writes for one ledger result can share a transaction. `backend/transaction_logger.py` builds a `transaction_log` row from the ledger's reply or the returned error code, with the estimate from `backend/fee_model.py` (#30). `backend/export.py` writes `transaction_log` as CSV or JSON for the research note, with short party names (#32). `backend/recording.py` connects the API to them (#43): every `POST` to `/api/trades`, `/approve` or `/reject` reserves its key before submission and writes its `trades`, `transaction_log`, `audit_events` and completed idempotency result in one completion transaction once its outcome is known. `db/README.md` lists the rows each outcome writes. Memory fallback is explicit local development only. `backend/sample_run.py` sends every demo case through the API on a freshly reset sandbox, fills `scenario`, writes `samples/` and checks the rows against Canton's update stream, the audit trail and the fee model (#59, #72).

- Write a row only after the ledger command's result is known.
- `transaction_log` has one row per command submitted to the ledger, committed or rejected. A request the backend refuses before submitting (F2 and F6 through the API, F4, F5) sends nothing to the network, so it gets an `audit_events` row only, with no `transaction_log` row and no fee.
- A command counts as rejected when Canton answers with an HTTP 4xx. A timeout, a lost connection or a 5xx gets no `transaction_log` row, because the command may still have committed.
- Record the error code and HTTP status the backend actually returns, so the log stays correct if the error handling changes (#52).
- Recording never changes the API's answer: when a write fails, the error is logged and the API still returns the ledger's result.
- `DATABASE_URL` is required for state-changing requests, because the idempotency keys are kept in PostgreSQL (#51). Without it, every `POST` returns `503` unless `CANTON_MEMORY_IDEMPOTENCY_FALLBACK=true`, and nothing is recorded. Reads work either way.
- Store full party ids; derive the short name from the part before `::` when exporting.
- A trade's settlement time is the `effectiveAt` of its `Accept` transaction.
- `notional` is the cash moved, so only a committed `APPROVE` has one, and `currency` names its unit (`MOCK-CASH`, not USD).
- Dex's data spec for the research exhibit is in the team's master doc (Week 1 tab). `004` adds the columns it asks for that the ledger can fill. Its traffic-balance, message-level and network tokenomics fields need LocalNet or network data, which the sandbox does not have.

### Fee model

The sandbox charges nothing, so token demand is **estimated** per ledger transaction and stored in `transaction_log`:

```
traffic_bytes = est_message_bytes x (1 + recipients x 0.0004)
fee_usd       = billable_bytes / 1e6 x traffic_price_usd_per_mb   (60 USD/MB; free base rate 400,000 bytes per 20 min per participant)
cc_burned     = fee_usd / cc_price_usd
cc_rewarded   = cc_burned x reward_ratio        (0 for us; only featured apps earn app rewards)
net_cc        = cc_burned - cc_rewarded
```

- `docs/fee-assumptions.md` holds every parameter with its source and date, the recipients per step, and the rules for the free base rate and rejected commands. Rows record its version date in `assumptions_version`.
- `est_message_bytes` is an assumption (5 / 20 / 50 KB cases) until it is calibrated on LocalNet.
- Every row records its inputs (`recipients`, `est_message_bytes`, `traffic_price_usd_per_mb`, `cc_price_usd`, `reward_ratio`, `calibrated`) and a timestamp.
- Never present an estimate as a measured figure.

## Repo layout

```
daml/daml/CantonSettlement.daml   templates and choices
daml/daml/Main.daml               Daml Script tests
backend/main.py                   FastAPI routes, idempotency records, trade reads
backend/canton_client.py          JSON Ledger API v2 client
backend/db_models.py              Pydantic models for the database rows
backend/db.py                     PostgreSQL connection pool and queries (psycopg 3)
backend/fee_model.py              fee estimate per ledger command (docs/fee-assumptions.md)
backend/transaction_logger.py     transaction_log rows from ledger replies
backend/export.py                 CSV and JSON export of transaction_log for the research note
backend/recording.py              records each state-changing API request in PostgreSQL
backend/sample_run.py             runs every demo case through the API, writes samples/ and checks the rows
backend/tests/                    pytest: API, client and model tests, plus Canton tests (marker `integration`) and PostgreSQL tests (marker `database`)
db/migrations/                    SQL schema, applied on the database's first start (see db/README.md)
frontend/                         React + TypeScript dashboard; the mock adapter is in src/mocks/
scripts/setup_canton.sh           allocates the four parties and issues the starting holdings
scripts/reset_demo.sh             on a restarted sandbox: empties the PostgreSQL tables, then runs setup (happy path or F2)
docs/api-contract.md              current interface between Daml, FastAPI and React
docs/specifications/              the build plan
docs/fee-assumptions.md           fee model parameters with sources and dates
samples/                          settlements.json and transaction_log.csv from one recorded sandbox run (see samples/README.md)
docker-compose.yml                PostgreSQL
```

## Commands

```bash
# Daml
cd daml && dpm build && dpm test

# Development sandbox, from daml/ (keep it running)
dpm sandbox --ledger-api-port 6865 --json-api-port 7575 --dar .daml/dist/canton-settlement-0.1.0.dar

# PostgreSQL (FastAPI needs it for every POST)
cp .env.example .env    # then set POSTGRES_PASSWORD
docker compose up -d --wait db

# Parties, starting holdings and bearer tokens, from the repo root (needs bash, curl, jq and Python 3)
bash scripts/setup_canton.sh
python3 scripts/setup_demo_auth.py   # prints BankA_TOKEN and BankB_TOKEN for the dashboard; tokens last 24 hours, --force replaces them
bash scripts/reset_demo.sh       # after restarting the sandbox: also empties the PostgreSQL tables and makes new tokens; add f2 for the F2 variant

# Backend, Python 3.11+
cd backend && python3.11 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload   # from the repo root; Swagger UI at /docs; without DATABASE_URL every POST returns 503
backend/.venv/bin/pytest -q                                                         # Canton and PostgreSQL tests are skipped
TEST_DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/pytest -q -m database   # uses its own schema, then drops it
DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/python -m backend.export --out transaction_log.csv   # research export; --format json for JSON
BankA_TOKEN=<token> BankB_TOKEN=<token> DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton backend/.venv/bin/python -m backend.sample_run   # with the API running on a freshly reset sandbox: every case, then samples/ and the checks

# Frontend, Node 24
cd frontend && npm install && npm run dev
cd frontend && npm test
```

- The sandbox needs an OpenJDK build such as Temurin 17 in `JAVA_HOME`. Under Oracle's JDK every ledger command fails with HTTP 500 (see `backend/README.md`).
- If the sandbox's internal ports clash, use the longer command in `backend/README.md`.
- Integration tests change ledger state, so they run against a separate sandbox on port 7576, never 7575. See `backend/README.md`.
- The sandbox keeps its state until it restarts, and a restart wipes every party and contract. After a restart, run `reset_demo.sh`. It also makes new bearer tokens, because the old ones name party ids that no longer exist and FastAPI answers them with `503`. Running setup again without a restart can issue extra starting holdings, so `reset_demo.sh` refuses a sandbox that has already been set up.
- On Windows, run the shell commands in Git Bash or WSL. A Windows virtual environment keeps its programs in `.venv/Scripts/` instead of `.venv/bin/`, and `requirements.txt` skips `uvloop` there because it does not support Windows. If `python3` only points to the Microsoft Store, use `python` instead.

## Rules for working in this repo

- **This repository is public.**
  - Never commit `.env` files, tokens, passwords or personal emails.
  - When bearer tokens land (#50), generate them at setup time; never hard-code them.
  - Keep `.env`, `.venv/`, `node_modules/` and `.daml/` in `.gitignore`.
- **Simulated assets only.** Label any external figure (prices, burn ratios, fee rates) with its source and date.
- **Don't change the agreed stack, scenario or error codes** without the team agreeing; record the change here.
- **Keep the ledger and the database consistent:** write to PostgreSQL only after the ledger command's result is known, and log rejected commands as well as committed ones.
- **Branch per feature.** Each PR is reviewed by one other member, and work is tracked in GitHub Issues.

## Timeline (December 2026)

Five phases. Each one ends with a deliverable that the next phase builds on.

| Phase | Dates | Goal | Deliverable at the end of the phase |
| --- | --- | --- | --- |
| 1. Foundation | 10 to 14 Dec | Working dev environment and agreed interfaces between workstreams | Daml project compiles and passes a simple contract test; FastAPI server runs locally; frontend shows mocked holdings and trade proposals; PostgreSQL schema ready; API spec agreed |
| 2. Core development | 15 to 19 Dec | The settlement logic itself | Daml tests show the basic settlement scenario, together with the frontend, for the happy path and F2 (atomicity) |
| 3. End-to-end integration | 20 to 23 Dec | Connect every component | The whole settlement workflow runs end to end |
| 4. Security and testing | 24 to 27 Dec | Handle invalid or unauthorised operations correctly | All planned security features in place; every failure case (F1 to F6) handled |
| 5. Final delivery | 28 Dec to 6 Jan | Finish and submit | 28: integration tests done, critical defects fixed. 29: feature freeze, demo rehearsal, check the setup is reproducible. 30: README, architecture diagrams, research note, logs and screenshots. 31: final check. Submission moved from 31 Dec to 6 Jan |

Tasks per phase:

| Phase | Kezmond and Tanmay | Taehun | Wei Feng | Dex |
| --- | --- | --- | --- | --- |
| 1 | Install dpm, run the sandbox, allocate BankA and BankB parties, basic Daml templates, first Daml Script test, initialise FastAPI | Initialise the React + TypeScript project, design the dashboard, build pages on mock JSON | Set up PostgreSQL, design the audit and transaction-log schema, draft the fee assumptions | Finalise the thesis, find primary sources, specify the data the quantitative exhibit needs |
| 2 | `BondHolding`, `CashHolding` and `TradeProposal` with `ProposeTrade`, `Accept` and `Reject`; test atomic settlement; FastAPI propose and approve endpoints | Proposal form, pending trades, approve and reject controls, holdings dashboard | PostgreSQL models, transaction logger, idempotency schema, first CSV export | Institutional Canton usage, traffic demand, Canton Coin economics, counterarguments |
| 3 | Connect FastAPI to the JSON Ledger API, party mapping, submit commands, read ledger outcomes | Replace mock JSON with real API calls; show settlement statuses and updated holdings | Connect backend events to PostgreSQL, verify audit logs, test API responses, repeatable seed/reset scripts | Research draft, quantitative exhibit, evidence ledger |
| 4 | Authenticated party mapping, duplicate-request protection, error handling and contract authorisation, with tests | Error messages, loading states, settlement history, dashboard presentation | Integration tests, validate transaction logs, fee model unit tests, CSV export | Counter-thesis, conclusions, source verification |

LocalNet fee calibration is not in the timeline. The team plan treats LocalNet as something to try only if time permits, so expect every fee figure to stay uncalibrated (`calibrated = false`).

## Decisions (as of 17 Dec 2026)

The numbers stay fixed so other files can refer to them.

1. Settled: two issuers, `BondIssuer` and `CashIssuer`, as in the code.
2. Open: whether LocalNet fee calibration happens at all, and who runs it (needs a machine with about 24 GB of RAM or more).
3. Open: bearer tokens (recommended for the MVP) or JWT (#50).
4. Settled: Kezmond and Tanmay own both the templates and the backend code that reads them, so they keep the two in sync.
5. Open: how Kezmond and Tanmay divide the backend tasks between them. Settled so far: Kezmond covers Tanmay's tasks whenever Tanmay is not available.
6. Settled: Dex has written the data spec for the research exhibit in the team's master doc (Week 1 tab). Issue #16 is still open.
7. Settled on 17 Dec: where the code differs from the build plan, the team follows the merged code (see "Where the code differs from the build plan").
8. Open: the interface questions listed at the end of `docs/api-contract.md`, such as the `/api/setup` response and who may read audit events, logs and fee estimates.

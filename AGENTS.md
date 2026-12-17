# AGENTS.md: Canton settlement demo

Context for coding agents (Codex, Claude Code, Cursor, GitHub Copilot and others) and for people working in this repository. Claude Code loads this file through `CLAUDE.md`. If your assistant cannot read the repository, such as the ChatGPT app, paste or upload this file at the start of the conversation. Keep it short and current: update it in the same PR whenever a decision below changes.

Last updated: 11 Dec 2026. The timeline and task split follow the team's master plan as of 9 Dec 2026


## What this project is

A team project for the NUS Fintech Society Blockchain Club, with two halves:

- **Build (this repo):** a small mock settlement app on the Canton Network. Two banks settle a bond-for-cash trade **atomically (delivery versus payment)** using Daml contracts on a local Canton node. It uses simulated assets only; no real funds or real network.
- **Research (outside this repo):** whether institutional use of Canton creates sustainable demand, and whether that demand turns into lasting value for its token, Canton Coin (CC).

The build must show:
1. the steps between the two parties
2. where a shared network is actually needed, and where a normal database would do
3. the link between a useful workflow, network demand and token value, **including where that link is weak**

**Deliverables (due 31 Dec 2026):** a runnable demo using simulated transactions, sample records, completed and rejected settlement examples with logs, and a setup guide.

## Team

| Role | Person | Owns |
| --- | --- | --- |
| Backend 1 and 2 | Kezmond and Tanmay | Daml templates and Daml Script tests, party allocation, FastAPI app, ledger client, party mapping and auth, idempotency, error handling |
| Frontend | Taehun | React + TypeScript dashboard, built on mock JSON first and then wired to the API |
| Data/Integration | Wei Feng | PostgreSQL schema and models, audit and transaction logging, idempotency schema, fee model and its unit tests, CSV export, seed/reset scripts, integration tests |
| Research | Dex | Research note (not in this repo); specifies the data the quantitative exhibit needs; consumes `transaction_log` exports |

The team plan gives every backend task to Kezmond and Tanmay together. Whenever Tanmay is not available, Kezmond takes on Tanmay's tasks. Beyond that, how they divide the work is up to the two of them.

## Project requirements

The official build plan is located at:
docs/specifications/canton-settlement-build-plan.md

Read the relevant sections before modifying project code.

Section 3 defines settlement scenarios and failure cases.
Section 5 defines the system architecture and workflow.
Section 6 defines API, ledger, database and output requirements.

docs/api-contract.md documents the current API contract.

If the implementation differs from the build plan,
report the discrepancy before making breaking changes.

Do not silently modify agreed frontend/backend interfaces.

## Settlement scenario

**BankA sells 100 `MOCK-BOND` to BankB for 500 `MOCK-CASH`.**

1. BankA proposes. This reserves its bonds and makes BankB an observer of them. Status: `PENDING_APPROVAL`.
2. BankB reviews and approves or rejects.
3. On approval, **one Canton transaction** moves the bonds to BankB and the cash to BankA, or nothing moves.
4. The backend records the result; the dashboard shows the updated holdings.

Parties: `BankA`, `BankB`, `BondIssuer`, `CashIssuer`. Two issuers is deliberate: with one issuer for both assets, that issuer could do the swap in its own database, which weakens the "is a blockchain needed" case.

Starting balances: happy path is BankA 100 BOND and BankB 500 CASH. In the F2 variant, BankB has 400 CASH.

### Failure cases (each must be demonstrable and logged)

| ID | Trigger | Expected result | Code |
| --- | --- | --- | --- |
| F1 | BankB rejects | Proposal archived, bonds unlocked; `REJECTED` | None |
| F2 | BankB has only 400 CASH | `Accept` fails, whole transaction rejected, holdings unchanged; trade stays pending | `E_INSUFFICIENT_FUNDS` |
| F3 | BankA withdraws before approval | Proposal archived, bonds unlocked; `WITHDRAWN` | None |
| F4 | BankA tries to approve as BankB | 403 from backend; Daml controller check would also reject | `E_UNAUTHORIZED` |
| F5 | Approve request sent twice | Stored result returned, no second settlement | `E_DUPLICATE_REQUEST` |
| F6 | Reserved bonds used in a second proposal | `ProposeTrade` fails | `E_ASSET_LOCKED` |

Also demonstrated: **transaction privacy** (a bank that isn't party to the trade sees none of its contracts) and the **audit trail**.

Statuses: `PENDING_APPROVAL` → `SETTLED` | `REJECTED` | `WITHDRAWN`. A failed approval is logged as an attempt and leaves the trade `PENDING_APPROVAL`.

## Tech stack

| Layer | Choice |
| --- | --- |
| Contracts | Daml, SDK 3.x via `dpm` (the `daml` assistant is deprecated; do not use it). Pin the SDK version in `daml/daml.yaml` |
| Ledger (dev) | `dpm sandbox --json-api-port 7575`: one in-memory Canton node, no fees, no Canton Coin, wiped on restart |
| Ledger (fee calibration only) | cn-quickstart LocalNet; needs about 16 GB of RAM for Docker alone |
| Backend | Python 3.11+, FastAPI, httpx calling the **JSON Ledger API v2**, Pydantic models |
| Database | PostgreSQL 16 in Docker |
| Frontend | React + TypeScript (Vite) |
| Tests | `dpm test` (Daml Script) and `pytest` |

Daml codegen does not support Python, so the Pydantic models for the Daml templates are **hand-written**. Any PR that changes a template must update its model in the same PR.

## Architecture

```
React dashboard --HTTP+bearer token--> FastAPI --JSON Ledger API v2--> Canton sandbox (participant + synchronizer)
                                          |                                    |
                                          +----------> PostgreSQL <---- update stream (logger)
                                                           |
                                                   CSV export --> research
```

- **Canton is the source of truth for holdings.** PostgreSQL holds trades, `audit_events`, `idempotency_keys` and `transaction_log`, never balances.
- **Auth:** each bank has a demo bearer token, and the backend maps the token to the bank's party. The seller is always taken from the token, never from the request body.
- **On the sandbox the backend can submit as any party,** so backend auth is the real gate. Per-bank Ledger API users are an extension.
- **Idempotency:** every state-changing request carries an `Idempotency-Key`, and the backend uses it as the Canton `commandId`.

## Daml contract design (sketch, Kezmond and Tanmay finalise)

The team plan names separate `BondHolding` and `CashHolding` templates. An earlier sketch used one `Holding` template with an `instrument` field.

- `BondHolding` (signatories: BondIssuer, owner; fields `lockedFor : Optional Text` and `observers : [Party]`)
  - `ProposeTrade` (owner): locks the holding for a trade, adds the buyer as observer, creates `TradeProposal`
  - `SettleTransfer` (owner + newOwner): moves `qty` to the new owner and returns any change
  - `Unlock` (owner)
- `CashHolding` (signatories: CashIssuer, owner)
  - `SettleTransfer` (owner + newOwner): same as on `BondHolding`
- `TradeProposal` (signatory: seller; observer: buyer)
  - `Accept` (buyer): checks the cash holding, then calls `SettleTransfer` on both legs and creates `SettlementRecord`. This is the atomic step
  - `Reject` (buyer) and `Withdraw` (seller): unlock the bonds
- `SettlementRecord` (signatories: seller, buyer)

That is four templates, so four hand-written Pydantic models.

Error codes are raised with `assertMsg` and use the exact strings above (`E_INSUFFICIENT_FUNDS` and so on), so the backend can map them to HTTP responses.

## Backend API (FastAPI)

| Endpoint | Caller | Ledger effect |
| --- | --- | --- |
| `POST /api/setup` (dev only; `scenario`: `happy-path` or `insufficient-cash`) | Dev only | Allocates parties, issues holdings, returns demo tokens |
| `GET /api/me`, `GET /api/holdings` | Any bank | Read |
| `POST /api/trades` | Seller | `ProposeTrade` |
| `GET /api/trades?status=`, `GET /api/trades/{id}` | Parties to the trade | Read |
| `POST /api/trades/{id}/approve` | Buyer | `Accept` |
| `POST /api/trades/{id}/reject` | Buyer | `Reject` |
| `POST /api/trades/{id}/withdraw` | Seller | `Withdraw` |
| `GET /api/audit`, `GET /api/logs?format=json\|csv`, `GET /api/metrics/fees` | Dev / research | Read |

HTTP status for each error code:

| Code | HTTP |
| --- | --- |
| `E_INSUFFICIENT_FUNDS` | 422 |
| `E_WRONG_ASSET` | 422 |
| `E_ASSET_LOCKED` | 409 |
| `E_DUPLICATE_REQUEST` | 409 |
| `E_TRADE_NOT_PENDING` | 409 |
| `E_UNAUTHORIZED` | 403 |
| `E_LEDGER_ERROR` | 502 |

**Amounts travel as strings** and are stored as `NUMERIC`, never floats.

JSON Ledger API v2 endpoints used:
- `POST /v2/parties`
- `POST /v2/users`
- `POST /v2/commands/submit-and-wait-for-transaction`
- `POST /v2/state/active-contracts`
- `GET /v2/state/ledger-end`
- `POST /v2/updates`

**Verify paths and payloads against `http://localhost:7575/docs/openapi`** before relying on them. The OpenAPI file is the authority, not this list.

## Fee model (Data/Integration)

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

## Repo layout (planned)

```
daml/                Daml contracts and Daml Script tests
backend/app/         main.py, auth.py, ledger_client.py, models.py, audit.py, fee_model.py
backend/tests/       pytest (F1-F6, fee model)
db/migrations/       SQL schema, applied on the database's first start (see db/README.md)
frontend/            React + TypeScript dashboard
scripts/             seed and reset scripts (parties, starting balances)
samples/             settlements.json, transaction_log.csv (deliverables)
docs/                setup guide, I/O spec, diagrams, fee assumptions
docker-compose.yml   PostgreSQL
```

## Commands

```bash
dpm install latest && dpm version --active
cd daml && dpm build && dpm test
dpm sandbox --json-api-port 7575 --dar .daml/dist/canton-settlement-0.1.0.dar
cp .env.example .env    # then set POSTGRES_PASSWORD
docker compose up -d db
cd backend && python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
cd frontend && npm install && npm run dev
curl -X POST localhost:8000/api/setup -H 'content-type: application/json' -d '{"scenario":"happy-path"}'
```

The two database commands work now; the rest are planned. Update this section as the scaffolding lands.

## Rules for working in this repo

- **This repository is public.**
  - Never commit `.env` files, tokens, passwords or personal emails.
  - Demo bearer tokens are generated at setup time, not hard-coded.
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
| 5. Final delivery | 28 to 31 Dec | Finish and submit | 28: integration tests done, critical defects fixed. 29: feature freeze, demo rehearsal, check the setup is reproducible. 30: README, architecture diagrams, research note, logs and screenshots. 31: final check and submission |

Tasks per phase:

| Phase | Kezmond and Tanmay | Taehun | Wei Feng | Dex |
| --- | --- | --- | --- | --- |
| 1 | Install dpm, run the sandbox, allocate BankA and BankB parties, basic Daml templates, first Daml Script test, initialise FastAPI | Initialise the React + TypeScript project, design the dashboard, build pages on mock JSON | Set up PostgreSQL, design the audit and transaction-log schema, draft the fee assumptions | Finalise the thesis, find primary sources, specify the data the quantitative exhibit needs |
| 2 | `BondHolding`, `CashHolding` and `TradeProposal` with `ProposeTrade`, `Accept` and `Reject`; test atomic settlement; FastAPI propose and approve endpoints | Proposal form, pending trades, approve and reject controls, holdings dashboard | PostgreSQL models, transaction logger, idempotency schema, first CSV export | Institutional Canton usage, traffic demand, Canton Coin economics, counterarguments |
| 3 | Connect FastAPI to the JSON Ledger API, party mapping, submit commands, read ledger outcomes | Replace mock JSON with real API calls; show settlement statuses and updated holdings | Connect backend events to PostgreSQL, verify audit logs, test API responses, repeatable seed/reset scripts | Research draft, quantitative exhibit, evidence ledger |
| 4 | Authenticated party mapping, duplicate-request protection, error handling and contract authorisation, with tests | Error messages, loading states, settlement history, dashboard presentation | Integration tests, validate transaction logs, fee model unit tests, CSV export | Counter-thesis, conclusions, source verification |

LocalNet fee calibration is not in the timeline. The team plan treats LocalNet as something to try only if time permits, so expect every fee figure to stay uncalibrated (`calibrated = false`).

## Open decisions (as of 10 Dec 2026)

1. Two issuers (recommended) or one combined issuer.
2. Whether LocalNet fee calibration happens at all, and who runs it (needs a machine with about 24 GB of RAM or more).
3. Bearer tokens (recommended for the MVP) or JWT.
4. Who keeps the Pydantic models in sync with the Daml templates.
5. How Kezmond and Tanmay divide the backend tasks between them. Settled so far: Kezmond covers Tanmay's tasks whenever Tanmay is not available.
6. Which `transaction_log` columns and runs Dex needs for the research exhibit. Dex's Phase 1 task is to specify this, so it is due by 14 Dec.

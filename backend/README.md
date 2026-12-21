# FastAPI backend

The backend is a small local integration service. It accepts HTTP requests,
reads active contracts from the Canton JSON Ledger API v2, and submits Daml
choices to Canton. Canton remains the source of truth for holdings; Python does
not simulate balances in dictionaries.

## Current implementation

Implemented routes:

| Method | Path | Ledger behavior |
| --- | --- | --- |
| `GET` | `/health` | FastAPI process health only |
| `GET` | `/api/holdings` | Reads active `BondHolding` and `CashHolding` contracts visible to the selected local party, then returns only contracts whose Daml `owner` matches that party |
| `GET` | `/api/trades?status=...` | Reconstructs visible proposal statuses from Canton updates, optionally filtered by status |
| `GET` | `/api/trades/{trade_id}` | Reads one proposal/status from Canton history |
| `POST` | `/api/trades` | Exercises `BondHolding.ProposeTrade` |
| `POST` | `/api/trades/{trade_id}/approve` | Exercises `TradeProposal.Accept` as the buyer |
| `POST` | `/api/trades/{trade_id}/reject` | Exercises `TradeProposal.Reject` as the buyer |

The former `/holdings` and `/settlements...` paths remain as temporary
backward-compatible aliases. They call the same handlers and ledger code as
the canonical `/api/*` routes, but are excluded from the generated OpenAPI
document so new clients use the official paths.

The canonical compatibility layer does not implement `/api/setup`, `/api/me`,
withdrawal, bearer-token authentication or the full `SettlementResult`
metadata. Those require separate implementation;
this change does not invent ledger offsets, audit events or fee values.

## Local development identity

Until real authentication is added, requests use this explicit development
header:

```http
X-Dev-Party: BankA
```

The application resolves `BankA` or `BankB` through the JSON state file written
by `scripts/setup_canton.sh`. It does not trust the request body to identify
the seller. This header is a local test switch, not production authentication;
do not expose it outside the development environment.

State-changing requests also require:

```http
Idempotency-Key: a-unique-request-key
```

The backend hashes this key into the Canton `commandId` and keeps a process-local
replay record. An identical retry returns the stored result with
`replayed: true` and does not submit another Canton command. Reusing the same
key for a different body or operation returns `409 E_DUPLICATE_REQUEST`.
PostgreSQL persistence across a restart is still planned.

## Environment configuration

The client reads deployment-specific values from environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CANTON_JSON_API_URL` | `http://127.0.0.1:7575` | Local JSON Ledger API v2 base URL |
| `CANTON_PACKAGE_NAME` | `canton-settlement` | Daml package-name reference |
| `CANTON_PACKAGE_ID` | state-file package ID, if available | Build-specific DAR package ID; never hard-coded in Python |
| `CANTON_STATE_FILE` | system temp `canton-settlement-parties.json` | Party/package mapping written by setup |
| `CANTON_USER_ID` | `fastapi-dev` | Local Ledger API command user ID |
| `CANTON_DEV_MODE` | `true` | Enables the local `X-Dev-Party` selector |
| `CANTON_TEST_JSON_API_URL` | unset | Explicit JSON API URL for isolated integration tests |
| `CANTON_TEST_PACKAGE_ID` | unset | DAR package ID loaded into the isolated test sandbox |
| `DATABASE_URL` | unset | PostgreSQL connection string. When set, state-changing requests are recorded in PostgreSQL (see `db/README.md`) |

The application does not load a `.env` file automatically. Export these values
in the shell or load them through the team's chosen process manager.

## Setup and run

Use Python 3.11 or newer for the supported backend environment:

Verification note: the existing local `.venv` used during this review reports
Python 3.9.6, and `python3.11` is not currently on this machine's `PATH`.
Recreate the environment with Python 3.11 or newer before relying on the
supported-runtime claim or opening the PR.

```bash
cd backend
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Build the DAR and start the local, in-memory Canton sandbox from the
repository root:

```bash
cd daml
dpm build
dpm sandbox --ledger-api-port 6865 --json-api-port 7575 \
  --dar .daml/dist/canton-settlement-0.1.0.dar
```

The sandbox runs on Java and needs an OpenJDK build, such as Eclipse Temurin
17, found through `JAVA_HOME`. Under Oracle's JDK it starts, but every ledger
command fails with HTTP 500, and `daml/log/canton.log` shows `The JCE Provider
... is not signed`: Oracle's Java refuses to load the unsigned BouncyCastle
library that Canton bundles.

If an internal Canton port is occupied, assign distinct local internal ports
while retaining the application-facing ports:

```bash
dpm sandbox --ledger-api-port 6865 --admin-api-port 16866 \
  --json-api-port 7575 --sequencer-public-port 16867 \
  --sequencer-admin-port 16868 --mediator-admin-port 16869 \
  --dar .daml/dist/canton-settlement-0.1.0.dar
```

In another terminal, allocate/reuse the four local parties and issue the
simulated starting assets:

```bash
bash scripts/setup_canton.sh
```

That script creates `BankA`, `BankB`, `BondIssuer` and `CashIssuer` when they
do not already exist, then creates 100 `MOCK-BOND` for BankA and 500
`MOCK-CASH` for BankB if matching active holdings are absent. It writes the
actual party IDs and DAR package ID to its temporary state file. Set
`CANTON_SETUP_CASH=400.0` to give BankB 400 `MOCK-CASH` instead, for the F2
variant.

Start FastAPI from the repository root:

```bash
backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

Swagger UI is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).
The Ledger API schema used by the client is available at
[http://127.0.0.1:7575/docs/openapi](http://127.0.0.1:7575/docs/openapi).

The regular development sandbox uses JSON API port `7575` and Ledger API port
`6865`. The integration suite uses a separate disposable sandbox on JSON API
port `7576` and Ledger API port `6866`, with separate admin ports. Do not point
the integration environment at `7575`.

## Example requests

Read BankA's live holdings:

```bash
curl http://127.0.0.1:8000/api/holdings \
  -H 'X-Dev-Party: BankA'
```

Each returned holding includes the full ledger party ID in `owner`. The
backend filters by this field rather than treating observer visibility as
ownership:

```json
[
  {
    "contractId": "00bond...",
    "instrument": "MOCK-BOND",
    "issuer": "BondIssuer::...",
    "owner": "BankA::...",
    "amount": "100.0000000000",
    "locked": false
  }
]
```

Propose a trade. Amounts are sent as strings so decimal values are not rounded
through JSON floating-point numbers:

```bash
curl -X POST http://127.0.0.1:8000/api/trades \
  -H 'content-type: application/json' \
  -H 'X-Dev-Party: BankA' \
  -H 'Idempotency-Key: propose-demo-001' \
  -d '{"tradeId":"demo-001","buyer":"BankB","bondLeg":{"instrument":"MOCK-BOND","issuer":"BondIssuer","quantity":"100"},"cashLeg":{"instrument":"MOCK-CASH","issuer":"CashIssuer","amount":"500"}}'
```

Approve as BankB. If `cashHoldingId` is omitted, the backend selects a visible
`MOCK-CASH` holding with enough quantity:

```bash
curl -X POST http://127.0.0.1:8000/api/trades/demo-001/approve \
  -H 'content-type: application/json' \
  -H 'X-Dev-Party: BankB' \
  -H 'Idempotency-Key: approve-demo-001' \
  -d '{}'
```

Reject as BankB:

```bash
curl -X POST http://127.0.0.1:8000/api/trades/demo-002/reject \
  -H 'content-type: application/json' \
  -H 'X-Dev-Party: BankB' \
  -H 'Idempotency-Key: reject-demo-002' \
  -d '{"reason":"Terms not accepted"}'
```

Successful approval returns `SETTLED` only after Canton confirms the
`Accept` transaction:

```json
{
  "ok": true,
  "tradeId": "demo-001",
  "status": "SETTLED",
  "replayed": false
}
```

The response uses the frontend-oriented trade fields (`tradeId`, nested legs,
decimal strings, and the four agreed status values). Contract IDs are returned
as opaque strings in `proposalId` and holding `contractId`.

When an identical proposal request is replayed with the same party and
`Idempotency-Key`, the stored response also contains `"replayed": true`. A
normal first proposal response does not need that field; action responses
always include `replayed` in their `ActionResult` shape.

## Swagger UI walkthrough

Swagger UI is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).
Use **Try it out** on each operation. The live API uses the canonical
`/api/holdings` and `/api/trades` paths. The former `/holdings` and
`/settlements` paths remain compatibility aliases.

For a local happy-path demonstration:

1. Open `POST /api/trades`, set `X-Dev-Party` to `BankA`, enter a new
   `Idempotency-Key`, and submit:

   ```json
   {
     "tradeId": "swagger-demo-001",
     "buyer": "BankB",
     "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
     "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": "500"}
   }
   ```

2. The proposal response should be `PENDING_APPROVAL`.
3. Open `POST /api/trades/{trade_id}/approve`, enter
   `swagger-demo-001`, set `X-Dev-Party` to `BankB`, use a new idempotency
   key, and submit `{}`. Omitting `cashHoldingId` lets the backend select an
   owned `MOCK-CASH` contract with enough quantity.
4. Canton confirms the atomic `Accept` transaction before the response says
   `SETTLED`.
5. For rejection, create another proposal and call
   `POST /api/trades/{trade_id}/reject` as BankB with
   `{"reason":"Terms not accepted"}`. The response says `REJECTED`.

These Swagger actions create transactions in the local development ledger.
Use a new idempotency key for each new action. A repeated identical request
replays the stored response; reusing a key for a different request returns
`E_DUPLICATE_REQUEST`.

## Canton client design

[`canton_client.py`](canton_client.py) is the reusable Ledger API layer. It
implements:

- `GET /v2/state/ledger-end` for connectivity;
- party-filtered `POST /v2/state/active-contracts` for holdings and active
  proposal lookup;
- bounded `POST /v2/updates` with ledger-effects events for historical trade
  status;
- `POST /v2/commands/submit-and-wait-for-transaction` for atomic commands;
- create and exercise command helpers; and
- timeout, HTTP and Canton error conversion.

The current read model scans the small local update history on each trade read.
That is suitable for this demo only. A production implementation should
consume updates continuously and persist a cursor.

The Daml mapping is:

| HTTP operation | Daml choice |
| --- | --- |
| Propose | `BondHolding.ProposeTrade` |
| Approve | `TradeProposal.Accept` |
| Reject | `TradeProposal.Reject` |
| Holdings | Active-contract query for `BondHolding` and `CashHolding` |

The Daml `Accept` choice performs both consuming transfer exercises in one
transaction. A failed cash check therefore causes Canton to reject the whole
transaction; the backend never updates holdings itself.

### Visibility, ownership and multiple holdings

`POST /v2/state/active-contracts` returns contracts visible to the requested
party, which can include observer contracts. The backend then applies a
second rule for `GET /api/holdings`: only `BondHolding` and `CashHolding` records
whose Daml `owner` exactly matches the selected party's full ledger party ID
are returned. Being able to observe a locked BankA bond does not make BankB its
owner.

Each holding is a separate Daml contract with its own opaque contract ID. Two
active `500` cash holdings can therefore be two legitimate holdings created by
two different settlements, not duplicate response rows. The endpoint returns
one item per active contract and includes `owner` explicitly.

`locked` is derived from `BondHolding.lockedFor`. Proposing consumes an
unlocked bond and creates a locked replacement. Successful acceptance
consumes the locked bond and creates an unlocked bond for BankB; it consumes
BankB's cash and creates an unlocked cash holding for BankA. Rejection or
withdrawal creates an unlocked replacement for BankA and transfers no cash.
The current Daml cash choice can also create a remainder contract for a
partial payment.

The setup script is development-only and replenishes missing initial
holdings; it is not a reset. Once a settlement consumes the original BankA
bond and BankB cash, rerunning setup can issue another `100 MOCK-BOND` and
`500 MOCK-CASH`. Repeated setup after settlements can therefore increase
active mock-asset supply. Starting a fresh in-memory sandbox removes all
ledger state. To return to the starting state, restart the sandbox and run
`bash scripts/reset_demo.sh` (or `bash scripts/reset_demo.sh f2`), which also
clears the PostgreSQL tables; see "Reset the demo" in `db/README.md`.

## Errors

The API returns this compact error shape for ledger and authorization failures:

```json
{
  "status": "FAILED",
  "errorCode": "E_INSUFFICIENT_FUNDS",
  "message": "..."
}
```

| Code | HTTP |
| --- | ---: |
| `E_INSUFFICIENT_FUNDS` | 422 |
| `E_WRONG_ASSET` | 422 |
| `E_ASSET_LOCKED` | 409 |
| `E_DUPLICATE_REQUEST` | 400 or 409 |
| `E_TRADE_NOT_PENDING` | 404 or 409 |
| `E_UNAUTHORIZED` | 401, 403 or 422 |
| `E_LEDGER_ERROR` | 502 |

Missing or overlong idempotency keys return `400 E_DUPLICATE_REQUEST`;
conflicting reuse returns `409`. A missing trade returns `404
E_TRADE_NOT_PENDING`, while an already closed or inactive trade returns `409`.
Missing development-party headers return `401`; an invalid actor returns
`403`. FastAPI request-validation failures use its standard `422 detail`
shape rather than the custom error envelope.

## Tests

Run isolated HTTP/client tests:

```bash
backend/.venv/bin/pytest -q
```

This runs the backend unit/client tests and skips the guarded integration tests
unless the integration variables below are set. The latest local unit/client
result was `18 passed, 5 deselected` when run with `-m 'not integration'`.

Run the Daml build and Daml Script suite separately:

```bash
cd daml
dpm build
dpm test
```

The default suite uses HTTPX/FastAPI fakes and does not mutate Canton. The
isolated integration suite must use a disposable sandbox on port `7576`, not
the regular development sandbox on `7575`:

```bash
RUN_CANTON_INTEGRATION=1 \
CANTON_INTEGRATION_ISOLATED=1 \
CANTON_TEST_JSON_API_URL=http://127.0.0.1:7576 \
CANTON_TEST_PACKAGE_ID=<package-id-loaded-into-the-isolated-sandbox> \
CANTON_TEST_USER_ID=canton-integration-tests \
backend/.venv/bin/pytest -q -m integration backend/tests/test_canton_integration.py
```

Start that disposable sandbox first with distinct ports:

```bash
cd daml
dpm build
dpm sandbox \
  --ledger-api-port 6866 \
  --admin-api-port 16876 \
  --json-api-port 7576 \
  --sequencer-public-port 16877 \
  --sequencer-admin-port 16878 \
  --mediator-admin-port 16879 \
  --dar .daml/dist/canton-settlement-0.1.0.dar
```

The package ID can be obtained with:

```bash
dpm inspect-dar .daml/dist/canton-settlement-0.1.0.dar
```

The latest reported isolated run passed all five tests against the disposable
sandbox on port `7576`. That run used the canonical `/api/*` routes and the
nested `bondLeg`/`cashLeg` proposal request. Its duration was not recorded in
this review:

| Test | Result |
| --- | --- |
| `test_isolated_canton_connectivity_and_contract_visibility` | Passed |
| `test_isolated_successful_proposal_and_atomic_approval` | Passed |
| `test_isolated_insufficient_cash_does_not_partially_settle` | Passed |
| `test_isolated_rejection_unlocks_bond_without_moving_cash` | Passed |
| `test_isolated_observer_contract_is_not_returned_as_owned_holding` | Passed |

The suite allocates unique parties and trade IDs for each test. Stop the
isolated sandbox after the run. The reported run left the regular sandbox on
7575 unchanged.

### Recording tests

`backend/tests/test_canton_recording.py` sends the demo cases through the API
to the same disposable sandbox with recording on, and checks the `trades`,
`transaction_log` and `audit_events` rows written from Canton's replies (#44
and #45). It also needs `TEST_DATABASE_URL` (see `db/README.md`). The API
under test records into the test's own schema, which is dropped afterwards:

```bash
TEST_DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton \
RUN_CANTON_INTEGRATION=1 \
CANTON_INTEGRATION_ISOLATED=1 \
CANTON_TEST_JSON_API_URL=http://127.0.0.1:7576 \
CANTON_TEST_PACKAGE_ID=<package-id-loaded-into-the-isolated-sandbox> \
CANTON_TEST_USER_ID=canton-integration-tests \
backend/.venv/bin/pytest -q backend/tests/test_canton_recording.py
```

| Test | Case |
| --- | --- |
| `test_a_settlement_is_recorded_from_cantons_replies` | Happy path |
| `test_a_rejection_is_recorded` | F1 |
| `test_too_little_cash_is_refused_before_the_ledger` | F2 through the API |
| `test_a_command_canton_refuses_is_logged_and_moves_nothing` | F2 on the ledger, with a named `cashHoldingId` |
| `test_the_seller_cannot_approve` | F4 |
| `test_a_replay_settles_once_and_a_reused_key_is_refused` | F5 |
| `test_reserved_bonds_cannot_be_proposed_again` | F6 through the API |

F3 has no test because the API has no withdraw route yet. On 21 Dec 2026 all
seven passed against SDK 3.8.0 on Windows, and the whole suite run with both
the sandbox and the database gave 110 passed and none skipped.

The live test must not be described as a MainNet or real-funds test. The
current implementation has no MainNet, DevNet or real asset configuration.

## Known limitations

- `X-Dev-Party` is a development selector, not bearer-token authentication.
- Idempotency records are process-local until #51 moves them to PostgreSQL.
- There is no `/api/trades/{trade_id}/withdraw` route yet, although the Daml
  `Withdraw` choice exists.
- Audit and transaction-log rows are written only when `DATABASE_URL` is set,
  and only for state-changing requests. No route reads them yet.
- `/api/setup`, `/api/me`, withdrawal, bearer authentication and the audit,
  log and fee-metric read routes remain planned. The current integration routes
  are canonical `/api/holdings` and `/api/trades` paths, with the former
  `/holdings` and `/settlements` paths retained as compatibility aliases.
- The frontend still uses its in-memory mock adapter and has not been changed.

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
| `POST` | `/api/trades/{trade_id}/withdraw` | Exercises `TradeProposal.Withdraw` as the seller |

The former `/holdings` and `/settlements...` paths remain as temporary
backward-compatible aliases. They call the same handlers and ledger code as
the canonical `/api/*` routes, but are excluded from the generated OpenAPI
document so new clients use the official paths.

The canonical compatibility layer does not implement `/api/setup` or the full
`SettlementResult` metadata. Seller withdrawal, bearer authentication and `/api/me` are
implemented for the local demo;
this change does not invent ledger offsets, audit events or fee values.

## Authentication and local identity

Live API requests use an opaque bearer token:

```http
Authorization: Bearer <token>
```

Generate credentials after running `scripts/setup_canton.sh`:

```bash
python3 scripts/setup_demo_auth.py
```

The script reads the external Canton state file and writes only SHA-256 token
hashes, exact BankA/BankB party IDs and expiry timestamps to an external
credentials file. It prints each plaintext token once for the local operator;
never commit or paste those values into source control. Set
`CANTON_CREDENTIALS_FILE` to the same file when starting FastAPI.

The authenticated token determines the exact Canton party used for reads and
commands. A conflicting `X-Dev-Party` header returns `401 E_UNAUTHORIZED`; a
matching header is tolerated but never determines identity.

The legacy `X-Dev-Party` selector is available only when
`CANTON_DEV_MODE=true`. It is disabled by default and must not be enabled in a
shared deployment. The seller, buyer and issuer party IDs are validated against
the configured party mapping; request bodies cannot choose arbitrary parties.

State-changing requests also require:

```http
Idempotency-Key: a-unique-request-key
```

The backend first reserves this key in PostgreSQL in a short committed
transaction. The reservation stores the authenticated party, operation,
SHA-256 request fingerprint and deterministic Canton `commandId`. Only the
reservation owner may submit the command. An identical completed retry returns
the stored result with `replayed: true`; a conflicting body or operation returns
`409 E_DUPLICATE_REQUEST`. A concurrent retry returns `409 E_REQUEST_IN_PROGRESS`
and can safely retry with the same key. The reservation's lease lasts 120
seconds, longer than the slowest request, so a worker that stops in the middle
of a request holds its key for up to that long.

Reservations use `PROCESSING`, `COMPLETED`, `FAILED` and `UNCERTAIN` states.
`FAILED` stores a refusal (a 4xx) and is replayed like a completed result.
Timeouts, lost responses and Canton's `DUPLICATE_COMMAND` answer leave the key
`UNCERTAIN`. A retry with the key then looks for its command ID in Canton's
update stream. If the command committed, the retry answers from that
transaction and records it. If not, the retry submits the command again with
the same command ID; Canton refuses a second copy of a command it already has,
or one whose contract the first copy consumed, so a trade cannot settle twice.
Any other server error (5xx) also leaves the key `UNCERTAIN`, so a retry runs
the request again instead of replaying the error. PostgreSQL is authoritative
across restarts and workers.

## Environment configuration

The client reads deployment-specific values from environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CANTON_JSON_API_URL` | `http://127.0.0.1:7575` | Local JSON Ledger API v2 base URL |
| `CANTON_PACKAGE_NAME` | `canton-settlement` | Daml package-name reference |
| `CANTON_PACKAGE_ID` | state-file package ID, if available | Build-specific DAR package ID; never hard-coded in Python |
| `CANTON_STATE_FILE` | system temp `canton-settlement-parties.json` | Party/package mapping written by setup |
| `CANTON_CREDENTIALS_FILE` | system temp `canton-settlement-credentials.json` | External hashed bearer credentials |
| `CANTON_USER_ID` | `fastapi-dev` | Local Ledger API command user ID |
| `CANTON_DEV_MODE` | `false` | Explicitly enables the local `X-Dev-Party` bypass |
| `CANTON_MEMORY_IDEMPOTENCY_FALLBACK` | `false` | Explicitly permits the non-durable in-memory fallback for local development only |
| `CANTON_TEST_JSON_API_URL` | unset | Explicit JSON API URL for isolated integration tests |
| `CANTON_TEST_PACKAGE_ID` | unset | DAR package ID loaded into the isolated test sandbox |
| `TEST_DATABASE_URL` | unset | Disposable PostgreSQL URL for database and PostgreSQL-backed Canton tests |
| `DATABASE_URL` | unset | PostgreSQL connection string. When set, it is required for idempotency and recording (see `db/README.md`) |

The application does not load a `.env` file automatically. Export these values
in the shell or load them through the team's chosen process manager.

## Setup and run

Use Python 3.11 or newer for the supported backend environment:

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

Generate bearer credentials from the resulting party mapping without changing
the ledger:

```bash
python3 scripts/setup_demo_auth.py
export CANTON_CREDENTIALS_FILE="${TMPDIR:-/tmp}/canton-settlement-credentials.json"
```

Keep the two printed tokens out of Git and pass them to the live frontend only
through its in-memory credential prompt. The script refuses to write inside the
repository and protects the credentials file with owner-only permissions.

That script creates `BankA`, `BankB`, `BondIssuer` and `CashIssuer` when they
do not already exist, then creates 100 `MOCK-BOND` for BankA and 500
`MOCK-CASH` for BankB if matching active holdings are absent. It writes the
actual party IDs and DAR package ID to its temporary state file. Set
`CANTON_SETUP_CASH=400.0` to give BankB 400 `MOCK-CASH` instead, for the F2
variant.

FastAPI keeps the idempotency keys in PostgreSQL, so every `POST` needs the
database. Start it as `db/README.md` describes (`docker compose up -d --wait db`
after copying `.env.example` to `.env`), then start FastAPI from the repository
root with `DATABASE_URL`:

```bash
DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton \
  backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

Without `DATABASE_URL`, reads work but every `POST` returns `503`, unless
`CANTON_MEMORY_IDEMPOTENCY_FALLBACK=true` is set for local development. A
database created before migration `005` needs it applied by hand, as
"Migrations" in `db/README.md` describes.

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
clears the PostgreSQL tables and generates new bearer tokens, because the
restarted sandbox gives the parties new ids. See "Reset the demo" in
`db/README.md`.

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
| `E_REQUEST_IN_PROGRESS` | 409 |
| `E_TRADE_NOT_PENDING` | 404 or 409 |
| `E_UNAUTHORIZED` | 401, 403 or 422 |
| `E_LEDGER_ERROR` | 502 |

Missing or overlong idempotency keys return `400 E_DUPLICATE_REQUEST`;
conflicting reuse returns `409 E_DUPLICATE_REQUEST`; a concurrent request for
the same fingerprint returns `409 E_REQUEST_IN_PROGRESS`. A missing trade returns `404
E_TRADE_NOT_PENDING`, while an already closed or inactive trade returns `409`.
Missing, invalid or expired bearer tokens return `401 E_UNAUTHORIZED`.
Conflicting `X-Dev-Party` headers also return `401`; an authenticated party
attempting an unauthorised trade action returns `403 E_UNAUTHORIZED`.
FastAPI request-validation failures use its standard `422 detail`
shape rather than the custom error envelope.

## Tests

Run isolated HTTP/client tests:

```bash
backend/.venv/bin/pytest -q -m 'not integration and not database'
```

This runs the backend unit/client tests and skips database and Canton integration
tests. The latest Phase 4 verification result was `85 passed, 48 deselected`.

Run the Daml build and Daml Script suite separately:

```bash
cd daml
dpm build
dpm test
```

The default suite uses HTTPX/FastAPI fakes and does not mutate Canton. The
isolated integration suite must use a disposable sandbox on port `7576`, not
the regular development sandbox on `7575`.

With an isolated PostgreSQL instance, the fixture applies migrations `001`–
`005` in a temporary schema and binds that schema to the API's `DATABASE_URL`.
This is the preferred mode because it verifies durable idempotency and
transaction recording:

```bash
TEST_DATABASE_URL=postgresql:///canton_idempotency_test?host=/private/tmp/<pg-root>/socket\&port=55432 \
RUN_CANTON_INTEGRATION=1 \
CANTON_INTEGRATION_ISOLATED=1 \
CANTON_TEST_JSON_API_URL=http://127.0.0.1:7576 \
CANTON_TEST_PACKAGE_ID=<package-id-loaded-into-the-isolated-sandbox> \
CANTON_TEST_USER_ID=canton-integration-tests \
backend/.venv/bin/pytest -q -m integration backend/tests/test_canton_integration.py
```

For the five standalone scenario tests only, PostgreSQL may be omitted when
the development-only fallback is explicitly enabled:

```bash
CANTON_MEMORY_IDEMPOTENCY_FALLBACK=true \
RUN_CANTON_INTEGRATION=1 \
CANTON_INTEGRATION_ISOLATED=1 \
CANTON_TEST_JSON_API_URL=http://127.0.0.1:7576 \
CANTON_TEST_PACKAGE_ID=<package-id-loaded-into-the-isolated-sandbox> \
backend/.venv/bin/pytest -q -m 'integration and not database' backend/tests/test_canton_integration.py
```

The fallback is never implicit, is not restart-safe or multi-worker-safe, and
must not be used for shared or production deployments. The bearer-authenticated
integration test requires `TEST_DATABASE_URL` so its recorded acting parties
can be checked without exposing plaintext credentials.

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

The latest Phase 4 cleanup verification passed all six integration tests in
`27.93s` against the disposable sandbox on port `7576`: five scenario tests
plus the bearer-authenticated test. The suite used the canonical `/api/*`
routes and nested `bondLeg`/`cashLeg` proposal requests:

| Test | Result |
| --- | --- |
| `test_isolated_canton_connectivity_and_contract_visibility` | Passed |
| `test_isolated_successful_proposal_and_atomic_approval` | Passed |
| `test_isolated_insufficient_cash_does_not_partially_settle` | Passed |
| `test_isolated_rejection_unlocks_bond_without_moving_cash` | Passed |
| `test_isolated_observer_contract_is_not_returned_as_owned_holding` | Passed |
| `test_isolated_bearer_auth_maps_party_and_act_as` | Passed with isolated PostgreSQL |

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
| `test_a_withdrawal_is_recorded_and_unlocks_the_bond` | F3 |

The recording suite includes F3 and the PostgreSQL-backed idempotency cases.
The latest real-Canton recording result was `10 passed`; the latest
database-only result was `33 passed, 11 skipped` (the skips are Canton-gated
recording tests when Canton variables are absent).

The live test must not be described as a MainNet or real-funds test. The
current implementation has no MainNet, DevNet or real asset configuration.

## Known limitations

- Bearer authentication uses external opaque-token credentials, but there is no
  production identity provider, token revocation service or refresh-token flow.
- `X-Dev-Party` remains a development-only bypass and must stay disabled outside
  an explicitly configured local environment.
- Idempotency records use PostgreSQL when `DATABASE_URL` is configured. The
  in-memory fallback requires `CANTON_MEMORY_IDEMPOTENCY_FALLBACK=true` and is
  not restart-safe or multi-worker-safe.
- Audit and transaction-log rows are written only when `DATABASE_URL` is set,
  and only for state-changing requests. No route reads them yet.
- `/api/setup` and the audit, log and fee-metric read routes remain planned. The current integration routes
  are canonical `/api/holdings` and `/api/trades` paths, with the former
  `/holdings` and `/settlements` paths retained as compatibility aliases.
- The frontend supports both the bearer-authenticated HTTP adapter and the
  in-memory mock adapter. Audit and fee panels remain mock-only until their
  read endpoints are implemented.

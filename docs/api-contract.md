# API contract: Daml, FastAPI and React

This document is the shared interface note for the settlement demo. It uses
three labels:

- **Implemented** means the current FastAPI application has the route.
- **Mock-only** means the React app can demonstrate the behavior locally, but
  it does not make an HTTP request.
- **Planned** means the route or behavior is part of the agreed architecture
  but is not implemented in the current working tree.

The labels are important: the examples marked planned are a proposed contract
for the teams to agree on, not evidence that the backend already supports
them.

Related documentation:

- [`daml/README.md`](../daml/README.md) explains the current Daml templates
  and choices.
- [`backend/README.md`](../backend/README.md) records the current FastAPI
  routes, Canton integration and test commands.
- [`frontend-mock-api.md`](frontend-mock-api.md) explains the mock adapter and
  its future HTTP mapping.
- [`dashboard-design.md`](dashboard-design.md) describes the dashboard's
  planned reads.

## System boundary

The intended request path is:

```text
React dashboard -> FastAPI -> JSON Ledger API v2 -> Canton sandbox
                         |
                         +-> PostgreSQL for trades, audit and idempotency
```

Canton is the source of truth for active bond and cash holdings. PostgreSQL
must not become a second balance database. The browser should call FastAPI;
it should not call the Ledger API directly.

The current FastAPI integration implements the canonical `/api/holdings` and
`/api/trades` routes against the local ledger. The former `/holdings` and
`/settlements` routes remain temporary backward-compatible aliases and are
hidden from generated OpenAPI. When `DATABASE_URL` is set, state-changing
requests are recorded in PostgreSQL (#43). Production authentication remains
future-facing.

There are two local sandbox roles:

| Sandbox | JSON Ledger API | Ledger API | Purpose |
| --- | ---: | ---: | --- |
| Regular development sandbox | `7575` | `6865` | Manual development and Swagger usage |
| Disposable integration sandbox | `7576` | `6866` | Opt-in state-changing integration tests |

The integration suite requires an explicit non-`7575` URL and
`CANTON_INTEGRATION_ISOLATED=1`; it allocates unique parties and trade IDs in
the disposable sandbox. The regular sandbox must not be used for those tests.

## Authentication and common headers

### Current behavior

The implemented FastAPI routes do not yet have bearer-token authentication.
For local development they use the explicit `X-Dev-Party: BankA` or
`X-Dev-Party: BankB` header, resolved through the state file written by
`scripts/setup_canton.sh`. This is a test selector, not production security.
The seller is derived from this selected party, not from the request body.

The React mock also does not authenticate. Its `bank` value is an in-memory
fixture selection, not an access-control decision.

### Planned behavior

The MVP authentication design from `AGENTS.md` is:

```http
Authorization: Bearer <demo-token>
```

The backend maps the token to a Daml party. It must take the seller from that
mapping rather than trusting a seller supplied by the client. The intended
permissions are:

| Operation | Authenticated party |
| --- | --- |
| Propose | seller / BankA |
| Approve | buyer / BankB |
| Reject | buyer / BankB |
| Withdraw | seller / BankA |
| Read a trade or its holdings | a party to that trade, subject to the agreed read policy |

Every planned state-changing request also carries:

```http
Idempotency-Key: <unique-request-key>
```

The current backend hashes the key into the Canton `commandId` and stores a
process-local replay record. Persistent idempotency in PostgreSQL and bearer
authentication are still planned.

For the implemented routes, `Idempotency-Key` is required on
`POST /api/trades` and both action routes. A missing or overlong key returns
`400 E_DUPLICATE_REQUEST`. Reusing a key for the same party and an identical
request replays the stored result; action responses and replayed proposal
responses set `replayed` to `true`.
Reusing it for a different action or body returns `409 E_DUPLICATE_REQUEST`.
The record is lost when the FastAPI process restarts.

The current header requirements are:

| Route | `X-Dev-Party` | `Idempotency-Key` |
| --- | --- | --- |
| `GET /health` | Not required | Not required |
| `GET /api/holdings`, `GET /api/trades*` | Required | Not required |
| `POST /api/trades` | Required; becomes the seller | Required |
| `POST /api/trades/{id}/approve` | Required; must be the buyer | Required |
| `POST /api/trades/{id}/reject` | Required; must be the buyer | Required |

The former `/holdings` and `/settlements*` paths accept the same headers and
body shapes as compatibility aliases. New clients should use `/api/*`.

## Amount and identifier conventions

- Asset amounts should cross the HTTP boundary as decimal **strings**, such as
  `"100"` and `"500"`. The generated Pydantic request schema also accepts
  JSON numbers because the fields are `Decimal`, but clients should use
  strings to avoid application-level floating-point conversions. Response
  amounts are always strings.
- Daml quantities are `Decimal`; a backend model should preserve their exact
  value when converting them to JSON.
- Canton contract IDs are opaque strings. The API must not make clients parse
  their structure.
- Daml uses `quantity` for bonds and `amount` for cash. The frontend currently
  uses `amount` for both. This naming decision is still open; see the mismatch
  table below.

## Actual generated schemas

The current FastAPI OpenAPI document is generated from these Pydantic models:

```text
HoldingResponse
  contractId: string
  instrument: "MOCK-BOND" | "MOCK-CASH"
  issuer: string
  owner: string
  amount: string
  locked: boolean

TradeResponse
  tradeId: string
  seller: string
  buyer: string
  bondLeg: TradeLeg
  cashLeg: TradeLeg
  unitPrice: string
  status: PENDING_APPROVAL | SETTLED | REJECTED | WITHDRAWN
  proposalId: string
  createdAt: string
  settledAt: string | null

TradeLeg
  instrument: string
  issuer: string
  quantity: string | null
  amount: string | null

ActionResult
  ok: true
  tradeId: string
  status: TradeStatus
  replayed: boolean
```

`SettlementProposalRequest` requires `buyer` and either the official nested
`bondLeg`/`cashLeg` pair or the compatibility `bonds`/`cash` fields. The nested
legs contain `instrument`, `issuer` and a decimal-string `quantity` or
`amount`. The compatibility form accepts optional `bondInstrument` (default
`MOCK-BOND`), `cashInstrument` (default `MOCK-CASH`), `bondIssuer`,
`bondHoldingId`, `tradeId` and `cashIssuer`. For backward compatibility,
`quantity` and `bondQuantity` are aliases for `bonds`, and `cashAmount` is an
alias for `cash`. Nested issuer aliases such as `BondIssuer` and `CashIssuer`
are resolved to the full ledger party IDs before the Daml command is sent.

`ApproveRequest` contains optional `cashHoldingId`. `RejectRequest` contains
optional `reason`. Both action bodies may be `{}`. Contract IDs and party IDs
are opaque strings; clients must not parse their internal structure.

The first `POST /api/trades` response is a `TradeResponse`. When the same
party repeats the identical request with the same key, the backend returns the
stored response with an additional `replayed: true` property. That replay
property is produced by the runtime response path and is not currently listed
in the generated `TradeResponse` OpenAPI schema; clients should tolerate it as
an optional response property.

## Implemented endpoints

These are the live HTTP endpoints currently implemented in `backend/main.py`.

### `GET /health` — Implemented

No authentication. This is a process health check; it does not check Canton or
PostgreSQL.

Response `200 OK`:

```json
{"status":"ok"}
```

### `GET /api/holdings` — Implemented, local Canton

Requires `X-Dev-Party`. It queries party-filtered active contracts, then keeps
only `BondHolding` and `CashHolding` contracts whose Daml `owner` exactly
matches the selected party's full ledger party ID. Observer visibility alone
does not make a contract an owned holding. Amounts are serialized as strings.

```http
GET /api/holdings
X-Dev-Party: BankA
```

Example response:

```json
[
  {
    "contractId":"00bond...",
    "instrument":"MOCK-BOND",
    "issuer":"BondIssuer::...",
    "owner":"BankA::...",
    "amount":"100.0000000000",
    "locked":false
  }
]
```

### `GET /api/trades` and `GET /api/trades/{trade_id}` — Implemented, local Canton

These routes read Canton update history using ledger-effects events. An active
proposal is `PENDING_APPROVAL`; a consuming `Accept`, `Reject` or `Withdraw`
exercise is mapped to `SETTLED`, `REJECTED` or `WITHDRAWN`. `proposalId` is the
opaque Daml `ContractId TradeProposal`.

Successful responses are a `TradeResponse` object for the detail route and an
array of those objects for the collection route. The current implementation
derives `createdAt` and settlement time from Canton transaction metadata; the
values are not fields on the Daml templates.

```json
{
  "tradeId": "demo-001",
  "seller": "BankA::...",
  "buyer": "BankB::...",
  "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer::...", "quantity": "100"},
  "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer::...", "amount": "500"},
  "unitPrice": "5",
  "status": "PENDING_APPROVAL",
  "proposalId": "00proposal...",
  "createdAt": "2026-12-16T00:00:00Z",
  "settledAt": null
}
```

### `POST /api/trades` — Implemented, local Canton

This route exercises the real `BondHolding.ProposeTrade` choice. The official
nested `bondLeg`/`cashLeg` fields are accepted, while the original flat field
names remain supported as compatibility input. Amounts should be sent as
decimal strings.

Request:

```http
POST /api/trades
Content-Type: application/json
X-Dev-Party: BankA
Idempotency-Key: propose-demo-001
```

```json
{
  "tradeId": "demo-001",
  "buyer": "BankB",
  "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
  "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": "500"}
}
```

Response `200 OK`:

```json
{
  "tradeId":"demo-001",
  "seller":"BankA::...",
  "buyer":"BankB::...",
  "bondLeg":{"instrument":"MOCK-BOND","issuer":"BondIssuer::...","quantity":"100"},
  "cashLeg":{"instrument":"MOCK-CASH","issuer":"CashIssuer::...","amount":"500"},
  "unitPrice":"5",
  "status":"PENDING_APPROVAL",
  "proposalId":"00proposal...",
  "createdAt":"2026-12-15T08:00:00Z",
  "settledAt":null
}
```

The seller is derived from `X-Dev-Party`. The backend selects an unlocked bond
holding matching the requested full quantity and determines the buyer's cash
issuer from visible cash holdings unless `cashIssuer` is supplied.

### `POST /api/trades/{trade_id}/approve` — Implemented, local Canton

Requires BankB's development party header and an idempotency key. The optional
`cashHoldingId` is an opaque active `CashHolding` contract ID. If omitted, the
backend selects a visible holding with sufficient cash.

```json
{"cashHoldingId":"00cash..."}
```

The backend returns success only after Canton confirms the atomic Daml
`TradeProposal.Accept` transaction:

```json
{"ok":true,"tradeId":"demo-001","status":"SETTLED","replayed":false}
```

### `POST /api/trades/{trade_id}/reject` — Implemented, local Canton

Requires BankB and exercises `TradeProposal.Reject`. The optional reason is
currently accepted at the HTTP boundary but is not a Daml argument. When
requests are recorded, it is kept in the request's `audit_events` row.

```json
{"reason":"Terms not accepted"}
```

The response uses the same action-result shape with `status: "REJECTED"`.

Both action routes return `200 OK` only after the corresponding Canton
transaction is confirmed. They require `X-Dev-Party` and `Idempotency-Key`.
The approve and reject actions are buyer-only; the seller cannot approve or
reject through the backend.

## Endpoint status

The table separates implemented canonical routes from the remaining planned
routes. Implemented routes currently use the development-only `X-Dev-Party`
header; bearer authentication remains planned.

| Method and path | Intended caller | Intended effect | Status |
| --- | --- | --- | --- |
| `POST /api/setup` | development operator | Allocate parties and issue mock starting holdings | Planned; dev-only |
| `GET /api/me` | authenticated bank | Return the party represented by the bearer token | Planned |
| `GET /api/holdings` | development-selected bank | Read owned active bond and cash holdings from Canton | Implemented; bearer auth planned |
| `POST /api/trades` | development-selected seller | Exercise `BondHolding.ProposeTrade` | Implemented; bearer auth planned |
| `GET /api/trades?status=...` | development-selected party | List visible trades, optionally filtered by status | Implemented; bearer auth planned |
| `GET /api/trades/{id}` | development-selected party | Read one trade | Implemented; bearer auth planned |
| `POST /api/trades/{id}/approve` | development-selected buyer | Exercise `TradeProposal.Accept` atomically | Implemented; compact result only |
| `POST /api/trades/{id}/reject` | development-selected buyer | Exercise `TradeProposal.Reject` | Implemented |
| `POST /api/trades/{id}/withdraw` | authenticated seller | Exercise `TradeProposal.Withdraw` | Planned |
| `GET /api/audit` | dev/research or agreed authorised caller | Read application audit events | Planned |
| `GET /api/logs?format=json\|csv` | dev/research | Read or export transaction logs | Planned |
| `GET /api/metrics/fees` | dev/research | Read estimated fee metrics | Planned |

The remaining planned rows require implementation and route-level tests before
they are marked implemented.

## Candidate JSON shapes and remaining planned fields

The canonical trade and holdings routes now exist, with the development header
and the models described above. The setup, bearer-authentication, audit, fee
and full settlement-result portions remain **candidate wire schemas**. They
require further implementation and agreement before being treated as a
production contract.

### Development setup — planned

Request:

```http
POST /api/setup
Authorization: Bearer <development-operator-token>
Content-Type: application/json
```

```json
{"scenario":"happy-path"}
```

The other documented scenario is:

```json
{"scenario":"insufficient-cash"}
```

The intended setup operation allocates `BankA`, `BankB`, `BondIssuer` and
`CashIssuer`, then creates the mock starting holdings. The exact response
schema, including how generated demo tokens are returned, is not yet defined.
It must not be inferred from the React mock fixture.

### Retrieve holdings — implemented compatibility shape

The frontend's `Holding` type is the closest existing shape. A candidate
response for the authenticated bank is:

```http
GET /api/holdings
X-Dev-Party: BankA
```

```json
[
  {
    "contractId": "00abc...",
    "instrument": "MOCK-BOND",
    "issuer": "BondIssuer",
    "owner": "BankA::...",
    "amount": "100",
    "locked": true
  },
  {
    "contractId": "00def...",
    "instrument": "MOCK-CASH",
    "issuer": "CashIssuer",
    "owner": "BankA::...",
    "amount": "500",
    "locked": false
  }
]
```

The contract ID and values above are examples only. The current implementation
queries active `BondHolding` and `CashHolding` contracts through
`POST /v2/state/active-contracts`, then filters the returned arguments by
`owner == the selected development party`. Bearer-token authentication is the
planned replacement for `X-Dev-Party`.

The team must decide whether to keep the frontend-friendly `amount` field or
expose Daml's more precise names (`quantity` for bonds and `amount` for cash).
The current frontend type does not include `lockedFor`, so a boolean loses the
trade ID that caused a bond to be locked.

### Propose a trade — implemented compatibility shape

In the planned bearer-authenticated form, the seller is taken from the bearer
token and is never trusted from the request body. The current local
implementation derives the seller from `X-Dev-Party` instead.

The canonical route accepts the official separate-leg request shape:

```http
POST /api/trades
X-Dev-Party: BankA
Idempotency-Key: propose-2026-12-001
Content-Type: application/json
```

```json
{
  "tradeId": "TRADE-2026-12-001",
  "buyer": "BankB",
  "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
  "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": "500"}
}
```

The legacy flat form with `bonds`, `cash`, `bondInstrument`, `cashInstrument`
and optional `cashIssuer` remains accepted. For compatibility, `tradeId` may
still be omitted and is generated by the backend; the official plan marks it
as required, so clients should provide it.

The Daml call needs the bond holding, buyer, cash issuer, cash instrument,
cash amount and trade ID. The current backend selects an unlocked bond by
owner, instrument and exact quantity, with an optional `bondHoldingId`.

The current response shape, aligned with the frontend `Trade` type, is:

```json
{
  "tradeId": "TRADE-2026-12-001",
  "seller": "BankA",
  "buyer": "BankB",
  "bondLeg": {
    "instrument": "MOCK-BOND",
    "issuer": "BondIssuer",
    "quantity": "100"
  },
  "cashLeg": {
    "instrument": "MOCK-CASH",
    "issuer": "CashIssuer",
    "amount": "500"
  },
  "unitPrice": "5",
  "status": "PENDING_APPROVAL",
  "proposalId": "00proposal...",
  "createdAt": "2026-12-15T10:00:00Z",
  "settledAt": null
}
```

`proposalId` is a convenient API name for the Daml `TradeProposal` contract ID.
The current Daml template has no `unitPrice`, `createdAt` or `settledAt`
field; those values would come from application/database metadata or ledger
transaction metadata and need a source-of-truth decision.

### Approve a trade — implemented compatibility shape

The frontend handoff currently suggests sending the cash holding ID:

```http
POST /api/trades/TRADE-2026-12-001/approve
X-Dev-Party: BankB
Idempotency-Key: approve-2026-12-001
Content-Type: application/json
```

```json
{"cashHoldingId":"00cash..."}
```

The current Daml choice argument is named `cashHolding`, and its value is a
`ContractId CashHolding`. The implemented
`POST /api/trades/{trade_id}/approve` accepts `cashHoldingId` and converts it
to the Daml argument. The former `/settlements/{trade_id}/approve` path is a
compatibility alias.

Current success response:

```json
{
  "ok": true,
  "tradeId": "TRADE-2026-12-001",
  "status": "SETTLED",
  "replayed": false
}
```

The backend must only return success after Canton confirms the one atomic
transaction. If the buyer has only 400 cash units, the planned response is
`422` with `E_INSUFFICIENT_FUNDS`; the bond and cash holdings must remain
unchanged and the trade must remain pending.

The official `SettlementResult` additionally contains `updateId`, `offset`,
settlement legs and `feeEstimate`. Those fields are not returned yet. When
`DATABASE_URL` is set, the backend stores the update id, offset and fee
estimate in `transaction_log` instead (#43).

### Reject a trade — implemented compatibility shape

The frontend mock supports an optional reason. The Daml `Reject` choice itself
only takes the bond holding contract ID, so the reason would be application
metadata, not a Daml argument.

```http
POST /api/trades/TRADE-2026-12-001/reject
X-Dev-Party: BankB
Idempotency-Key: reject-2026-12-001
Content-Type: application/json
```

```json
{"reason":"Price no longer suitable"}
```

Success response candidate:

```json
{
  "ok": true,
  "tradeId": "TRADE-2026-12-001",
  "status": "REJECTED",
  "replayed": false
}
```

The Daml rejection consumes the proposal and unlocks the original bond. It
does not transfer cash or bonds.

### Withdraw a trade — planned

```http
POST /api/trades/TRADE-2026-12-001/withdraw
Authorization: Bearer <BankA-token>
Idempotency-Key: withdraw-2026-12-001
Content-Type: application/json
```

The request body is currently expected to be empty. The success response would
use the same candidate action-result shape with status `WITHDRAWN`.

### Error envelope — implemented runtime behavior

The frontend already has an `ApiError` type with this general shape:

```json
{
  "status":"FAILED",
  "errorCode":"E_INSUFFICIENT_FUNDS",
  "message":"BankB does not have enough MOCK-CASH"
}
```

Custom application and ledger errors use this envelope:

| Error code | HTTP status | Meaning |
| --- | ---: | --- |
| `E_INSUFFICIENT_FUNDS` | 422 | The cash leg cannot cover the requested amount |
| `E_WRONG_ASSET` | 422 | Instrument or issuer does not match |
| `E_ASSET_LOCKED` | 409 | A holding is already reserved |
| `E_DUPLICATE_REQUEST` | 400 or 409 | Missing/overlong key (`400`) or conflicting key reuse (`409`) |
| `E_TRADE_NOT_PENDING` | 404 or 409 | Trade not found (`404`) or already closed/inactive (`409`) |
| `E_UNAUTHORIZED` | 401, 403 or 422 | Missing development party (`401`), wrong actor/party (`403`), or unknown request party (`422`) |
| `E_LEDGER_ERROR` | 502 | Canton could not complete the command or could not be reached |

FastAPI's own request-validation failures are a separate `422` response with
the standard `{"detail":[...]}` shape rather than the custom `ApiError`
shape. This can occur when required fields are missing or a Decimal value is
invalid. Canton errors are converted by the backend into the custom shape.

Task #25 adds `E_WRONG_ASSET` and `E_ASSET_LOCKED` to the frontend `ErrorCode`
union and display messages. The proposal form explains locked holdings before
submission; the mock submit path follows the current backend precheck, which
returns `E_WRONG_ASSET` for locked holdings. Live HTTP wiring remains #41.

## Daml-to-HTTP mapping

The current Daml contracts are the ledger-side interface:

| HTTP operation | Daml operation | Important authorization |
| --- | --- | --- |
| Propose | `BondHolding.ProposeTrade` | bond owner controls the choice |
| Approve | `TradeProposal.Accept` | buyer controls the choice; both transfer legs are exercised in one transaction |
| Reject | `TradeProposal.Reject` | buyer controls the choice |
| Withdraw | `TradeProposal.Withdraw` | seller controls the choice |
| Holdings | active-contract query | visibility is limited by Daml signatories/observers and API party access |

The current Daml model has `BondHolding`, `CashHolding` and `TradeProposal`.
It does not currently define the earlier-planned `SettlementRecord` template.
Therefore an API `settledAt` field or settlement-history record cannot be
claimed to come from a Daml `SettlementRecord` until that design changes.

## Local sandbox state behavior

The development setup starts with these mock holdings when the matching active
contracts are absent:

- BankA owns `100 MOCK-BOND`.
- BankB owns `500 MOCK-CASH`.

Every holding is an individual Canton contract. A consuming Daml choice archives
its input contract and may create replacement contracts. In the normal happy
path, `Accept` consumes BankB's cash and BankA's locked bond, then creates an
unlocked `500 MOCK-CASH` for BankA and an unlocked `100 MOCK-BOND` for BankB.
Reject and withdraw create an unlocked replacement bond and transfer no cash.
Consequently, multiple active contracts with the same instrument and quantity
can be expected after repeated settlements; they are not necessarily duplicate
HTTP records.

[`scripts/setup_canton.sh`](../scripts/setup_canton.sh) checks only for matching
active starting holdings. It replenishes a missing starting bond or cash
holding; it does not reset, archive or consolidate existing contracts. If a
settlement has consumed the original starting holdings, rerunning setup can
issue another 100 bonds and 500 cash. This increases the total active mock
asset supply and is a development setup limitation, not normal production
settlement behavior.

A newly started in-memory sandbox has no previous ledger state. Stopping the
current instance and starting a fresh one therefore removes all parties,
contracts and transaction history, after which the setup script can initialize
the four parties and starting holdings again.

## Verification record

The repository's current verification commands are:

```bash
cd daml
dpm build
dpm test
```

```bash
backend/.venv/bin/pytest -q
```

The latest recorded Daml Script result was `11 passed`. The latest local
backend unit/client result was `18 passed, 5 deselected` when the integration
marker was explicitly excluded. Running the full backend command without the
integration environment skips the five guarded integration tests.

The isolated integration run used a separate Canton sandbox on ports 7576 and
6866:

```bash
RUN_CANTON_INTEGRATION=1 \
CANTON_INTEGRATION_ISOLATED=1 \
CANTON_TEST_JSON_API_URL=http://127.0.0.1:7576 \
CANTON_TEST_PACKAGE_ID=<package-id-loaded-into-the-isolated-sandbox> \
CANTON_TEST_USER_ID=canton-integration-tests \
backend/.venv/bin/pytest -q -m integration backend/tests/test_canton_integration.py
```

The latest reported isolated integration run passed all five tests against the
disposable sandbox on port `7576`. The tests used the canonical `/api/*`
routes and nested `bondLeg`/`cashLeg` request schema. They covered proposal and
atomic approval, insufficient cash, rejection and bond unlocking, and observer
visibility versus ownership filtering. The run's duration was not recorded in
this review; the regular sandbox on port 7575 was not used.

## Backend and frontend comparison

### Existing backend versus existing frontend

| Topic | Current backend | Current frontend/mock | Mismatch or implication |
| --- | --- | --- | --- |
| Base route | Live canonical `/api/holdings` and `/api/trades` routes; legacy aliases remain | Mock mapping uses the same `/api/*` convention | Frontend can target the canonical paths |
| Propose request | Official nested `bondLeg`/`cashLeg` shape plus flat compatibility fields | Form sends nested legs with string amounts and selected `bondHoldingId`; quantity is the whole holding | Shape aligned; the HTTP adapter and party-ID mapping remain #41 |
| Propose response status | `PENDING_APPROVAL` from Canton-derived state | `PENDING_APPROVAL` | Status now matches |
| Seller identity | Derived from `X-Dev-Party` in local mode | Form uses selected bank; request body omits seller | Map selected bank to development identity for #41; bearer auth remains #50 |
| Holdings | Returns `contractId`, `instrument`, `issuer`, `owner`, `amount`, `locked` from Canton, filtered by Daml owner | `Holding` now includes `owner`; fixtures, view filtering and proposal validation use it | Mock owners are aliases; full Daml IDs still need mapping in #41 |
| Trade identifier | `tradeId` and opaque `proposalId` returned | `tradeId` and `proposalId` expected by the mock | Compatible for the canonical route |
| Approve/reject/withdraw | Approve and reject are live; withdraw is not implemented | Mock supports all three actions | Add withdraw before replacing the mock; audit rows are written when `DATABASE_URL` is set |
| Authentication | Local `X-Dev-Party`; no bearer auth | Mock has a selected `Bank` value | Both are development-only; neither is production authentication |
| Idempotency | `Idempotency-Key` maps to a Canton command ID and process-local replay record | Mock uses `requestId` and replay behavior | Map `requestId` to the header; persist records in PostgreSQL later |

### Existing frontend types/mock versus Daml

| Topic | Frontend/mock | Daml | Decision needed |
| --- | --- | --- | --- |
| Bond amount name | `bondLeg.quantity` | `BondHolding.quantity` | Compatible |
| Cash amount name | `cashLeg.amount` | `CashHolding.quantity`, while `TradeProposal` calls the requested amount `cashAmount` | Keep leg-specific names or standardize on one API name |
| Generic holding amount | `Holding.amount` for both instruments | `quantity` | Decide whether the API normalizes this to `amount` |
| Lock state | `Holding.locked: boolean` | `BondHolding.lockedFor: Optional Text` | Decide whether to expose only a boolean or also the trade ID |
| Proposal ID | `Trade.proposalId` | `ContractId TradeProposal` | Map the opaque Daml contract ID to this field or rename it |
| Status | Four values: pending, settled, rejected, withdrawn | Daml contracts represent lifecycle through consuming/creating contracts; status is not a field | Backend/database derives status; document the derivation |
| Settlement time | `Trade.settledAt` | No field on current templates | Choose ledger transaction time, database time, or a new Daml record |
| Reject reason | Mock action has optional `reason` | `Reject` has no reason argument | Kept in the request's audit row (#43) |
| Choice argument | Mock handoff suggests `cashHoldingId` | Daml choice field is `cashHolding` | Agree on the HTTP name and conversion |

## Decisions to make before implementation

The following points are intentionally not silently resolved by this document:

1. The canonical request and response schema for `POST /api/trades`.
2. Whether a proposal selects a specific bond holding by `contractId`, or the
   backend selects a suitable unlocked holding from the authenticated seller.
3. Whether approval sends `cashHoldingId` and whether the frontend should see
   the Daml-oriented name `cashHolding`.
4. Whether generic holdings use `amount`, or preserve Daml's `quantity`.
5. Whether the API exposes `lockedFor` in addition to `locked`.
6. The source of `tradeId`, `proposalId`, `createdAt` and `settledAt`.
7. The exact `/api/setup` response and the safe development-only format for
   generated demo tokens.
8. Resolved by task #25: the frontend error union includes `E_WRONG_ASSET` and
   `E_ASSET_LOCKED`, with user-facing messages.
9. Which callers may read audit events, logs and fee estimates.
10. Whether a replayed idempotent response returns `200`, `201`, or another
    status while setting `replayed: true`.

Until these decisions are recorded, the candidate examples above should be
treated as review material rather than a promise to frontend or integration
code.

## Beginner's implementation checklist

When the teams start connecting the layers, the safe order is:

1. Add Pydantic request/response models that match the agreed JSON shapes.
2. Add bearer-token-to-party mapping and reject identity supplied by the body.
3. Query active contracts through the JSON Ledger API v2 OpenAPI-defined
   payloads; do not guess the payload from the Daml source alone.
4. Submit one Daml command for each state-changing operation and wait for its
   confirmed result.
5. Only after confirmation, write the corresponding PostgreSQL trade/audit
   row. Record rejected attempts as well.
6. Make the React HTTP adapter call these routes, while keeping the current
   mock adapter useful for frontend development.
7. Add contract/integration tests for the happy path and failure cases F1-F6.

The Daml contracts and frontend code were not changed during the backend
integration. The FastAPI application and its tests were intentionally updated
for this integration milestone.

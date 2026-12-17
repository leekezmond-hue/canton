# Frontend mock API — tasks #10 and #25–28

The React dashboard consumes `DashboardApi` from `frontend/src/types.ts`.
`createMockApi` is the current implementation. It holds a session in memory,
waits 250 ms to exercise loading states, and reads the shared JSON fixture.
Resetting or selecting another example creates a new session.

## Read model and future endpoints

`load(bank, signal?, tradeId?)` returns a composed **frontend view**, not a claim that the
backend already returns this exact object.

Omit `tradeId` for the session's newest proposal; pass a specific ID to select
its detail and audit events. An unknown or inaccessible ID returns `trade: null`,
without falling back to another trade. A read never changes the mock session.

| View field | Contents | Future source |
| --- | --- | --- |
| `bank` | Selected BankA or BankB | Authenticated `GET /api/me` |
| `holdings` | Only that bank's holdings, including `owner`; amounts are decimal strings | `GET /api/holdings` |
| `trade` | Selected trade, or `null` before a proposal exists | `GET /api/trades/{id}` |
| `pendingTrades` | Only `PENDING_APPROVAL` trades involving the selected bank, newest first | `GET /api/trades?status=PENDING_APPROVAL` |
| `auditEvents` | Events for this trade, actor, result, UTC time and optional reason | `GET /api/audit?tradeId=...`; access still needs agreement |
| `feeEstimate` | Fixed, uncalibrated completed-trade example and dated assumptions | `GET /api/metrics/fees`; access still needs agreement |
| `lastError` | Latest failed attempt only when it belongs to the selected trade | Failed action response |

The current plan marks audit and fee endpoints as dev/research. Agree with the
backend team whether these panels belong in a separate dev view or receive a
bank-scoped response before connecting them. The mock bank picker and all-browser
JSON fixture provide no security or privacy boundary.

## Holdings presentation (#28)

`summarizeHoldings(holdings, owner)` keeps only exact owner matches and groups by
`instrument` plus `issuer`. It returns decimal-string `total`, `available` and
`reserved` amounts and individual holding records. Available sums unlocked
holdings; reserved sums locked holdings. Total is their sum. These are derived
frontend values; no API fields or backend schema changed.

The helper uses scaled BigInt and never converts asset amounts to Number. Each
holding must fit the existing Decimal input limits, but the display sum can
exceed a single holding's limit. Invalid amounts and duplicate/missing contract
IDs fail visibly instead of silently discarding records. Zero holdings returned
by the mock remain visible; no holdings means an empty view, not invented zeros.

`HoldingsDashboard` displays the summaries and an expandable table with the
owner, issuer, contract ID, amount and availability. Multiple cash holdings
remain separate in the table: the current backend needs one sufficiently large
cash holding, not merely enough aggregate cash. The bank picker still uses mock
aliases; #41 must resolve the exact live party identity before owner comparisons.

The hook sets `updatedAt` after a successful dashboard read and clears it on a
new read or unknown outcome. This is local UI metadata for **Last refreshed**,
not a field in `DashboardData`, an API response, or a ledger timestamp. During a
write, the view labels its last confirmed snapshot and disables refresh. After
confirmation it reads the new holdings. A read failure or unknown outcome hides
balances behind an error and offers refresh. Reads never reset the mock session.

## Actions

`propose({ bank, requestId, request }, signal)` creates a pending proposal and
returns `{ ok: true, trade, replayed }` or `{ ok: false, error }`. The form uses
the current backend request shape:

| Request field | Form source |
| --- | --- |
| `buyer` | Bank B in the fixed Bank A seller scenario |
| `bondHoldingId` | Selected owned, unlocked bond holding's `contractId` |
| `bondLeg` | `instrument`, `issuer`, and full holding `quantity` as a decimal string |
| `cashLeg` | `MOCK-CASH`, `CashIssuer`, and entered total `amount` as a decimal string |
| `tradeId` | Omitted by the form; the mock/API generates it |

Seller identity is not sent in the body. For #41, map the selected bank to
`X-Dev-Party` in development mode, `requestId` to `Idempotency-Key`, and this
request to `POST /api/trades`. The HTTP response must be wrapped into the
adapter's result type; it is not the wrapper above. Current endpoints are
documented in `api-contract.md`.

The current backend selects a whole bond holding of exactly the requested
quantity. The form therefore keeps quantity read-only and displays a derived
price per bond. Only that informational price may be rounded (marked `≈`);
quantity and total cash stay exact. The form accepts positive decimal strings
with at most 18 integer and 10 fractional digits.

`Holding.owner` is a string. Mock owners, buyers and issuers are short aliases;
live responses contain full Daml party IDs. Resolve IDs at the HTTP adapter
boundary in #41 before comparing owners, rather than assuming an alias equals
a full ID.

The form explains reserved selections with `E_ASSET_LOCKED` and wrong/missing
holdings with `E_WRONG_ASSET`. Both codes now have TypeScript and display support.
The mock submission mirrors the current backend's locked-holding precheck by
returning `E_WRONG_ASSET`; it does not invent a live `E_ASSET_LOCKED` response.
The mock only supports the fixture's `CashIssuer` alias. FastAPI also has native
`422 {detail: ...}` validation errors; mapping those remains part of #41.

Creation reserves the selected holding and adds one `PROPOSE` event without
moving either asset. State retains earlier trades and their reservations; the
dashboard selects the newly created proposal and adds it to the pending list.
Proposal retries reuse a request ID for unchanged form values. Changing values
uses a new ID. Duplicate submissions never create a second proposal.

`act({ bank, tradeId, action, requestId, reason? }, signal)` returns either
`{ ok: true, tradeId, status, replayed }` or `{ ok: false, error }`.

| Mock action | Who can use it | Future HTTP mapping |
| --- | --- | --- |
| `approve` | Buyer | `POST /api/trades/{id}/approve`, with `{ "cashHoldingId": null }` if the agreed API selects the holding |
| `reject` | Buyer | `POST /api/trades/{id}/reject`, with the optional reason |
| `withdraw` | Seller | `POST /api/trades/{id}/withdraw` (not implemented by backend yet) |

An HTTP adapter should use the authenticated party rather than trust `bank`, map
`requestId` to `Idempotency-Key`, preserve that key for retries, and refresh holdings
and trade state after a confirmed result. The UI must not infer settlement from
an accepted/submitted request. Confirm response fields with Kezmond and Tanmay
before replacing the mock adapter; do not call the Ledger API from the browser.

The #27 confirmation dialog captures the trade ID and action when it opens.
`createDecisionRequest` retains a key and body until the outcome is known.
An uncertain transport failure is marked `retrySameRequest` by the frontend
hook; that flag is UI metadata, not an HTTP response field. The reason field
stays frozen during an uncertain retry. A known refusal allows a new attempt
with a fresh key. The dialog closes on confirmed success; failures remain
visible with the entered reason preserved.

After a confirmed decision, the hook reloads holdings, pending trades and the
same trade's detail. Completed/rejected proposals leave the pending list, while
their detail stays visible. F2 leaves the proposal pending. If the write is
confirmed but the read fails, the UI reports the confirmed decision and offers
a read-only refresh; it does not repeat the write or show stale holdings.
Bank, scenario and selection changes cancel stale reads. Refresh reads the
existing session; Reset discards it and reloads the fixture.

## Behaviour already demonstrated

- Approval updates both legs in one mock transition: Bank A → 0 bonds / 500 cash;
  Bank B → 100 bonds / 0 cash.
- Insufficient cash records `FAILED` / `E_INSUFFICIENT_FUNDS`, but the trade stays
  `PENDING_APPROVAL`. Holdings and the bond reservation remain unchanged.
- Rejection/withdrawal releases the reservation without transferring assets.
  A 400-cash scenario keeps 400 cash after either action.
- Invalid roles and actions on closed trades return errors. Identical requests
  with one request ID replay the original result; conflicting reuse returns
  `E_DUPLICATE_REQUEST`. These are mock checks, not backend or Daml enforcement.
- Buttons disable while an action runs. Bank/example changes cancel stale reads.
  Confirmation dialogs support Cancel/Escape, and rejection reasons render as text.
- The multiple-proposals fixture reserves 60 and 40 bonds in two separate whole
  holdings, for 300 and 200 cash respectively. Decisions affect only their named
  trade; previous trades and audit events remain in the model.

The screen starts at **Ready to propose**, with Bank A selected and no trade.
The five original examples and a multiple-proposals example remain selectable.
Live authentication and HTTP wiring remain separate tasks. This change does not
add real settlement or fee calculation.

# Frontend mock API — task #10

The React dashboard consumes `DashboardApi` from `frontend/src/types.ts`.
`createMockApi` is the current implementation. It holds a session in memory,
waits 250 ms to exercise loading states, and reads the shared JSON fixture.
Resetting or selecting another example creates a new session.

## Read model and future endpoints

`load(bank, signal)` returns a composed **frontend view**, not a claim that the
backend already returns this exact object.

| View field | Contents | Future source |
| --- | --- | --- |
| `bank` | Selected BankA or BankB | Authenticated `GET /api/me` |
| `holdings` | Only that bank's holdings; amounts are decimal strings | `GET /api/holdings` |
| `trade` | Trade ID, parties, nested bond/cash legs, status and timestamps | `GET /api/trades/{id}` |
| `auditEvents` | Events for this trade, actor, result, UTC time and optional reason | `GET /api/audit?tradeId=...`; access still needs agreement |
| `feeEstimate` | Fixed, uncalibrated completed-trade example and dated assumptions | `GET /api/metrics/fees`; access still needs agreement |
| `lastError` | Latest failed attempt, separate from trade status | Failed action response |

The current plan marks audit and fee endpoints as dev/research. Agree with the
backend team whether these panels belong in a separate dev view or receive a
bank-scoped response before connecting them. The mock bank picker and all-browser
JSON fixture provide no security or privacy boundary.

## Actions

`act({ bank, tradeId, action, requestId, reason? }, signal)` returns either
`{ ok: true, tradeId, status, replayed }` or `{ ok: false, error }`.

| Mock action | Who can use it | Future HTTP mapping |
| --- | --- | --- |
| `approve` | Buyer | `POST /api/trades/{id}/approve`, with `{ "cashHoldingId": null }` if the agreed API selects the holding |
| `reject` | Buyer | `POST /api/trades/{id}/reject`, with the optional reason |
| `withdraw` | Seller | `POST /api/trades/{id}/withdraw` |

An HTTP adapter should use the authenticated party rather than trust `bank`, map
`requestId` to `Idempotency-Key`, preserve that key for retries, and refresh holdings
and trade state after a confirmed result. The UI must not infer settlement from
an accepted/submitted request. Confirm response fields with Kezmond and Tanmay
before replacing the mock adapter; do not call the Ledger API from the browser.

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

The screen starts with an existing proposal. A proposal-creation form, live
authentication, backend integration and the remaining contract failure cases
remain later tasks. This change does not add real settlement or fee calculation.

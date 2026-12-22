# Frontend integration — issues #41 and #42

The frontend now uses FastAPI by default. It reads ledger-derived statuses and
holdings, creates proposals, and submits buyer approvals/rejections. The
optional mock mode remains available for offline demonstrations and tests.
This implementation starts from the supplied `canton-main(4).zip` snapshot on
22 December 2026, including the merged #25–28 work and the team's recording,
API-test and seed/reset changes. It does not modify ledger contracts, database
migrations, transaction recording, dependency versions or lockfiles.

## Run the integrated demo

Apply the frontend changes **and `backend/main.py`**, then restart FastAPI.
The small new `GET /api/me` route is required; the old backend alone returns 404.

Use the existing setup in [backend/README.md](../backend/README.md), with Node 24
for the frontend and the project's Daml SDK/OpenJDK requirements for Canton.
From the repository root, in separate terminals:

```bash
# Terminal 1: build and keep the local sandbox running
cd daml
dpm build
dpm sandbox --ledger-api-port 6865 --json-api-port 7575 --dar .daml/dist/canton-settlement-0.1.0.dar
```

```bash
# Terminal 2: on a fresh sandbox, allocate the parties and starting holdings
bash scripts/setup_canton.sh
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
backend/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

```bash
# Terminal 3: frontend
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173. The label should say **FastAPI · Local Canton**.
PostgreSQL is optional for this frontend workflow. Configure `DATABASE_URL` as
in the backend guide to record requests; holdings still come from Canton.

To verify the identity route independently:

```bash
curl http://127.0.0.1:8000/api/me -H 'X-Dev-Party: BankA'
```

If ports differ, copy `frontend/.env.example` to `frontend/.env.local`, set
`CANTON_BACKEND_URL`, and restart Vite. Its development and preview servers proxy
`/api` to FastAPI. The browser uses the same origin, so no broad CORS change is
needed. For a deployed static build, configure the same `/api` reverse proxy.
An optional `VITE_API_BASE_URL` specifies an origin/base prefix, excluding `/api`;
a different origin requires deliberate backend CORS configuration.

For an offline demo, set `VITE_DATA_MODE=mock` in `.env.local` and restart Vite.
Mock mode displays its own label, fixtures and Reset control. API mode has no
fixture reset, no mock fallback and no synthetic holdings, audit events or fees.

## Identity and request contract

`GET /api/me` is an additive, read-only development endpoint. It uses the same
`X-Dev-Party` gate as the existing routes and reads the current setup mapping:

```json
{
  "party": "BankA",
  "partyId": "<full BankA party ID>",
  "parties": {
    "BankA": "<full BankA party ID>",
    "BankB": "<full BankB party ID>",
    "BondIssuer": "<full BondIssuer party ID>",
    "CashIssuer": "<full CashIssuer party ID>"
  }
}
```

These are public ledger identifiers, not credentials. The route allocates
nothing, submits no commands, and is disabled when `CANTON_DEV_MODE=false`.
An incomplete or duplicate mapping returns `503 E_LEDGER_ERROR`. Full IDs and
aliases must come from the setup state file; the frontend never parses a prefix.
This supports development integration and does not implement bearer auth or
claim to complete every requirement of backend issue #38/#50.

The HTTP adapter checks identity before reading trades and holdings. Exact
known bank IDs become `BankA`/`BankB` in the existing UI model; the response's
full map remains in `DashboardData.partyIds`. Individual holding owner cells
show the full owner ID, and trade-party labels expose it in their title.
Contract IDs and issuer IDs stay unchanged. Unknown owners/parties, duplicate
identifiers or malformed data produce an error instead of partial balances.

| Operation | HTTP request |
| --- | --- |
| Read identity | `GET /api/me` |
| Read statuses and terms | `GET /api/trades` (all statuses, filtered in the UI for the pending list) |
| Read current owned balances | `GET /api/holdings`, after the trade read |
| Create proposal | `POST /api/trades`, nested `bondLeg`/`cashLeg`, whole `bondHoldingId`, stable client `tradeId` |
| Approve | `POST /api/trades/{id}/approve`, `{ "cashHoldingId": null }` |
| Reject | `POST /api/trades/{id}/reject`, `{ "reason": "..." }` or `null` |

Every request sends `X-Dev-Party`. Every POST sends `Idempotency-Key`.
Seller identity is never put in a proposal body. Amounts remain strings and
use the existing exact decimal helpers. The backend still enforces ownership,
authorisation, asset rules and atomic settlement.

## Status, balances and failure recovery

- A successful read publishes one dashboard view. Polling runs every five
  seconds while the page is visible, pauses while a dialog is open, and skips
  overlapping reads and active writes. Returning to the tab requests a refresh.
- After a confirmed POST or known refusal, read the trade and holdings again.
  `SETTLED`, `REJECTED` and `WITHDRAWN` are backend statuses. `FAILED` describes
  an attempt; it is never invented as a trade status. F2 stays pending.
- Read trade status before holdings, and publish both after both reads succeed.
  This prevents using a balance response requested before the status read.
  These endpoints are separate reads, not a new atomic snapshot API; another
  client's concurrent action may become visible on the next poll.
- During a submission, show the last confirmed balances with a waiting label.
  Never move assets optimistically. A failed read hides stale balances and
  shows refresh controls, rather than displaying zeros.
- A confirmed write with a failed follow-up read keeps the confirmation notice.
  Refresh retries reads only. A stale pending response after a confirmed
  settlement is also withheld until a consistent read arrives.
- A lost connection, timeout, malformed success, or POST 5xx has an unknown
  outcome. Retain the request ID, body and trade ID. Block competing writes
  and bank changes. **Retry same request** (or **Retry previous request** after
  closing the dialog) reuses them; writes are never retried automatically.
- A read can resolve an uncertain proposal or terminal decision without another
  POST. Proposal fields and rejection reasons stay frozen during uncertain
  retries. A known refusal allows a new attempt with a new key.
- FastAPI validation details become readable field messages. Known error codes
  are preserved. Transport/protocol/validation failures without a recognised
  backend code use the UI's generic `E_LEDGER_ERROR` fallback; this does not add
  new backend error codes.
- Changing bank or unmounting cancels reads. Late responses cannot overwrite the
  current bank. Request timeout is 15 seconds. Last refreshed is the browser's
  successful-read time; settlement time is the backend's `settledAt`.

Pending trades remain in the review table. **View trade** also selects completed
or rejected records after refresh/reload. API mode hides withdrawal because no
HTTP route exists. The mock audit/fee panels are hidden because their read
endpoints are not implemented, even though backend recording already exists.

## Rehearsal

1. On the happy-path setup, view Bank A: 100 available bonds. Create a 500-cash
   proposal. The bonds become reserved; the trade is pending.
2. In another tab, select Bank B. The pending trade appears on refresh/poll.
   Approve it: status becomes Settled; Bank B has 100 bonds and no cash holding.
   Bank A's tab refreshes to 500 cash and no bond holding. The real ledger may
   omit spent holdings entirely; the UI does not manufacture zero contracts.
3. On a fresh setup, reject a proposal. Its status becomes Rejected, the pending
   row disappears, and Bank A's 100 bonds are available again.
4. On a freshly restarted test sandbox, use the team's `reset_demo.sh f2`
   workflow. Propose 100 bonds for 500 cash, then approve as Bank B with only
   400 cash. Expect `E_INSUFFICIENT_FUNDS`, pending status and unchanged holdings.
5. Stop FastAPI temporarily. Refresh must show an error without sample values.
   Restart it and refresh. Do not use backend restarts as a retry mechanism:
   the existing server's idempotency cache is process-local until #51.
6. Run desktop/mobile and keyboard checks on the bank selector, proposal and
   decision dialogs, holdings table, completed-trade selector and error recovery.

## Verification in the preparation environment

- `npm test`: 85 passing checks, including HTTP request/response tests, one
  real loopback HTTP transport test, and controller tests for state transitions,
  unknown outcomes, stale reads, cancellation, F2 and refresh recovery.
- Syntax parsing: 21 TS/TSX files and 58 relative imports checked. This is not
  TypeScript type-checking. Modified Python modules compile successfully.
- Four additional backend tests cover `/api/me` identity, access restrictions,
  incomplete mappings and refreshed setup IDs. Execution is pending here.
- `npm ci` failed with npm registry HTTP 403. Build/type-check and lint stop at
  missing `tsc`/`oxlint`; browser rendering has not been tested.
- `pytest` and psycopg dependencies could not be installed; the backend suite
  could not run. Daml/Canton and Docker are unavailable here, so an actual
  React → FastAPI → Canton run remains to be verified locally.

Run `npm test`, `npm run build`, `npm run lint`, and
`backend/.venv/bin/pytest -q backend/tests/test_api.py` after installing dependencies.
Then use the rehearsal above. The HTTP transport test uses a contract fixture
server, not a real Canton node. Keep the team's separate integration sandbox
rules for the existing state-changing backend integration tests.

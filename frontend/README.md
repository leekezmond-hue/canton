# Canton frontend

Issues **#41 and #42** connect the #25–28 dashboard to FastAPI by default.
Proposals, approvals and rejections use real HTTP calls to the local Canton
backend. Statuses and holdings refresh after decisions and every five seconds.
The supplied `canton-main(4).zip` snapshot (22 December 2026) is the base.

See [frontend-api-integration.md](../docs/frontend-api-integration.md) for the
full setup, identity contract, failure recovery, rehearsal and verification limits.
Apply the included `backend/main.py` change and restart FastAPI: its new
read-only `/api/me` endpoint supplies the exact demo party mapping.

## Run the dashboard

Use **Node.js 24** (also specified in `.nvmrc`). From the repository root:

```bash
cd frontend
npm ci
npm run dev
```

First start and seed Canton and run FastAPI on port 8000 as described in the
integration guide. Open <http://127.0.0.1:5173>. The dashboard starts as **Bank A**
and reads the existing ledger state. A fresh happy-path setup has 100 bonds
and a buyer with 500 cash. If port 5173 is occupied, run
`npm run dev -- --port 5174` and use the URL Vite prints.

The app includes a pending trades list, bank-specific holdings, trade details, confirmation dialogs,
settlement progress and completed-trade selection. Activity and illustrative fee
panels are available only in offline mock mode, since their HTTP read routes
are not implemented.
Only the authenticated bank's holdings are shown in API mode; the bank picker is
hidden there and cannot grant another bank's permissions. In mock mode, the
existing bank picker remains an unrestricted fixture perspective.

## Optional mock mode

Copy `.env.example` to `.env.local`, set `VITE_DATA_MODE=mock`, and restart Vite
for the fixture walkthroughs below. These examples do not call FastAPI. Default
API mode never falls back to mock data and has no Reset or Withdraw button.
Use the integration guide's rehearsal for the real local ledger workflow.

## Try the mock workflow

1. Click **New proposal**. Bank A is the seller; Bank B is the buyer. Select an
   owned, unlocked bond holding and enter the **total** cash payment. Quantity is
   the full holding, matching the current backend. The default payment is 500.
2. Create the proposal. Its status becomes **Pending approval**, and the bonds
   are reserved. Switch to **Bank B**, approve and confirm. Bank B gets 100 bonds
   and has 0 cash. Switch to **Bank A** to see 0 bonds and 500 cash.
3. Load **Pending approval** again. Reject with an optional reason; the reason
   appears in the activity log. Bank A's bonds become available again.
4. Load **Pending approval**, switch to Bank A and withdraw the proposal.
5. Load **Insufficient cash**. Bank B has 400 cash and a failed attempt is shown.
   The trade stays pending and Bank A's 100 bonds stay reserved. Approving again
   records another failed attempt. Rejecting or withdrawing unlocks the bonds
   without changing the 400 cash.
6. Load **Ready to propose** and try a blank, zero or negative payment. The form
   explains the error. Cancel/Escape leaves holdings unchanged. After creating a
   proposal, open the form again to see that the reserved holding is unavailable.
7. Use **Reset** to reload the selected example. Reloading the browser starts a
   fresh session. The Settled, Rejected and Withdrawn examples are also selectable.

## Try tasks #26 and #27

1. Load **Multiple pending proposals** and switch to **Bank B**. The list shows
   two proposals, newest first: 40 bonds for 200 cash and 60 bonds for 300 cash.
   This separate fixture starts with two whole holdings totalling 100 bonds;
   it does not add a bond-splitting feature to the API.
2. Click **Review** on either row. Its terms, status and activity appear below.
   The selected row is highlighted. **Refresh** keeps this session and selection;
   **Reset** reloads the sample.
3. Click **Approve trade**. The dialog shows the exact trade ID, parties and
   amounts. Cancel/Escape makes no change. Confirming removes only that trade
   from the pending list and updates holdings. Its settled detail stays visible.
4. Review the remaining proposal, click **Reject**, enter an optional reason
   and confirm. It leaves the pending list, its bonds become available again,
   and the reason appears in that trade's activity. Closed trades have no actions.
5. Load **Insufficient cash**, review the proposal as Bank B and approve.
   The dialog stays open with `E_INSUFFICIENT_FUNDS`. Close it to see the trade
   still pending, with unchanged holdings and bonds still reserved. Reject it
   to release the bonds.
6. Switch to **Bank A**. The seller can review its proposals and withdraw in
   the mock demo, but cannot approve or reject them.

Controls disable during submission. A confirmed error keeps the dialog and
reason available. If a response is lost, **Retry same request** keeps the same
trade, action, body and request ID, preventing another decision. A later attempt
after a known refusal receives a new ID. Errors belong to the selected trade;
reviewing another row does not show the first trade's error.

## Try task #28: holdings dashboard

The **Holdings** section shows **Total owned**, **Available** and **Reserved** for
each asset and issuer. It combines separate holdings of the same asset/issuer
using exact decimal arithmetic. It includes only holdings whose `owner` exactly
matches the selected bank. It never combines bond and cash values into a
portfolio value, or pools different issuers.

1. Start at **Ready to propose**, Bank A. Bond total and available are both 100;
   reserved is 0. Create a proposal: total stays 100, available becomes 0 and
   reserved becomes 100. No asset has changed owner yet.
2. Load **Multiple pending proposals**. Bank A's 60- and 40-bond holdings appear
   in one summary card. Expand **Individual holdings** to see amounts, owner,
   issuer, contract IDs and availability for each holding.
3. Switch to Bank B and reject the 40-bond proposal. Return to Bank A: total is
   100, available is 40, reserved is 60. Approve the remaining 60-bond trade as
   Bank B, then check both banks:

   | Bank | Bond total / available / reserved | Cash total / available / reserved |
   | --- | --- | --- |
   | Bank A | 40 / 40 / 0 | 300 / 300 / 0 |
   | Bank B | 60 / 60 / 0 | 200 / 200 / 0 |

4. **Refresh** reloads the current session without resetting it. The UTC
   **Last refreshed** time records a successful dashboard read in the browser;
   it is not a ledger settlement timestamp. **Reset** still resets the example.
5. Load **Insufficient cash** and try approval. Bank B keeps 400 cash; Bank A
   keeps 100 reserved bonds. Rejection or withdrawal releases the reservation.

While a decision is running, the section labels the displayed balances as the
last confirmed snapshot. Loading and failed reads show their own states, not
zero balances. An empty response shows **No owned holdings**; an actual returned
zero holding remains visible. Invalid amounts or duplicate contract IDs show
an error instead of misleading totals. On narrow screens cards stack, and the
details table scrolls horizontally with keyboard focus support.

Available cash can be split between holdings. The current backend requires one
cash holding to cover the payment; a sufficient aggregate total alone does not
guarantee approval. The dashboard explains this when multiple cash holdings exist.

The fee panel is a fixed completed-trade illustration from the team plan, not a
running charge for clicks. Its assumptions are dated 11 December 2026 and remain
uncalibrated. Mock state changes do not prove Canton settlement or authorisation.

## Files to work in

| File | Purpose |
| --- | --- |
| `src/mocks/data/settlement.json` | Starting holdings with owners, trade, sample audit events, fee estimate and seven scenarios |
| `src/types.ts` | Shared TypeScript types; decimal amounts are strings |
| `src/mocks/model.ts` | Pure mock transitions and bank-specific view projection |
| `src/mocks/api.ts` | Async mock adapter, cancellation and duplicate-request handling |
| `src/useDashboard.ts`, `src/lib/dashboard-controller.ts` | API/mock selection, polling, read cancellation, confirmed snapshots and uncertain request recovery |
| `src/api/http.ts` | FastAPI adapter, exact identity mapping, response validation, timeouts and error translation |
| `src/components/` | Holdings, trade, timeline, activity, fees and confirmation dialog |
| `src/components/ProposalDialog.tsx` | Proposal fields, validation feedback, submission and retry state |
| `src/components/PendingTrades.tsx`, `src/components/ActionDialog.tsx` | Pending list and confirmations tied to a specific trade |
| `src/lib/proposal.ts`, `src/lib/errors.ts` | Proposal validation and user-facing error labels |
| `src/lib/trades.ts`, `src/lib/decision.ts` | Party/status filtering, action permissions and decision retry IDs |
| `src/components/HoldingsDashboard.tsx`, `src/lib/holdings.ts` | Asset/issuer summaries, exact ownership filtering, individual holdings and refresh states |
| `src/App.tsx`, `src/styles.css` | Dashboard composition and responsive styling |
| `tests/*.test.mjs` | Proposal validation, holding summaries, exact amounts, reservations, settlement and retry tests |

Edit `settlement.json` to change the sample data. Keep decimal values quoted.
Scenario actions derive settled/rejected/withdrawn views from the same seed so
balances and status cannot drift independently. Mock balance arithmetic uses
scaled BigInt, not floating-point numbers.

See `../docs/frontend-mock-api.md` for the handoff to FastAPI. The original
standalone design remains in `design/dashboard.html`; it is the #9 prototype,
not the React application.

## Checks

Run inside `frontend/`:

| Command | Purpose |
| --- | --- |
| `npm test` | 85 checks; runs on Node 24 without installing packages |
| `npm run typecheck` | Check React source and Vite config after installing dependencies |
| `npm run lint` | Run Oxlint after installing dependencies |
| `npm run build` | Type-check and build the app into `dist/` |
| `npm run preview` | Serve an existing build at <http://127.0.0.1:4173> |

Validation on 22 December 2026: all 85 frontend checks passed, including the
61 previous checks and 24 HTTP/controller checks. Syntax in 21 TS/TSX files and
58 relative imports was also checked. This is not a TypeScript type-check.

Dependency installation returned npm HTTP 403. Build/type-check and lint remain
blocked by missing `tsc`/`oxlint`; browser rendering is unverified. Python syntax
checks passed, but missing test/database dependencies prevented the backend
suite from running. There is no Canton runtime here. Run the full checks and
integrated rehearsal locally; details are in the integration guide.

The existing `package-lock.json` is unchanged. Generated dependencies and build
files are ignored by git.
Package versions carry forward task #8's Vite starter; Node 24 is required for
the dependency-free TypeScript mock tests.

Use a feature branch and one teammate's PR review, as described in `../AGENTS.md`.

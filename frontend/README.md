# Canton frontend

The React dashboard uses FastAPI by default. Each tab signs in as one bank.
The local Canton demo exchanges simulated bonds for simulated cash. For the
setup and API contract see the [integration guide](../docs/frontend-api-integration.md).

## Run the dashboard

Use **Node.js 24** (also specified in `.nvmrc`). From the repository root:

```bash
cd frontend
npm ci
npm run dev
```

First start and seed Canton and run FastAPI on port 8000 as described in the
integration guide. Open <http://127.0.0.1:5173> in two tabs. Use the token
values printed by `scripts/setup_demo_auth.py` to sign in as Bank A (seller)
and Bank B (buyer) separately. Keep credentials out of source files and
screenshots. Reloading or logging out clears the tab's session.

The dashboard shows only the signed-in bank's holdings. Bank A proposes or
withdraws. Bank B approves or rejects. The dashboard reads status and balances
after a decision and every five seconds while visible, pausing for open dialogs.
The buyer can review a new proposal in their tab. Activity and fee estimates
are fixture examples available only in mock mode.

## Phase 4 demo checks (#54–57)

| Issue | What to check |
| --- | --- |
| #54 Error messages | Try **Insufficient cash** as Bank B in mock mode. Approval explains how much cash is needed and why the trade stays pending. Expand the error code for details. |
| #55 Loading states | Refresh while looking at a trade. Confirmed balances stay visible during a read. If the read fails, balances disappear until a successful retry. Submitting a decision disables repeat clicks. |
| #56 Settlement history | In **Multiple pending proposals**, reject one as Bank B and approve the other. Search by part of a trade ID, filter by outcome and select **View**. A failed attempt stays in the pending list until the proposal closes. |
| #57 Presentation | Check the signed-in bank, reserved bonds, action buttons and progress steps at desktop and phone widths. On a phone the pending and history rows turn into cards. |

A session that receives HTTP 401 returns to sign-in and drops its open forms,
trade selection and balances. A permission refusal (403) keeps the session open.
If the result of a submission is unknown, use **Check status** after closing
the dialog or **Retry same request** within it. Avoid starting a new request.

## Optional mock mode

Copy `.env.example` to `.env.local`, set `VITE_DATA_MODE=mock`, and restart Vite
for the fixture walkthroughs below. These examples do not call FastAPI. Default
API mode never falls back to mock data. Only mock mode has a bank picker and **Reset**.
Use the integration guide's rehearsal for the real local ledger workflow.

## Try the mock workflow

1. Click **New proposal**. Bank A is the seller; Bank B is the buyer. Select an
   owned, unlocked bond holding and enter the **total** cash payment. Quantity is
   the full holding, matching the current backend. The default payment is 500.
2. Create the proposal. Its status becomes **Pending approval**, and the bonds
   are reserved. Switch to **Bank B**, approve and confirm. Bank B gets 100 bonds
   and has 0 cash. Switch to **Bank A** to see 0 bonds and 500 cash.
3. Load **Pending approval** and switch to Bank B. Reject with an optional reason. The reason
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
2. Click **Review** or **Selected** on either row. Its terms, status and activity appear below.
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
   **Updated** time records a successful dashboard read in the browser. **Reset** still resets the example.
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
| `src/components/SettlementHistory.tsx` | Closed outcomes, ID search, filtering and UTC timestamps |
| `src/components/CredentialEntry.tsx`, `src/components/Feedback.tsx` | Token sign-in, connection recovery, errors and loading |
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
| `npm test` | Regression tests on Node 24, including HTTP fixtures, session handling and history. No package install required. |
| `npm run typecheck` | Check React source and Vite config after installing dependencies |
| `npm run lint` | Run Oxlint after installing dependencies |
| `npm run build` | Type-check and build the app into `dist/` |
| `npm run preview` | Serve an existing build at <http://127.0.0.1:4173> |

The tests run without a Canton node. For a release, also run the build and
lint checks and rehearse the two-bank flow against a seeded sandbox using
the [integration guide](../docs/frontend-api-integration.md).

Use a feature branch and one teammate's PR review, as described in `../AGENTS.md`.

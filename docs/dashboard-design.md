# Dashboard design — task #9

Open `frontend/design/dashboard.html` in a browser. It is a self-contained,
interactive design prototype: no server, npm install or network access is needed.
All values and events are sample data. The confirmation dialogs only change the
prototype; they never submit a transaction.

## Layout

| Area | Purpose | Later API connection |
| --- | --- | --- |
| Bank selector | Preview the seller's or buyer's view | Demo token and `GET /api/me` |
| Holdings | Show the selected bank's total, available and reserved assets | `GET /api/holdings` |
| Trade proposal | Show the two legs, participants, status and permitted actions | `GET /api/trades/{id}`; approve, reject and withdraw endpoints |
| Settlement progress | Make the current workflow step understandable | Confirmed trade state and audit events |
| Trade activity | Show who did what and the result | `GET /api/audit?tradeId=...`; confirm bank access with backend |
| Fee estimate | Display a clearly labelled estimate and its assumptions | `GET /api/metrics/fees`; confirm dev/research access before exposing it in a bank view |

The desktop layout uses a compact sidebar, holdings at the top, a main trade
panel and a narrower progress/fee column. Below 680 px, panels stack into one
column. The activity table can scroll horizontally on small screens.

## States to review

- **Pending approval:** Bank A has 100 bonds reserved; Bank B has 500 cash.
  Bank B can preview approval/rejection. Bank A can preview withdrawal.
- **Settled:** Bank A has 500 cash and no bonds; Bank B has 100 bonds and no cash.
- **Rejected / withdrawn:** starting holdings are restored to availability;
  the proposal has no further actions.
- **Insufficient cash (F2):** Bank B has 400 cash. Show the error separately from
  the trade status: the trade stays `PENDING_APPROVAL`, Bank A's bonds stay
  reserved, and no assets move.

Use the preview-state selector to reset or inspect each case. Sample audit times
are explicitly dated. The fee panel is a fixed **completed-trade illustration**
from the team plan, not a charge incurred by the selected state. Its assumptions
are dated 11 December 2026 and marked uncalibrated.

## React implementation — task #10

The layout is implemented as React components: `BankSelector`,
`HoldingsCards`, `TradeCard`, `SettlementProgress`, `ActivityTable` and
`FeeEstimatePanel`, plus `ActionDialog`. `frontend/src/mocks/data/settlement.json`
supplies the example trade, bank holdings, audit events and fee illustration.
Decimal amounts stay strings, with exact arithmetic for mock balance changes.
Failed approval attempts remain separate from trade status. The demo selector
does not replace authentication.

All panels now use the same mock session through an async adapter. See
`frontend/README.md` for running the React app and `docs/frontend-mock-api.md` for
integration notes. Kezmond and Tanmay own actual authorisation and settlement;
Wei Feng supplies fee estimates.

The standalone HTML remains the design deliverable for #9. The React dashboard
implements #10 with mock JSON; real API integration is still a later task.

## Review status

Task #10: 20 mock-logic checks passed, and TS/TSX syntax and relative imports
were checked. Full TypeScript, lint, build and React browser checks remain
unverified because npm dependencies could not be installed (registry HTTP 403).

For the original task #9 prototype:

HTML references and JavaScript syntax were checked. Preview-state transitions
were checked in isolation with a DOM stub: bank switching, approval, insufficient
cash, rejection, withdrawal, cancellation and rejection-reason text all passed.
Browser rendering could not be inspected because the preparation environment's
browser could not access the local preview. Desktop/mobile appearance and
keyboard interaction still need a visual check when reviewing the file locally.

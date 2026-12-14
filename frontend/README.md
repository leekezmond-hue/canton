# Canton frontend

Task #10 implements the task #9 dashboard in React + TypeScript, using JSON
fixtures and an in-memory mock API. It runs independently of FastAPI, PostgreSQL
and Canton. No credentials or environment variables are needed.

## Run the dashboard

Use **Node.js 24** (also specified in `.nvmrc`). From the repository root:

```bash
cd frontend
npm install
npm run dev
```

Open <http://127.0.0.1:5173>. The dashboard starts as **Bank B** with a pending
proposal: 100 MOCK-BOND for 500 MOCK-CASH. If port 5173 is occupied, run
`npm run dev -- --port 5174` and use the URL Vite prints.

The app includes bank-specific holdings, a trade proposal, confirmation dialogs,
settlement progress, an activity log and a dated illustrative fee estimate.
Only the selected bank's holdings are shown. The bank picker changes the demo
perspective; it is not authentication.

## Try the mock workflow

1. As **Bank B**, approve the pending trade and confirm. Bank B gets 100 bonds
   and has 0 cash. Switch to **Bank A** to see 0 bonds and 500 cash.
2. Load **Pending approval** again. Reject with an optional reason; the reason
   appears in the activity log. Bank A's bonds become available again.
3. Load **Pending approval**, switch to Bank A and withdraw the proposal.
4. Load **Insufficient cash**. Bank B has 400 cash and a failed attempt is shown.
   The trade stays pending and Bank A's 100 bonds stay reserved. Approving again
   records another failed attempt. Rejecting or withdrawing unlocks the bonds
   without changing the 400 cash.
5. Use **Reset** to reload the selected example. Reloading the browser starts a
   fresh session. The Settled, Rejected and Withdrawn examples are also selectable.

The fee panel is a fixed completed-trade illustration from the team plan, not a
running charge for clicks. Its assumptions are dated 11 December 2026 and remain
uncalibrated. Mock state changes do not prove Canton settlement or authorisation.

## Files to work in

| File | Purpose |
| --- | --- |
| `src/mocks/data/settlement.json` | Starting holdings, trade, sample audit events, fee estimate and five scenarios |
| `src/types.ts` | Shared TypeScript types; decimal amounts are strings |
| `src/mocks/model.ts` | Pure mock transitions and bank-specific view projection |
| `src/mocks/api.ts` | Async mock adapter, cancellation and duplicate-request handling |
| `src/useDashboard.ts` | Loading, bank/scenario selection and action state |
| `src/components/` | Holdings, trade, timeline, activity, fees and confirmation dialog |
| `src/App.tsx`, `src/styles.css` | Dashboard composition and responsive styling |
| `tests/mock-settlement.test.mjs` | Tests against the actual mock model and adapter |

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
| `npm test` | 20 mock-logic checks; runs on Node 24 without installing packages |
| `npm run typecheck` | Check React source and Vite config after installing dependencies |
| `npm run lint` | Run Oxlint after installing dependencies |
| `npm run build` | Type-check and build the app into `dist/` |
| `npm run preview` | Serve an existing build at <http://127.0.0.1:4173> |

Validation on 14 December 2026: all 20 mock-logic checks passed. TS/TSX source
syntax and relative imports were also checked with an available Babel parser.
This was not a TypeScript type-check or a React browser test.

Dependency installation returned HTTP 403 from the npm registry in the
preparation environment. Consequently `npm run build` stopped at missing `tsc`,
and `npm run lint` stopped at missing `oxlint`. The production build, full
TypeScript check and browser rendering remain unverified. Run them after
`npm install`, and check the dashboard and dialogs on desktop and mobile.

The first successful install creates `package-lock.json`; commit it so teammates
can use `npm ci`. Generated dependencies and build files are ignored by git.
Package versions carry forward task #8's Vite starter; Node 24 is required for
the dependency-free TypeScript mock tests.

Use a feature branch and one teammate's PR review, as described in `../AGENTS.md`.

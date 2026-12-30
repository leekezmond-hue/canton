# Sample records

The two files here come from one run of `backend/sample_run.py` at 17:42 UTC on 30 Dec 2026. The run sent the happy path and the failure cases F1 to F6 through the API, as BankA and BankB with bearer tokens, against a freshly set up `dpm sandbox` (Daml SDK 3.8.0) with recording in PostgreSQL turned on.

- `transaction_log.csv` has one row for every command the run submitted to the ledger, committed or rejected. It is the research export from `backend/export.py`, so `db/README.md` ("Export for the research note") describes its columns. The script fills `scenario` with each trade's case.
- `settlements.json` has one example for the happy path and one for each failure case. Each example has its trades (rows from `trades`), a timeline with one entry per API request (from `audit_events`, with the trade's status after the request) and the ledger commands of those requests (some of the `transaction_log` columns).

## The run

Every trade is BankA selling 100 MOCK-BOND to BankB. BankA has one bond holding, so each case before the happy path ends by unlocking it for the next one.

| Case | Trade | Requests | Rows in `transaction_log` |
| --- | --- | --- | --- |
| F1 | `sample-f1` | BankA proposes for 500 MOCK-CASH; BankB rejects | `PROPOSE`, `REJECT` |
| F2 | `sample-f2` | BankA proposes for 600 MOCK-CASH, more than BankB's 500. BankB approves without naming a cash holding, and the API refuses with `422 E_INSUFFICIENT_FUNDS` before submitting. BankB approves naming its 500 holding, and Canton rejects the command with the same code. BankA withdraws | `PROPOSE`, `APPROVE` (`REJECTED`), `WITHDRAW` |
| F3 | `sample-f3` | BankA proposes, then withdraws | `PROPOSE`, `WITHDRAW` |
| F4 | `sample-f4` | BankA proposes, tries to approve its own proposal (`403 E_UNAUTHORIZED`), then withdraws | `PROPOSE`, `WITHDRAW` |
| F6 | `sample-f6`, `sample-f6-second` | BankA proposes, then proposes `sample-f6-second` with the same bonds (`422 E_WRONG_ASSET`, nothing submitted), then withdraws the first | `PROPOSE`, `WITHDRAW` |
| happy-path | `sample-happy` | BankA proposes for 500 MOCK-CASH; BankB approves, and one transaction moves both assets | `PROPOSE`, `APPROVE` |
| F5 | `sample-happy` | BankB sends the same approval again with the same `Idempotency-Key` (`200`, `replayed: true`), then a rejection with that key (`409 E_DUPLICATE_REQUEST`) | none |

At the end BankA holds 500 MOCK-CASH and BankB holds 100 MOCK-BOND.

## Checks

After the run the script compares the stored rows with the ledger (#59) and exits with status 1 if any check fails. All of them passed for these files.

- Each `COMMITTED` row's command id, offset, synchronizer and created and archived templates match the transaction in the acting bank's update stream from Canton.
- No `REJECTED` row's command id appears in that stream.
- `transaction_log` has one row for each transaction the run committed, and no others.
- The commands that `audit_events` records as submitted are exactly the commands in `transaction_log`, so the requests refused before submission (F2 without a holding, F4, F5 and F6) have no row and no fee.
- The fee columns equal what `backend/fee_model.py` gives for the row's step and outcome.
- `notional` is the trade's price on the committed `APPROVE` and 0 on every other row, and `currency` is `MOCK-CASH`.
- Each trade's status in `trades` equals the status the API derives from the ledger, and the settled trade's `settle_update_id` is its `APPROVE` row.
- The final holdings are the ones above.

## Making the files again

Restart the sandbox, run `bash scripts/reset_demo.sh` (happy path, not `f2`), and start the API with `DATABASE_URL`. Then, from the repository root, with the tokens that `reset_demo.sh` printed:

```bash
BankA_TOKEN=<token> BankB_TOKEN=<token> DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton \
  backend/.venv/bin/python -m backend.sample_run
```

The script refuses to start unless BankA holds 100 MOCK-BOND, BankB holds 500 MOCK-CASH and `transaction_log` is empty, so the files only ever hold one run. It overwrites both files. `--out` writes them somewhere else and `--api` points at another API address.

## Limitations

- Update ids, command ids, contract ids and offsets belong to that one sandbox and change with every run. Party ids are shortened to the name before `::`.
- The fee columns are estimates from `docs/fee-assumptions.md`, not measurements. The sandbox charges no fees, and `calibrated` is false on every row.
- The issuance of the starting holdings is not in `transaction_log`, because `scripts/setup_canton.sh` calls the Ledger API directly rather than going through the API. Dex's data spec asks for setup to be recorded separately, and nothing records it yet.
- F2 asks 600 MOCK-CASH from BankB's 500 instead of using the `f2` seed (400 against a price of 500), so that one run covers every case. The cause of the failure is the same: BankB has no cash holding large enough.
- F2, F4 and F6 end `WITHDRAWN` because BankA withdraws to unlock its bonds. Left alone, those trades would stay `PENDING_APPROVAL`.
- `recorded_at` and the timeline's `at` are when PostgreSQL stored the row, in UTC. The settlement time is the trade's `settled_at`, the `effectiveAt` of the Accept transaction.

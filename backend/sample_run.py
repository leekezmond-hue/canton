"""Run every demo case through the API once and write the sample records (#72).

The script sends the happy path and the failure cases F1 to F6 to a running
FastAPI server as BankA and BankB, then:

* labels each trade's ``transaction_log`` rows with its case in ``scenario``,
* writes ``transaction_log.csv`` (the research export) and
  ``settlements.json`` (each case's trades, status timeline and ledger
  commands) to ``samples/``, and
* checks the recorded rows against Canton's update stream, the audit trail
  and the fee model (#59), and exits with status 1 if any check fails.

It needs a sandbox just set up by ``scripts/reset_demo.sh`` (happy path:
BankA 100 MOCK-BOND, BankB 500 MOCK-CASH), an empty ``transaction_log``, the
API running with ``DATABASE_URL``, and the tokens ``setup_demo_auth.py``
printed. Run it from the repository root with the API's environment:

    BankA_TOKEN=... BankB_TOKEN=... DATABASE_URL=postgresql://... \\
        backend/.venv/bin/python -m backend.sample_run
"""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from typing import Any

import httpx
from psycopg import Connection

from .canton_client import CantonClient
from .db import (
    Database,
    get_trade,
    list_audit_events,
    list_trades,
    list_transaction_log,
    set_transaction_log_scenario,
)
from .db_models import Trade
from .export import _plain, export_record, short_name, write_csv
from .fee_model import fee_columns
from .main import Settings
from .transaction_logger import _ledger_columns

START = ({"MOCK-BOND": Decimal(100)}, {"MOCK-CASH": Decimal(500)})  # BankA, BankB
END = ({"MOCK-CASH": Decimal(500)}, {"MOCK-BOND": Decimal(100)})

# The scenario label of each trade's transaction_log rows.
SCENARIOS = {
    "sample-happy": "happy-path",
    "sample-f1": "F1",
    "sample-f2": "F2",
    "sample-f3": "F3",
    "sample-f4": "F4",
    "sample-f6": "F6",
}

# The examples in settlements.json: case, what it shows, its trades, and for F5
# the Idempotency-Key whose requests it is about.
EXAMPLES = (
    ("happy-path", "BankB approves, and one Canton transaction moves 100 MOCK-BOND to BankB and 500 MOCK-CASH to BankA.",
     ("sample-happy",), None),
    ("F1", "BankB rejects. The proposal is archived and BankA's bonds are unlocked.", ("sample-f1",), None),
    ("F2", "BankA asks 600 MOCK-CASH and BankB holds 500. The API refuses an approval that names no cash holding "
           "before submitting it. Canton rejects an approval that names BankB's 500 MOCK-CASH holding, and nothing "
           "moves. BankA then withdraws the proposal to unlock its bonds for the next case.", ("sample-f2",), None),
    ("F3", "BankA withdraws before BankB decides. The proposal is archived and the bonds are unlocked.",
     ("sample-f3",), None),
    ("F4", "BankA tries to approve its own proposal and gets 403 before anything is submitted. BankA then withdraws "
           "the proposal.", ("sample-f4",), None),
    ("F5", "BankB sends the happy-path approval again with the same Idempotency-Key and gets the stored answer with "
           "replayed true. Reusing the key for a rejection gets 409. Neither request reaches Canton, so the trade "
           "has one APPROVE command.", ("sample-happy",), "sample-happy-approve"),
    ("F6", "BankA proposes a second trade with the bonds the first one reserved, and the API refuses it with "
           "E_WRONG_ASSET before submitting. BankA then withdraws the first proposal.",
     ("sample-f6", "sample-f6-second"), None),
)

STATUS_AFTER = {"PROPOSE": "PENDING_APPROVAL", "APPROVE": "SETTLED", "REJECT": "REJECTED", "WITHDRAW": "WITHDRAWN"}
LOG_FIELDS = (
    "step", "acting_party", "outcome", "error_code", "command_id", "update_id", "ledger_offset",
    "created_templates", "archived_templates", "notional", "currency", "est_fee_usd", "est_cc_burned",
)


class Api:
    """The FastAPI server, called as BankA or BankB with their bearer tokens."""

    def __init__(self, url: str, tokens: dict[str, str]) -> None:
        self.http = httpx.Client(base_url=url, timeout=60.0)
        self.tokens = tokens

    def get(self, bank: str, path: str) -> Any:
        response = self.http.get(path, headers=self._auth(bank))
        response.raise_for_status()
        return response.json()

    def post(self, bank: str, path: str, key: str, body: dict[str, Any] | None = None, *,
             expect: tuple[int, str]) -> dict[str, Any]:
        """Send one request. Stop the run unless it gets the expected HTTP status and trade status or error code."""

        response = self.http.post(path, headers={**self._auth(bank), "Idempotency-Key": key}, json=body or {})
        answer = response.json()
        got = (response.status_code, answer.get("errorCode") or answer.get("status"))
        if got != expect:
            raise SystemExit(f"{bank} POST {path} answered {got}, expected {expect}: {answer}")
        return answer

    def _auth(self, bank: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[bank]}"}


def proposal(trade_id: str, cash: str = "500") -> dict[str, Any]:
    return {
        "tradeId": trade_id,
        "buyer": "BankB",
        "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
        "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": cash},
    }


def run_cases(api: Api) -> None:
    """Every request of the run, in order. Each case before the happy path leaves BankA's bonds unlocked."""

    api.post("BankA", "/api/trades", "sample-f1-propose", proposal("sample-f1"), expect=(200, "PENDING_APPROVAL"))
    api.post("BankB", "/api/trades/sample-f1/reject", "sample-f1-reject", {"reason": "Terms not accepted"},
             expect=(200, "REJECTED"))

    api.post("BankA", "/api/trades", "sample-f2-propose", proposal("sample-f2", cash="600"),
             expect=(200, "PENDING_APPROVAL"))
    api.post("BankB", "/api/trades/sample-f2/approve", "sample-f2-approve", expect=(422, "E_INSUFFICIENT_FUNDS"))
    [cash] = [item["contractId"] for item in api.get("BankB", "/api/holdings") if item["instrument"] == "MOCK-CASH"]
    api.post("BankB", "/api/trades/sample-f2/approve", "sample-f2-approve-with-holding", {"cashHoldingId": cash},
             expect=(422, "E_INSUFFICIENT_FUNDS"))
    api.post("BankA", "/api/trades/sample-f2/withdraw", "sample-f2-withdraw", expect=(200, "WITHDRAWN"))

    api.post("BankA", "/api/trades", "sample-f3-propose", proposal("sample-f3"), expect=(200, "PENDING_APPROVAL"))
    api.post("BankA", "/api/trades/sample-f3/withdraw", "sample-f3-withdraw", expect=(200, "WITHDRAWN"))

    api.post("BankA", "/api/trades", "sample-f4-propose", proposal("sample-f4"), expect=(200, "PENDING_APPROVAL"))
    api.post("BankA", "/api/trades/sample-f4/approve", "sample-f4-approve", expect=(403, "E_UNAUTHORIZED"))
    api.post("BankA", "/api/trades/sample-f4/withdraw", "sample-f4-withdraw", expect=(200, "WITHDRAWN"))

    api.post("BankA", "/api/trades", "sample-f6-propose", proposal("sample-f6"), expect=(200, "PENDING_APPROVAL"))
    api.post("BankA", "/api/trades", "sample-f6-second-propose", proposal("sample-f6-second"),
             expect=(422, "E_WRONG_ASSET"))
    api.post("BankA", "/api/trades/sample-f6/withdraw", "sample-f6-withdraw", expect=(200, "WITHDRAWN"))

    api.post("BankA", "/api/trades", "sample-happy-propose", proposal("sample-happy"), expect=(200, "PENDING_APPROVAL"))
    api.post("BankB", "/api/trades/sample-happy/approve", "sample-happy-approve", expect=(200, "SETTLED"))
    # F5: the same approval again, then the same key for a different request.
    replay = api.post("BankB", "/api/trades/sample-happy/approve", "sample-happy-approve", expect=(200, "SETTLED"))
    if replay.get("replayed") is not True:
        raise SystemExit(f"The repeated approval was not replayed: {replay}")
    api.post("BankB", "/api/trades/sample-happy/reject", "sample-happy-approve", expect=(409, "E_DUPLICATE_REQUEST"))


def balances(api: Api, bank: str) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for item in api.get(bank, "/api/holdings"):
        totals[item["instrument"]] = totals.get(item["instrument"], Decimal(0)) + Decimal(item["amount"])
    return totals


def trade_record(trade: Trade) -> dict[str, Any]:
    row = {name: _plain(value) for name, value in trade.model_dump().items()}
    for name in ("seller", "buyer", "bond_issuer", "cash_issuer"):
        row[name] = short_name(row[name])
    return row


def settlements(conn: Connection) -> list[dict[str, Any]]:
    """The examples for settlements.json, from the stored trades, audit_events and transaction_log rows."""

    statuses: dict[str, str] = {}
    timeline = []
    for event in list_audit_events(conn):
        if event.outcome == "OK":
            statuses[event.trade_id] = STATUS_AFTER[event.action]
        timeline.append({
            "at": _plain(event.at),
            "trade_id": event.trade_id,
            "party": short_name(event.actor),
            "action": event.action,
            "http_status": event.http_status,
            "outcome": event.outcome,
            "status": statuses.get(event.trade_id),  # the trade's status after this request
            "idempotency_key": event.idempotency_key,
            "replayed": event.detail.get("replayed", False),
            "command_id": event.detail.get("commandId"),
            "message": event.detail.get("message"),
        })
    log = [export_record(row) for row in list_transaction_log(conn)]

    examples = []
    for case, description, trade_ids, key in EXAMPLES:
        steps = [step for step in timeline if step["trade_id"] in trade_ids and key in (None, step["idempotency_key"])]
        commands = {step["command_id"] for step in steps}
        examples.append({
            "case": case,
            "description": description,
            "trades": [trade_record(trade) for trade_id in trade_ids if (trade := get_trade(conn, trade_id))],
            "timeline": steps,
            "transaction_log": [{name: row[name] for name in LOG_FIELDS} for row in log if row["command_id"] in commands],
        })
    return examples


def check(conn: Connection, api: Api, ledger: CantonClient, parties: dict[str, str], begin: int) -> list[str]:
    """Compare the recorded rows with Canton, the audit trail and the fee model (#59). Return the problems."""

    problems: list[str] = []
    rows = list_transaction_log(conn)
    bank_of = {party: bank for bank, party in parties.items()}
    streams = {bank: {tx["updateId"]: tx for tx in ledger.updates(parties[bank], begin_exclusive=begin)}
               for bank in ("BankA", "BankB")}

    for row in rows:
        stream = streams[bank_of[row.acting_party]]
        if row.outcome == "REJECTED":
            if any(tx.get("commandId") == row.command_id for tx in stream.values()):
                problems.append(f"{row.command_id} is logged as REJECTED, but Canton committed it")
            continue
        tx = stream.get(row.update_id)
        if tx is None:
            problems.append(f"{row.update_id} is not in the acting party's update stream")
            continue
        seen = _ledger_columns(row.acting_party, {"transaction": tx})
        if (tx.get("commandId"), tx.get("offset"), tx.get("synchronizerId"),
                sorted(seen["created_templates"]), sorted(seen["archived_templates"])) != (
                row.command_id, row.ledger_offset, row.synchronizer_id,
                sorted(row.created_templates), sorted(row.archived_templates)):
            problems.append(f"{row.update_id} differs from Canton's transaction")

    # update_id is unique in transaction_log, so equal sets mean one row per transaction.
    if {row.update_id for row in rows if row.update_id} != set(streams["BankA"]) | set(streams["BankB"]):
        problems.append("transaction_log does not hold one row for each transaction the run committed")

    submitted = Counter(event.detail["commandId"] for event in list_audit_events(conn) if "commandId" in event.detail)
    if submitted != Counter(row.command_id for row in rows):
        problems.append("the commands in audit_events differ from the commands in transaction_log")

    for row in rows:
        fees = fee_columns(row.step, committed=row.outcome == "COMMITTED")
        if row.model_dump(include=set(fees)) != fees or row.est_net_cc != row.est_cc_burned - row.est_cc_rewarded:
            problems.append(f"{row.command_id} has fee columns that differ from the fee model")
        moved = (row.step, row.outcome) == ("APPROVE", "COMMITTED")
        if (row.notional, row.currency) != (get_trade(conn, row.trade_id).price if moved else 0, "MOCK-CASH"):
            problems.append(f"{row.command_id} has the wrong notional or currency")

    for trade in list_trades(conn):
        if api.get("BankA", f"/api/trades/{trade.trade_id}")["status"] != trade.status:
            problems.append(f"{trade.trade_id} has a different status on the ledger")
        approvals = {row.update_id for row in rows if row.trade_id == trade.trade_id and row.step == "APPROVE"}
        if trade.status == "SETTLED" and trade.settle_update_id not in approvals:
            problems.append(f"{trade.trade_id} names a settlement update that is not logged")

    if (balances(api, "BankA"), balances(api, "BankB")) != END:
        problems.append("the final holdings are not BankA 500 MOCK-CASH and BankB 100 MOCK-BOND")
    return problems


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the demo cases through the API and write the sample records.")
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="the FastAPI server")
    parser.add_argument("--out", default="samples", type=Path, help="directory for the two files")
    args = parser.parse_args(argv)

    tokens = {bank: os.getenv(f"{bank}_TOKEN", "") for bank in ("BankA", "BankB")}
    if not all(tokens.values()):
        parser.error("set BankA_TOKEN and BankB_TOKEN to the tokens scripts/setup_demo_auth.py printed")
    try:
        database = Database.from_env()
    except RuntimeError as exc:
        parser.error(str(exc))

    api = Api(args.api, tokens)
    settings = Settings()
    ledger = CantonClient(settings.api_url, user_id=settings.user_id)  # the API's user, which sees its command ids
    try:
        with database.transaction() as conn:
            if list_transaction_log(conn) or (balances(api, "BankA"), balances(api, "BankB")) != START:
                parser.error("this needs a sandbox just set up by scripts/reset_demo.sh and an empty transaction_log")
        parties = api.get("BankA", "/api/me")["parties"]
        begin = ledger.ledger_end()
        run_cases(api)
        with database.transaction() as conn:
            for trade_id, scenario in SCENARIOS.items():
                set_transaction_log_scenario(conn, trade_id, scenario)
        with database.transaction() as conn:
            records = [export_record(row) for row in list_transaction_log(conn)]
            examples = settlements(conn)
            problems = check(conn, api, ledger, parties, begin)
    finally:
        database.close()

    args.out.mkdir(parents=True, exist_ok=True)
    with open(args.out / "transaction_log.csv", "w", newline="", encoding="utf-8") as out:
        write_csv(records, out)
    with open(args.out / "settlements.json", "w", newline="\n", encoding="utf-8") as out:
        json.dump(examples, out, indent=2)
        out.write("\n")
    print(f"Wrote {len(records)} ledger commands and {len(examples)} examples to {args.out}")
    for problem in problems:
        print(f"Check failed: {problem}")
    if problems:
        sys.exit(1)
    print("Every check passed: the rows match Canton's update stream, the audit trail and the fee model.")


if __name__ == "__main__":
    main()

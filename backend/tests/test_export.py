"""The research export's records, CSV and JSON, without a database."""

import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import json

from backend.db_models import TransactionLogEntry
from backend.export import COLUMNS, export_record, short_name, write_csv, write_json


A = "BankA::1220aa"
B = "BankB::1220bb"


def entry(**changes) -> TransactionLogEntry:
    values = {
        "log_id": 7,
        "recorded_at": datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc),
        "trade_id": "trade-1",
        "step": "APPROVE",
        "acting_party": B,
        "command_id": "fastapi-abc",
        "outcome": "COMMITTED",
        "update_id": "1220update",
        "ledger_offset": 57,
        "synchronizer_id": "sandbox::1220sync",
        "created_templates": ["BondHolding", "CashHolding"],
        "archived_templates": ["TradeProposal", "BondHolding", "CashHolding"],
        "stakeholders": [A, B, "CashIssuer::1220dd"],
        "notional": Decimal("500.0000000000"),
        "currency": "MOCK-CASH",
        "est_traffic_bytes": 20_032,
        "est_fee_usd": Decimal("1.2019200000"),
        "est_net_cc": Decimal("17.5426920046"),
    }
    values.update(changes)
    return TransactionLogEntry(**values)


def test_a_record_uses_short_names_counts_and_exact_amounts():
    record = export_record(entry())
    assert list(record) == list(COLUMNS)
    assert record["acting_party"] == "BankB"
    assert record["stakeholders"] == ["BankA", "BankB", "CashIssuer"]
    assert (record["created_count"], record["archived_count"]) == (2, 3)
    assert record["notional"] == "500.0000000000" and record["est_net_cc"] == "17.5426920046"
    assert record["recorded_at"] == "2026-12-17T09:00:00Z"
    assert record["synchronizer_id"] == "sandbox::1220sync"  # only party ids are shortened


def test_csv_has_a_header_and_reads_back():
    out = io.StringIO()
    write_csv([export_record(entry()), export_record(entry(log_id=8, outcome="REJECTED", error_code="E_INSUFFICIENT_FUNDS",
                                                            update_id=None, ledger_offset=None, created_templates=[]))], out)
    rows = list(csv.DictReader(io.StringIO(out.getvalue())))
    assert out.getvalue().splitlines()[0] == ",".join(COLUMNS)
    assert rows[0]["created_templates"] == "BondHolding;CashHolding"
    assert rows[0]["stakeholders"] == "BankA;BankB;CashIssuer"
    assert rows[0]["est_fee_usd"] == "1.2019200000"
    assert rows[1]["update_id"] == "" and rows[1]["created_templates"] == "" and rows[1]["created_count"] == "0"
    assert rows[1]["error_code"] == "E_INSUFFICIENT_FUNDS"


def test_json_keeps_lists_and_nulls():
    out = io.StringIO()
    write_json([export_record(entry(scenario=None))], out)
    [record] = json.loads(out.getvalue())
    assert record["created_templates"] == ["BondHolding", "CashHolding"]
    assert record["scenario"] is None
    assert record["notional"] == "500.0000000000"


def test_an_empty_log_gives_a_header_only():
    out = io.StringIO()
    write_csv([], out)
    assert out.getvalue() == ",".join(COLUMNS) + "\n"


def test_short_name_keeps_a_name_without_a_fingerprint():
    assert short_name("BankA::1220aa") == "BankA"
    assert short_name("BankA") == "BankA"


def test_zero_amounts_and_other_time_zones_are_written_plainly():
    # PostgreSQL returns a zero NUMERIC(28,10) as Decimal("0E-10").
    record = export_record(entry(notional=Decimal("0E-10"), est_cc_rewarded=Decimal("0E-10"),
                                 recorded_at=datetime(2026, 12, 17, 17, 0, tzinfo=timezone(timedelta(hours=8)))))
    assert record["notional"] == record["est_cc_rewarded"] == "0.0000000000"
    assert record["recorded_at"] == "2026-12-17T09:00:00Z"

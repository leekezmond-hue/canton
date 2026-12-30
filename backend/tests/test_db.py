"""PostgreSQL tests for backend/db.py.

They run only when TEST_DATABASE_URL is set, for example to the local Compose
database. Each run creates its own schema, applies every file in
db/migrations/ to it, and drops it at the end, so existing tables and data are
never touched:

    TEST_DATABASE_URL=postgresql://canton:<password>@127.0.0.1:5432/canton pytest -q -m database
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
import json

import psycopg
import pytest

from backend.db import (
    claim_stale_idempotency_record,
    get_idempotency_record,
    get_trade,
    insert_audit_event,
    insert_trade,
    insert_transaction_log_entry,
    list_audit_events,
    list_trades,
    list_transaction_log,
    reserve_idempotency_record,
    save_idempotency_record,
    set_transaction_log_scenario,
    update_idempotency_result,
    update_trade_status,
)
from backend.db_models import NewAuditEvent, NewIdempotencyRecord, NewTrade, NewTransactionLogEntry
from backend.export import COLUMNS, main as export_main
from backend.transaction_logger import LedgerCommand, log_command


pytestmark = pytest.mark.database

A = "BankA::1220aa"
B = "BankB::1220bb"
SETTLED_AT = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)


def new_trade(trade_id: str = "trade-1") -> NewTrade:
    return NewTrade(
        trade_id=trade_id,
        seller=A,
        buyer=B,
        bond_instrument="MOCK-BOND",
        bond_issuer="BondIssuer::1220cc",
        quantity="100",
        cash_instrument="MOCK-CASH",
        cash_issuer="CashIssuer::1220dd",
        price="500",
        proposal_cid="00proposal",
    )


def test_trade_round_trip_keeps_exact_amounts(db):
    with db.transaction() as conn:
        stored = insert_trade(conn, new_trade())
    with db.transaction() as conn:
        read = get_trade(conn, "trade-1")
    assert read == stored
    assert read.quantity == Decimal("100") and str(read.quantity) == "100.0000000000"
    assert read.price == Decimal("500")
    assert read.status == "PENDING_APPROVAL"
    assert read.created_at.tzinfo is not None


def test_settling_a_trade_records_its_update(db):
    with db.transaction() as conn:
        insert_trade(conn, new_trade())
        settled = update_trade_status(conn, "trade-1", "SETTLED", settle_update_id="1220update", settled_at=SETTLED_AT)
    assert settled.status == "SETTLED"
    assert settled.settle_update_id == "1220update"
    assert settled.settled_at == SETTLED_AT
    assert settled.updated_at >= settled.created_at


def test_a_closed_trade_cannot_change_status(db):
    with db.transaction() as conn:
        insert_trade(conn, new_trade())
        update_trade_status(conn, "trade-1", "REJECTED")
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction() as conn:
            update_trade_status(conn, "trade-1", "SETTLED", settle_update_id="1220update", settled_at=SETTLED_AT)
    with db.transaction() as conn:
        assert get_trade(conn, "trade-1").status == "REJECTED"


def test_settled_status_without_its_update_is_refused(db):
    with db.transaction() as conn:
        insert_trade(conn, new_trade())
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction() as conn:
            update_trade_status(conn, "trade-1", "SETTLED")


def test_updating_a_missing_trade_raises_lookup_error(db):
    with pytest.raises(LookupError):
        with db.transaction() as conn:
            update_trade_status(conn, "no-such-trade", "REJECTED")


def test_list_trades_filters_by_status(db):
    with db.transaction() as conn:
        insert_trade(conn, new_trade("trade-1"))
        insert_trade(conn, new_trade("trade-2"))
        update_trade_status(conn, "trade-2", "WITHDRAWN")
    with db.transaction() as conn:
        assert [t.trade_id for t in list_trades(conn)] == ["trade-1", "trade-2"]
        assert [t.trade_id for t in list_trades(conn, "WITHDRAWN")] == ["trade-2"]


def test_writes_in_one_transaction_roll_back_together(db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            insert_trade(conn, new_trade())
            insert_audit_event(conn, NewAuditEvent(actor=A, action="PROPOSE", trade_id="trade-1", outcome="OK"))
            raise RuntimeError("the ledger result could not be read")
    with db.transaction() as conn:
        assert get_trade(conn, "trade-1") is None
        assert list_audit_events(conn) == []


def test_audit_events_keep_their_detail_and_order(db):
    with db.transaction() as conn:
        first = insert_audit_event(
            conn, NewAuditEvent(actor=A, action="PROPOSE", trade_id="trade-1", outcome="OK", http_status=200)
        )
        second = insert_audit_event(
            conn,
            NewAuditEvent(
                actor=B,
                action="APPROVE",
                trade_id="trade-1",
                outcome="E_INSUFFICIENT_FUNDS",
                http_status=422,
                idempotency_key="approve-demo-001",
                detail={"message": "No suitable cash holding is visible to the buyer.", "reason": None},
            ),
        )
        insert_audit_event(conn, NewAuditEvent(actor=A, action="VIEW", trade_id="trade-2", outcome="OK"))
    with db.transaction() as conn:
        events = list_audit_events(conn, "trade-1")
    assert [e.id for e in events] == [first.id, second.id]
    assert events[1].detail == {"message": "No suitable cash holding is visible to the buyer.", "reason": None}
    assert events[0].detail == {}


def test_transaction_log_stores_a_committed_step_and_computes_net_cc(db):
    entry = NewTransactionLogEntry(
        scenario="happy-path",
        trade_id="trade-1",
        step="APPROVE",
        acting_party=B,
        command_id="fastapi-" + "1" * 64,
        outcome="COMMITTED",
        update_id="1220update",
        ledger_offset=57,
        created_templates=["BondHolding", "CashHolding"],
        archived_templates=["TradeProposal", "BondHolding", "CashHolding"],
        stakeholders=[A, B],
        notional="500",
        assumptions_version="2026-12-11",
        recipients=4,
        est_message_bytes=20000,
        traffic_price_usd_per_mb="60",
        cc_price_usd="0.068514",
        reward_ratio="0",
        est_traffic_bytes=20032,
        est_billable_bytes=20032,
        est_fee_usd="1.20192",
        est_cc_burned="17.5426920046",
        est_cc_rewarded="0",
    )
    with db.transaction() as conn:
        stored = insert_transaction_log_entry(conn, entry)
    assert stored.est_net_cc == Decimal("17.5426920046")
    assert stored.created_templates == ["BondHolding", "CashHolding"]
    assert stored.notional == Decimal("500")
    assert stored.calibrated is False


def test_transaction_log_stores_a_rejected_command_without_an_update(db):
    with db.transaction() as conn:
        insert_transaction_log_entry(
            conn,
            NewTransactionLogEntry(
                trade_id="trade-1",
                step="APPROVE",
                acting_party=B,
                command_id="fastapi-" + "2" * 64,
                outcome="REJECTED",
                error_code="E_INSUFFICIENT_FUNDS",
            ),
        )
        insert_transaction_log_entry(
            conn,
            NewTransactionLogEntry(
                trade_id="trade-2", step="PROPOSE", acting_party=A, command_id="fastapi-" + "3" * 64,
                outcome="COMMITTED", update_id="1220other", ledger_offset=12,
            ),
        )
    with db.transaction() as conn:
        rows = list_transaction_log(conn, "trade-1")
    assert len(rows) == 1
    assert rows[0].update_id is None and rows[0].error_code == "E_INSUFFICIENT_FUNDS"
    assert rows[0].created_templates == [] and rows[0].est_net_cc is None


def test_logged_commands_keep_the_research_columns(db):
    approve = LedgerCommand(
        step="APPROVE", acting_party=B, command_id="fastapi-" + "5" * 64, trade_id="trade-1",
        cash_amount=Decimal("500"), cash_instrument="MOCK-CASH",
    )
    reply = {"transaction": {"updateId": "1220logged", "offset": 58, "synchronizerId": "sandbox::1220sync", "events": []}}
    with db.transaction() as conn:
        rejected = log_command(conn, approve, error_code="E_INSUFFICIENT_FUNDS")
        committed = log_command(conn, approve, response=reply)
    with db.transaction() as conn:
        assert list_transaction_log(conn, "trade-1") == [rejected, committed]
    assert committed.currency == "MOCK-CASH" and committed.synchronizer_id == "sandbox::1220sync"
    assert committed.notional == Decimal("500") and committed.est_net_cc == Decimal("17.5426920046")
    assert rejected.notional == 0 and rejected.est_net_cc == 0 and rejected.synchronizer_id is None


def test_a_trades_rows_can_be_labelled_with_their_scenario(db):
    for trade_id in ("trade-1", "trade-1", "trade-2"):
        command = LedgerCommand(step="PROPOSE", acting_party=A, command_id=f"fastapi-{trade_id}", trade_id=trade_id)
        with db.transaction() as conn:
            log_command(conn, command, error_code="E_LEDGER_ERROR")
    with db.transaction() as conn:
        assert set_transaction_log_scenario(conn, "trade-1", "F2") == 2
    with db.transaction() as conn:
        assert [(row.trade_id, row.scenario) for row in list_transaction_log(conn)] == [
            ("trade-1", "F2"), ("trade-1", "F2"), ("trade-2", None),
        ]


def test_the_export_command_writes_csv_and_json(db, tmp_path, monkeypatch):
    approve = LedgerCommand(step="APPROVE", acting_party=B, command_id="fastapi-" + "6" * 64, trade_id="trade-1",
                            cash_amount=Decimal("500"), cash_instrument="MOCK-CASH")
    other = LedgerCommand(step="PROPOSE", acting_party=A, command_id="fastapi-" + "7" * 64, trade_id="trade-2")
    with db.transaction() as conn:
        log_command(conn, approve, error_code="E_INSUFFICIENT_FUNDS")
        log_command(conn, approve, response={"transaction": {"updateId": "1220e", "offset": 60, "events": []}})
        log_command(conn, other, response={"transaction": {"updateId": "1220f", "offset": 61, "events": []}})
    monkeypatch.setenv("DATABASE_URL", db.pool.conninfo)  # the export opens its own pool on the test schema

    export_main(["--out", str(tmp_path / "log.csv")])
    lines = (tmp_path / "log.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(COLUMNS) and len(lines) == 4
    assert ",trade-1,,APPROVE,BankB," in lines[1] and ",REJECTED,E_INSUFFICIENT_FUNDS," in lines[1]

    export_main(["--format", "json", "--trade-id", "trade-1", "--out", str(tmp_path / "log.json")])
    records = json.loads((tmp_path / "log.json").read_text(encoding="utf-8"))
    assert [r["outcome"] for r in records] == ["REJECTED", "COMMITTED"]
    assert records[1]["notional"] == "500.0000000000" and records[1]["est_net_cc"] == "17.5426920046"
    assert records[0]["notional"] == "0.0000000000"  # a zero NUMERIC comes back as Decimal("0E-10")


def idempotency_record(party: str = A, request_hash: str = "a" * 64) -> NewIdempotencyRecord:
    return NewIdempotencyRecord(
        party=party,
        idempotency_key="approve-demo-001",
        action="APPROVE",
        trade_id="trade-1",
        request_hash=request_hash,
        command_id="fastapi-" + "4" * 64,
        http_status=200,
        response={"ok": True, "tradeId": "trade-1", "status": "SETTLED", "replayed": False},
    )


def test_an_idempotency_record_is_stored_once(db):
    with db.transaction() as conn:
        first, stored = save_idempotency_record(conn, idempotency_record())
    assert stored is True
    with db.transaction() as conn:
        again, stored_again = save_idempotency_record(conn, idempotency_record(request_hash="b" * 64))
    assert stored_again is False
    assert again == first and again.request_hash == "a" * 64
    assert again.response["status"] == "SETTLED"


def test_another_party_can_use_the_same_key(db):
    with db.transaction() as conn:
        save_idempotency_record(conn, idempotency_record(A))
        _, stored = save_idempotency_record(conn, idempotency_record(B))
    assert stored is True
    with db.transaction() as conn:
        assert get_idempotency_record(conn, B, "approve-demo-001").party == B
        assert get_idempotency_record(conn, A, "unknown-key") is None


def processing_record(key: str = "processing-key", owner: str = "worker-1", lease: datetime | None = None) -> NewIdempotencyRecord:
    return NewIdempotencyRecord(
        party=A,
        idempotency_key=key,
        action="APPROVE",
        trade_id="trade-1",
        request_hash="c" * 64,
        command_id="fastapi-" + "c" * 64,
        processing_state="PROCESSING",
        processing_owner=owner,
        lease_expires_at=lease or datetime.now(timezone.utc),
    )


def test_processing_reservation_can_be_completed_once_and_replayed_after_restart(db):
    with db.transaction() as conn:
        reserved, inserted = reserve_idempotency_record(conn, processing_record())
        assert inserted is True and reserved.processing_state == "PROCESSING"
        completed = update_idempotency_result(
            conn, party=A, idempotency_key="processing-key", owner="worker-1",
            state="COMPLETED", response={"ok": True, "tradeId": "trade-1"}, http_status=200,
        )
        assert completed.processing_state == "COMPLETED"
    with db.transaction() as conn:
        replay = get_idempotency_record(conn, A, "processing-key")
        assert replay is not None and replay.response == {"ok": True, "tradeId": "trade-1"}


def test_stale_processing_reservation_is_claimed_as_uncertain(db):
    with db.transaction() as conn:
        reserve_idempotency_record(conn, processing_record("stale-key", lease=datetime(2020, 1, 1, tzinfo=timezone.utc)))
        claimed = claim_stale_idempotency_record(
            conn, A, "stale-key", "recovery-worker", datetime.now(timezone.utc),
        )
        assert claimed is not None
        assert claimed.processing_state == "UNCERTAIN"
        assert claimed.processing_owner == "recovery-worker"


def test_concurrent_reservations_have_one_winner(db):
    key = "concurrent-key"

    def reserve(owner: str):
        record = processing_record(key, owner, datetime.now(timezone.utc) + timedelta(seconds=30))
        with db.transaction() as conn:
            return reserve_idempotency_record(conn, record)[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, ("worker-a", "worker-b")))
    assert sorted(results) == [False, True]

"""The API records each state-changing request in PostgreSQL (#43).

The tests marked ``database`` run the routes against the fake ledger from
test_api.py and a test schema (see conftest.py), then read back the trades,
audit_events and transaction_log rows. They run only when TEST_DATABASE_URL
is set. The last test needs no database.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from typing import Any, Iterator, Optional
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from backend import idempotency, main, recording
from backend.canton_client import CantonClientError
from backend.db import get_idempotency_record, list_audit_events, list_trades, list_transaction_log
from backend.tests.conftest import MIGRATIONS
from backend.tests.test_api import A, B, BOND_ISSUER, CASH_ISSUER, FakeLedger, FakeSettings, propose


class ReplyingLedger(FakeLedger):
    """FakeLedger that answers like Canton's submit-and-wait-for-transaction.

    A committed command returns its transaction with an update id and offset,
    and a failed Daml assertion comes back as an HTTP 400 error that names the
    code. ``fail_next`` makes the next command fail with that error instead.
    """

    def __init__(self, cash_quantity: str = "500.0000000000") -> None:
        super().__init__(cash_quantity)
        self.fail_next: Optional[CantonClientError] = None

    def exercise(self, template_name: str, contract_id: str, choice: str, argument: dict[str, Any], **options: Any) -> dict[str, Any]:
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        try:
            super().exercise(template_name, contract_id, choice, argument, **options)
        except CantonClientError as exc:
            raise CantonClientError(f"Canton returned HTTP 400: {exc}", status_code=400, code="DAML_INTERPRETATION_ERROR") from exc
        offset = len(self.transactions)
        transaction = self.transactions[-1]
        # Canton's update stream carries these fields too, and reconcile_request reads them there.
        transaction.update(updateId=f"update-{offset}", commandId=options["command_id"], offset=offset, synchronizerId="sync::test")
        return {"transaction": dict(transaction)}


class CommitThenTimeoutLedger(ReplyingLedger):
    """Commits the ledger mutation, then loses the HTTP response once."""

    def __init__(self, cash_quantity: str = "500.0000000000") -> None:
        super().__init__(cash_quantity)
        self.timeout_next = False

    def exercise(self, template_name: str, contract_id: str, choice: str, argument: dict[str, Any], **options: Any) -> dict[str, Any]:
        reply = super().exercise(template_name, contract_id, choice, argument, **options)
        self.transactions[-1]["commandId"] = options["command_id"]
        if self.timeout_next:
            self.timeout_next = False
            raise CantonClientError("Canton request timed out")
        return reply


@pytest.fixture
def ledger(request) -> CommitThenTimeoutLedger:
    return CommitThenTimeoutLedger(getattr(request, "param", "500.0000000000"))


@pytest.fixture
def api(db, ledger, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", db.pool.conninfo)  # the API opens its own pool on the test schema
    monkeypatch.setattr(main, "settings", FakeSettings())
    main.app.state.canton_client = ledger
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as client:
        yield client


def post(api: TestClient, path: str, party: Optional[str], key: Optional[str], body: Optional[dict[str, Any]] = None) -> Any:
    headers = {name: value for name, value in (("X-Dev-Party", party), ("Idempotency-Key", key)) if value is not None}
    return api.post(path, headers=headers, json=body or {})


def stored(db) -> tuple[list[Any], list[Any], list[Any]]:
    with db.transaction() as conn:
        return list_trades(conn), list_transaction_log(conn), list_audit_events(conn)


def key_record(db, party: str, key: str) -> Any:
    with db.transaction() as conn:
        return get_idempotency_record(conn, party, key)


def fail_once(function: Any, error: Exception, *, call: int = 1) -> Any:
    """Wrap ``function`` so that its ``call``-th call raises ``error`` and every other call runs it."""

    calls: list[None] = []

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls.append(None)
        if len(calls) == call:
            raise error
        return function(*args, **kwargs)

    return wrapper


def audit_summary(events: list[Any]) -> list[tuple[str, str, Optional[str], str, Optional[int]]]:
    return [(event.actor, event.action, event.trade_id, event.outcome, event.http_status) for event in events]


@pytest.mark.database
def test_a_settled_trade_is_recorded_from_the_ledger_replies(api, db):
    propose(api, "happy")
    assert post(api, "/api/trades/happy/approve", "BankB", "approve-happy").status_code == 200

    trades, log, audit = stored(db)
    [trade] = trades
    assert (trade.trade_id, trade.seller, trade.buyer, trade.status) == ("happy", A, B, "SETTLED")
    assert (trade.bond_issuer, trade.cash_issuer, trade.quantity, trade.price) == (BOND_ISSUER, CASH_ISSUER, Decimal(100), Decimal(500))
    assert trade.proposal_cid == "proposal-happy"
    assert trade.settle_update_id == "update-2"  # the Accept transaction
    assert trade.settled_at == datetime(2026, 12, 15, 0, 0, 2, tzinfo=timezone.utc)  # its effectiveAt

    assert [(row.step, row.outcome, row.update_id, row.ledger_offset) for row in log] == [
        ("PROPOSE", "COMMITTED", "update-1", 1),
        ("APPROVE", "COMMITTED", "update-2", 2),
    ]
    assert [row.notional for row in log] == [Decimal(0), Decimal(500)]
    assert {row.currency for row in log} == {"MOCK-CASH"}
    assert [row.command_id for row in log] == [
        main.command_id("propose-happy", A, "PROPOSE"),
        main.command_id("approve-happy", B, "APPROVE"),
    ]
    assert log[1].synchronizer_id == "sync::test"
    assert log[1].est_fee_usd > 0

    assert audit_summary(audit) == [(A, "PROPOSE", "happy", "OK", 200), (B, "APPROVE", "happy", "OK", 200)]
    assert [event.idempotency_key for event in audit] == ["propose-happy", "approve-happy"]
    assert audit[1].detail["commandId"] == main.command_id("approve-happy", B, "APPROVE")


@pytest.mark.database
def test_a_rejection_closes_the_trade(api, db):  # F1
    propose(api, "f1")
    assert post(api, "/api/trades/f1/reject", "BankB", "reject-f1", {"reason": "Terms not accepted"}).status_code == 200

    trades, log, audit = stored(db)
    assert [(trade.status, trade.settle_update_id, trade.settled_at) for trade in trades] == [("REJECTED", None, None)]
    assert [(row.step, row.outcome, row.notional) for row in log] == [
        ("PROPOSE", "COMMITTED", Decimal(0)),
        ("REJECT", "COMMITTED", Decimal(0)),
    ]
    assert audit_summary(audit)[-1] == (B, "REJECT", "f1", "OK", 200)
    assert audit[-1].detail["request"] == {"reason": "Terms not accepted"}


@pytest.mark.database
def test_a_seller_withdrawal_is_recorded_and_restores_the_pending_asset(api, db):  # F3
    propose(api, "f3")
    response = post(api, "/api/trades/f3/withdraw", "BankA", "withdraw-f3", {})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "tradeId": "f3", "status": "WITHDRAWN", "replayed": False}

    trades, log, audit = stored(db)
    assert [(trade.status, trade.settle_update_id, trade.settled_at) for trade in trades] == [("WITHDRAWN", None, None)]
    assert [(row.step, row.outcome, row.notional) for row in log] == [
        ("PROPOSE", "COMMITTED", Decimal(0)),
        ("WITHDRAW", "COMMITTED", Decimal(0)),
    ]
    assert audit_summary(audit)[-1] == (A, "WITHDRAW", "f3", "OK", 200)


@pytest.mark.database
@pytest.mark.parametrize("ledger", ["400.0000000000"], indirect=True)
@pytest.mark.parametrize(
    "party, key, status, code, actor",
    [
        ("BankB", "approve", 422, "E_INSUFFICIENT_FUNDS", B),  # F2: the API finds no cash holding large enough
        ("BankA", "approve", 403, "E_UNAUTHORIZED", A),  # F4: the seller tries to approve
        ("BankB", None, 400, "E_DUPLICATE_REQUEST", B),  # no Idempotency-Key
        (None, "approve", 401, "E_UNAUTHORIZED", "anonymous"),  # no X-Dev-Party
        ("BankC", "approve", 403, "E_UNAUTHORIZED", "anonymous"),  # X-Dev-Party names no bank
    ],
)
def test_a_request_refused_before_the_ledger_gets_an_audit_row_only(api, db, ledger, party, key, status, code, actor):
    propose(api, "refused")
    response = post(api, "/api/trades/refused/approve", party, key)
    assert (response.status_code, response.json()["errorCode"]) == (status, code)
    assert ("TradeProposal", "Accept") not in ledger.exercise_calls

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    assert [row.step for row in log] == ["PROPOSE"]
    assert audit_summary(audit)[-1] == (actor, "APPROVE", "refused", code, status)
    assert audit[-1].detail["message"] == response.json()["message"]
    assert "commandId" not in audit[-1].detail
    if party == "BankC":
        assert audit[-1].detail["devParty"] == "BankC"


@pytest.mark.database
def test_a_second_proposal_of_reserved_bonds_gets_an_audit_row_only(api, db):  # F6 through the API
    propose(api, "f6-first")
    response = post(api, "/api/trades", "BankA", "propose-f6-second", {"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": "f6-second"})
    assert (response.status_code, response.json()["errorCode"]) == (422, "E_WRONG_ASSET")

    trades, log, audit = stored(db)
    assert [trade.trade_id for trade in trades] == ["f6-first"]
    assert [row.trade_id for row in log] == ["f6-first"]
    assert audit_summary(audit)[-1] == (A, "PROPOSE", "f6-second", "E_WRONG_ASSET", 422)


@pytest.mark.database
@pytest.mark.parametrize("ledger", ["400.0000000000"], indirect=True)
def test_a_command_the_ledger_refuses_is_logged_with_no_traffic(api, db):  # F2 on the ledger
    propose(api, "f2")
    response = post(api, "/api/trades/f2/approve", "BankB", "approve-f2", {"cashHoldingId": "cash-1"})
    assert (response.status_code, response.json()["errorCode"]) == (422, "E_INSUFFICIENT_FUNDS")

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    rejected = log[-1]
    assert (rejected.step, rejected.outcome, rejected.error_code) == ("APPROVE", "REJECTED", "E_INSUFFICIENT_FUNDS")
    assert (rejected.update_id, rejected.notional, rejected.est_traffic_bytes, rejected.est_fee_usd) == (None, Decimal(0), 0, Decimal(0))
    assert rejected.command_id == main.command_id("approve-f2", B, "APPROVE")
    assert audit_summary(audit)[-1] == (B, "APPROVE", "f2", "E_INSUFFICIENT_FUNDS", 422)
    assert audit[-1].detail["commandId"] == rejected.command_id


@pytest.mark.database
def test_a_timeout_gets_an_audit_row_but_no_log_row(api, db, ledger):
    propose(api, "timeout")
    ledger.fail_next = CantonClientError("Canton request timed out")  # it may still have committed
    response = post(api, "/api/trades/timeout/approve", "BankB", "approve-timeout")
    assert (response.status_code, response.json()["errorCode"]) == (502, "E_LEDGER_ERROR")

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    assert [row.step for row in log] == ["PROPOSE"]
    assert audit_summary(audit)[-1] == (B, "APPROVE", "timeout", "E_LEDGER_ERROR", 502)


@pytest.mark.database
def test_timeout_after_commit_is_reconciled_without_a_second_command(db, monkeypatch):
    ledger = CommitThenTimeoutLedger()
    monkeypatch.setenv("DATABASE_URL", db.pool.conninfo)
    monkeypatch.setattr(main, "settings", FakeSettings())
    monkeypatch.setattr(main.app.state, "canton_client", ledger)
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as api:
        propose(api, "uncertain")
        ledger.timeout_next = True
        first = post(api, "/api/trades/uncertain/approve", "BankB", "approve-uncertain")
        assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
        calls_after_timeout = len(ledger.exercise_calls)
        second = post(api, "/api/trades/uncertain/approve", "BankB", "approve-uncertain")
        assert second.status_code == 200
        assert second.json()["status"] == "SETTLED"
        assert len(ledger.exercise_calls) == calls_after_timeout


@pytest.mark.database
def test_a_reconciled_approval_records_the_rows_its_lost_reply_would_have(api, db, ledger):  # #94
    propose(api, "lost-reply")
    ledger.timeout_next = True  # Canton commits the Accept, but its reply is lost
    first = post(api, "/api/trades/lost-reply/approve", "BankB", "approve-lost-reply")
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")

    retry = post(api, "/api/trades/lost-reply/approve", "BankB", "approve-lost-reply")
    assert retry.json() == {"ok": True, "tradeId": "lost-reply", "status": "SETTLED", "replayed": False}
    assert ledger.exercise_calls.count(("TradeProposal", "Accept")) == 1

    trades, log, audit = stored(db)
    [trade] = trades
    assert (trade.status, trade.settle_update_id) == ("SETTLED", "update-2")
    assert trade.settled_at == datetime(2026, 12, 15, 0, 0, 2, tzinfo=timezone.utc)
    assert [(row.step, row.outcome, row.update_id, row.notional) for row in log] == [
        ("PROPOSE", "COMMITTED", "update-1", Decimal(0)),
        ("APPROVE", "COMMITTED", "update-2", Decimal(500)),
    ]
    assert log[1].command_id == main.command_id("approve-lost-reply", B, "APPROVE")
    assert audit_summary(audit)[1:] == [
        (B, "APPROVE", "lost-reply", "E_LEDGER_ERROR", 502),
        (B, "APPROVE", "lost-reply", "OK", 200),
    ]
    assert audit[2].detail["reconciled"] is True
    assert audit[2].detail["commandId"] == log[1].command_id
    assert key_record(db, B, "approve-lost-reply").processing_state == "COMPLETED"

    replay = post(api, "/api/trades/lost-reply/approve", "BankB", "approve-lost-reply")
    assert replay.json() == {**retry.json(), "replayed": True}


@pytest.mark.database
def test_a_reconciled_proposal_records_its_rows(api, db, ledger):  # #94
    body = {"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": "lost-proposal"}
    ledger.timeout_next = True
    first = post(api, "/api/trades", "BankA", "propose-lost-proposal", body)
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")

    retry = post(api, "/api/trades", "BankA", "propose-lost-proposal", body)
    assert retry.status_code == 200, retry.text
    assert (retry.json()["tradeId"], retry.json()["status"]) == ("lost-proposal", "PENDING_APPROVAL")
    assert ledger.exercise_calls.count(("BondHolding", "ProposeTrade")) == 1

    trades, log, audit = stored(db)
    assert [(trade.trade_id, trade.status, trade.proposal_cid) for trade in trades] == [("lost-proposal", "PENDING_APPROVAL", "proposal-lost-proposal")]
    assert [(row.step, row.outcome, row.update_id) for row in log] == [("PROPOSE", "COMMITTED", "update-1")]
    assert audit_summary(audit) == [
        (A, "PROPOSE", "lost-proposal", "E_LEDGER_ERROR", 502),
        (A, "PROPOSE", "lost-proposal", "OK", 200),
    ]
    assert audit[1].detail["reconciled"] is True


@pytest.mark.database
def test_a_retry_after_a_timeout_before_submission_settles_the_trade(api, db, ledger):  # #95
    propose(api, "never-sent")
    ledger.fail_next = CantonClientError("Canton request timed out")  # nothing reaches the ledger
    first = post(api, "/api/trades/never-sent/approve", "BankB", "approve-never-sent")
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
    assert key_record(db, B, "approve-never-sent").processing_state == "UNCERTAIN"

    # The retry finds no transaction with the command ID, so it submits the command again.
    retry = post(api, "/api/trades/never-sent/approve", "BankB", "approve-never-sent")
    assert retry.json() == {"ok": True, "tradeId": "never-sent", "status": "SETTLED", "replayed": False}
    replay = post(api, "/api/trades/never-sent/approve", "BankB", "approve-never-sent")
    assert replay.json() == {**retry.json(), "replayed": True}

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["SETTLED"]
    assert [(row.step, row.outcome, row.command_id) for row in log] == [
        ("PROPOSE", "COMMITTED", main.command_id("propose-never-sent", A, "PROPOSE")),
        ("APPROVE", "COMMITTED", main.command_id("approve-never-sent", B, "APPROVE")),
    ]
    assert audit_summary(audit)[1:3] == [
        (B, "APPROVE", "never-sent", "E_LEDGER_ERROR", 502),
        (B, "APPROVE", "never-sent", "OK", 200),
    ]
    assert "reconciled" not in audit[2].detail


@pytest.mark.database
def test_a_read_failure_before_submission_is_not_replayed(api, db, ledger, monkeypatch):  # #95
    propose(api, "read-failure")
    monkeypatch.setattr(ledger, "active_contracts", fail_once(ledger.active_contracts, CantonClientError("Canton request timed out")))
    first = post(api, "/api/trades/read-failure/approve", "BankB", "approve-read-failure")
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
    assert key_record(db, B, "approve-read-failure").processing_state == "UNCERTAIN"
    assert ("TradeProposal", "Accept") not in ledger.exercise_calls

    retry = post(api, "/api/trades/read-failure/approve", "BankB", "approve-read-failure")
    assert retry.json() == {"ok": True, "tradeId": "read-failure", "status": "SETTLED", "replayed": False}
    assert key_record(db, B, "approve-read-failure").processing_state == "COMPLETED"


@pytest.mark.database
def test_a_duplicate_command_answer_keeps_the_key_uncertain(api, db, ledger):  # #95
    propose(api, "in-flight")
    ledger.fail_next = CantonClientError("Canton request timed out")
    assert post(api, "/api/trades/in-flight/approve", "BankB", "approve-in-flight").status_code == 502
    # The resubmitted command meets the first one, which Canton still has in flight.
    ledger.fail_next = CantonClientError(
        "Canton returned HTTP 409: Command submission already exists.", status_code=409, code="DUPLICATE_COMMAND",
    )
    second = post(api, "/api/trades/in-flight/approve", "BankB", "approve-in-flight")
    assert (second.status_code, second.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
    assert key_record(db, B, "approve-in-flight").processing_state == "UNCERTAIN"

    third = post(api, "/api/trades/in-flight/approve", "BankB", "approve-in-flight")
    assert third.json()["status"] == "SETTLED"


@pytest.mark.database
def test_a_failed_read_after_a_commit_is_reconciled_without_a_second_log_row(api, db, ledger, monkeypatch):  # #95
    propose(api, "read-after-commit")
    # The approval reads the update stream once before the Accept and once after it.
    monkeypatch.setattr(ledger, "updates", fail_once(ledger.updates, CantonClientError("Canton request timed out"), call=2))
    first = post(api, "/api/trades/read-after-commit/approve", "BankB", "approve-read-after-commit")
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
    assert key_record(db, B, "approve-read-after-commit").processing_state == "UNCERTAIN"

    retry = post(api, "/api/trades/read-after-commit/approve", "BankB", "approve-read-after-commit")
    assert retry.json() == {"ok": True, "tradeId": "read-after-commit", "status": "SETTLED", "replayed": False}
    assert ledger.exercise_calls.count(("TradeProposal", "Accept")) == 1

    trades, log, audit = stored(db)
    assert [(trade.status, trade.settle_update_id) for trade in trades] == [("SETTLED", "update-2")]
    assert [(row.step, row.update_id) for row in log] == [("PROPOSE", "update-1"), ("APPROVE", "update-2")]
    assert audit_summary(audit)[1:] == [
        (B, "APPROVE", "read-after-commit", "E_LEDGER_ERROR", 502),
        (B, "APPROVE", "read-after-commit", "OK", 200),
    ]
    assert audit[2].detail["reconciled"] is True
    assert key_record(db, B, "approve-read-after-commit").processing_state == "COMPLETED"


@pytest.mark.database
def test_a_retried_proposal_is_answered_after_the_buyer_approved(api, db, ledger):  # #97
    body = {"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": "approved-first"}
    ledger.timeout_next = True
    assert post(api, "/api/trades", "BankA", "propose-approved-first", body).status_code == 502
    approved = post(api, "/api/trades/approved-first/approve", "BankB", "approve-approved-first")
    assert approved.json()["status"] == "SETTLED"

    retry = post(api, "/api/trades", "BankA", "propose-approved-first", body)
    assert retry.status_code == 200, retry.text
    assert (retry.json()["tradeId"], retry.json()["status"]) == ("approved-first", "SETTLED")
    assert key_record(db, A, "propose-approved-first").processing_state == "COMPLETED"

    trades, log, audit = stored(db)
    assert [(trade.status, trade.settle_update_id) for trade in trades] == [("SETTLED", "update-2")]
    assert sorted((row.step, row.update_id) for row in log) == [("APPROVE", "update-2"), ("PROPOSE", "update-1")]
    assert audit_summary(audit)[2] == (A, "PROPOSE", "approved-first", "OK", 200)
    assert audit[2].detail["reconciled"] is True


@pytest.mark.database
def test_a_retry_during_a_request_gets_409_and_the_request_keeps_its_rows(api, db, ledger, monkeypatch):  # #97
    propose(api, "slow")
    retries: list[Any] = []
    exercise = ledger.exercise

    def retry_while_submitting(*args: Any, **kwargs: Any) -> Any:
        if args[2] == "Accept":
            # The lease must still cover the reads after the submission, so a retry cannot take the key over.
            lease = key_record(db, B, "approve-slow").lease_expires_at
            assert lease - datetime.now(timezone.utc) > timedelta(seconds=60)
            retries.append(post(api, "/api/trades/slow/approve", "BankB", "approve-slow"))
        return exercise(*args, **kwargs)

    monkeypatch.setattr(ledger, "exercise", retry_while_submitting)
    response = post(api, "/api/trades/slow/approve", "BankB", "approve-slow")

    assert response.json() == {"ok": True, "tradeId": "slow", "status": "SETTLED", "replayed": False}
    assert [(retry.status_code, retry.json()["errorCode"]) for retry in retries] == [(409, "E_REQUEST_IN_PROGRESS")]
    assert ledger.exercise_calls.count(("TradeProposal", "Accept")) == 1
    assert key_record(db, B, "approve-slow").processing_state == "COMPLETED"
    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["SETTLED"]
    assert [(row.step, row.outcome) for row in log] == [("PROPOSE", "COMMITTED"), ("APPROVE", "COMMITTED")]
    assert audit_summary(audit)[1:] == [
        (B, "APPROVE", "slow", "E_REQUEST_IN_PROGRESS", 409),
        (B, "APPROVE", "slow", "OK", 200),
    ]


@pytest.fixture
def schema_without_005(database) -> Iterator[str]:
    """A database URL whose schema has migrations 001 to 004 only, like one created before PR #92."""

    url = os.environ["TEST_DATABASE_URL"]
    schema = f"test_{uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        admin.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        for path in sorted(MIGRATIONS.glob("00[1-4]_*.sql")):
            admin.execute(path.read_text(encoding="utf-8"))
    try:
        yield make_conninfo(url, options=f"-c search_path={schema}")
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.mark.database
def test_a_database_without_migration_005_gives_the_503_body(schema_without_005, monkeypatch, caplog):  # #97
    monkeypatch.setenv("DATABASE_URL", schema_without_005)
    monkeypatch.setattr(main, "settings", FakeSettings())
    main.app.state.canton_client = ReplyingLedger()
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as client:
        response = post(client, "/api/trades", "BankA", "propose-old-schema", {"buyer": "BankB", "bonds": "100", "cash": "500"})

    assert response.status_code == 503
    assert response.json()["errorCode"] == "E_LEDGER_ERROR"
    assert main.app.state.canton_client.exercise_calls == []
    assert "Could not reserve the Idempotency-Key" in caplog.text
    assert "does not exist" in caplog.text  # the cause: a 005 column such as processing_state


@pytest.mark.database
def test_a_reservation_that_finds_no_row_gives_the_503_body(api, db, ledger, monkeypatch):  # #97
    lost = LookupError("idempotency key 'propose-lost-row' disappeared during reservation")
    monkeypatch.setattr(idempotency, "reserve_idempotency_record", fail_once(idempotency.reserve_idempotency_record, lost))
    response = post(api, "/api/trades", "BankA", "propose-lost-row", {"buyer": "BankB", "bonds": "100", "cash": "500"})
    assert (response.status_code, response.json()["errorCode"]) == (503, "E_LEDGER_ERROR")
    assert ledger.exercise_calls == []


@pytest.mark.database
def test_postgres_replay_survives_a_fresh_fastapi_app_instance(api, db):
    ledger = main.app.state.canton_client
    body = {"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": "restart-replay"}
    first = api.post(
        "/api/trades", headers={"X-Dev-Party": "BankA", "Idempotency-Key": "propose-restart-replay"}, json=body,
    )
    assert first.status_code == 200
    exercise_count = len(ledger.exercise_calls)
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as restarted:
        replay = post(restarted, "/api/trades", "BankA", "propose-restart-replay", body)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert len(ledger.exercise_calls) == exercise_count


@pytest.mark.database
def test_a_replay_and_a_reused_key_are_audited_without_a_second_command(api, db):  # F5
    propose(api, "f5")
    first = post(api, "/api/trades/f5/approve", "BankB", "approve-f5")
    retry = post(api, "/api/trades/f5/approve", "BankB", "approve-f5")
    reused = post(api, "/api/trades/f5/reject", "BankB", "approve-f5")
    assert (first.status_code, retry.status_code, reused.status_code) == (200, 200, 409)
    assert retry.json()["replayed"] is True

    _, log, audit = stored(db)
    assert [row.step for row in log] == ["PROPOSE", "APPROVE"]
    assert audit_summary(audit)[1:] == [
        (B, "APPROVE", "f5", "OK", 200),
        (B, "APPROVE", "f5", "OK", 200),
        (B, "REJECT", "f5", "E_DUPLICATE_REQUEST", 409),
    ]
    assert audit[2].detail["replayed"] is True


@pytest.mark.database
def test_a_replayed_proposal_is_audited_with_the_generated_trade_id(api, db):
    body = {"buyer": "BankB", "bonds": "100", "cash": "500"}  # no tradeId, so the backend makes one
    first = post(api, "/api/trades", "BankA", "propose-generated", body)
    retry = post(api, "/api/trades", "BankA", "propose-generated", body)
    trade_id = first.json()["tradeId"]
    assert retry.json() == {**first.json(), "replayed": True}

    trades, _, audit = stored(db)
    assert [trade.trade_id for trade in trades] == [trade_id]
    assert [(event.trade_id, event.detail.get("replayed")) for event in audit] == [(trade_id, None), (trade_id, True)]


@pytest.mark.database
def test_closing_a_trade_proposed_while_recording_was_off_adds_its_row(api, db):
    database, main.app.state.database = main.app.state.database, None
    propose(api, "unrecorded")
    main.app.state.database = database
    assert post(api, "/api/trades/unrecorded/approve", "BankB", "approve-unrecorded").status_code == 200

    trades, log, _ = stored(db)
    assert [(trade.trade_id, trade.status, trade.settle_update_id) for trade in trades] == [("unrecorded", "SETTLED", "update-2")]
    assert [row.step for row in log] == ["APPROVE"]


@pytest.mark.database
def test_a_failed_row_write_still_stores_the_idempotency_result(api, db, monkeypatch, caplog):  # #96
    propose(api, "row-failure")
    monkeypatch.setattr(recording, "insert_audit_event", fail_once(recording.insert_audit_event, RuntimeError("audit row failed")))
    first = post(api, "/api/trades/row-failure/approve", "BankB", "approve-row-failure")
    assert first.json() == {"ok": True, "tradeId": "row-failure", "status": "SETTLED", "replayed": False}
    assert "Could not record the APPROVE request (outcome OK, trade row-failure)" in caplog.text

    # None of the approval's rows are stored, but its idempotency result is.
    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    assert [row.step for row in log] == ["PROPOSE"]
    assert [event.action for event in audit] == ["PROPOSE"]
    key = key_record(db, B, "approve-row-failure")
    assert (key.processing_state, key.http_status, key.response) == ("COMPLETED", 200, first.json())

    retry = post(api, "/api/trades/row-failure/approve", "BankB", "approve-row-failure")
    assert (retry.status_code, retry.json()) == (200, {**first.json(), "replayed": True})


@pytest.mark.database
def test_a_failed_idempotency_update_still_stores_the_rows(api, db, monkeypatch, caplog):  # #96
    propose(api, "key-failure")
    monkeypatch.setattr(idempotency, "update_idempotency_result", fail_once(idempotency.update_idempotency_result, LookupError("not the owner")))
    response = post(api, "/api/trades/key-failure/approve", "BankB", "approve-key-failure")
    assert response.json()["status"] == "SETTLED"
    assert "Could not store the idempotency result of the APPROVE request (outcome OK, trade key-failure)" in caplog.text

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["SETTLED"]
    assert [row.step for row in log] == ["PROPOSE", "APPROVE"]
    assert audit_summary(audit)[-1] == (B, "APPROVE", "key-failure", "OK", 200)
    assert key_record(db, B, "approve-key-failure").processing_state == "PROCESSING"


def test_idempotency_database_failure_fails_closed_before_ledger_submission(monkeypatch, caplog):
    class BrokenDatabase:
        @contextmanager
        def transaction(self) -> Iterator[None]:
            raise psycopg.OperationalError("connection refused")
            yield  # pragma: no cover

    monkeypatch.setattr(main, "settings", FakeSettings())
    main.app.state.canton_client = ReplyingLedger()
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as client:
        main.app.state.database = BrokenDatabase()
        response = client.post(
            "/settlements",
            headers={"X-Dev-Party": "BankA", "Idempotency-Key": "propose-broken-database"},
            json={"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": "broken-database"},
        )

    assert (response.status_code, response.json()["errorCode"]) == (503, "E_LEDGER_ERROR")
    assert main.app.state.canton_client.exercise_calls == []
    assert "Could not record the PROPOSE request (outcome E_LEDGER_ERROR, trade broken-database)" in caplog.text

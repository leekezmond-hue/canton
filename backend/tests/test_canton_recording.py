"""The demo cases through the API against a disposable Canton sandbox, with
recording on (#44 and #45).

Each test checks the HTTP response and the trades, transaction_log and
audit_events rows the API records from Canton's real replies. They need the
isolated sandbox that test_canton_integration.py uses and TEST_DATABASE_URL,
    and are skipped otherwise.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from backend.canton_client import CantonClientError
from backend.tests.test_api_recording import audit_summary, key_record, post, stored
from backend.tests.test_canton_integration import (  # noqa: F401 (integration is a fixture)
    IntegrationContext,
    _holdings,
    _propose,
    _seed,
    integration,
)

pytestmark = [pytest.mark.integration, pytest.mark.database]


@pytest.fixture
def ctx(db, monkeypatch, request) -> IntegrationContext:
    monkeypatch.setenv("DATABASE_URL", db.pool.conninfo)  # before the API starts, so it records into the test schema
    return request.getfixturevalue("integration")


def test_a_settlement_is_recorded_from_cantons_replies(ctx, db):
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    response = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", f"approve-{trade_id}")
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "tradeId": trade_id, "status": "SETTLED", "replayed": False}

    trades, log, audit = stored(db)
    [trade] = trades
    assert (trade.trade_id, trade.seller, trade.buyer, trade.status) == (trade_id, p.bank_a, p.bank_b, "SETTLED")
    assert (trade.bond_issuer, trade.cash_issuer, trade.quantity, trade.price) == (p.bond_issuer, p.cash_issuer, Decimal(100), Decimal(500))

    proposed, approved = log
    assert [(row.step, row.outcome) for row in log] == [("PROPOSE", "COMMITTED"), ("APPROVE", "COMMITTED")]
    assert approved.ledger_offset > proposed.ledger_offset
    assert approved.synchronizer_id and approved.synchronizer_id == proposed.synchronizer_id
    assert (proposed.notional, approved.notional, approved.currency) == (Decimal(0), Decimal(500), "MOCK-CASH")
    assert {"TradeProposal", "BondHolding"} <= set(proposed.created_templates)
    assert {"BondHolding", "CashHolding"} <= set(approved.created_templates)
    assert {"TradeProposal", "BondHolding", "CashHolding"} <= set(approved.archived_templates)

    # The settlement time is the Accept transaction's effectiveAt, as the API reports it.
    assert trade.settle_update_id == approved.update_id
    settled_at = ctx.api.get(f"/api/trades/{trade_id}", headers={"X-Dev-Party": "BankB"}).json()["settledAt"]
    assert trade.settled_at == datetime.fromisoformat(settled_at.replace("Z", "+00:00"))

    assert audit_summary(audit) == [(p.bank_a, "PROPOSE", trade_id, "OK", 200), (p.bank_b, "APPROVE", trade_id, "OK", 200)]
    assert audit[1].detail["commandId"] == approved.command_id


def test_a_rejection_is_recorded(ctx, db):  # F1
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    response = post(ctx.api, f"/api/trades/{trade_id}/reject", "BankB", f"reject-{trade_id}", {"reason": "Terms not accepted"})
    assert response.json() == {"ok": True, "tradeId": trade_id, "status": "REJECTED", "replayed": False}

    trades, log, audit = stored(db)
    assert [(trade.status, trade.settle_update_id, trade.settled_at) for trade in trades] == [("REJECTED", None, None)]
    assert [(row.step, row.outcome, row.notional) for row in log] == [("PROPOSE", "COMMITTED", 0), ("REJECT", "COMMITTED", 0)]
    assert audit_summary(audit)[-1] == (p.bank_b, "REJECT", trade_id, "OK", 200)


def test_a_withdrawal_is_recorded_and_unlocks_the_bond(ctx, db):  # F3
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    response = post(ctx.api, f"/api/trades/{trade_id}/withdraw", "BankA", f"withdraw-{trade_id}")
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "tradeId": trade_id, "status": "WITHDRAWN", "replayed": False}

    bank_a = _holdings(ctx, "BankA")
    bank_b = _holdings(ctx, "BankB")
    assert any(item["instrument"] == "MOCK-BOND" and item["locked"] is False for item in bank_a)
    assert not any(item["instrument"] == "MOCK-CASH" for item in bank_a)
    assert any(item["instrument"] == "MOCK-CASH" and item["amount"] == "500.0000000000" for item in bank_b)

    trades, log, audit = stored(db)
    assert [(trade.status, trade.settle_update_id, trade.settled_at) for trade in trades] == [("WITHDRAWN", None, None)]
    assert [(row.step, row.outcome, row.notional) for row in log] == [
        ("PROPOSE", "COMMITTED", Decimal(0)),
        ("WITHDRAW", "COMMITTED", Decimal(0)),
    ]
    assert audit_summary(audit)[-1] == (p.bank_a, "WITHDRAW", trade_id, "OK", 200)


def test_the_buyer_cannot_withdraw_the_sellers_pending_proposal(ctx, db):  # F3 authorization
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    response = post(ctx.api, f"/api/trades/{trade_id}/withdraw", "BankB", f"withdraw-wrong-party-{trade_id}")
    assert (response.status_code, response.json()["errorCode"]) == (403, "E_UNAUTHORIZED")
    assert any(item["locked"] is True for item in _holdings(ctx, "BankA"))
    assert any(item["instrument"] == "MOCK-CASH" and item["amount"] == "500.0000000000" for item in _holdings(ctx, "BankB"))

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    assert [row.step for row in log] == ["PROPOSE"]
    assert audit_summary(audit)[-1] == (p.bank_b, "WITHDRAW", trade_id, "E_UNAUTHORIZED", 403)


def test_identical_withdrawal_retry_replays_without_a_second_canton_command(ctx, db):  # F5 for F3
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    key = f"withdraw-replay-{trade_id}"
    first = post(ctx.api, f"/api/trades/{trade_id}/withdraw", "BankA", key)
    second = post(ctx.api, f"/api/trades/{trade_id}/withdraw", "BankA", key)
    assert first.status_code == second.status_code == 200
    assert second.json() == {**first.json(), "replayed": True}

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["WITHDRAWN"]
    assert [row.step for row in log] == ["PROPOSE", "WITHDRAW"]
    assert audit_summary(audit)[-2:] == [
        (p.bank_a, "WITHDRAW", trade_id, "OK", 200),
        (p.bank_a, "WITHDRAW", trade_id, "OK", 200),
    ]
    assert audit[-1].detail["replayed"] is True


def test_too_little_cash_is_refused_before_the_ledger(ctx, db):  # F2 through the API
    p = ctx.parties
    _seed(ctx, cash_quantity="400.0")
    trade_id = _propose(ctx)
    response = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", f"approve-{trade_id}")
    assert (response.status_code, response.json()["errorCode"]) == (422, "E_INSUFFICIENT_FUNDS")

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    assert [row.step for row in log] == ["PROPOSE"]
    assert audit_summary(audit)[-1] == (p.bank_b, "APPROVE", trade_id, "E_INSUFFICIENT_FUNDS", 422)


def test_a_command_canton_refuses_is_logged_and_moves_nothing(ctx, db):  # F2 on the ledger
    p = ctx.parties
    _seed(ctx, cash_quantity="400.0")
    trade_id = _propose(ctx)
    before = (_holdings(ctx, "BankA"), _holdings(ctx, "BankB"))
    [cash] = [item for item in before[1] if item["instrument"] == "MOCK-CASH"]
    response = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", f"approve-{trade_id}", {"cashHoldingId": cash["contractId"]})
    assert (response.status_code, response.json()["errorCode"]) == (422, "E_INSUFFICIENT_FUNDS"), response.text
    assert (_holdings(ctx, "BankA"), _holdings(ctx, "BankB")) == before

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    refused = log[-1]
    assert (refused.step, refused.outcome, refused.error_code, refused.update_id) == ("APPROVE", "REJECTED", "E_INSUFFICIENT_FUNDS", None)
    assert (refused.notional, refused.est_traffic_bytes, refused.est_fee_usd) == (0, 0, 0)
    assert audit_summary(audit)[-1] == (p.bank_b, "APPROVE", trade_id, "E_INSUFFICIENT_FUNDS", 422)
    assert audit[-1].detail["commandId"] == refused.command_id


def test_the_seller_cannot_approve(ctx, db):  # F4
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    response = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankA", f"approve-{trade_id}")
    assert (response.status_code, response.json()["errorCode"]) == (403, "E_UNAUTHORIZED")

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["PENDING_APPROVAL"]
    assert [row.step for row in log] == ["PROPOSE"]
    assert audit_summary(audit)[-1] == (p.bank_a, "APPROVE", trade_id, "E_UNAUTHORIZED", 403)


def test_a_replay_settles_once_and_a_reused_key_is_refused(ctx, db):  # F5
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    key = f"approve-{trade_id}"
    first = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    retry = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    reused = post(ctx.api, f"/api/trades/{trade_id}/reject", "BankB", key)
    assert (first.status_code, retry.status_code, reused.status_code) == (200, 200, 409)
    assert retry.json() == {**first.json(), "replayed": True}
    assert reused.json()["errorCode"] == "E_DUPLICATE_REQUEST"

    _, log, audit = stored(db)
    assert [row.step for row in log] == ["PROPOSE", "APPROVE"]
    assert audit_summary(audit)[1:] == [
        (p.bank_b, "APPROVE", trade_id, "OK", 200),
        (p.bank_b, "APPROVE", trade_id, "OK", 200),
        (p.bank_b, "REJECT", trade_id, "E_DUPLICATE_REQUEST", 409),
    ]
    assert audit[2].detail["replayed"] is True


def test_an_approval_whose_reply_is_lost_is_reconciled_and_recorded(ctx, db, monkeypatch):  # #94
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    key = f"approve-lost-reply-{trade_id}"
    exercise = ctx.ledger.exercise

    def commit_then_lose_the_reply(*args, **kwargs):
        exercise(*args, **kwargs)
        raise CantonClientError("Canton request timed out")

    monkeypatch.setattr(ctx.ledger, "exercise", commit_then_lose_the_reply)
    first = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
    monkeypatch.setattr(ctx.ledger, "exercise", exercise)

    retry = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    assert retry.json() == {"ok": True, "tradeId": trade_id, "status": "SETTLED", "replayed": False}
    assert any(item["instrument"] == "MOCK-CASH" and item["amount"] == "500.0000000000" for item in _holdings(ctx, "BankA"))

    trades, log, audit = stored(db)
    [trade] = trades
    proposed, approved = log
    assert [(row.step, row.outcome) for row in log] == [("PROPOSE", "COMMITTED"), ("APPROVE", "COMMITTED")]
    assert approved.ledger_offset > proposed.ledger_offset
    assert (approved.notional, approved.synchronizer_id) == (Decimal(500), proposed.synchronizer_id)
    assert {"TradeProposal", "BondHolding", "CashHolding"} <= set(approved.archived_templates)
    assert (trade.status, trade.settle_update_id) == ("SETTLED", approved.update_id)
    settled_at = ctx.api.get(f"/api/trades/{trade_id}", headers={"X-Dev-Party": "BankB"}).json()["settledAt"]
    assert trade.settled_at == datetime.fromisoformat(settled_at.replace("Z", "+00:00"))
    assert audit_summary(audit)[1:] == [
        (p.bank_b, "APPROVE", trade_id, "E_LEDGER_ERROR", 502),
        (p.bank_b, "APPROVE", trade_id, "OK", 200),
    ]
    assert audit[2].detail["reconciled"] is True
    assert audit[2].detail["commandId"] == approved.command_id
    assert key_record(db, p.bank_b, key).processing_state == "COMPLETED"


def test_a_retry_after_a_timeout_before_submission_settles_once(ctx, db, monkeypatch):  # #95
    p = ctx.parties
    _seed(ctx)
    trade_id = _propose(ctx)
    key = f"approve-never-sent-{trade_id}"
    exercise = ctx.ledger.exercise

    def time_out_before_submitting(*_args, **_kwargs):
        raise CantonClientError("Canton request timed out")

    monkeypatch.setattr(ctx.ledger, "exercise", time_out_before_submitting)
    first = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    assert (first.status_code, first.json()["errorCode"]) == (502, "E_LEDGER_ERROR")
    assert key_record(db, p.bank_b, key).processing_state == "UNCERTAIN"
    monkeypatch.setattr(ctx.ledger, "exercise", exercise)

    retry = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    assert retry.json() == {"ok": True, "tradeId": trade_id, "status": "SETTLED", "replayed": False}
    replay = post(ctx.api, f"/api/trades/{trade_id}/approve", "BankB", key)
    assert replay.json() == {**retry.json(), "replayed": True}

    trades, log, audit = stored(db)
    assert [trade.status for trade in trades] == ["SETTLED"]
    assert [(row.step, row.outcome) for row in log] == [("PROPOSE", "COMMITTED"), ("APPROVE", "COMMITTED")]
    assert audit_summary(audit)[1:3] == [
        (p.bank_b, "APPROVE", trade_id, "E_LEDGER_ERROR", 502),
        (p.bank_b, "APPROVE", trade_id, "OK", 200),
    ]


def test_reserved_bonds_cannot_be_proposed_again(ctx, db):  # F6 through the API
    p = ctx.parties
    _seed(ctx)
    first = _propose(ctx)
    second = f"{first}-again"
    response = post(ctx.api, "/api/trades", "BankA", f"propose-{second}", {
        "tradeId": second,
        "buyer": "BankB",
        "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
        "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": "500"},
    })
    assert (response.status_code, response.json()["errorCode"]) == (422, "E_WRONG_ASSET")

    trades, log, audit = stored(db)
    assert [trade.trade_id for trade in trades] == [first]
    assert [row.trade_id for row in log] == [first]
    assert audit_summary(audit)[-1] == (p.bank_a, "PROPOSE", second, "E_WRONG_ASSET", 422)

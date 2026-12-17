"""Checks on the database row models that need no database."""

from datetime import datetime, timezone
from decimal import Decimal
import hashlib

from pydantic import ValidationError
import pytest

from backend.db_models import (
    NewAuditEvent,
    NewIdempotencyRecord,
    NewTrade,
    NewTransactionLogEntry,
    request_hash,
)


A = "BankA::1220aa"
B = "BankB::1220bb"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)


def trade(**changes):
    values = {
        "trade_id": "trade-1",
        "seller": A,
        "buyer": B,
        "bond_instrument": "MOCK-BOND",
        "bond_issuer": "BondIssuer::1220cc",
        "quantity": "100",
        "cash_instrument": "MOCK-CASH",
        "cash_issuer": "CashIssuer::1220dd",
        "price": "500",
        "proposal_cid": "00proposal",
    }
    values.update(changes)
    return NewTrade(**values)


def log_entry(**changes):
    values = {
        "step": "APPROVE",
        "acting_party": B,
        "command_id": "fastapi-" + "0" * 64,
        "outcome": "COMMITTED",
        "update_id": "1220update",
        "ledger_offset": 57,
    }
    values.update(changes)
    return NewTransactionLogEntry(**values)


def test_trade_amounts_are_exact_decimals_from_strings():
    row = trade(quantity="100.5", price="500")
    assert row.quantity == Decimal("100.5")
    assert row.price == Decimal("500")
    assert row.status == "PENDING_APPROVAL"


@pytest.mark.parametrize(
    "changes",
    [
        {"buyer": A},
        {"quantity": "0"},
        {"price": "-1"},
        {"quantity": "1.12345678901"},
        {"status": "FAILED"},
        {"status": "SETTLED"},
        {"settled_at": NOW},
    ],
    ids=[
        "same seller and buyer",
        "zero quantity",
        "negative price",
        "eleven decimal places",
        "unknown status",
        "settled without its update",
        "pending with a settlement time",
    ],
)
def test_trade_rejects_values_the_schema_refuses(changes):
    with pytest.raises(ValidationError):
        trade(**changes)


def test_settled_trade_carries_its_update():
    row = trade(status="SETTLED", settle_update_id="1220update", settled_at=NOW)
    assert row.settled_at == NOW


@pytest.mark.parametrize("outcome", ["OK", "E_INSUFFICIENT_FUNDS", "E_WRONG_ASSET"])
def test_audit_outcome_accepts_ok_and_error_codes(outcome):
    assert NewAuditEvent(actor=A, action="APPROVE", outcome=outcome).outcome == outcome


@pytest.mark.parametrize("changes", [{"outcome": "FAILED"}, {"outcome": "e_lower"}, {"http_status": 99}, {"action": "DELETE"}])
def test_audit_event_rejects_values_the_schema_refuses(changes):
    values = {"actor": A, "action": "APPROVE", "outcome": "OK"}
    values.update(changes)
    with pytest.raises(ValidationError):
        NewAuditEvent(**values)


def test_rejected_command_needs_an_error_code_and_no_update():
    entry = log_entry(outcome="REJECTED", error_code="E_INSUFFICIENT_FUNDS", update_id=None, ledger_offset=None)
    assert entry.error_code == "E_INSUFFICIENT_FUNDS"


@pytest.mark.parametrize(
    "changes",
    [
        {"update_id": None},
        {"error_code": "E_LEDGER_ERROR"},
        {"outcome": "REJECTED", "update_id": None, "ledger_offset": None},
        {"outcome": "REJECTED", "error_code": "E_LEDGER_ERROR"},
        {"est_traffic_bytes": 100, "est_billable_bytes": 101},
        {"reward_ratio": "1.5"},
        {"cc_price_usd": "0"},
        {"step": "VIEW"},
    ],
    ids=[
        "committed without update",
        "committed with error code",
        "rejected without error code",
        "rejected with update",
        "billable over traffic",
        "reward ratio over 1",
        "zero CC price",
        "VIEW is not a ledger step",
    ],
)
def test_transaction_log_rejects_inconsistent_outcomes(changes):
    with pytest.raises(ValidationError):
        log_entry(**changes)


@pytest.mark.parametrize(
    "changes",
    [{"idempotency_key": "k" * 256}, {"idempotency_key": ""}, {"request_hash": "A" * 64}, {"action": "VIEW"}],
    ids=["key over 255 characters", "empty key", "upper-case hash", "VIEW is not state-changing"],
)
def test_idempotency_record_rejects_values_the_schema_refuses(changes):
    values = {
        "party": A,
        "idempotency_key": "approve-demo-001",
        "action": "APPROVE",
        "request_hash": "a" * 64,
        "command_id": "fastapi-x",
        "http_status": 200,
        "response": {"ok": True},
    }
    values.update(changes)
    with pytest.raises(ValidationError):
        NewIdempotencyRecord(**values)


def test_request_hash_is_lower_case_sha256():
    fingerprint = '["approve", "trade-1", {"cashHoldingId": null}]'
    assert request_hash(fingerprint) == hashlib.sha256(fingerprint.encode()).hexdigest()
    assert len(request_hash(fingerprint)) == 64


def test_models_refuse_unknown_fields():
    with pytest.raises(ValidationError):
        NewAuditEvent(actor=A, action="APPROVE", outcome="OK", token="secret")

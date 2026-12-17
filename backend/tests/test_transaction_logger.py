"""Building transaction_log rows from Ledger API replies, without a database.

The replies follow the JSON Ledger API v2 schema for
submit-and-wait-for-transaction (JsTransaction), in the ACS delta shape
Canton uses when the request sets no transactionFormat.
"""

from decimal import Decimal

from pydantic import ValidationError
import pytest

from backend.transaction_logger import LedgerCommand, build_entry


A = "BankA::1220aa"
B = "BankB::1220bb"
BOND_ISSUER = "BondIssuer::1220cc"
CASH_ISSUER = "CashIssuer::1220dd"


def created(template, signatories, observers=()):
    return {"CreatedEvent": {
        "templateId": f"pkg:CantonSettlement:{template}", "contractId": f"00{template}",
        "signatories": list(signatories), "observers": list(observers), "witnessParties": [B],
    }}


def archived(template):
    return {"ArchivedEvent": {"templateId": f"pkg:CantonSettlement:{template}", "contractId": "00old", "witnessParties": [B]}}


APPROVE_REPLY = {"transaction": {
    "updateId": "1220update",
    "commandId": "fastapi-abc",
    "effectiveAt": "2026-12-17T09:00:00Z",
    "offset": 57,
    "synchronizerId": "sandbox::1220sync",
    "recordTime": "2026-12-17T09:00:00Z",
    "events": [
        archived("TradeProposal"),
        archived("BondHolding"),
        created("BondHolding", [BOND_ISSUER], [B]),
        archived("CashHolding"),
        created("CashHolding", [CASH_ISSUER], [A]),
    ],
}}

APPROVE = LedgerCommand(
    step="APPROVE", acting_party=B, command_id="fastapi-abc", trade_id="trade-1",
    scenario="happy-path", cash_amount=Decimal("500"), cash_instrument="MOCK-CASH",
)


def test_a_committed_approve_records_the_ledger_result_and_its_estimate():
    entry = build_entry(APPROVE, response=APPROVE_REPLY)
    assert entry.outcome == "COMMITTED" and entry.error_code is None
    assert (entry.update_id, entry.ledger_offset, entry.synchronizer_id) == ("1220update", 57, "sandbox::1220sync")
    assert entry.created_templates == ["BondHolding", "CashHolding"]
    assert entry.archived_templates == ["TradeProposal", "BondHolding", "CashHolding"]
    assert entry.stakeholders == sorted([A, B, BOND_ISSUER, CASH_ISSUER])
    assert entry.notional == Decimal("500") and entry.currency == "MOCK-CASH"
    assert entry.payload_bytes > 0
    assert entry.est_traffic_bytes == 20_032 and entry.est_cc_burned == Decimal("17.5426920046")
    assert entry.calibrated is False


def test_a_committed_propose_moves_no_cash():
    command = LedgerCommand(step="PROPOSE", acting_party=A, command_id="fastapi-p", cash_amount=Decimal("500"))
    entry = build_entry(command, response={"transaction": {"updateId": "1220p", "offset": 12, "events": []}})
    assert entry.notional == 0
    assert entry.recipients == 3
    assert entry.stakeholders == [A]


def test_a_rejected_approve_records_the_code_and_no_fee():
    entry = build_entry(APPROVE, error_code="E_INSUFFICIENT_FUNDS")
    assert entry.outcome == "REJECTED" and entry.error_code == "E_INSUFFICIENT_FUNDS"
    assert entry.update_id is None and entry.ledger_offset is None and entry.synchronizer_id is None
    assert entry.notional == 0 and entry.currency == "MOCK-CASH"
    assert entry.est_message_bytes == 0 and entry.est_fee_usd == 0
    assert entry.payload_bytes is None


def test_a_consuming_exercise_counts_as_an_archive():
    reply = {"transaction": {"updateId": "1220r", "offset": 13, "events": [
        {"ExercisedEvent": {"templateId": "pkg:CantonSettlement:TradeProposal", "consuming": True, "actingParties": [B]}},
        {"ExercisedEvent": {"templateId": "pkg:CantonSettlement:BondHolding", "consuming": False, "actingParties": [A]}},
    ]}}
    command = LedgerCommand(step="REJECT", acting_party=B, command_id="fastapi-r")
    assert build_entry(command, response=reply).archived_templates == ["TradeProposal"]


@pytest.mark.parametrize("arguments", [{}, {"response": APPROVE_REPLY, "error_code": "E_LEDGER_ERROR"}], ids=["neither", "both"])
def test_needs_exactly_one_result(arguments):
    with pytest.raises(ValueError, match="either"):
        build_entry(APPROVE, **arguments)


def test_a_reply_without_an_update_id_is_refused():
    with pytest.raises(ValidationError):
        build_entry(APPROVE, response={"transaction": {"events": []}})

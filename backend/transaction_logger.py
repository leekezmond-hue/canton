"""The ``transaction_log`` row for one command submitted to the ledger.

Call ``log_command`` once the ledger's answer is known, as AGENTS.md
requires: with the reply Canton returned for a committed command, or with the
error code the backend returns for a rejected one. A timeout is not a
rejection, because the command may still have committed, so it gets no row.
Requests the backend refuses before submitting (F2 and F6 through the API,
F4, F5) never reach the ledger and get an ``audit_events`` row only.

``build_entry`` does the same without a database, for tests and previews.
``backend/recording.py`` calls ``log_command`` for each command the API
submits.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
from typing import Any, Mapping, Optional

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .db import Connection, insert_transaction_log_entry
    from .db_models import LedgerStep, NewTransactionLogEntry, TransactionLogEntry
    from .fee_model import CURRENT, FeeAssumptions, fee_columns
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from db import Connection, insert_transaction_log_entry
    from db_models import LedgerStep, NewTransactionLogEntry, TransactionLogEntry
    from fee_model import CURRENT, FeeAssumptions, fee_columns


@dataclass(frozen=True)
class LedgerCommand:
    """What the backend knew when it submitted the command."""

    step: LedgerStep
    acting_party: str  # full Canton party id
    command_id: str  # the commandId sent to Canton
    trade_id: Optional[str] = None
    scenario: Optional[str] = None  # e.g. happy-path or F2, when the caller knows it
    cash_amount: Decimal = Decimal("0")  # the trade's cash leg
    cash_instrument: Optional[str] = None  # e.g. MOCK-CASH


def build_entry(
    command: LedgerCommand,
    *,
    response: Optional[Mapping[str, Any]] = None,
    error_code: Optional[str] = None,
    assumptions: FeeAssumptions = CURRENT,
) -> NewTransactionLogEntry:
    """Build the row from the Ledger API's reply or from the error code, whichever applies."""

    if (response is None) == (error_code is None):
        raise ValueError("pass either the ledger's response or the error code")
    committed = response is not None
    ledger = _ledger_columns(command.acting_party, response) if committed else {}
    return NewTransactionLogEntry(
        scenario=command.scenario,
        trade_id=command.trade_id,
        step=command.step,
        acting_party=command.acting_party,
        command_id=command.command_id,
        outcome="COMMITTED" if committed else "REJECTED",
        error_code=error_code,
        # Only a committed APPROVE moves cash; every other step moves nothing.
        notional=command.cash_amount if committed and command.step == "APPROVE" else Decimal("0"),
        currency=command.cash_instrument,
        **ledger,
        **fee_columns(command.step, committed=committed, assumptions=assumptions),
    )


def log_command(
    conn: Connection,
    command: LedgerCommand,
    *,
    response: Optional[Mapping[str, Any]] = None,
    error_code: Optional[str] = None,
    assumptions: FeeAssumptions = CURRENT,
) -> TransactionLogEntry:
    """Store the row inside the caller's transaction and return it."""

    entry = build_entry(command, response=response, error_code=error_code, assumptions=assumptions)
    return insert_transaction_log_entry(conn, entry)


def _ledger_columns(acting_party: str, response: Mapping[str, Any]) -> dict[str, Any]:
    """Read the ledger columns from a submit-and-wait-for-transaction reply.

    Without a transactionFormat, Canton replies with the ACS delta as the
    submitting and read-as parties see it: CreatedEvent and ArchivedEvent
    items. A consuming ExercisedEvent also counts as an archive, so a reply
    in the ledger-effects shape gives the same result.
    """

    transaction = response.get("transaction", {})
    created: list[str] = []
    archived: list[str] = []
    parties = {acting_party}
    for event in transaction.get("events", []):
        for kind, value in event.items():
            template = str(value.get("templateId", "")).rsplit(":", 1)[-1]
            if kind == "CreatedEvent":
                created.append(template)
            elif kind == "ArchivedEvent" or (kind == "ExercisedEvent" and value.get("consuming")):
                archived.append(template)
            for key in ("signatories", "observers", "witnessParties", "actingParties"):
                parties.update(value.get(key) or [])
    return {
        "update_id": transaction.get("updateId"),
        "ledger_offset": transaction.get("offset"),
        "synchronizer_id": transaction.get("synchronizerId"),
        "created_templates": created,
        "archived_templates": archived,
        "stakeholders": sorted(parties),
        # A rough proxy only: the reply re-encoded as compact JSON, not the sequenced message.
        "payload_bytes": len(json.dumps(response, separators=(",", ":")).encode("utf-8")),
    }

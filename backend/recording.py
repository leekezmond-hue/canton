"""Records each state-changing API request in PostgreSQL (#43).

While a route handles a request it fills in a ``RequestRecord``: which bank
asked, the command it submitted and Canton's answer, and the trade as it
stands afterwards. When the request ends, ``write_record`` stores it in one
database transaction:

- an ``audit_events`` row for every request, including the ones the backend
  refuses before reaching the ledger (F2 and F6 through the API, F4, F5), with
  the error code and HTTP status the API returned;
- a ``transaction_log`` row when Canton committed or refused the command. A
  timeout, a lost connection or a server error gets no row, because the
  command may still have committed;
- the ``trades`` row: added when a proposal commits, and closed when an
  approval or a rejection commits.

Canton is the source of truth, so recording never changes the API's answer.
Without ``DATABASE_URL`` nothing is recorded, and when a write fails the error
is logged and the request still returns the ledger's result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any, Mapping, Optional

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .canton_client import CantonClientError
    from .db import Connection, Database, get_trade, insert_audit_event, insert_trade, update_trade_status
    from .db_models import AuditAction, NewAuditEvent, NewTrade
    from .transaction_logger import LedgerCommand, log_command
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from canton_client import CantonClientError
    from db import Connection, Database, get_trade, insert_audit_event, insert_trade, update_trade_status
    from db_models import AuditAction, NewAuditEvent, NewTrade
    from transaction_logger import LedgerCommand, log_command


logger = logging.getLogger(__name__)

ANONYMOUS = "anonymous"  # audit actor when X-Dev-Party is missing or names no bank


@dataclass
class RequestRecord:
    """What one state-changing request did, filled in by the route as it goes."""

    action: AuditAction
    idempotency_key: Optional[str] = None
    trade_id: Optional[str] = None
    actor: str = ANONYMOUS
    detail: dict[str, Any] = field(default_factory=dict)
    command: Optional[LedgerCommand] = None  # set when a command is submitted
    reply: Optional[Mapping[str, Any]] = None  # Canton's reply when it committed the command
    refused: bool = False  # Canton answered that it would not commit the command
    trade: Optional[dict[str, Any]] = None  # NewTrade fields; checked when the row is written


def canton_refused(exc: CantonClientError) -> bool:
    """Whether Canton answered that the command will not commit.

    Canton answers a refused command, such as a failed Daml assertion, with an
    HTTP 4xx status. A timeout or a lost connection has no status, and a 5xx
    says nothing about the command, so it may still have committed.
    """

    return exc.status_code is not None and 400 <= exc.status_code < 500


def write_record(
    database: Optional[Database],
    record: RequestRecord,
    *,
    outcome: str,
    http_status: int,
    message: Optional[str] = None,
) -> None:
    """Store the request in one transaction. ``outcome`` is OK or the error code the API returned."""

    if database is None:
        return
    try:
        with database.transaction() as conn:
            if record.command is not None and record.reply is not None:
                log_command(conn, record.command, response=record.reply)
            elif record.command is not None and record.refused:
                log_command(conn, record.command, error_code=outcome)
            if record.trade is not None:
                _store_trade(conn, _trade_row(record))
            insert_audit_event(conn, _audit_event(record, outcome, http_status, message))
    except Exception:  # Recording must never change the ledger's answer to the caller.
        logger.exception(
            "Could not record the %s request (outcome %s, trade %s) in PostgreSQL",
            record.action, outcome, record.trade_id,
        )


def _audit_event(record: RequestRecord, outcome: str, http_status: int, message: Optional[str]) -> NewAuditEvent:
    detail = dict(record.detail)
    if record.command is not None:
        detail["commandId"] = record.command.command_id
    if message:
        detail["message"] = message
    return NewAuditEvent(
        actor=record.actor,
        action=record.action,
        trade_id=record.trade_id,
        outcome=outcome,
        http_status=http_status,
        idempotency_key=record.idempotency_key,
        detail=detail,
    )


def _trade_row(record: RequestRecord) -> NewTrade:
    fields = dict(record.trade or {})
    if fields.get("status") == "SETTLED":
        # The settlement time is the Accept transaction's effectiveAt.
        transaction = (record.reply or {}).get("transaction") or {}
        fields["settle_update_id"] = transaction.get("updateId")
        fields["settled_at"] = transaction.get("effectiveAt")
    return NewTrade(**fields)


def _store_trade(conn: Connection, trade: NewTrade) -> None:
    """Add the trade, or move its stored row to the new status.

    A trade proposed while recording was off has no row yet, so closing it
    adds the row with its final status.
    """

    stored = get_trade(conn, trade.trade_id)
    if stored is None:
        insert_trade(conn, trade)
    elif stored.status != trade.status:
        update_trade_status(
            conn, trade.trade_id, trade.status, settle_update_id=trade.settle_update_id, settled_at=trade.settled_at
        )

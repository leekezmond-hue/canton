"""Records each state-changing API request in PostgreSQL (#43).

A route fills in a ``RequestRecord`` while it handles the request, and
``write_record`` stores its ``trades``, ``transaction_log`` and
``audit_events`` rows and its idempotency result in one transaction once the
outcome is known; ``db/README.md`` lists the rows each outcome writes. Canton
is the source of truth, so recording never changes the API's answer: without
``DATABASE_URL`` nothing is recorded, and a failed write is logged. The rows
and the idempotency result are written in separate savepoints, so when one
fails the other is still stored.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any, Mapping, Optional

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .db import Connection, Database, get_trade, insert_audit_event, insert_trade, list_transaction_log, update_trade_status
    from .db_models import AuditAction, NewAuditEvent, NewTrade
    from .idempotency import IdempotencyCoordinator
    from .transaction_logger import LedgerCommand, log_command
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from db import Connection, Database, get_trade, insert_audit_event, insert_trade, list_transaction_log, update_trade_status
    from db_models import AuditAction, NewAuditEvent, NewTrade
    from idempotency import IdempotencyCoordinator
    from transaction_logger import LedgerCommand, log_command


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
    canton_status: Optional[int] = None  # HTTP status of Canton's error answer, if any
    trade: Any = None  # main.ResolvedTrade with the status the command leaves it in
    idempotency_reserved: bool = False
    idempotency_owner: Optional[str] = None
    idempotency_fingerprint: Optional[str] = None
    idempotency_command_id: Optional[str] = None
    idempotency_final_state: Optional[str] = None
    idempotency_response: Optional[dict[str, Any]] = None
    idempotency_uncertain: bool = False
    idempotency_reconcile: bool = False


def write_record(
    database: Optional[Database],
    record: RequestRecord,
    *,
    outcome: str,
    http_status: int,
    message: Optional[str] = None,
    idempotency: Optional[IdempotencyCoordinator] = None,
) -> None:
    """Store the request's rows and its idempotency result. ``outcome`` is OK or the error code the API returned.

    Both are written in one transaction, each inside its own savepoint. When a
    row cannot be written, none of the request's rows are stored, but the
    idempotency result still is, so a retry replays the answer instead of
    finding the key still in progress. When the idempotency result cannot be
    written, the rows are still stored.
    """

    if database is None:
        return
    log = logging.getLogger(__name__)
    try:
        with database.transaction() as conn, conn.transaction():
            try:
                with conn.transaction():
                    _write_rows(conn, record, outcome=outcome, http_status=http_status, message=message)
            except Exception:  # Recording must never change the ledger's answer to the caller.
                log.exception(
                    "Could not record the %s request (outcome %s, trade %s) in PostgreSQL",
                    record.action, outcome, record.trade_id,
                )
            if (
                idempotency is not None
                and record.idempotency_reserved
                and record.idempotency_final_state in {"COMPLETED", "FAILED"}
                and record.idempotency_key
            ):
                try:
                    with conn.transaction():
                        idempotency.complete_connection(
                            conn,
                            party=record.actor,
                            key=record.idempotency_key,
                            owner=record.idempotency_owner,
                            response=record.idempotency_response or {"status": "FAILED", "errorCode": outcome, "message": message or outcome},
                            http_status=http_status,
                            error_code=None if record.idempotency_final_state == "COMPLETED" else outcome,
                        )
                except Exception:
                    log.exception(
                        "Could not store the idempotency result of the %s request (outcome %s, trade %s)",
                        record.action, outcome, record.trade_id,
                    )
    except Exception:  # For example, PostgreSQL went away during the request.
        log.exception(
            "Could not record the %s request (outcome %s, trade %s) in PostgreSQL",
            record.action, outcome, record.trade_id,
        )


def _write_rows(conn: Connection, record: RequestRecord, *, outcome: str, http_status: int, message: Optional[str]) -> None:
    """Add the request's transaction_log, trades and audit_events rows."""

    detail = dict(record.detail)
    if record.command is not None:
        detail["commandId"] = record.command.command_id
    if message:
        detail["message"] = message
    if record.command is not None and record.reply is not None:
        # A retry that reconciles a command can find it already logged by the request
        # that submitted it, when that request got its reply but failed afterwards.
        if not _already_logged(conn, record.command, record.reply):
            log_command(conn, record.command, response=record.reply)
    # Canton answers a command it refuses, such as one whose Daml assertion fails, with an
    # HTTP 4xx. A timeout or a lost connection has no status and a 5xx says nothing about
    # the command, which may still have committed, so those get no row.
    elif record.command is not None and 400 <= (record.canton_status or 0) < 500:
        log_command(conn, record.command, error_code=outcome)
    if record.trade is not None:
        _store_trade(conn, record)
    insert_audit_event(conn, NewAuditEvent(
        actor=record.actor, action=record.action, trade_id=record.trade_id, outcome=outcome,
        http_status=http_status, idempotency_key=record.idempotency_key, detail=detail,
    ))


def _already_logged(conn: Connection, command: LedgerCommand, reply: Mapping[str, Any]) -> bool:
    update_id = (reply.get("transaction") or {}).get("updateId")
    return update_id is not None and any(row.update_id == update_id for row in list_transaction_log(conn, command.trade_id))


def _store_trade(conn: Connection, record: RequestRecord) -> None:
    """Add the trade's row, or move it to the new status.

    A trade proposed while recording was off has no row yet, so closing it adds
    the row with its final status. A settled trade's time is the ``Accept``
    transaction's ``effectiveAt``. A proposal never changes an existing row: a
    retried proposal can be reconciled after its trade was already closed.
    """

    trade = record.trade
    settlement = ((record.reply or {}).get("transaction") or {}) if trade.status == "SETTLED" else {}
    row = NewTrade(
        trade_id=trade.trade_id, seller=trade.seller, buyer=trade.buyer,
        bond_instrument=trade.bond_instrument, bond_issuer=trade.bond_issuer, quantity=trade.bond_quantity,
        cash_instrument=trade.cash_instrument, cash_issuer=trade.cash_issuer, price=trade.cash_amount,
        status=trade.status, proposal_cid=trade.proposal_id,
        settle_update_id=settlement.get("updateId"), settled_at=settlement.get("effectiveAt"),
    )
    stored = get_trade(conn, row.trade_id)
    if stored is None:
        insert_trade(conn, row)
    elif row.status != "PENDING_APPROVAL" and stored.status != row.status:
        update_trade_status(conn, row.trade_id, row.status, settle_update_id=row.settle_update_id, settled_at=row.settled_at)

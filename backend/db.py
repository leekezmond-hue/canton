"""PostgreSQL access for the settlement backend, using psycopg 3.

``Database`` opens a small connection pool from ``DATABASE_URL``. The
functions below each do one read or write and take an open connection, so a
caller can group several writes in one transaction. For example, once a
ledger result is known, the backend can store the trade's new status, its
audit row and its transaction-log row together, or none of them:

    with database.transaction() as conn:
        update_trade_status(conn, trade_id, "SETTLED", ...)
        insert_audit_event(conn, NewAuditEvent(...))
        insert_transaction_log_entry(conn, NewTransactionLogEntry(...))

Reads select the columns the models name, so a column added by a later
migration is ignored until its model adds the field.

``backend/recording.py`` uses it to record every state-changing API request
(#43). #51 moves the idempotency records from memory into
``idempotency_keys``.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import os
from typing import Any, Iterator, Literal, Optional, TypeVar

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .db_models import (
        AuditEvent,
        IdempotencyRecord,
        NewAuditEvent,
        NewIdempotencyRecord,
        NewTrade,
        NewTransactionLogEntry,
        Trade,
        TradeStatus,
        TransactionLogEntry,
    )
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from db_models import (
        AuditEvent,
        IdempotencyRecord,
        NewAuditEvent,
        NewIdempotencyRecord,
        NewTrade,
        NewTransactionLogEntry,
        Trade,
        TradeStatus,
        TransactionLogEntry,
    )


Connection = psycopg.Connection[dict[str, Any]]
RowModel = TypeVar("RowModel", bound=BaseModel)


class Database:
    """A connection pool. Each ``transaction()`` block commits on success and rolls back on an error."""

    def __init__(self, conninfo: str) -> None:
        self.pool = ConnectionPool(conninfo, min_size=1, max_size=5, kwargs={"row_factory": dict_row}, open=True)

    @classmethod
    def from_env(cls) -> "Database":
        url = os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError(
                "DATABASE_URL is not set. Use the values from .env, for example "
                "postgresql://canton:<password>@127.0.0.1:5432/canton"
            )
        return cls(url)

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self.pool.connection() as conn:
            yield conn

    def close(self) -> None:
        self.pool.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _columns(model: type[BaseModel]) -> sql.Composable:
    return sql.SQL(", ").join(sql.Identifier(name) for name in model.model_fields)


def _insert_row(
    conn: Connection,
    table: str,
    row: BaseModel,
    returns: type[BaseModel],
    *,
    skip_if_exists: tuple[str, ...] = (),
) -> Optional[dict[str, Any]]:
    """Insert a row and return it, or None when ``skip_if_exists`` names a key that is already taken."""

    values = {
        name: Jsonb(value) if isinstance(value, dict) else value  # JSONB columns need the Jsonb wrapper
        for name, value in row.model_dump().items()
    }
    query = sql.SQL("INSERT INTO {table} ({names}) VALUES ({values})").format(
        table=sql.Identifier(table),
        names=sql.SQL(", ").join(sql.Identifier(name) for name in values),
        values=sql.SQL(", ").join(sql.Placeholder(name) for name in values),
    )
    if skip_if_exists:
        query += sql.SQL(" ON CONFLICT ({}) DO NOTHING").format(
            sql.SQL(", ").join(sql.Identifier(name) for name in skip_if_exists)
        )
    query += sql.SQL(" RETURNING {}").format(_columns(returns))
    return conn.execute(query, values).fetchone()


def _insert(conn: Connection, table: str, row: BaseModel, returns: type[RowModel]) -> RowModel:
    return returns.model_validate(_insert_row(conn, table, row, returns))


def _select(
    conn: Connection,
    table: str,
    returns: type[RowModel],
    *,
    where: Optional[dict[str, Any]] = None,
    order_by: tuple[str, ...] = (),
) -> list[RowModel]:
    query = sql.SQL("SELECT {columns} FROM {table}").format(columns=_columns(returns), table=sql.Identifier(table))
    params = {name: value for name, value in (where or {}).items() if value is not None}
    if params:
        query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(
            sql.SQL("{} = {}").format(sql.Identifier(name), sql.Placeholder(name)) for name in params
        )
    if order_by:
        query += sql.SQL(" ORDER BY ") + sql.SQL(", ").join(sql.Identifier(name) for name in order_by)
    return [returns.model_validate(row) for row in conn.execute(query, params).fetchall()]


# ---------------------------------------------------------------------------
# trades
# ---------------------------------------------------------------------------

def insert_trade(conn: Connection, trade: NewTrade) -> Trade:
    return _insert(conn, "trades", trade, Trade)


def get_trade(conn: Connection, trade_id: str) -> Optional[Trade]:
    rows = _select(conn, "trades", Trade, where={"trade_id": trade_id})
    return rows[0] if rows else None


def list_trades(conn: Connection, status: Optional[TradeStatus] = None) -> list[Trade]:
    return _select(conn, "trades", Trade, where={"status": status}, order_by=("created_at", "trade_id"))


def update_trade_status(
    conn: Connection,
    trade_id: str,
    status: TradeStatus,
    *,
    settle_update_id: Optional[str] = None,
    settled_at: Optional[datetime] = None,
) -> Trade:
    """Close a pending trade.

    The schema refuses a change to a trade that is no longer
    ``PENDING_APPROVAL`` and a ``SETTLED`` status without its update id and
    time; both raise ``psycopg.errors.CheckViolation``.
    """

    query = sql.SQL(
        "UPDATE trades SET status = %(status)s, settle_update_id = %(settle_update_id)s, "
        "settled_at = %(settled_at)s WHERE trade_id = %(trade_id)s RETURNING {columns}"
    ).format(columns=_columns(Trade))
    row = conn.execute(
        query,
        {"status": status, "settle_update_id": settle_update_id, "settled_at": settled_at, "trade_id": trade_id},
    ).fetchone()
    if row is None:
        raise LookupError(f"no trade with id {trade_id!r}")
    return Trade.model_validate(row)


# ---------------------------------------------------------------------------
# audit_events
# ---------------------------------------------------------------------------

def insert_audit_event(conn: Connection, event: NewAuditEvent) -> AuditEvent:
    return _insert(conn, "audit_events", event, AuditEvent)


def list_audit_events(conn: Connection, trade_id: Optional[str] = None) -> list[AuditEvent]:
    return _select(conn, "audit_events", AuditEvent, where={"trade_id": trade_id}, order_by=("at", "id"))


# ---------------------------------------------------------------------------
# transaction_log
# ---------------------------------------------------------------------------

def insert_transaction_log_entry(conn: Connection, entry: NewTransactionLogEntry) -> TransactionLogEntry:
    return _insert(conn, "transaction_log", entry, TransactionLogEntry)


def list_transaction_log(conn: Connection, trade_id: Optional[str] = None) -> list[TransactionLogEntry]:
    return _select(
        conn, "transaction_log", TransactionLogEntry, where={"trade_id": trade_id}, order_by=("recorded_at", "log_id")
    )


def set_transaction_log_scenario(conn: Connection, trade_id: str, scenario: str) -> int:
    """Label a trade's rows with the demo case they belong to. The API leaves ``scenario`` empty."""

    return conn.execute(
        "UPDATE transaction_log SET scenario = %s WHERE trade_id = %s", (scenario, trade_id)
    ).rowcount


# ---------------------------------------------------------------------------
# idempotency_keys
# ---------------------------------------------------------------------------

def get_idempotency_record(conn: Connection, party: str, idempotency_key: str) -> Optional[IdempotencyRecord]:
    rows = _select(
        conn, "idempotency_keys", IdempotencyRecord, where={"party": party, "idempotency_key": idempotency_key}
    )
    return rows[0] if rows else None


def save_idempotency_record(conn: Connection, record: NewIdempotencyRecord) -> tuple[IdempotencyRecord, bool]:
    """Store a result unless the party already used the key.

    Returns the stored record and whether this call stored it. When the key
    was already used, the first record is returned unchanged; comparing its
    ``request_hash`` tells a retry of the same request from a key reused for
    a different one.
    """

    row = _insert_row(
        conn, "idempotency_keys", record, IdempotencyRecord, skip_if_exists=("party", "idempotency_key")
    )
    if row is not None:
        return IdempotencyRecord.model_validate(row), True
    existing = get_idempotency_record(conn, record.party, record.idempotency_key)
    if existing is None:  # deleted between the insert and the read; very unlikely
        raise LookupError(f"idempotency key {record.idempotency_key!r} for {record.party!r} disappeared")
    return existing, False


def reserve_idempotency_record(conn: Connection, record: NewIdempotencyRecord) -> tuple[IdempotencyRecord, bool]:
    """Atomically insert a PROCESSING reservation, or return the winner's row."""

    if record.processing_state != "PROCESSING":
        raise ValueError("idempotency reservations must be PROCESSING")
    row = _insert_row(
        conn, "idempotency_keys", record, IdempotencyRecord, skip_if_exists=("party", "idempotency_key")
    )
    if row is not None:
        return IdempotencyRecord.model_validate(row), True
    existing = get_idempotency_record(conn, record.party, record.idempotency_key)
    if existing is None:
        raise LookupError(f"idempotency key {record.idempotency_key!r} disappeared after reservation conflict")
    return existing, False


def claim_stale_idempotency_record(
    conn: Connection,
    party: str,
    idempotency_key: str,
    owner: str,
    lease_expires_at: datetime,
) -> Optional[IdempotencyRecord]:
    """Claim one expired reservation and move it to UNCERTAIN.

    The compare-and-set predicate makes recovery safe across workers. A stale
    PROCESSING row is never assumed to have been unsubmitted: it becomes
    UNCERTAIN and must be reconciled against Canton before any retry.
    """

    query = sql.SQL(
        "UPDATE idempotency_keys SET processing_state = 'UNCERTAIN', processing_owner = %(owner)s, "
        "lease_expires_at = %(lease_expires_at)s, updated_at = now() "
        "WHERE party = %(party)s AND idempotency_key = %(idempotency_key)s "
        "AND processing_state IN ('PROCESSING', 'UNCERTAIN') "
        "AND (lease_expires_at IS NULL OR lease_expires_at <= now()) "
        "RETURNING {columns}"
    ).format(columns=_columns(IdempotencyRecord))
    row = conn.execute(query, {
        "party": party,
        "idempotency_key": idempotency_key,
        "owner": owner,
        "lease_expires_at": lease_expires_at,
    }).fetchone()
    return IdempotencyRecord.model_validate(row) if row is not None else None


def update_idempotency_result(
    conn: Connection,
    *,
    party: str,
    idempotency_key: str,
    owner: str,
    state: Literal["COMPLETED", "FAILED", "UNCERTAIN"],
    response: Optional[dict[str, Any]] = None,
    http_status: Optional[int] = None,
    error_code: Optional[str] = None,
) -> IdempotencyRecord:
    """Finalize or mark uncertain a row owned by this worker."""

    query = sql.SQL(
        "UPDATE idempotency_keys SET processing_state = %(state)s, response = %(response)s, "
        "http_status = %(http_status)s, error_code = %(error_code)s, "
        "lease_expires_at = NULL, updated_at = now() "
        "WHERE party = %(party)s AND idempotency_key = %(idempotency_key)s "
        "AND processing_owner = %(owner)s AND processing_state IN ('PROCESSING', 'UNCERTAIN') "
        "RETURNING {columns}"
    ).format(columns=_columns(IdempotencyRecord))
    row = conn.execute(query, {
        "party": party,
        "idempotency_key": idempotency_key,
        "owner": owner,
        "state": state,
        "response": Jsonb(response) if response is not None else None,
        "http_status": http_status,
        "error_code": error_code,
    }).fetchone()
    if row is None:
        raise LookupError(f"idempotency key {idempotency_key!r} is not owned by {owner!r}")
    return IdempotencyRecord.model_validate(row)

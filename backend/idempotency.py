"""Durable idempotency coordination for state-changing API requests.

PostgreSQL is authoritative whenever it is configured. The small in-memory
implementation is retained only for explicitly database-free local tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import uuid4

import psycopg

try:
    from .db import (
        Connection,
        Database,
        claim_stale_idempotency_record,
        reserve_idempotency_record,
        update_idempotency_result,
    )
    from .db_models import NewIdempotencyRecord
except ImportError:  # pragma: no cover
    from db import Connection, Database, claim_stale_idempotency_record, reserve_idempotency_record, update_idempotency_result
    from db_models import NewIdempotencyRecord


@dataclass(frozen=True)
class Reservation:
    kind: str
    owner: Optional[str] = None
    command_id: Optional[str] = None
    response: Optional[dict[str, Any]] = None
    http_status: Optional[int] = None


class IdempotencyUnavailable(RuntimeError):
    """PostgreSQL is configured but cannot provide the idempotency guarantee."""


class IdempotencyCoordinator:
    """Reserve keys and manage their state transitions without duplicate submits.

    A retry that finds the lease expired takes the key over, so the lease must
    outlast a request. An approval makes at most 11 Canton HTTP calls with a 10
    second timeout each, so the lease is 120 seconds. A worker that stops in
    the middle of a request leaves its key in progress for that long.
    """

    def __init__(self, database: Optional[Database], memory_store: Any, *, lease_seconds: int = 120) -> None:
        self.database = database
        self.memory_store = memory_store
        self.lease_seconds = lease_seconds
        self.worker_id = f"worker-{uuid4().hex}"

    def _lease(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)

    def reserve(
        self,
        *,
        party: str,
        action: str,
        key: str,
        request_hash: str,
        command_id: str,
    ) -> Reservation:
        if self.database is None:
            return self.memory_store.reserve(party, key, request_hash, command_id)

        owner = self.worker_id
        try:
            transaction = self.database.transaction()
            with transaction as conn:
                record, created = reserve_idempotency_record(conn, NewIdempotencyRecord(
                    party=party,
                    idempotency_key=key,
                    action=action,
                    request_hash=request_hash,
                    command_id=command_id,
                    processing_state="PROCESSING",
                    processing_owner=owner,
                    lease_expires_at=self._lease(),
                ))
                return self._reservation_from_record(
                    conn, record, created, party, key, owner, request_hash=request_hash, action=action, command_id=command_id,
                )
        # Any database error, such as UndefinedColumn when migration 005 is missing, and the
        # LookupError from reserve_idempotency_record, means the key was not reserved.
        except (psycopg.Error, LookupError) as exc:
            raise IdempotencyUnavailable("PostgreSQL could not reserve the idempotency key") from exc

    def _reservation_from_record(
        self, conn: Connection, record: Any, created: bool, party: str, key: str, owner: str,
        *, request_hash: str, action: str, command_id: str,
    ) -> Reservation:
        if created:
            return Reservation("OWNER", owner=owner, command_id=command_id)
        if record.request_hash != request_hash or record.action != action or record.command_id != command_id:
            return Reservation("CONFLICT", command_id=record.command_id)
        if record.processing_state in {"COMPLETED", "FAILED"}:
            replay = dict(record.response or {})
            replay["replayed"] = True
            return Reservation("REPLAY", command_id=record.command_id, response=replay, http_status=record.http_status)
        if record.processing_state == "PROCESSING":
            if record.lease_expires_at is None or record.lease_expires_at > datetime.now(timezone.utc):
                return Reservation("IN_PROGRESS", command_id=record.command_id)
        elif record.processing_state == "UNCERTAIN":
            if record.lease_expires_at is not None and record.lease_expires_at > datetime.now(timezone.utc):
                return Reservation("UNCERTAIN", command_id=record.command_id)

        claimed = claim_stale_idempotency_record(conn, party, key, owner, self._lease())
        if claimed is None:
            return Reservation("IN_PROGRESS", command_id=record.command_id)
        return Reservation("RECONCILE", owner=owner, command_id=claimed.command_id)

    def mark_uncertain(self, *, party: str, key: str, owner: Optional[str], error_code: str = "E_LEDGER_ERROR") -> None:
        if self.database is None:
            self.memory_store.mark_uncertain(party, key, owner)
            return
        if owner is None:
            return
        with self.database.transaction() as conn:
            update_idempotency_result(
                conn, party=party, idempotency_key=key, owner=owner,
                state="UNCERTAIN", error_code=error_code,
            )

    def complete_connection(
        self,
        conn: Connection,
        *,
        party: str,
        key: str,
        owner: Optional[str],
        response: dict[str, Any],
        http_status: int,
        error_code: Optional[str],
    ) -> None:
        if owner is None:
            return
        update_idempotency_result(
            conn, party=party, idempotency_key=key, owner=owner,
            state="FAILED" if error_code else "COMPLETED",
            response=response, http_status=http_status, error_code=error_code,
        )

    def complete_memory(
        self, *, party: str, key: str, owner: Optional[str], response: dict[str, Any], error_code: Optional[str], http_status: int,
    ) -> None:
        if self.database is None and owner is not None:
            self.memory_store.complete(party, key, owner, response, error_code, http_status)

"""Pydantic models for the rows of the PostgreSQL tables in ``db/migrations/``.

Each table has a ``New...`` model for the values the backend supplies when it
writes a row, and a model for the stored row, which adds the values the
database fills in (ids, timestamps and the generated ``est_net_cc``).

The models repeat the simple constraints from the migrations, so a bad value
fails here with a readable message before it reaches the database. The
database constraints and triggers remain the final guard.

Canton is the source of truth for holdings, so no model here holds a balance.
Party fields hold full Canton party ids such as ``BankA::1220...``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


TradeStatus = Literal["PENDING_APPROVAL", "SETTLED", "REJECTED", "WITHDRAWN"]
AuditAction = Literal["SETUP", "PROPOSE", "APPROVE", "REJECT", "WITHDRAW", "VIEW"]
LedgerStep = Literal["SETUP", "PROPOSE", "APPROVE", "REJECT", "WITHDRAW"]
LedgerOutcome = Literal["COMMITTED", "REJECTED"]
IdempotentAction = Literal["PROPOSE", "APPROVE", "REJECT", "WITHDRAW"]
IdempotencyState = Literal["PROCESSING", "COMPLETED", "FAILED", "UNCERTAIN"]

# NUMERIC(28,10) in the schema: up to 28 digits, 10 of them after the point.
PositiveAmount = Annotated[Decimal, Field(gt=0, max_digits=28, decimal_places=10)]
NonNegativeAmount = Annotated[Decimal, Field(ge=0, max_digits=28, decimal_places=10)]
NonNegativeInt = Annotated[int, Field(ge=0, le=2_147_483_647)]
HttpStatus = Annotated[int, Field(ge=100, le=599)]
NonEmptyText = Annotated[str, Field(min_length=1)]


class _Row(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ---------------------------------------------------------------------------
# trades
# ---------------------------------------------------------------------------

class NewTrade(_Row):
    """A proposal that committed on the ledger."""

    trade_id: NonEmptyText
    seller: NonEmptyText
    buyer: NonEmptyText
    bond_instrument: NonEmptyText
    bond_issuer: NonEmptyText
    quantity: PositiveAmount
    cash_instrument: NonEmptyText
    cash_issuer: NonEmptyText
    price: PositiveAmount  # total cash paid for the whole quantity
    status: TradeStatus = "PENDING_APPROVAL"
    proposal_cid: NonEmptyText
    settle_update_id: Optional[str] = None
    settled_at: Optional[datetime] = None  # effectiveAt of the Accept transaction

    @model_validator(mode="after")
    def _check_trade(self) -> "NewTrade":
        if self.seller == self.buyer:
            raise ValueError("seller and buyer must be different parties")
        has_record = self.settle_update_id is not None or self.settled_at is not None
        if self.status == "SETTLED" and (self.settle_update_id is None or self.settled_at is None):
            raise ValueError("a SETTLED trade needs settle_update_id and settled_at")
        if self.status != "SETTLED" and has_record:
            raise ValueError("only a SETTLED trade has settle_update_id or settled_at")
        return self


class Trade(NewTrade):
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# audit_events
# ---------------------------------------------------------------------------

class NewAuditEvent(_Row):
    """One API request, including requests refused before reaching the ledger."""

    actor: NonEmptyText  # full party id, 'system' for setup, or 'anonymous'
    action: AuditAction
    trade_id: Optional[str] = None
    outcome: str = Field(pattern=r"^(OK|E_[A-Z_]+)$")  # OK, or the error code the backend returned
    http_status: Optional[HttpStatus] = None
    idempotency_key: Optional[str] = None
    detail: dict[str, Any] = Field(default_factory=dict)  # request summary and error message; never a token


class AuditEvent(NewAuditEvent):
    id: int
    at: datetime


# ---------------------------------------------------------------------------
# transaction_log
# ---------------------------------------------------------------------------

class NewTransactionLogEntry(_Row):
    """One command submitted to the ledger, committed or rejected, with its fee estimate."""

    scenario: Optional[str] = None
    trade_id: Optional[str] = None
    step: LedgerStep
    acting_party: NonEmptyText
    command_id: NonEmptyText

    outcome: LedgerOutcome
    error_code: Optional[str] = Field(default=None, pattern=r"^E_[A-Z_]+$")
    update_id: Optional[str] = None
    synchronizer_id: Optional[str] = None  # added by 004
    ledger_offset: Optional[Annotated[int, Field(ge=0)]] = None
    created_templates: list[str] = Field(default_factory=list)
    archived_templates: list[str] = Field(default_factory=list)
    stakeholders: list[str] = Field(default_factory=list)
    notional: NonNegativeAmount = Decimal("0")
    currency: Optional[str] = None  # added by 004; the unit of notional, e.g. MOCK-CASH
    payload_bytes: Optional[NonNegativeInt] = None

    assumptions_version: Optional[str] = None
    recipients: Optional[Annotated[int, Field(ge=0, le=32_767)]] = None
    est_message_bytes: Optional[NonNegativeInt] = None
    traffic_price_usd_per_mb: Optional[NonNegativeAmount] = None
    cc_price_usd: Optional[PositiveAmount] = None
    reward_ratio: Optional[Annotated[Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4)]] = None
    calibrated: bool = False

    est_traffic_bytes: Optional[NonNegativeInt] = None
    est_billable_bytes: Optional[NonNegativeInt] = None
    est_fee_usd: Optional[NonNegativeAmount] = None
    est_cc_burned: Optional[NonNegativeAmount] = None
    est_cc_rewarded: Optional[NonNegativeAmount] = None

    @model_validator(mode="after")
    def _check_outcome(self) -> "NewTransactionLogEntry":
        if (self.outcome == "REJECTED") != (self.error_code is not None):
            raise ValueError("a REJECTED command carries an error_code, and a COMMITTED one does not")
        if self.outcome == "COMMITTED" and (self.update_id is None or self.ledger_offset is None):
            raise ValueError("a COMMITTED command needs update_id and ledger_offset")
        if self.outcome == "REJECTED" and (self.update_id is not None or self.ledger_offset is not None):
            raise ValueError("a REJECTED command has no update_id or ledger_offset")
        if (
            self.est_billable_bytes is not None
            and self.est_traffic_bytes is not None
            and self.est_billable_bytes > self.est_traffic_bytes
        ):
            raise ValueError("est_billable_bytes cannot exceed est_traffic_bytes")
        return self


class TransactionLogEntry(NewTransactionLogEntry):
    log_id: int
    recorded_at: datetime
    est_net_cc: Optional[Decimal] = None  # generated by the database: est_cc_burned - est_cc_rewarded


# ---------------------------------------------------------------------------
# idempotency_keys
# ---------------------------------------------------------------------------

class NewIdempotencyRecord(_Row):
    """A durable idempotency reservation or its final result."""

    party: NonEmptyText
    idempotency_key: Annotated[str, Field(min_length=1, max_length=255)]
    action: IdempotentAction
    trade_id: Optional[str] = None
    request_hash: str = Field(pattern=r"^[0-9a-f]{64}$")  # SHA-256 (hex) of the fingerprint signature() in main.py builds
    command_id: NonEmptyText
    http_status: Optional[HttpStatus] = None
    response: Optional[dict[str, Any]] = None
    processing_state: IdempotencyState = "COMPLETED"
    processing_owner: Optional[str] = None
    lease_expires_at: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    error_code: Optional[str] = None

    @model_validator(mode="after")
    def _check_state(self) -> "NewIdempotencyRecord":
        if self.processing_state in {"PROCESSING", "UNCERTAIN"}:
            if self.response is not None or self.http_status is not None:
                raise ValueError("an in-progress or uncertain idempotency record has no response")
        elif self.response is None or self.http_status is None:
            raise ValueError("a completed or failed idempotency record needs a response and HTTP status")
        elif self.processing_state == "FAILED" and not self.error_code:
            raise ValueError("a failed idempotency record needs an error code")
        elif self.processing_state == "COMPLETED" and self.error_code is not None:
            raise ValueError("a completed idempotency record cannot have an error code")
        return self


class IdempotencyRecord(NewIdempotencyRecord):
    created_at: datetime

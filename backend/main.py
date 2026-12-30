from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, AsyncIterator, Iterator, Literal, Optional, Union
from uuid import uuid4

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

try:  # Works both with `uvicorn main:app` from backend and package imports.
    from .canton_client import ActiveContract, CantonClient, CantonClientError, error_code_from_message
    from .db import Database
    from .db_models import AuditAction
    from .idempotency import IdempotencyCoordinator, IdempotencyUnavailable
    from .auth import CredentialStore, CredentialsConfigurationError, ExpiredCredential, InvalidCredential
    from .recording import ANONYMOUS, RequestRecord, write_record
    from .transaction_logger import LedgerCommand
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from canton_client import ActiveContract, CantonClient, CantonClientError, error_code_from_message
    from db import Database
    from db_models import AuditAction
    from idempotency import IdempotencyCoordinator, IdempotencyUnavailable
    from auth import CredentialStore, CredentialsConfigurationError, ExpiredCredential, InvalidCredential
    from recording import ANONYMOUS, RequestRecord, write_record
    from transaction_logger import LedgerCommand


TEMPLATE_NAMES = {"BondHolding", "CashHolding", "TradeProposal"}
TradeStatus = Literal["PENDING_APPROVAL", "SETTLED", "REJECTED", "WITHDRAWN"]


class Settings:
    def __init__(self) -> None:
        self.api_url = os.getenv("CANTON_JSON_API_URL", "http://127.0.0.1:7575")
        self.package_name = os.getenv("CANTON_PACKAGE_NAME", "canton-settlement")
        self.user_id = os.getenv("CANTON_USER_ID", "fastapi-dev")
        self.state_file = Path(
            os.getenv(
                "CANTON_STATE_FILE",
                str(Path(tempfile.gettempdir()) / "canton-settlement-parties.json"),
            )
        )
        self.credentials_file = Path(
            os.getenv(
                "CANTON_CREDENTIALS_FILE",
                str(Path(tempfile.gettempdir()) / "canton-settlement-credentials.json"),
            )
        )
        self.package_id = os.getenv("CANTON_PACKAGE_ID") or self._state_value("packageId")
        self.dev_mode = os.getenv("CANTON_DEV_MODE", "false").lower() in {"1", "true", "yes"}
        self.memory_idempotency_fallback = os.getenv("CANTON_MEMORY_IDEMPOTENCY_FALLBACK", "false").lower() in {"1", "true", "yes"}

    def _state(self) -> dict[str, Any]:
        try:
            return json.loads(self.state_file.read_text())
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {}

    def _state_value(self, key: str) -> Optional[str]:
        value = self._state().get(key)
        return value if isinstance(value, str) and value else None

    def party(self, alias: str) -> Optional[str]:
        value = self._state().get("parties", {}).get(alias)
        return value if isinstance(value, str) and value else None

    def bank_alias_for(self, party: str) -> Optional[str]:
        for alias in ("BankA", "BankB"):
            if self.party(alias) == party:
                return alias
        return None


@dataclass(frozen=True)
class ResolvedTrade:
    trade_id: str
    seller: str
    buyer: str
    bond_instrument: str
    bond_issuer: str
    bond_quantity: Decimal
    cash_issuer: str
    cash_instrument: str
    cash_amount: Decimal
    proposal_id: str
    created_at: str
    status: TradeStatus
    settled_at: Optional[str] = None


class ApiError(BaseModel):
    status: Literal["FAILED"] = "FAILED"
    errorCode: str
    message: str


class ApiErrorException(Exception):
    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        self.status_code = status_code
        self.body = ApiError(errorCode=error_code, message=message).model_dump()


class HoldingResponse(BaseModel):
    contractId: str
    instrument: Literal["MOCK-BOND", "MOCK-CASH"]
    issuer: str
    owner: str
    amount: str
    locked: bool


class DevelopmentIdentity(BaseModel):
    party: Literal["BankA", "BankB"]
    partyId: str
    parties: dict[str, str]


class TradeLeg(BaseModel):
    instrument: str
    issuer: str
    quantity: Optional[str] = None
    amount: Optional[str] = None


class BondTradeLegRequest(BaseModel):
    instrument: str
    issuer: str
    quantity: Decimal

    @field_validator("quantity", mode="before")
    @classmethod
    def parse_quantity(cls, value: Any) -> Decimal:
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("bond quantity must be a decimal value") from exc
        if not parsed.is_finite() or parsed <= 0:
            raise ValueError("bond quantity must be positive and finite")
        return parsed


class CashTradeLegRequest(BaseModel):
    instrument: str
    issuer: str
    amount: Decimal

    @field_validator("amount", mode="before")
    @classmethod
    def parse_amount(cls, value: Any) -> Decimal:
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("cash amount must be a decimal value") from exc
        if not parsed.is_finite() or parsed <= 0:
            raise ValueError("cash amount must be positive and finite")
        return parsed


class TradeResponse(BaseModel):
    tradeId: str
    seller: str
    buyer: str
    bondLeg: TradeLeg
    cashLeg: TradeLeg
    unitPrice: str
    status: TradeStatus
    proposalId: str
    createdAt: str
    settledAt: Optional[str]


class ActionResult(BaseModel):
    ok: Literal[True] = True
    tradeId: str
    status: TradeStatus
    replayed: bool = False


class SettlementProposalRequest(BaseModel):
    """Official nested trade request plus the legacy flat-field form."""

    buyer: str
    bonds: Optional[Decimal] = Field(default=None, validation_alias=AliasChoices("bonds", "quantity", "bondQuantity"))
    cash: Optional[Decimal] = Field(default=None, validation_alias=AliasChoices("cash", "cashAmount"))
    bondInstrument: str = "MOCK-BOND"
    cashInstrument: str = "MOCK-CASH"
    bondIssuer: Optional[str] = None
    bondHoldingId: Optional[str] = None
    tradeId: Optional[str] = None
    cashIssuer: Optional[str] = None
    bondLeg: Optional[BondTradeLegRequest] = None
    cashLeg: Optional[CashTradeLegRequest] = None

    @field_validator("bonds", "cash", mode="before")
    @classmethod
    def parse_decimal(cls, value: Any) -> Decimal:
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("asset amounts must be decimal values") from exc
        if not parsed.is_finite() or parsed <= 0:
            raise ValueError("asset amounts must be positive finite decimals")
        return parsed

    @model_validator(mode="after")
    def normalise_trade_legs(self) -> "SettlementProposalRequest":
        if self.bondLeg is not None:
            self.bondInstrument = self.bondLeg.instrument
            self.bondIssuer = self.bondLeg.issuer
            if self.bonds is None:
                self.bonds = self.bondLeg.quantity
        if self.cashLeg is not None:
            self.cashInstrument = self.cashLeg.instrument
            self.cashIssuer = self.cashLeg.issuer
            if self.cash is None:
                self.cash = self.cashLeg.amount
        if self.bonds is None or self.cash is None:
            raise ValueError("bondLeg/cashLeg or bonds/cash are required")
        return self


class ApproveRequest(BaseModel):
    cashHoldingId: Optional[str] = None


class RejectRequest(BaseModel):
    reason: Optional[str] = None


class IdempotencyStore:
    """Process-local fallback used only when PostgreSQL is intentionally absent."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], dict[str, Any]] = {}
        self._lock = threading.RLock()

    def get(self, party: str, key: str, signature: str) -> Optional[dict[str, Any]]:
        record = self._records.get((party, key))
        if record is None:
            return None
        if record["fingerprint"] != signature:
            raise ApiErrorException(
                409,
                "E_DUPLICATE_REQUEST",
                "This Idempotency-Key was already used for a different request.",
            )
        replay = dict(record["response"])
        replay["replayed"] = True
        return replay

    def put(self, party: str, key: str, signature: str, response: dict[str, Any]) -> None:
        with self._lock:
            self._records[(party, key)] = {
                "fingerprint": signature, "response": dict(response), "state": "COMPLETED",
                "owner": None, "command_id": None,
            }

    def reserve(self, party: str, key: str, fingerprint: str, command_id_value: str) -> Any:
        try:
            from .idempotency import Reservation
        except ImportError:  # pragma: no cover
            from idempotency import Reservation
        with self._lock:
            record = self._records.get((party, key))
            if record is None:
                owner = f"memory-{uuid4().hex}"
                self._records[(party, key)] = {
                    "fingerprint": fingerprint, "response": None, "state": "PROCESSING",
                    "owner": owner, "command_id": command_id_value,
                }
                return Reservation("OWNER", owner=owner, command_id=command_id_value)
            if record["fingerprint"] != fingerprint:
                return Reservation("CONFLICT", command_id=record["command_id"])
            if record["state"] in {"COMPLETED", "FAILED"}:
                replay = dict(record["response"] or {})
                replay["replayed"] = True
                return Reservation("REPLAY", command_id=record["command_id"], response=replay, http_status=record.get("http_status"))
            return Reservation("IN_PROGRESS" if record["state"] == "PROCESSING" else "UNCERTAIN", command_id=record["command_id"])

    def complete(self, party: str, key: str, owner: str, response: dict[str, Any], error_code: Optional[str], http_status: int) -> None:
        with self._lock:
            record = self._records.get((party, key))
            if record and record["owner"] == owner:
                record.update({"state": "FAILED" if error_code else "COMPLETED", "response": dict(response), "owner": None, "http_status": http_status})

    def mark_uncertain(self, party: str, key: str, owner: Optional[str]) -> None:
        with self._lock:
            record = self._records.get((party, key))
            if record and record["owner"] == owner:
                record["state"] = "UNCERTAIN"


def client() -> CantonClient:
    return app.state.canton_client


def dev_party(value: Optional[str]) -> str:
    if not settings.dev_mode:
        raise ApiErrorException(401, "E_UNAUTHORIZED", "Development party selection is disabled.")
    if not value:
        raise ApiErrorException(401, "E_UNAUTHORIZED", "Set X-Dev-Party to BankA or BankB for local development.")
    resolved = settings.party(value) or value
    if settings.bank_alias_for(resolved) is None:
        raise ApiErrorException(403, "E_UNAUTHORIZED", "Only BankA and BankB may use this endpoint.")
    return resolved


def authenticated_party(authorization: Optional[str], x_dev_party: Optional[str]) -> str:
    """Resolve identity from a bearer token, with an explicit local bypass only."""

    if authorization is not None:
        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
            raise ApiErrorException(401, "E_UNAUTHORIZED", "A valid bearer token is required.")
        try:
            credential = CredentialStore(settings.credentials_file).authenticate(parts[1])
        except ExpiredCredential as exc:
            raise ApiErrorException(401, "E_UNAUTHORIZED", "The bearer token has expired.") from exc
        except InvalidCredential as exc:
            raise ApiErrorException(401, "E_UNAUTHORIZED", "The bearer token is invalid.") from exc
        except CredentialsConfigurationError as exc:
            raise ApiErrorException(503, "E_LEDGER_ERROR", "Bearer authentication is not configured correctly.") from exc

        party = credential.party_id
        if settings.bank_alias_for(party) is None:
            raise ApiErrorException(503, "E_LEDGER_ERROR", "The bearer credential maps to an unknown bank party.")
        if x_dev_party:
            selected = settings.party(x_dev_party) or x_dev_party
            if selected != party:
                raise ApiErrorException(401, "E_UNAUTHORIZED", "X-Dev-Party conflicts with the bearer identity.")
        return party

    if settings.dev_mode:
        return dev_party(x_dev_party)
    raise ApiErrorException(401, "E_UNAUTHORIZED", "A bearer token is required.")


def resolve_party(value: str, allowed_aliases: tuple[str, ...]) -> str:
    for alias in allowed_aliases:
        configured = settings.party(alias)
        if value == alias or value == configured:
            if configured:
                return configured
            break
    raise ApiErrorException(422, "E_UNAUTHORIZED", f"Unknown or unauthorised party: {value}")


def command_id(idempotency_key: str, party: Optional[str] = None, action: Optional[str] = None) -> str:
    """Build a deterministic Canton command ID scoped to caller and operation."""

    material = idempotency_key if party is None or action is None else f"{party}\n{action}\n{idempotency_key}"
    return "fastapi-" + hashlib.sha256(material.encode()).hexdigest()


def require_idempotency(key: Optional[str]) -> str:
    if not key or len(key) > 255:
        raise ApiErrorException(400, "E_DUPLICATE_REQUEST", "Idempotency-Key is required and must be at most 255 characters.")
    return key


def ledger_error(exc: CantonClientError) -> ApiErrorException:
    code = error_code_from_message(str(exc)) or error_code_from_message(exc.code or "")
    status_by_code = {
        "E_INSUFFICIENT_FUNDS": 422,
        "E_WRONG_ASSET": 422,
        "E_ASSET_LOCKED": 409,
        "E_TRADE_NOT_PENDING": 409,
        "E_UNAUTHORIZED": 403,
    }
    if code in status_by_code:
        return ApiErrorException(status_by_code[code], code, str(exc))
    return ApiErrorException(502, "E_LEDGER_ERROR", str(exc))


def decimal_text(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return "0" if text in {"-0", ""} else text


def active_for_party(party: str, name: Optional[str] = None) -> list[ActiveContract]:
    try:
        contracts = client().active_contracts(party)
    except CantonClientError as exc:
        raise ledger_error(exc) from exc
    if name:
        return [item for item in contracts if item.template_name == name and item.package_name in {"", settings.package_name}]
    return [item for item in contracts if item.template_name in TEMPLATE_NAMES]


def holding_response(contract: ActiveContract) -> HoldingResponse:
    argument = contract.argument
    instrument = argument.get("instrument")
    if instrument not in {"MOCK-BOND", "MOCK-CASH"}:
        raise ApiErrorException(502, "E_LEDGER_ERROR", f"Unexpected instrument on {contract.contract_id}")
    return HoldingResponse(
        contractId=contract.contract_id,
        instrument=instrument,
        issuer=argument.get("issuer", ""),
        owner=argument.get("owner", ""),
        amount=str(argument.get("quantity", "0")),
        locked=argument.get("lockedFor") is not None,
    )


def event_values(transaction: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    result: list[tuple[str, dict[str, Any]]] = []
    for event in transaction.get("events", []):
        if not isinstance(event, dict):
            continue
        for kind, value in event.items():
            if kind in {"CreatedEvent", "ArchivedEvent", "ExercisedEvent"} and isinstance(value, dict):
                result.append((kind, value))
                break
    return result


def discovered_trades(party: str) -> list[ResolvedTrade]:
    """Build a small read model from Canton transactions for this local demo."""

    try:
        transactions = client().updates(party)
    except CantonClientError as exc:
        raise ledger_error(exc) from exc

    trades: dict[str, ResolvedTrade] = {}
    by_proposal_id: dict[str, str] = {}
    bond_issuers: dict[str, str] = {}
    for transaction in transactions:
        effective_at = transaction.get("effectiveAt")
        exercised_choices: dict[str, str] = {}
        for kind, event in event_values(transaction):
            template_name = event.get("templateId", "").rsplit(":", 1)[-1]
            if kind == "CreatedEvent" and template_name == "BondHolding":
                bond_issuers[event.get("contractId", "")] = event.get("createArgument", {}).get("issuer", "")
            elif kind == "CreatedEvent" and template_name == "TradeProposal":
                argument = event.get("createArgument", {})
                try:
                    trade = ResolvedTrade(
                        trade_id=argument["tradeId"],
                        seller=argument["seller"],
                        buyer=argument["buyer"],
                        bond_instrument=argument["bondInstrument"],
                        bond_issuer=bond_issuers.get(argument.get("bondHolding", ""), ""),
                        bond_quantity=Decimal(str(argument["bondQuantity"])),
                        cash_issuer=argument["cashIssuer"],
                        cash_instrument=argument["cashInstrument"],
                        cash_amount=Decimal(str(argument["cashAmount"])),
                        proposal_id=event["contractId"],
                        created_at=event.get("createdAt", effective_at or ""),
                        status="PENDING_APPROVAL",
                    )
                except (KeyError, InvalidOperation) as exc:
                    raise ApiErrorException(502, "E_LEDGER_ERROR", "Malformed TradeProposal on Canton") from exc
                trades[trade.trade_id] = trade
                by_proposal_id[trade.proposal_id] = trade.trade_id
            elif kind == "ExercisedEvent":
                exercised_choices[event.get("contractId", "")] = event.get("choice", "")

                trade_id = by_proposal_id.get(event.get("contractId", ""))
                status: Optional[TradeStatus] = {
                    "Accept": "SETTLED",
                    "Reject": "REJECTED",
                    "Withdraw": "WITHDRAWN",
                }.get(event.get("choice", ""))
                if template_name == "TradeProposal" and trade_id and status and trade_id in trades:
                    old = trades[trade_id]
                    trades[trade_id] = ResolvedTrade(
                        trade_id=old.trade_id,
                        seller=old.seller,
                        buyer=old.buyer,
                        bond_instrument=old.bond_instrument,
                        bond_issuer=old.bond_issuer,
                        bond_quantity=old.bond_quantity,
                        cash_issuer=old.cash_issuer,
                        cash_instrument=old.cash_instrument,
                        cash_amount=old.cash_amount,
                        proposal_id=old.proposal_id,
                        created_at=old.created_at,
                        status=status,
                        settled_at=effective_at if status == "SETTLED" else None,
                    )

        for kind, event in event_values(transaction):
            if kind != "ArchivedEvent":
                continue
            trade_id = by_proposal_id.get(event.get("contractId", ""))
            choice = exercised_choices.get(event.get("contractId", ""))
            status: Optional[TradeStatus] = {
                "Accept": "SETTLED",
                "Reject": "REJECTED",
                "Withdraw": "WITHDRAWN",
            }.get(choice or "")
            if trade_id and status and trade_id in trades:
                old = trades[trade_id]
                trades[trade_id] = ResolvedTrade(
                    trade_id=old.trade_id,
                    seller=old.seller,
                    buyer=old.buyer,
                    bond_instrument=old.bond_instrument,
                    bond_issuer=old.bond_issuer,
                    bond_quantity=old.bond_quantity,
                    cash_issuer=old.cash_issuer,
                    cash_instrument=old.cash_instrument,
                    cash_amount=old.cash_amount,
                    proposal_id=old.proposal_id,
                    created_at=old.created_at,
                    status=status,
                    settled_at=effective_at if status == "SETTLED" else None,
                )

    return sorted(trades.values(), key=lambda item: item.created_at, reverse=True)


def trade_response(trade: ResolvedTrade) -> TradeResponse:
    unit_price = trade.cash_amount / trade.bond_quantity
    return TradeResponse(
        tradeId=trade.trade_id,
        seller=trade.seller,
        buyer=trade.buyer,
        bondLeg=TradeLeg(instrument=trade.bond_instrument, issuer=trade.bond_issuer, quantity=decimal_text(trade.bond_quantity)),
        cashLeg=TradeLeg(instrument=trade.cash_instrument, issuer=trade.cash_issuer, amount=decimal_text(trade.cash_amount)),
        unitPrice=decimal_text(unit_price),
        status=trade.status,
        proposalId=trade.proposal_id,
        createdAt=trade.created_at,
        settledAt=trade.settled_at,
    )


def find_trade(party: str, trade_id: str) -> ResolvedTrade:
    for trade in discovered_trades(party):
        if trade.trade_id == trade_id:
            return trade
    raise ApiErrorException(404, "E_TRADE_NOT_PENDING", f"Settlement {trade_id} was not found for this party.")


def signature(action: str, trade_id: str, body: Any) -> str:
    return json.dumps([action, trade_id, body], sort_keys=True, default=str)


def request_hash(action: str, trade_id: str, body: Any) -> str:
    return hashlib.sha256(signature(action, trade_id, body).encode()).hexdigest()


def deterministic_trade_id(party: str, key: str) -> str:
    return "trade-" + hashlib.sha256(f"{party}\n{key}".encode()).hexdigest()[:32]


def idempotency() -> IdempotencyCoordinator:
    return IdempotencyCoordinator(app.state.database, app.state.idempotency)


def reserve_request(record: RequestRecord, action: str, key: str, body: dict[str, Any], trade_id: str) -> Optional[dict[str, Any]]:
    fingerprint = request_hash(action, trade_id, body)
    command = command_id(key, record.actor, action)
    if app.state.database is None and not getattr(settings, "memory_idempotency_fallback", False):
        raise ApiErrorException(503, "E_LEDGER_ERROR", "PostgreSQL is required for idempotency in this deployment.")
    try:
        reservation = idempotency().reserve(
            party=record.actor, action=action, key=key, request_hash=fingerprint, command_id=command,
        )
    except IdempotencyUnavailable as exc:
        logging.getLogger(__name__).error("Could not reserve the Idempotency-Key: %s", exc.__cause__ or exc)
        raise ApiErrorException(503, "E_LEDGER_ERROR", "PostgreSQL is unavailable; the request was not submitted to Canton.") from exc
    if reservation.kind == "CONFLICT":
        raise ApiErrorException(409, "E_DUPLICATE_REQUEST", "This Idempotency-Key was already used for a different request.")
    if reservation.kind == "REPLAY":
        record.detail["replayed"] = True
        if reservation.http_status is not None and reservation.http_status >= 400:
            body = reservation.response or {"errorCode": "E_LEDGER_ERROR", "message": "The stored request failed."}
            error = ApiErrorException(reservation.http_status, body.get("errorCode", "E_LEDGER_ERROR"), body.get("message", "The stored request failed."))
            error.body["replayed"] = True
            raise error
        return reservation.response
    if reservation.kind == "IN_PROGRESS":
        raise ApiErrorException(409, "E_REQUEST_IN_PROGRESS", "This request is still processing. Retry with the same Idempotency-Key.")
    if reservation.kind == "UNCERTAIN":
        raise ApiErrorException(502, "E_LEDGER_ERROR", "The previous request outcome is uncertain. Retry with the same Idempotency-Key.")
    record.idempotency_reserved = True
    record.idempotency_owner = reservation.owner
    record.idempotency_fingerprint = fingerprint
    record.idempotency_command_id = reservation.command_id
    record.idempotency_reconcile = reservation.kind == "RECONCILE"
    return None


def reconcile_request(record: RequestRecord, action: str, trade_id: str) -> Optional[dict[str, Any]]:
    """Look for the command an earlier attempt with this key may have submitted.

    When Canton's update stream has a transaction with that exact command ID,
    the request is answered from it. When it has none, the command was never
    submitted, was refused or is still in flight, so this returns None and the
    route runs the request again with the same command ID. Canton refuses a
    second copy of a command it already has (DUPLICATE_COMMAND), and a copy
    whose contract the first one consumed (CONTRACT_NOT_FOUND), so nothing
    can settle twice. Any error from then on keeps the key UNCERTAIN.
    """

    if not record.idempotency_reconcile or not record.idempotency_command_id:
        return None
    try:
        transactions = client().updates(record.actor)
    except CantonClientError as exc:
        raise ApiErrorException(502, "E_LEDGER_ERROR", f"The previous request outcome is still uncertain: {exc}") from exc
    committed = next((item for item in transactions if item.get("commandId") == record.idempotency_command_id), None)
    if committed is None:
        return None
    trade = find_trade(record.actor, trade_id)
    # A proposal that committed can be approved, rejected or withdrawn before its retry
    # arrives, so it is answered with the trade as it is now. The other actions close the
    # trade, so the trade must show the status their command leaves.
    expected = {"APPROVE": "SETTLED", "REJECT": "REJECTED", "WITHDRAW": "WITHDRAWN"}.get(action)
    if expected is not None and trade.status != expected:
        raise ApiErrorException(502, "E_LEDGER_ERROR", "Canton recorded the command, but its resulting trade state is not available yet.")
    # The update stream holds the committed transaction, with the update id, offset and
    # effectiveAt that the lost reply had, so the request writes the same rows as one
    # that got its reply the first time.
    record.command = LedgerCommand(
        action, record.actor, record.idempotency_command_id, trade_id,
        cash_amount=trade.cash_amount, cash_instrument=trade.cash_instrument,
    )
    record.reply = {"transaction": committed}
    record.detail["reconciled"] = True
    record.trade = replace(trade, status="PENDING_APPROVAL") if action == "PROPOSE" else trade
    if action == "PROPOSE":
        response: dict[str, Any] = trade_response(trade).model_dump()
    else:
        response = ActionResult(tradeId=trade_id, status=trade.status).model_dump()
    record.idempotency_reconcile = False
    record.idempotency_uncertain = False
    record.idempotency_final_state = "COMPLETED"
    record.idempotency_response = response
    return response


@contextmanager
def recorded_request(
    action_name: AuditAction,
    authorization: Optional[str],
    x_dev_party: Optional[str],
    idempotency_key: Optional[str],
    body: dict[str, Any],
    trade_id: Optional[str] = None,
) -> Iterator[RequestRecord]:
    """Resolve the calling bank, run the request, then record it in PostgreSQL.

    Refusals are recorded with the error code and HTTP status the API returns,
    including missing or invalid credentials, which are recorded as
    ``anonymous`` with the supplied development header when one was present.
    """

    record = RequestRecord(action=action_name, idempotency_key=idempotency_key, trade_id=trade_id, detail={"request": body})
    coordinator = idempotency()
    try:
        record.actor = authenticated_party(authorization, x_dev_party)
        yield record
    except ApiErrorException as exc:
        if record.actor == ANONYMOUS and x_dev_party:
            record.detail["devParty"] = x_dev_party
        if record.idempotency_reserved and (
            record.idempotency_uncertain or record.reply is not None or record.idempotency_reconcile or exc.status_code >= 500
        ):
            # Only a refusal (4xx) is stored as FAILED and replayed. After a command that may
            # have committed (or did, and only the answer failed), a retry of such a command,
            # or a server error that a retry may not get again, the key stays UNCERTAIN, and a
            # retry looks for the command in Canton before it runs the request again.
            record.idempotency_uncertain = True
            try:
                coordinator.mark_uncertain(party=record.actor, key=record.idempotency_key or "", owner=record.idempotency_owner)
            except Exception:
                logging.getLogger(__name__).exception("Could not mark the Idempotency-Key %r as uncertain", record.idempotency_key)
        if record.idempotency_reserved and not record.idempotency_uncertain:
            record.idempotency_final_state = "FAILED"
            record.idempotency_response = exc.body
        write_record(
            app.state.database, record,
            outcome=exc.body["errorCode"], http_status=exc.status_code, message=exc.body["message"],
            idempotency=coordinator,
        )
        if app.state.database is None and record.idempotency_reserved and not record.idempotency_uncertain:
            coordinator.complete_memory(
                party=record.actor, key=record.idempotency_key or "", owner=record.idempotency_owner,
                response=record.idempotency_response or exc.body, error_code=exc.body["errorCode"], http_status=exc.status_code,
            )
        raise
    write_record(app.state.database, record, outcome="OK", http_status=200, idempotency=coordinator)
    if app.state.database is None and record.idempotency_reserved and not record.idempotency_uncertain:
        coordinator.complete_memory(
            party=record.actor, key=record.idempotency_key or "", owner=record.idempotency_owner,
            response=record.idempotency_response or {}, error_code=None, http_status=200,
        )


def action(
    trade_id: str,
    *,
    action_name: Literal["approve", "reject", "withdraw"],
    record: RequestRecord,
    key: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    actor = record.actor
    previous = reserve_request(record, action_name.upper(), key, body, trade_id)
    if previous is not None:
        record.trade_id = previous.get("tradeId", trade_id)
        record.detail["replayed"] = True
        return previous

    reconciled = reconcile_request(record, action_name.upper(), trade_id)
    if reconciled is not None:
        return reconciled

    trade = find_trade(actor, trade_id)
    expected_actor = trade.buyer if action_name in {"approve", "reject"} else trade.seller
    if actor != expected_actor:
        raise ApiErrorException(403, "E_UNAUTHORIZED", "This party cannot perform the requested action.")
    if trade.status != "PENDING_APPROVAL":
        raise ApiErrorException(409, "E_TRADE_NOT_PENDING", "This settlement is already closed.")

    proposal = next((item for item in active_for_party(actor, "TradeProposal") if item.contract_id == trade.proposal_id), None)
    if proposal is None:
        raise ApiErrorException(409, "E_TRADE_NOT_PENDING", "The proposal is no longer active.")

    choice_argument: dict[str, Any] = {}
    if action_name == "approve":
        cash_id = body.get("cashHoldingId")
        available_cash = active_for_party(actor, "CashHolding")
        if cash_id:
            cash = next((item for item in available_cash if item.contract_id == cash_id), None)
        else:
            cash = next(
                (
                    item for item in available_cash
                    if item.argument.get("owner") == actor
                    and item.argument.get("instrument") == trade.cash_instrument
                    and Decimal(str(item.argument.get("quantity", "0"))) >= trade.cash_amount
                ),
                None,
            )
        if cash is None:
            raise ApiErrorException(422, "E_INSUFFICIENT_FUNDS", "No suitable cash holding is visible to the buyer.")
        if cash.argument.get("owner") != actor:
            raise ApiErrorException(403, "E_UNAUTHORIZED", "The cash holding is not owned by the buyer.")
        choice_argument = {"cashHolding": cash.contract_id}
        choice = "Accept"
    else:
        choice = "Reject" if action_name == "reject" else "Withdraw"

    command = command_id(key, actor, action_name.upper())
    record.command = LedgerCommand(
                                   "APPROVE" if choice == "Accept" else ("REJECT" if choice == "Reject" else "WITHDRAW"),
                                   actor, command, trade_id,
                                   cash_amount=trade.cash_amount, cash_instrument=trade.cash_instrument)
    try:
        record.reply = client().exercise(
            "TradeProposal",
            proposal.contract_id,
            choice,
            choice_argument,
            act_as=actor,
            command_id=command,
            read_as=[trade.seller, trade.buyer],
        )
    except CantonClientError as exc:
        record.canton_status = exc.status_code
        if record.idempotency_reserved and (exc.definite_answer is not True and (exc.status_code is None or exc.status_code >= 500)):
            record.idempotency_uncertain = True
        raise ledger_error(exc) from exc
    # Set before the read below, so the stored trade follows the ledger even if that read fails.
    resulting_status: TradeStatus = {
        "Accept": "SETTLED",
        "Reject": "REJECTED",
        "Withdraw": "WITHDRAWN",
    }[choice]
    record.trade = replace(trade, status=resulting_status)

    updated = find_trade(actor, trade_id)
    if updated.status == "PENDING_APPROVAL":
        raise ApiErrorException(502, "E_LEDGER_ERROR", "Canton confirmed a command without closing the proposal.")
    result = ActionResult(tradeId=trade_id, status=updated.status)
    response = result.model_dump()
    record.idempotency_final_state = "COMPLETED"
    record.idempotency_response = response
    return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open PostgreSQL when DATABASE_URL is set; without it the API records nothing."""

    database = Database.from_env() if os.getenv("DATABASE_URL") else None
    if database is None:
        logging.getLogger(__name__).warning("DATABASE_URL is not set, so requests are not recorded in PostgreSQL.")
    else:
        try:
            database.pool.wait(timeout=10.0)
        except PoolTimeout as exc:
            database.close()
            raise RuntimeError(
                "DATABASE_URL is set, but PostgreSQL did not accept a connection within 10 seconds. "
                "Start it with `docker compose up -d --wait db`, or unset DATABASE_URL to run without recording."
            ) from exc
    app.state.database = database
    try:
        yield
    finally:
        app.state.database = None
        if database is not None:
            database.close()


settings = Settings()
app = FastAPI(title="Canton Settlement API", lifespan=lifespan)
app.state.settings = settings
app.state.canton_client = CantonClient(
    settings.api_url,
    package_name=settings.package_name,
    package_id=settings.package_id,
    user_id=settings.user_id,
)
app.state.idempotency = IdempotencyStore()
app.state.database = None  # opened by lifespan() when DATABASE_URL is set


@app.exception_handler(ApiErrorException)
async def api_error_handler(_: Request, exc: ApiErrorException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.body)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/me", response_model=DevelopmentIdentity)
def development_identity(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
) -> DevelopmentIdentity:
    """Read the current setup's public party IDs; this does not allocate parties."""
    party_id = authenticated_party(authorization, x_dev_party)
    aliases = ("BankA", "BankB", "BondIssuer", "CashIssuer")
    parties = {alias: settings.party(alias) for alias in aliases}
    if any(not value for value in parties.values()) or len(set(parties.values())) != len(aliases):
        raise ApiErrorException(503, "E_LEDGER_ERROR", "The demo party mapping is incomplete. Run the setup script first.")
    bank = next((alias for alias in ("BankA", "BankB") if parties[alias] == party_id), None)
    if bank is None:
        raise ApiErrorException(503, "E_LEDGER_ERROR", "The demo party mapping changed. Refresh and try again.")
    return DevelopmentIdentity(party=bank, partyId=party_id, parties=parties)


@app.get("/api/holdings", response_model=list[HoldingResponse])
@app.get("/holdings", response_model=list[HoldingResponse], include_in_schema=False)
def holdings(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
) -> list[HoldingResponse]:
    party = authenticated_party(authorization, x_dev_party)
    return [
        holding_response(item)
        for item in active_for_party(party)
        if item.template_name in {"BondHolding", "CashHolding"}
        and item.argument.get("owner") == party
    ]


@app.get("/api/trades", response_model=list[TradeResponse])
@app.get("/settlements", response_model=list[TradeResponse], include_in_schema=False)
def settlements(
    status: Optional[TradeStatus] = None,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
) -> list[TradeResponse]:
    party = authenticated_party(authorization, x_dev_party)
    return [
        trade_response(trade)
        for trade in discovered_trades(party)
        if status is None or trade.status == status
    ]


@app.get("/api/trades/{trade_id}", response_model=TradeResponse)
@app.get("/settlements/{trade_id}", response_model=TradeResponse, include_in_schema=False)
def settlement(
    trade_id: str,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
) -> TradeResponse:
    return trade_response(find_trade(authenticated_party(authorization, x_dev_party), trade_id))


@app.post("/api/trades", response_model=TradeResponse)
@app.post("/settlements", response_model=TradeResponse, include_in_schema=False)
def propose_settlement(
    trade: SettlementProposalRequest,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> Union[TradeResponse, dict[str, Any]]:
    with recorded_request("PROPOSE", authorization, x_dev_party, idempotency_key, trade.model_dump(mode="json"), trade.tradeId) as record:
        return propose(trade, record, idempotency_key)


def propose(trade: SettlementProposalRequest, record: RequestRecord, idempotency_key: Optional[str]) -> Union[TradeResponse, JSONResponse]:
    seller = record.actor
    key = require_idempotency(idempotency_key)
    request_body = trade.model_dump(mode="json")
    candidate_trade_id = trade.tradeId or deterministic_trade_id(seller, key)
    previous = reserve_request(record, "PROPOSE", key, request_body, candidate_trade_id)
    if previous is not None:
        record.trade_id = previous["tradeId"]
        record.detail["replayed"] = True
        # The replay marker is intentionally added by IdempotencyStore. Return
        # the stored JSON directly so the TradeResponse model does not strip
        # the extra ``replayed`` field from an idempotent replay.
        return JSONResponse(status_code=200, content=previous)

    reconciled = reconcile_request(record, "PROPOSE", candidate_trade_id)
    if reconciled is not None:
        record.trade_id = reconciled["tradeId"]
        return JSONResponse(status_code=200, content=reconciled)

    buyer = resolve_party(trade.buyer, ("BankA", "BankB"))
    if buyer == seller:
        raise ApiErrorException(403, "E_UNAUTHORIZED", "Seller and buyer must be distinct parties.")
    requested_bond_issuer = resolve_party(trade.bondIssuer, ("BondIssuer",)) if trade.bondIssuer else None
    selected: Optional[ActiveContract] = None
    for holding in active_for_party(seller, "BondHolding"):
        argument = holding.argument
        if trade.bondHoldingId and holding.contract_id != trade.bondHoldingId:
            continue
        if (
            argument.get("owner") == seller
            and argument.get("instrument") == trade.bondInstrument
            and argument.get("issuer") == settings.party("BondIssuer")
            and (requested_bond_issuer is None or argument.get("issuer") == requested_bond_issuer)
            and argument.get("lockedFor") is None
            and Decimal(str(argument.get("quantity", "0"))) == trade.bonds
        ):
            selected = holding
            break
    if selected is None:
        raise ApiErrorException(422, "E_WRONG_ASSET", "No unlocked bond holding matches the requested amount and instrument.")

    buyer_cash = active_for_party(buyer, "CashHolding")
    cash_candidates = [
        item for item in buyer_cash
        if item.argument.get("owner") == buyer
        and item.argument.get("instrument") == trade.cashInstrument
        and item.argument.get("issuer") == settings.party("CashIssuer")
    ]
    cash_issuer = resolve_party(trade.cashIssuer, ("CashIssuer",)) if trade.cashIssuer else (cash_candidates[0].argument.get("issuer") if cash_candidates else None)
    if not cash_issuer:
        raise ApiErrorException(422, "E_WRONG_ASSET", "No matching cash issuer is visible for the buyer.")

    trade_id = record.trade_id = candidate_trade_id
    command = command_id(key, seller, "PROPOSE")
    record.command = LedgerCommand("PROPOSE", seller, command, trade_id,
                                   cash_amount=trade.cash, cash_instrument=trade.cashInstrument)
    try:
        record.reply = client().exercise(
            "BondHolding",
            selected.contract_id,
            "ProposeTrade",
            {
                "buyer": buyer,
                "cashIssuer": cash_issuer,
                "cashInstrument": trade.cashInstrument,
                "cashAmount": decimal_text(trade.cash),
                "tradeId": trade_id,
            },
            act_as=seller,
            command_id=command,
        )
    except CantonClientError as exc:
        record.canton_status = exc.status_code
        if record.idempotency_reserved and (exc.definite_answer is not True and (exc.status_code is None or exc.status_code >= 500)):
            record.idempotency_uncertain = True
        raise ledger_error(exc) from exc

    proposed = find_trade(seller, trade_id)
    record.trade = replace(proposed, status="PENDING_APPROVAL")
    result = trade_response(proposed)
    record.idempotency_final_state = "COMPLETED"
    record.idempotency_response = result.model_dump()
    return result


@app.post("/api/trades/{trade_id}/approve", response_model=ActionResult)
@app.post("/settlements/{trade_id}/approve", response_model=ActionResult, include_in_schema=False)
def approve_settlement(
    trade_id: str,
    request: Optional[ApproveRequest] = None,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    body = (request or ApproveRequest()).model_dump()
    with recorded_request("APPROVE", authorization, x_dev_party, idempotency_key, body, trade_id) as record:
        key = require_idempotency(idempotency_key)
        return action(trade_id, action_name="approve", record=record, key=key, body=body)


@app.post("/api/trades/{trade_id}/reject", response_model=ActionResult)
@app.post("/settlements/{trade_id}/reject", response_model=ActionResult, include_in_schema=False)
def reject_settlement(
    trade_id: str,
    request: Optional[RejectRequest] = None,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    body = (request or RejectRequest()).model_dump()
    with recorded_request("REJECT", authorization, x_dev_party, idempotency_key, body, trade_id) as record:
        key = require_idempotency(idempotency_key)
        return action(trade_id, action_name="reject", record=record, key=key, body=body)


@app.post("/api/trades/{trade_id}/withdraw", response_model=ActionResult)
@app.post("/settlements/{trade_id}/withdraw", response_model=ActionResult, include_in_schema=False)
def withdraw_settlement(
    trade_id: str,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    with recorded_request("WITHDRAW", authorization, x_dev_party, idempotency_key, {}, trade_id) as record:
        key = require_idempotency(idempotency_key)
        return action(trade_id, action_name="withdraw", record=record, key=key, body={})

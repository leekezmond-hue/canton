from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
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
    from .recording import ANONYMOUS, RequestRecord, canton_refused, write_record
    from .transaction_logger import LedgerCommand
except ImportError:  # pragma: no cover - exercised by the documented uvicorn command
    from canton_client import ActiveContract, CantonClient, CantonClientError, error_code_from_message
    from db import Database
    from db_models import AuditAction
    from recording import ANONYMOUS, RequestRecord, canton_refused, write_record
    from transaction_logger import LedgerCommand


logger = logging.getLogger(__name__)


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
        self.package_id = os.getenv("CANTON_PACKAGE_ID") or self._state_value("packageId")
        self.dev_mode = os.getenv("CANTON_DEV_MODE", "true").lower() in {"1", "true", "yes"}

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
    """Process-local replay protection for the no-database local MVP."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}

    def get(self, party: str, key: str, signature: str) -> Optional[dict[str, Any]]:
        record = self._records.get((party, key))
        if record is None:
            return None
        old_signature, response = record
        if old_signature != signature:
            raise ApiErrorException(
                409,
                "E_DUPLICATE_REQUEST",
                "This Idempotency-Key was already used for a different request.",
            )
        replay = dict(response)
        replay["replayed"] = True
        return replay

    def put(self, party: str, key: str, signature: str, response: dict[str, Any]) -> None:
        self._records[(party, key)] = (signature, dict(response))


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


def resolve_party(value: str) -> str:
    resolved = settings.party(value) or value
    if not resolved or (resolved == value and "::" not in value):
        raise ApiErrorException(422, "E_UNAUTHORIZED", f"Unknown party: {value}")
    return resolved


def command_id(idempotency_key: str) -> str:
    return "fastapi-" + hashlib.sha256(idempotency_key.encode()).hexdigest()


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


@contextmanager
def recorded_request(
    action_name: AuditAction,
    x_dev_party: Optional[str],
    idempotency_key: Optional[str],
    body: dict[str, Any],
    trade_id: Optional[str] = None,
) -> Iterator[RequestRecord]:
    """Resolve the calling bank, run the request, then record it in PostgreSQL.

    Refusals are recorded with the error code and HTTP status the API returns,
    including a missing or unknown X-Dev-Party, which is recorded as
    ``anonymous`` with the header's value in the detail.
    """

    record = RequestRecord(action=action_name, idempotency_key=idempotency_key, trade_id=trade_id, detail={"request": body})
    try:
        record.actor = dev_party(x_dev_party)
        yield record
    except ApiErrorException as exc:
        if record.actor == ANONYMOUS and x_dev_party:
            record.detail["devParty"] = x_dev_party
        write_record(
            app.state.database, record,
            outcome=exc.body["errorCode"], http_status=exc.status_code, message=exc.body["message"],
        )
        raise
    write_record(app.state.database, record, outcome="OK", http_status=200)


def replayed(record: RequestRecord, previous: dict[str, Any]) -> dict[str, Any]:
    record.trade_id = previous.get("tradeId", record.trade_id)
    record.detail["replayed"] = True
    return previous


def submit(
    record: RequestRecord,
    command: LedgerCommand,
    template_name: str,
    contract_id: str,
    choice: str,
    argument: dict[str, Any],
    **options: Any,
) -> None:
    """Exercise ``choice`` as ``command`` describes and keep Canton's answer on the record."""

    record.command = command
    try:
        record.reply = client().exercise(
            template_name, contract_id, choice, argument,
            act_as=command.acting_party, command_id=command.command_id, **options,
        )
    except CantonClientError as exc:
        record.refused = canton_refused(exc)
        raise ledger_error(exc) from exc


def trade_row(trade: ResolvedTrade, status: TradeStatus) -> dict[str, Any]:
    """The trades row for ``trade`` with ``status``; recording.py adds the settlement fields."""

    return {
        "trade_id": trade.trade_id,
        "seller": trade.seller,
        "buyer": trade.buyer,
        "bond_instrument": trade.bond_instrument,
        "bond_issuer": trade.bond_issuer,
        "quantity": trade.bond_quantity,
        "cash_instrument": trade.cash_instrument,
        "cash_issuer": trade.cash_issuer,
        "price": trade.cash_amount,
        "status": status,
        "proposal_cid": trade.proposal_id,
    }


def action(
    trade_id: str,
    *,
    action_name: Literal["approve", "reject"],
    record: RequestRecord,
    key: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    actor = record.actor
    request_signature = signature(action_name, trade_id, body)
    previous = app.state.idempotency.get(actor, key, request_signature)
    if previous is not None:
        return replayed(record, previous)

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
        choice = "Reject"

    command = LedgerCommand(
        step="APPROVE" if choice == "Accept" else "REJECT",
        acting_party=actor,
        command_id=command_id(key),
        trade_id=trade_id,
        cash_amount=trade.cash_amount,
        cash_instrument=trade.cash_instrument,
    )
    submit(record, command, "TradeProposal", proposal.contract_id, choice, choice_argument, read_as=[trade.seller, trade.buyer])
    # The committed choice closes the proposal, so the stored trade follows the ledger
    # even if the read below fails.
    record.trade = trade_row(trade, "SETTLED" if choice == "Accept" else "REJECTED")

    updated = find_trade(actor, trade_id)
    if updated.status == "PENDING_APPROVAL":
        raise ApiErrorException(502, "E_LEDGER_ERROR", "Canton confirmed a command without closing the proposal.")
    result = ActionResult(tradeId=trade_id, status=updated.status)
    response = result.model_dump()
    app.state.idempotency.put(actor, key, request_signature, response)
    return response


def open_database() -> Optional[Database]:
    """Open the PostgreSQL pool named by DATABASE_URL, or return None when it is not set."""

    if not os.getenv("DATABASE_URL"):
        logger.warning("DATABASE_URL is not set, so requests are not recorded in PostgreSQL.")
        return None
    database = Database.from_env()
    try:
        database.pool.wait(timeout=10.0)
    except PoolTimeout as exc:
        database.close()
        raise RuntimeError(
            "DATABASE_URL is set, but PostgreSQL did not accept a connection within 10 seconds. "
            "Start it with `docker compose up -d --wait db`, or unset DATABASE_URL to run without recording."
        ) from exc
    return database


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    database = open_database()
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


@app.get("/api/holdings", response_model=list[HoldingResponse])
@app.get("/holdings", response_model=list[HoldingResponse], include_in_schema=False)
def holdings(x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party")) -> list[HoldingResponse]:
    party = dev_party(x_dev_party)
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
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
) -> list[TradeResponse]:
    party = dev_party(x_dev_party)
    return [
        trade_response(trade)
        for trade in discovered_trades(party)
        if status is None or trade.status == status
    ]


@app.get("/api/trades/{trade_id}", response_model=TradeResponse)
@app.get("/settlements/{trade_id}", response_model=TradeResponse, include_in_schema=False)
def settlement(trade_id: str, x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party")) -> TradeResponse:
    return trade_response(find_trade(dev_party(x_dev_party), trade_id))


@app.post("/api/trades", response_model=TradeResponse)
@app.post("/settlements", response_model=TradeResponse, include_in_schema=False)
def propose_settlement(
    trade: SettlementProposalRequest,
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> Union[TradeResponse, dict[str, Any]]:
    body = trade.model_dump(mode="json")
    with recorded_request("PROPOSE", x_dev_party, idempotency_key, body, trade.tradeId) as record:
        return propose(trade, body, record, idempotency_key)


def propose(
    trade: SettlementProposalRequest,
    body: dict[str, Any],
    record: RequestRecord,
    idempotency_key: Optional[str],
) -> Union[TradeResponse, JSONResponse]:
    seller = record.actor
    if not idempotency_key:
        raise ApiErrorException(400, "E_DUPLICATE_REQUEST", "Idempotency-Key is required for state-changing requests.")
    request_signature = signature("propose", trade.tradeId or "", body)
    previous = app.state.idempotency.get(seller, idempotency_key, request_signature)
    if previous is not None:
        # The replay marker is intentionally added by IdempotencyStore. Return
        # the stored JSON directly so the TradeResponse model does not strip
        # the extra ``replayed`` field from an idempotent replay.
        return JSONResponse(status_code=200, content=replayed(record, previous))

    buyer = resolve_party(trade.buyer)
    if buyer == seller:
        raise ApiErrorException(403, "E_UNAUTHORIZED", "Seller and buyer must be distinct parties.")
    requested_bond_issuer = resolve_party(trade.bondIssuer) if trade.bondIssuer else None
    selected: Optional[ActiveContract] = None
    for holding in active_for_party(seller, "BondHolding"):
        argument = holding.argument
        if trade.bondHoldingId and holding.contract_id != trade.bondHoldingId:
            continue
        if (
            argument.get("owner") == seller
            and argument.get("instrument") == trade.bondInstrument
            and (requested_bond_issuer is None or argument.get("issuer") == requested_bond_issuer)
            and argument.get("lockedFor") is None
            and Decimal(str(argument.get("quantity", "0"))) == trade.bonds
        ):
            selected = holding
            break
    if selected is None:
        raise ApiErrorException(422, "E_WRONG_ASSET", "No unlocked bond holding matches the requested amount and instrument.")

    buyer_cash = active_for_party(buyer, "CashHolding")
    cash_candidates = [item for item in buyer_cash if item.argument.get("owner") == buyer and item.argument.get("instrument") == trade.cashInstrument]
    cash_issuer = resolve_party(trade.cashIssuer) if trade.cashIssuer else (cash_candidates[0].argument.get("issuer") if cash_candidates else None)
    if not cash_issuer:
        raise ApiErrorException(422, "E_WRONG_ASSET", "No matching cash issuer is visible for the buyer.")

    trade_id = record.trade_id = trade.tradeId or f"trade-{uuid4().hex}"
    command = LedgerCommand(
        step="PROPOSE",
        acting_party=seller,
        command_id=command_id(idempotency_key),
        trade_id=trade_id,
        cash_amount=trade.cash,
        cash_instrument=trade.cashInstrument,
    )
    submit(
        record,
        command,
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
    )

    proposed = find_trade(seller, trade_id)
    record.trade = trade_row(proposed, "PENDING_APPROVAL")
    result = trade_response(proposed)
    app.state.idempotency.put(seller, idempotency_key, request_signature, result.model_dump())
    return result


@app.post("/api/trades/{trade_id}/approve", response_model=ActionResult)
@app.post("/settlements/{trade_id}/approve", response_model=ActionResult, include_in_schema=False)
def approve_settlement(
    trade_id: str,
    request: Optional[ApproveRequest] = None,
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    body = (request or ApproveRequest()).model_dump()
    with recorded_request("APPROVE", x_dev_party, idempotency_key, body, trade_id) as record:
        key = require_idempotency(idempotency_key)
        return action(trade_id, action_name="approve", record=record, key=key, body=body)


@app.post("/api/trades/{trade_id}/reject", response_model=ActionResult)
@app.post("/settlements/{trade_id}/reject", response_model=ActionResult, include_in_schema=False)
def reject_settlement(
    trade_id: str,
    request: Optional[RejectRequest] = None,
    x_dev_party: Optional[str] = Header(None, alias="X-Dev-Party"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    body = (request or RejectRequest()).model_dump()
    with recorded_request("REJECT", x_dev_party, idempotency_key, body, trade_id) as record:
        key = require_idempotency(idempotency_key)
        return action(trade_id, action_name="reject", record=record, key=key, body=body)

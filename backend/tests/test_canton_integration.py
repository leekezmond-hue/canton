"""Opt-in tests against a dedicated disposable Canton sandbox.

These tests deliberately refuse the repository's normal development endpoint
on port 7575. Run them only after starting a separate sandbox and setting
both ``CANTON_INTEGRATION_ISOLATED=1`` and ``CANTON_TEST_JSON_API_URL``.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.canton_client import CantonClient


@dataclass(frozen=True)
class Parties:
    bank_a: str
    bank_b: str
    bond_issuer: str
    cash_issuer: str


class IntegrationSettings:
    package_name = "canton-settlement"
    dev_mode = True

    def __init__(self, api_url: str, package_id: str, user_id: str, parties: Parties) -> None:
        self.api_url = api_url
        self.package_id = package_id
        self.user_id = user_id
        self.parties = {
            "BankA": parties.bank_a,
            "BankB": parties.bank_b,
            "BondIssuer": parties.bond_issuer,
            "CashIssuer": parties.cash_issuer,
        }

    def party(self, alias: str) -> str | None:
        return self.parties.get(alias)

    def bank_alias_for(self, party: str) -> str | None:
        return next(
            (alias for alias in ("BankA", "BankB") if self.parties[alias] == party),
            None,
        )


@dataclass
class IntegrationContext:
    api: TestClient
    ledger: CantonClient
    parties: Parties


def _configuration() -> tuple[str, str, str]:
    if os.getenv("RUN_CANTON_INTEGRATION") != "1":
        pytest.skip("set RUN_CANTON_INTEGRATION=1 to run isolated Canton tests")
    if os.getenv("CANTON_INTEGRATION_ISOLATED") != "1":
        pytest.fail("refusing to run state-changing tests without CANTON_INTEGRATION_ISOLATED=1")

    api_url = os.getenv("CANTON_TEST_JSON_API_URL", "").rstrip("/")
    if not api_url:
        pytest.fail("CANTON_TEST_JSON_API_URL must point to the disposable sandbox")
    if api_url in {"http://127.0.0.1:7575", "http://localhost:7575"}:
        pytest.fail("refusing to run against the normal development sandbox on port 7575")

    package_id = os.getenv("CANTON_TEST_PACKAGE_ID")
    if not package_id:
        pytest.fail("CANTON_TEST_PACKAGE_ID must identify the DAR loaded into the disposable sandbox")
    user_id = os.getenv("CANTON_TEST_USER_ID", "canton-integration-tests")
    return api_url, package_id, user_id


def _allocate_party(http: httpx.Client, hint: str) -> str:
    response = http.post("/v2/parties", json={"partyIdHint": hint})
    response.raise_for_status()
    party = response.json().get("partyDetails", {}).get("party")
    assert isinstance(party, str) and party
    return party


@pytest.fixture()
def integration(monkeypatch: pytest.MonkeyPatch) -> IntegrationContext:
    api_url, package_id, user_id = _configuration()
    unique = uuid4().hex[:12]

    admin = httpx.Client(base_url=api_url, timeout=10.0)
    parties = Parties(
        bank_a=_allocate_party(admin, f"BankA-integration-{unique}"),
        bank_b=_allocate_party(admin, f"BankB-integration-{unique}"),
        bond_issuer=_allocate_party(admin, f"BondIssuer-integration-{unique}"),
        cash_issuer=_allocate_party(admin, f"CashIssuer-integration-{unique}"),
    )
    ledger = CantonClient(api_url, package_id=package_id, user_id=user_id)
    settings = IntegrationSettings(api_url, package_id, user_id, parties)
    monkeypatch.setattr(main, "settings", settings)
    main.app.state.canton_client = ledger
    main.app.state.idempotency = main.IdempotencyStore()

    try:
        with TestClient(main.app) as api:
            yield IntegrationContext(api=api, ledger=ledger, parties=parties)
    finally:
        ledger.close()
        admin.close()


def _command_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _seed(ctx: IntegrationContext, cash_quantity: str = "500.0") -> None:
    p = ctx.parties
    ctx.ledger.create(
        "BondHolding",
        {
            "issuer": p.bond_issuer,
            "owner": p.bank_a,
            "instrument": "MOCK-BOND",
            "quantity": "100.0",
            "lockedFor": None,
            "observers": [],
        },
        act_as=p.bond_issuer,
        command_id=_command_id("seed-bond"),
    )
    ctx.ledger.create(
        "CashHolding",
        {
            "issuer": p.cash_issuer,
            "owner": p.bank_b,
            "instrument": "MOCK-CASH",
            "quantity": cash_quantity,
        },
        act_as=p.cash_issuer,
        command_id=_command_id("seed-cash"),
    )


def _propose(ctx: IntegrationContext) -> str:
    trade_id = f"integration-{uuid4().hex}"
    response = ctx.api.post(
        "/api/trades",
        headers={"X-Dev-Party": "BankA", "Idempotency-Key": _command_id("propose")},
        json={
            "tradeId": trade_id,
            "buyer": "BankB",
            "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
            "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": "500"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "PENDING_APPROVAL"
    return trade_id


def _holdings(ctx: IntegrationContext, bank: str) -> list[dict[str, Any]]:
    response = ctx.api.get("/api/holdings", headers={"X-Dev-Party": bank})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.integration
def test_isolated_canton_connectivity_and_contract_visibility(integration: IntegrationContext):
    assert integration.ledger.check_connectivity()["offset"] >= 0
    _seed(integration)
    visible = integration.ledger.active_contracts(integration.parties.bank_b)
    assert any(item.template_name == "CashHolding" for item in visible)


@pytest.mark.integration
def test_isolated_successful_proposal_and_atomic_approval(integration: IntegrationContext):
    _seed(integration)
    trade_id = _propose(integration)

    response = integration.api.post(
        f"/api/trades/{trade_id}/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": _command_id("approve")},
        json={},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "SETTLED"
    bank_a = _holdings(integration, "BankA")
    bank_b = _holdings(integration, "BankB")
    assert any(item["instrument"] == "MOCK-CASH" and item["amount"] == "500.0000000000" for item in bank_a)
    assert any(item["instrument"] == "MOCK-BOND" and item["amount"] == "100.0000000000" for item in bank_b)
    assert all(item["owner"] == integration.parties.bank_a for item in bank_a)
    assert all(item["owner"] == integration.parties.bank_b for item in bank_b)


@pytest.mark.integration
def test_isolated_insufficient_cash_does_not_partially_settle(integration: IntegrationContext):
    _seed(integration, cash_quantity="400.0")
    trade_id = _propose(integration)
    before_a = _holdings(integration, "BankA")
    before_b = _holdings(integration, "BankB")

    response = integration.api.post(
        f"/api/trades/{trade_id}/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": _command_id("approve-insufficient")},
        json={},
    )

    assert response.status_code == 422
    assert response.json()["errorCode"] == "E_INSUFFICIENT_FUNDS"
    assert _holdings(integration, "BankA") == before_a
    assert _holdings(integration, "BankB") == before_b
    assert integration.api.get(
        f"/api/trades/{trade_id}", headers={"X-Dev-Party": "BankB"}
    ).json()["status"] == "PENDING_APPROVAL"


@pytest.mark.integration
def test_isolated_rejection_unlocks_bond_without_moving_cash(integration: IntegrationContext):
    _seed(integration)
    trade_id = _propose(integration)

    response = integration.api.post(
        f"/api/trades/{trade_id}/reject",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": _command_id("reject")},
        json={"reason": "integration test rejection"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "REJECTED"
    bank_a = _holdings(integration, "BankA")
    bank_b = _holdings(integration, "BankB")
    assert any(item["instrument"] == "MOCK-BOND" and item["locked"] is False for item in bank_a)
    assert not any(item["instrument"] == "MOCK-CASH" for item in bank_a)
    assert any(item["instrument"] == "MOCK-CASH" and item["amount"] == "500.0000000000" for item in bank_b)


@pytest.mark.integration
def test_isolated_observer_contract_is_not_returned_as_owned_holding(integration: IntegrationContext):
    _seed(integration)
    trade_id = _propose(integration)
    p = integration.parties

    visible_to_buyer = integration.ledger.active_contracts(p.bank_b)
    locked = [
        item for item in visible_to_buyer
        if item.template_name == "BondHolding"
        and item.argument.get("owner") == p.bank_a
        and item.argument.get("lockedFor") == trade_id
    ]
    assert len(locked) == 1

    buyer_holdings = _holdings(integration, "BankB")
    seller_holdings = _holdings(integration, "BankA")
    assert locked[0].contract_id not in {item["contractId"] for item in buyer_holdings}
    seller_locked = next(item for item in seller_holdings if item["contractId"] == locked[0].contract_id)
    assert seller_locked["owner"] == p.bank_a
    assert seller_locked["locked"] is True

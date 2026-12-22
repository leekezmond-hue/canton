from decimal import Decimal
from typing import Any, Optional

from fastapi.testclient import TestClient
import pytest

from backend import main
from backend.canton_client import ActiveContract, CantonClientError


A = "BankA::test"
B = "BankB::test"
BOND_ISSUER = "BondIssuer::test"
CASH_ISSUER = "CashIssuer::test"


def contract(cid: str, name: str, argument: dict[str, Any], offset: int = 1) -> ActiveContract:
    return ActiveContract(cid, f"pkg:CantonSettlement:{name}", "canton-settlement", argument, "2026-12-15T00:00:00Z", offset)


class FakeSettings:
    api_url = "http://fake-ledger"
    package_name = "canton-settlement"
    package_id = "pkg"
    user_id = "test"
    dev_mode = True

    parties = {"BankA": A, "BankB": B, "BondIssuer": BOND_ISSUER, "CashIssuer": CASH_ISSUER}

    def party(self, alias: str) -> Optional[str]:
        return self.parties.get(alias)

    def bank_alias_for(self, party: str) -> Optional[str]:
        return next((alias for alias in ("BankA", "BankB") if self.parties[alias] == party), None)


class FakeLedger:
    def __init__(self, cash_quantity: str = "500.0000000000") -> None:
        self.bond = contract("bond-1", "BondHolding", {
            "issuer": BOND_ISSUER, "owner": A, "instrument": "MOCK-BOND",
            "quantity": "100.0000000000", "lockedFor": None, "observers": [],
        })
        self.cash = contract("cash-1", "CashHolding", {
            "issuer": CASH_ISSUER, "owner": B, "instrument": "MOCK-CASH",
            "quantity": cash_quantity,
        })
        self.proposal: Optional[ActiveContract] = None
        self.seller_cash: Optional[ActiveContract] = None
        self.buyer_bond: Optional[ActiveContract] = None
        self.transactions: list[dict[str, Any]] = []
        self.exercise_calls: list[tuple[str, str]] = []

    def check_connectivity(self) -> dict[str, Any]:
        return {"offset": len(self.transactions) + 1}

    def _visible(self, party: str) -> list[ActiveContract]:
        result: list[ActiveContract] = []
        for item in (self.bond, self.cash, self.proposal, self.seller_cash, self.buyer_bond):
            if item is None:
                continue
            owner = item.argument.get("owner")
            observers = item.argument.get("observers", [])
            if owner == party or party in observers or item.template_name == "TradeProposal":
                result.append(item)
        return result

    def active_contracts(self, party: str, **_: Any) -> list[ActiveContract]:
        return self._visible(party)

    def updates(self, party: str, **_: Any) -> list[dict[str, Any]]:
        return self.transactions

    def exercise(self, template_name: str, contract_id: str, choice: str, argument: dict[str, Any], **_: Any) -> dict[str, Any]:
        self.exercise_calls.append((template_name, choice))
        if template_name == "BondHolding" and choice == "ProposeTrade":
            locked_id = "bond-locked-" + argument["tradeId"]
            self.bond = contract(locked_id, "BondHolding", {
                **self.bond.argument,
                "lockedFor": argument["tradeId"],
                "observers": [argument["buyer"]],
            })
            self.proposal = contract("proposal-" + argument["tradeId"], "TradeProposal", {
                "tradeId": argument["tradeId"], "seller": A, "buyer": argument["buyer"],
                "bondHolding": locked_id, "bondInstrument": "MOCK-BOND", "bondQuantity": "100.0000000000",
                "cashIssuer": argument["cashIssuer"], "cashInstrument": argument["cashInstrument"],
                "cashAmount": argument["cashAmount"],
            })
            self.transactions.append({"effectiveAt": "2026-12-15T00:00:01Z", "events": [
                {"CreatedEvent": {"contractId": locked_id, "templateId": "pkg:CantonSettlement:BondHolding", "createArgument": self.bond.argument, "createdAt": "2026-12-15T00:00:01Z"}},
                {"CreatedEvent": {"contractId": self.proposal.contract_id, "templateId": "pkg:CantonSettlement:TradeProposal", "createArgument": self.proposal.argument, "createdAt": "2026-12-15T00:00:01Z"}},
            ]})
        elif template_name == "TradeProposal" and choice == "Accept":
            if Decimal(self.cash.argument["quantity"]) < Decimal(self.proposal.argument["cashAmount"]):
                raise CantonClientError("E_INSUFFICIENT_FUNDS")
            proposal_id = self.proposal.contract_id
            self.proposal = None
            self.bond = None
            self.cash = None
            self.seller_cash = contract("cash-paid", "CashHolding", {"issuer": CASH_ISSUER, "owner": A, "instrument": "MOCK-CASH", "quantity": "500.0000000000"})
            self.buyer_bond = contract("bond-paid", "BondHolding", {"issuer": BOND_ISSUER, "owner": B, "instrument": "MOCK-BOND", "quantity": "100.0000000000", "lockedFor": None, "observers": []})
            self.transactions.append({"effectiveAt": "2026-12-15T00:00:02Z", "events": [
                {"ExercisedEvent": {"contractId": proposal_id, "templateId": "pkg:CantonSettlement:TradeProposal", "choice": "Accept"}},
                {"CreatedEvent": {"contractId": self.seller_cash.contract_id, "templateId": "pkg:CantonSettlement:CashHolding", "createArgument": self.seller_cash.argument, "createdAt": "2026-12-15T00:00:02Z"}},
                {"CreatedEvent": {"contractId": self.buyer_bond.contract_id, "templateId": "pkg:CantonSettlement:BondHolding", "createArgument": self.buyer_bond.argument, "createdAt": "2026-12-15T00:00:02Z"}},
            ]})
        elif template_name == "TradeProposal" and choice == "Reject":
            proposal_id = self.proposal.contract_id
            self.proposal = None
            self.bond = contract("bond-unlocked", "BondHolding", {**self.bond.argument, "lockedFor": None, "observers": []})
            self.transactions.append({"effectiveAt": "2026-12-15T00:00:03Z", "events": [{"ExercisedEvent": {"contractId": proposal_id, "templateId": "pkg:CantonSettlement:TradeProposal", "choice": "Reject"}}]})
        return {"transaction": {"events": []}}


@pytest.fixture()
def api(monkeypatch: pytest.MonkeyPatch):
    fake = FakeLedger()
    monkeypatch.setattr(main, "settings", FakeSettings())
    main.app.state.canton_client = fake
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as test_client:
        yield test_client, fake


def propose(api: Any, trade_id: str = "trade-1") -> Any:
    api = api[0] if isinstance(api, tuple) else api
    response = api.post(
        "/settlements",
        headers={"X-Dev-Party": "BankA", "Idempotency-Key": "propose-" + trade_id},
        json={"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": trade_id},
    )
    assert response.status_code == 200, response.text
    return response


def test_health_endpoint(api: Any):
    response = api[0].get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_initial_holdings_are_read_from_canton_client(api: Any):
    bank_a = api[0].get("/holdings", headers={"X-Dev-Party": "BankA"})
    bank_b = api[0].get("/holdings", headers={"X-Dev-Party": "BankB"})
    assert bank_a.status_code == 200
    assert bank_b.status_code == 200
    assert bank_a.json() == [{
        "contractId": "bond-1",
        "instrument": "MOCK-BOND",
        "issuer": BOND_ISSUER,
        "owner": A,
        "amount": "100.0000000000",
        "locked": False,
    }]
    assert bank_b.json() == [{
        "contractId": "cash-1",
        "instrument": "MOCK-CASH",
        "issuer": CASH_ISSUER,
        "owner": B,
        "amount": "500.0000000000",
        "locked": False,
    }]


def test_canonical_holdings_route_matches_legacy_route(api: Any):
    legacy = api[0].get("/holdings", headers={"X-Dev-Party": "BankA"})
    canonical = api[0].get("/api/holdings", headers={"X-Dev-Party": "BankA"})
    assert canonical.status_code == 200
    assert canonical.json() == legacy.json()


def test_canonical_trade_routes_accept_official_nested_request_shape(api: Any):
    response = api[0].post(
        "/api/trades",
        headers={"X-Dev-Party": "BankA", "Idempotency-Key": "canonical-proposal"},
        json={
            "tradeId": "canonical-trade",
            "buyer": "BankB",
            "bondLeg": {"instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity": "100"},
            "cashLeg": {"instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount": "500"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "PENDING_APPROVAL"
    assert api[0].get("/api/trades", headers={"X-Dev-Party": "BankA"}).status_code == 200
    pending = api[0].get(
        "/api/trades?status=PENDING_APPROVAL",
        headers={"X-Dev-Party": "BankA"},
    )
    assert pending.status_code == 200
    assert [item["tradeId"] for item in pending.json()] == ["canonical-trade"]
    assert api[0].get("/api/trades/canonical-trade", headers={"X-Dev-Party": "BankB"}).status_code == 200

    approved = api[0].post(
        "/api/trades/canonical-trade/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "canonical-approval"},
        json={},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "SETTLED"


def test_canonical_reject_route_preserves_legacy_behavior(api: Any):
    propose(api, "canonical-reject")
    response = api[0].post(
        "/api/trades/canonical-reject/reject",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "canonical-rejection"},
        json={"reason": "Terms not accepted"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "REJECTED"


def test_observer_does_not_receive_another_party_holding_as_owned(api: Any):
    fake = api[1]
    fake.bond = contract("bond-locked", "BondHolding", {
        "issuer": BOND_ISSUER,
        "owner": A,
        "instrument": "MOCK-BOND",
        "quantity": "100.0000000000",
        "lockedFor": "pending-trade",
        "observers": [B],
    })
    bank_a_response = api[0].get("/holdings", headers={"X-Dev-Party": "BankA"})
    assert bank_a_response.status_code == 200
    assert bank_a_response.json() == [{
        "contractId": "bond-locked",
        "instrument": "MOCK-BOND",
        "issuer": BOND_ISSUER,
        "owner": A,
        "amount": "100.0000000000",
        "locked": True,
    }]

    bank_b_response = api[0].get("/holdings", headers={"X-Dev-Party": "BankB"})
    assert bank_b_response.status_code == 200
    assert bank_b_response.json() == [{
        "contractId": "cash-1",
        "instrument": "MOCK-CASH",
        "issuer": CASH_ISSUER,
        "owner": B,
        "amount": "500.0000000000",
        "locked": False,
    }]


def test_successful_proposal_exercises_propose_trade(api: Any):
    response = propose(api, "proposal-test")
    assert response.json()["status"] == "PENDING_APPROVAL"
    assert ("BondHolding", "ProposeTrade") in api[1].exercise_calls


def test_successful_approval_returns_settled_only_after_canton_result(api: Any):
    propose(api, "approval-test")
    response = api[0].post(
        "/settlements/approval-test/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "approve-approval-test"},
        json={},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "tradeId": "approval-test", "status": "SETTLED", "replayed": False}
    bank_a_holdings = api[0].get("/holdings", headers={"X-Dev-Party": "BankA"}).json()
    bank_b_holdings = api[0].get("/holdings", headers={"X-Dev-Party": "BankB"}).json()
    assert {item["owner"] for item in bank_a_holdings} == {A}
    assert {item["owner"] for item in bank_b_holdings} == {B}
    assert any(item["instrument"] == "MOCK-CASH" and item["amount"] == "500.0000000000" for item in bank_a_holdings)
    assert any(item["instrument"] == "MOCK-BOND" and item["amount"] == "100.0000000000" for item in bank_b_holdings)


def test_insufficient_cash_does_not_submit_accept_or_change_state(monkeypatch: pytest.MonkeyPatch):
    fake = FakeLedger("400.0000000000")
    monkeypatch.setattr(main, "settings", FakeSettings())
    main.app.state.canton_client = fake
    main.app.state.idempotency = main.IdempotencyStore()
    with TestClient(main.app) as api:
        propose(api, "insufficient-test")
        response = api.post(
            "/settlements/insufficient-test/approve",
            headers={"X-Dev-Party": "BankB", "Idempotency-Key": "approve-insufficient"},
            json={},
        )
        assert response.status_code == 422
        assert response.json()["errorCode"] == "E_INSUFFICIENT_FUNDS"
        assert ("TradeProposal", "Accept") not in fake.exercise_calls
        assert api.get("/settlements/insufficient-test", headers={"X-Dev-Party": "BankB"}).json()["status"] == "PENDING_APPROVAL"


def test_unauthorised_bank_cannot_approve(api: Any):
    propose(api, "unauthorised-test")
    response = api[0].post(
        "/settlements/unauthorised-test/approve",
        headers={"X-Dev-Party": "BankA", "Idempotency-Key": "approve-unauthorised"},
        json={},
    )
    assert response.status_code == 403
    assert response.json()["errorCode"] == "E_UNAUTHORIZED"


def test_buyer_rejection_changes_only_the_trade_status(api: Any):
    propose(api, "reject-test")
    response = api[0].post(
        "/settlements/reject-test/reject",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "reject-test"},
        json={"reason": "Not accepted"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "REJECTED"
    assert api[1].proposal is None
    assert api[1].bond is not None
    assert api[1].bond.contract_id == "bond-unlocked"
    assert api[1].bond.argument["owner"] == A
    assert api[1].bond.argument["lockedFor"] is None
    assert api[1].cash.argument["quantity"] == "500.0000000000"


def test_consumed_trade_cannot_be_exercised_again(api: Any):
    propose(api, "consumed-test")
    first = api[0].post(
        "/settlements/consumed-test/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "approve-consumed-1"},
        json={},
    )
    assert first.status_code == 200
    second = api[0].post(
        "/settlements/consumed-test/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "approve-consumed-2"},
        json={},
    )
    assert second.status_code == 409
    assert second.json()["errorCode"] == "E_TRADE_NOT_PENDING"


def test_canton_service_unavailable_is_502(monkeypatch: pytest.MonkeyPatch):
    class Down:
        def active_contracts(self, *_: Any, **__: Any) -> list[ActiveContract]:
            raise CantonClientError("sandbox unavailable")

    monkeypatch.setattr(main, "settings", FakeSettings())
    main.app.state.canton_client = Down()
    with TestClient(main.app) as api:
        response = api.get("/holdings", headers={"X-Dev-Party": "BankA"})
    assert response.status_code == 502
    assert response.json()["errorCode"] == "E_LEDGER_ERROR"


def test_identical_request_replays_without_submitting_another_command(api: Any):
    first = propose(api, "idempotent-proposal")
    first_call_count = len(api[1].exercise_calls)

    second = api[0].post(
        "/settlements",
        headers={"X-Dev-Party": "BankA", "Idempotency-Key": "propose-idempotent-proposal"},
        json={"buyer": "BankB", "bonds": "100", "cash": "500", "tradeId": "idempotent-proposal"},
    )

    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True
    assert second.json()["proposalId"] == first.json()["proposalId"]
    assert len(api[1].exercise_calls) == first_call_count


def test_reusing_idempotency_key_for_different_body_returns_409(api: Any):
    propose(api, "idempotency-body")

    response = api[0].post(
        "/settlements",
        headers={"X-Dev-Party": "BankA", "Idempotency-Key": "propose-idempotency-body"},
        json={"buyer": "BankB", "bonds": "100", "cash": "400", "tradeId": "idempotency-body"},
    )

    assert response.status_code == 409
    assert response.json()["errorCode"] == "E_DUPLICATE_REQUEST"
    assert len(api[1].exercise_calls) == 1


def test_reusing_idempotency_key_for_different_operation_returns_409(api: Any):
    propose(api, "idempotency-operation")
    first = api[0].post(
        "/settlements/idempotency-operation/approve",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "shared-action-key"},
        json={},
    )
    assert first.status_code == 200

    response = api[0].post(
        "/settlements/idempotency-operation/reject",
        headers={"X-Dev-Party": "BankB", "Idempotency-Key": "shared-action-key"},
        json={"reason": "different operation"},
    )

    assert response.status_code == 409
    assert response.json()["errorCode"] == "E_DUPLICATE_REQUEST"


def test_development_identity_returns_exact_setup_mapping(api: Any):
    for alias, party_id in (("BankA", A), ("BankB", B)):
        for header in (alias, party_id):
            response = api[0].get("/api/me", headers={"X-Dev-Party": header})
            assert response.status_code == 200
            assert response.json() == {"party": alias, "partyId": party_id, "parties": FakeSettings.parties}
    assert api[1].exercise_calls == []


def test_development_identity_requires_allowed_bank_and_dev_mode(api: Any, monkeypatch):
    assert api[0].get("/api/me").status_code == 401
    for header in (BOND_ISSUER, "BankA::wrong", "BankC"):
        assert api[0].get("/api/me", headers={"X-Dev-Party": header}).status_code == 403
    monkeypatch.setattr(main.settings, "dev_mode", False)
    assert api[0].get("/api/me", headers={"X-Dev-Party": "BankA"}).status_code == 401


def test_development_identity_fails_on_incomplete_or_duplicate_mapping(api: Any, monkeypatch):
    for cash_issuer in (None, BOND_ISSUER):
        monkeypatch.setattr(main.settings, "parties", {**FakeSettings.parties, "CashIssuer": cash_issuer})
        response = api[0].get("/api/me", headers={"X-Dev-Party": "BankA"})
        assert response.status_code == 503
        assert response.json()["errorCode"] == "E_LEDGER_ERROR"


def test_development_identity_reads_new_ids_after_setup_changes(api: Any, monkeypatch):
    assert api[0].get("/api/me", headers={"X-Dev-Party": "BankA"}).json()["partyId"] == A
    changed = {name: value + "-new" for name, value in FakeSettings.parties.items()}
    monkeypatch.setattr(main.settings, "parties", changed)
    assert api[0].get("/api/me", headers={"X-Dev-Party": "BankA"}).json() == {
        "party": "BankA", "partyId": changed["BankA"], "parties": changed,
    }

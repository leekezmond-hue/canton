import json

import httpx
import pytest

from backend.canton_client import ActiveContract, CantonClient, CantonClientError


def test_client_uses_live_v2_shapes_for_reads_and_exercises():
    active_event = {
        "contractId": "00bond",
        "templateId": "pkg:CantonSettlement:BondHolding",
        "packageName": "canton-settlement",
        "createArgument": {
            "issuer": "BondIssuer::test",
            "owner": "BankA::test",
            "instrument": "MOCK-BOND",
            "quantity": "100.0000000000",
            "lockedFor": None,
            "observers": [],
        },
        "createdAt": "2026-12-15T00:00:00Z",
        "offset": 4,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v2/state/ledger-end":
            return httpx.Response(200, json={"offset": 4, "synchronizerTimes": []})
        if request.method == "POST" and request.url.path == "/v2/state/active-contracts":
            body = json.loads(request.content)
            assert body["activeAtOffset"] == 4
            assert "BankA::test" in body["eventFormat"]["filtersByParty"]
            return httpx.Response(200, json=[{"contractEntry": {"JsActiveContract": {"createdEvent": active_event}}}])
        if request.method == "POST" and request.url.path == "/v2/commands/submit-and-wait-for-transaction":
            body = json.loads(request.content)["commands"]
            assert body["actAs"] == ["BankA::test"]
            command = body["commands"][0]["ExerciseCommand"]
            assert command["templateId"] == "pkg:CantonSettlement:BondHolding"
            assert command["choice"] == "Unlock"
            return httpx.Response(200, json={"transaction": {"events": []}})
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    canton = CantonClient(
        "http://ledger.test",
        package_id="pkg",
        transport=httpx.MockTransport(handler),
    )
    assert canton.check_connectivity()["offset"] == 4
    assert canton.active_contracts("BankA::test")[0] == ActiveContract(
        contract_id="00bond",
        template_id="pkg:CantonSettlement:BondHolding",
        package_name="canton-settlement",
        argument=active_event["createArgument"],
        created_at="2026-12-15T00:00:00Z",
        offset=4,
    )
    canton.exercise(
        "BondHolding",
        "00bond",
        "Unlock",
        {"tradeId": "trade-1"},
        act_as="BankA::test",
        command_id="command-1",
    )
    canton.close()


def test_client_surfaces_ledger_errors():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"code": "UNAVAILABLE", "cause": "sandbox stopped"})

    canton = CantonClient("http://ledger.test", transport=httpx.MockTransport(handler))
    with pytest.raises(CantonClientError, match="sandbox stopped"):
        canton.check_connectivity()
    canton.close()

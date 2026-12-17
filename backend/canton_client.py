"""Small synchronous client for the Canton JSON Ledger API v2.

The FastAPI application is synchronous today, so this module deliberately uses
``httpx.Client``. It keeps Canton-specific HTTP and JSON details out of the
route handlers and makes the client replaceable with a mocked transport in
unit tests.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping

import httpx


class CantonClientError(RuntimeError):
    """An HTTP, timeout, or ledger error returned by Canton."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        definite_answer: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.definite_answer = definite_answer


@dataclass(frozen=True)
class ActiveContract:
    contract_id: str
    template_id: str
    package_name: str
    argument: dict[str, Any]
    created_at: str
    offset: int

    @property
    def template_name(self) -> str:
        return self.template_id.rsplit(":", 1)[-1]


class CantonClient:
    """Client for the subset of the local JSON Ledger API used by this app."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:7575",
        *,
        package_name: str = "canton-settlement",
        package_id: str | None = None,
        user_id: str = "fastapi-dev",
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.package_name = package_name
        self.package_id = package_id
        self.user_id = user_id
        self.http = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self.http.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise CantonClientError("Canton request timed out") from exc
        except httpx.HTTPError as exc:
            raise CantonClientError(f"Canton request failed: {exc}") from exc

        if response.is_success:
            if not response.content:
                return None
            return response.json()

        try:
            payload = response.json()
        except ValueError:
            payload = response.text

        if isinstance(payload, dict):
            code = payload.get("code")
            cause = payload.get("cause") or payload.get("message") or str(payload)
            definite_answer = payload.get("definiteAnswer")
        else:
            code = None
            cause = str(payload)
            definite_answer = None
        raise CantonClientError(
            f"Canton returned HTTP {response.status_code}: {cause}",
            status_code=response.status_code,
            code=code,
            definite_answer=definite_answer,
        )

    def ledger_end(self) -> int:
        payload = self._request("GET", "/v2/state/ledger-end")
        return int(payload["offset"])

    def check_connectivity(self) -> dict[str, Any]:
        """Return the ledger-end response as a cheap connectivity check."""

        return self._request("GET", "/v2/state/ledger-end")

    def template_id(self, template_name: str) -> str:
        # Canton 3.8 accepts both package-name and package-id references. The
        # configured package ID is preferred when available; otherwise the
        # package name avoids baking a build-specific hash into the code.
        package_ref = self.package_id or self.package_name
        return f"{package_ref}:CantonSettlement:{template_name}"

    @staticmethod
    def _party_filter(party: str) -> dict[str, Any]:
        return {
            "cumulative": [
                {
                    "identifierFilter": {
                        "WildcardFilter": {
                            "value": {"includeCreatedEventBlob": False}
                        }
                    }
                }
            ]
        }

    def active_contracts(self, party: str, *, limit: int = 1000) -> list[ActiveContract]:
        offset = self.ledger_end()
        body = {
            "activeAtOffset": offset,
            "eventFormat": {
                "filtersByParty": {party: self._party_filter(party)},
                "verbose": True,
            },
        }
        payload = self._request(
            "POST",
            "/v2/state/active-contracts",
            params={"limit": limit},
            json=body,
        )
        if not isinstance(payload, list):
            raise CantonClientError("Unexpected active-contract response from Canton")

        result: list[ActiveContract] = []
        for item in payload:
            event = (
                item.get("contractEntry", {})
                .get("JsActiveContract", {})
                .get("createdEvent")
            )
            if not event:
                continue
            result.append(
                ActiveContract(
                    contract_id=event["contractId"],
                    template_id=event["templateId"],
                    package_name=event.get("packageName", ""),
                    argument=dict(event.get("createArgument") or {}),
                    created_at=event.get("createdAt", ""),
                    offset=int(event.get("offset", 0)),
                )
            )
        return result

    def updates(
        self,
        party: str,
        *,
        begin_exclusive: int = 0,
        end_inclusive: int | None = None,
    ) -> list[dict[str, Any]]:
        """Read the bounded transaction stream visible to ``party``.

        The bounded stream is intentionally used only for this small local
        demo. A production service should consume `/v2/updates` continuously
        and persist its cursor.
        """

        if end_inclusive is None:
            end_inclusive = self.ledger_end()
        body: dict[str, Any] = {
            "beginExclusive": begin_exclusive,
            "endInclusive": end_inclusive,
            "updateFormat": {
                "includeTransactions": {
                    "transactionShape": "TRANSACTION_SHAPE_LEDGER_EFFECTS",
                    "eventFormat": {
                        "filtersByParty": {party: self._party_filter(party)},
                        "verbose": True,
                    },
                }
            },
        }
        payload = self._request("POST", "/v2/updates", json=body)
        if not isinstance(payload, list):
            raise CantonClientError("Unexpected update-stream response from Canton")

        transactions: list[dict[str, Any]] = []
        for item in payload:
            transaction = item.get("update", {}).get("Transaction", {}).get("value")
            if transaction:
                transactions.append(transaction)
        return transactions

    def submit(
        self,
        commands: Iterable[dict[str, Any]],
        *,
        act_as: str,
        command_id: str,
        read_as: Iterable[str] = (),
    ) -> dict[str, Any]:
        command_group: dict[str, Any] = {
            "commandId": command_id,
            "userId": self.user_id,
            "actAs": [act_as],
            "commands": list(commands),
        }
        read_as_list = list(read_as)
        if read_as_list:
            command_group["readAs"] = read_as_list

        return self._request(
            "POST",
            "/v2/commands/submit-and-wait-for-transaction",
            json={"commands": command_group},
        )

    def create(
        self,
        template_name: str,
        arguments: Mapping[str, Any],
        *,
        act_as: str,
        command_id: str,
    ) -> dict[str, Any]:
        return self.submit(
            [
                {
                    "CreateCommand": {
                        "templateId": self.template_id(template_name),
                        "createArguments": dict(arguments),
                    }
                }
            ],
            act_as=act_as,
            command_id=command_id,
        )

    def exercise(
        self,
        template_name: str,
        contract_id: str,
        choice: str,
        argument: Mapping[str, Any],
        *,
        act_as: str,
        command_id: str,
        read_as: Iterable[str] = (),
    ) -> dict[str, Any]:
        return self.submit(
            [
                {
                    "ExerciseCommand": {
                        "templateId": self.template_id(template_name),
                        "contractId": contract_id,
                        "choice": choice,
                        "choiceArgument": dict(argument),
                    }
                }
            ],
            act_as=act_as,
            command_id=command_id,
            read_as=read_as,
        )


def error_code_from_message(message: str) -> str | None:
    match = re.search(r"\bE_[A-Z0-9_]+\b", message)
    return match.group(0) if match else None

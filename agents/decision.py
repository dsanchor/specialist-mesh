from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx2
from azure.core.credentials import TokenCredential
from azure.identity import DefaultAzureCredential
from typesafe_sdk import AsyncTypeSafeClient, Choice, Noul, RetryPolicy

from .models import DecisionParticipantName, ParticipantName, RoutingDecision
from .request_context import apply_platform_headers

TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"
PARTICIPANT_CRITERIA = {
    "orchestrator": {
        "covers": (
            "Greetings, capabilities, ambiguous requests, and requests outside specialist domains"
        ),
        "not_for": "A request that clearly belongs to Billing, IAM, Ticketing, or Knowledge",
    },
    "billing_specialist": {
        "covers": "Invoices, payments, balances, statements, refunds, and billing history",
        "not_for": "User access, tickets, or general product documentation",
    },
    "iam_specialist": {
        "covers": "Users, passwords, roles, permissions, and account lifecycle",
        "not_for": "Invoices, payments, or issue tracking",
    },
    "ticket_specialist": {
        "covers": "Creating, listing, updating, or closing GitHub support and work tickets",
        "not_for": "Responding to product questions without an issue-management action",
    },
    "knowledge_specialist": {
        "covers": (
            "Fictional financial product information, internal rules, KYC, KYB, and "
            "cited procedure guidance"
        ),
        "not_for": "Live account or billing operations",
    },
    "cannot_tell": {
        "covers": "Insufficient or conflicting information to choose safely",
        "not_for": "Any case with one clear primary goal",
    },
}

ROUTING_QUESTIONS = {
    "participant": Choice(
        instructions=(
            "Which single participant should handle the latest user request according to "
            "the user's primary goal?"
        ),
        criteria=PARTICIPANT_CRITERIA,
    ),
    "needs_clarification": Noul(
        instructions=(
            "Is essential information missing such that the selected specialist cannot "
            "safely perform the requested task without first asking the user?"
        ),
    ),
    "changes_external_state": Noul(
        instructions=(
            "Would fulfilling the latest user request create, update, delete, pay, cancel, "
            "reset, or otherwise modify external state?"
        ),
    ),
}


class DecisionClientProtocol(Protocol):
    async def system_one(self, *, state: object, questions: dict[str, Any]) -> Any: ...

    async def aclose(self) -> None: ...


class EntraAsyncTransport(httpx2.AsyncHTTPTransport):
    def __init__(self, credential: TokenCredential) -> None:
        super().__init__()
        self._credential = credential

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        token = await asyncio.to_thread(
            self._credential.get_token,
            TOKEN_SCOPE,
        )
        request.headers["Authorization"] = f"Bearer {token.token}"
        apply_platform_headers(request.headers)
        return await super().handle_async_request(request)


class DecisionRoutingError(RuntimeError):
    pass


class DecisionRouter:
    def __init__(self, client: DecisionClientProtocol) -> None:
        self._client = client

    @classmethod
    def from_environment(
        cls,
        credential: TokenCredential | None = None,
    ) -> DecisionRouter:
        resource_endpoint = os.environ.get("AZURE_FOUNDRY_RESOURCE_ENDPOINT")
        project_endpoint = os.environ.get("FOUNDRY_PROJECT_ENDPOINT")
        if not resource_endpoint and project_endpoint and "/api/projects/" in project_endpoint:
            resource_endpoint = project_endpoint.split("/api/projects/", 1)[0]
        if not resource_endpoint:
            raise RuntimeError(
                "AZURE_FOUNDRY_RESOURCE_ENDPOINT or FOUNDRY_PROJECT_ENDPOINT is required."
            )

        deployment_name = os.environ.get("AZURE_DECISION_DEPLOYMENT_NAME")
        if not deployment_name:
            raise RuntimeError("AZURE_DECISION_DEPLOYMENT_NAME is required.")

        timeout = float(os.environ.get("AZURE_DECISION_TIMEOUT_SECONDS", "30"))
        retry_timeout = float(
            os.environ.get("AZURE_DECISION_RETRY_TIMEOUT_SECONDS", "90")
        )
        token_credential = credential or DefaultAzureCredential()
        client = AsyncTypeSafeClient(
            api_key="unused",
            base_url=f"{resource_endpoint.rstrip('/')}/providers/microsoft",
            model=deployment_name,
            retry=RetryPolicy(
                max_retries=5,
                backoff_initial=2.0,
                backoff_max=10.0,
                backoff_jitter=0.2,
                respect_retry_after=True,
                timeout=retry_timeout,
            ),
            transport=EntraAsyncTransport(token_credential),
            timeout=timeout,
        )
        return cls(client)

    async def decide(self, state: object) -> RoutingDecision:
        response = await self._client.system_one(
            state=state,
            questions=ROUTING_QUESTIONS,
        )
        try:
            route = response.choices["participant"]
            needs_clarification = response.nouls["needs_clarification"].noul
            changes_external_state = response.nouls["changes_external_state"].noul
        except (AttributeError, KeyError, TypeError) as exc:
            raise DecisionRoutingError(
                "Microsoft-Decision-1.1 returned an unexpected answer shape."
            ) from exc

        requested = route.choice
        if requested not in PARTICIPANT_CRITERIA:
            raise DecisionRoutingError(
                f"Microsoft-Decision-1.1 returned unsupported participant {requested!r}."
            )

        probabilities = dict(route.probabilities)
        ranked = sorted(probabilities.values(), reverse=True)
        margin = ranked[0] - ranked[1] if len(ranked) > 1 else ranked[0]
        return RoutingDecision(
            requested_participant=requested,
            participant="orchestrator",
            confidence=route.confidence,
            top_probability=probabilities[requested],
            margin=margin,
            probabilities=probabilities,
            needs_clarification=needs_clarification,
            changes_external_state=changes_external_state,
        )

    async def close(self) -> None:
        await self._client.aclose()


@dataclass(frozen=True)
class RoutingPolicy:
    minimum_confidence: float = 0.55
    minimum_margin: float = 0.15
    clarification_threshold: float = 0.60
    mutation_threshold: float = 0.65
    allow_mutating_operations: bool = False

    @classmethod
    def from_environment(cls) -> RoutingPolicy:
        return cls(
            minimum_confidence=float(os.environ.get("ROUTING_MIN_CONFIDENCE", "0.55")),
            minimum_margin=float(os.environ.get("ROUTING_MIN_MARGIN", "0.15")),
            clarification_threshold=float(
                os.environ.get("ROUTING_CLARIFICATION_THRESHOLD", "0.60")
            ),
            mutation_threshold=float(os.environ.get("ROUTING_MUTATION_THRESHOLD", "0.65")),
            allow_mutating_operations=_environment_flag(
                "ALLOW_MUTATING_OPERATIONS",
                default=False,
            ),
        )

    def apply(self, decision: RoutingDecision) -> RoutingDecision:
        requested: DecisionParticipantName = decision.requested_participant
        fallback_reason: str | None = None
        participant: ParticipantName

        if requested == "cannot_tell":
            fallback_reason = "decision_model_abstained"
        elif decision.confidence < self.minimum_confidence:
            fallback_reason = "decision_model_low_confidence"
        elif decision.margin < self.minimum_margin:
            fallback_reason = "decision_model_low_margin"
        elif decision.needs_clarification >= self.clarification_threshold:
            fallback_reason = "required_information_missing"

        if fallback_reason is None:
            participant = requested
        else:
            participant = "orchestrator"

        if (
            participant != "orchestrator"
            and decision.changes_external_state >= self.mutation_threshold
            and not self.allow_mutating_operations
        ):
            participant = "orchestrator"
            fallback_reason = "mutating_operation_blocked"

        return decision.model_copy(
            update={
                "participant": participant,
                "fallback_reason": fallback_reason,
            }
        )


def _environment_flag(name: str, *, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, received {value!r}.")

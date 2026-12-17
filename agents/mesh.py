from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from agent_framework import (
    Agent,
    AgentResponse,
    AgentResponseUpdate,
    AgentRunInputs,
    AgentSession,
    BaseAgent,
    Message,
    ResponseStream,
    normalize_messages,
)
from agent_framework.foundry import FoundryAgent, FoundryChatClient
from azure.core.credentials import TokenCredential
from azure.identity import DefaultAzureCredential

from .context import (
    build_decision_state,
    build_handoff_envelope,
    handoff_message,
)
from .decision import DecisionRouter, RoutingPolicy
from .models import ParticipantName, RoutingDecision
from .request_context import platform_client_kwargs

logger = logging.getLogger(__name__)
HISTORY_STATE_KEY = "specialist_mesh.conversation"
PENDING_APPROVAL_STATE_KEY = "specialist_mesh.pending_approval"


ORCHESTRATOR_INSTRUCTIONS = """
Role
- You are the Specialist Mesh fallback responder.
- Answer greetings, capability questions, ambiguous requests, and policy messages that do not
  require a specialist tool.

Available services
- Billing: invoices, balances, payments, statements, and history.
- IAM: users, roles, permissions, account state, and password workflows.
- Tickets: GitHub issue creation and management.
- Knowledge: product documentation and procedures grounded in Azure AI Search.

Rules
- Respond in the user's language.
- Follow policy messages supplied by the orchestrator exactly.
- If routing is uncertain, ask one concise question that identifies the required domain or
  identifier.
- If a mutating operation is blocked, state clearly that no change was performed.
- Never invent account, invoice, issue, or knowledge-base data.
- Do not attempt to select or call a specialist; routing is handled outside this agent.
"""


class SpecialistMeshAgent(BaseAgent):
    def __init__(
        self,
        *,
        router: DecisionRouter,
        policy: RoutingPolicy,
        orchestrator: Agent,
        specialists: Mapping[ParticipantName, Any],
        credential: TokenCredential | None = None,
        max_context_messages: int = 6,
    ) -> None:
        super().__init__(
            id="specialist-mesh",
            name="specialist-mesh",
            description=(
                "Routes requests with Microsoft-Decision-1.1 and delegates to Foundry "
                "specialist agents."
            ),
        )
        self._router = router
        self._policy = policy
        self._orchestrator = orchestrator
        self._specialists = dict(specialists)
        self._credential = credential
        self._max_context_messages = max_context_messages
        self._opened = False

    async def open(self) -> SpecialistMeshAgent:
        if self._opened:
            return self
        await self._orchestrator.open()
        for specialist in self._specialists.values():
            open_method = getattr(specialist, "open", None)
            if open_method is not None:
                await open_method()
        self._opened = True
        return self

    async def close(self) -> None:
        if not self._opened:
            return
        for specialist in reversed(tuple(self._specialists.values())):
            close_method = getattr(specialist, "close", None)
            if close_method is not None:
                await close_method()
        await self._orchestrator.close()
        await self._router.close()
        if self._credential is not None:
            close_credential = getattr(self._credential, "close", None)
            if close_credential is not None:
                await asyncio.to_thread(close_credential)
        self._opened = False

    def run(
        self,
        messages: AgentRunInputs | None = None,
        *,
        stream: bool = False,
        session: AgentSession | None = None,
        function_invocation_kwargs: Mapping[str, Any] | None = None,
        client_kwargs: Mapping[str, Any] | None = None,
    ) -> Any:
        normalized = normalize_messages(messages)
        if not normalized:
            raise ValueError("The mesh requires a message to route.")

        if not stream:
            return self._run_non_streaming(
                normalized,
                session=session,
                function_invocation_kwargs=function_invocation_kwargs,
                client_kwargs=client_kwargs,
            )

        async def get_stream() -> ResponseStream:
            (
                target,
                target_messages,
                target_session,
                conversation_messages,
                participant,
            ) = await self._prepare_target(
                normalized,
                session=session,
            )
            response = await self._invoke_target_buffered(
                target,
                target_messages,
                target_session,
                function_invocation_kwargs=function_invocation_kwargs,
                client_kwargs=client_kwargs,
            )
            self._update_pending_approval(
                session,
                participant,
                target_session,
                response,
            )
            self._persist_history(
                session,
                conversation_messages,
                response.messages,
            )

            async def emit_response():
                for message in response.messages:
                    yield AgentResponseUpdate(
                        contents=message.contents,
                        role=message.role,
                        author_name=message.author_name,
                        agent_id=response.agent_id,
                        response_id=response.response_id,
                    )

            return ResponseStream(
                emit_response(),
                finalizer=lambda _updates: response,
            )

        return ResponseStream.from_awaitable(get_stream())

    async def _run_non_streaming(
        self,
        messages: list[Message],
        *,
        session: AgentSession | None,
        function_invocation_kwargs: Mapping[str, Any] | None,
        client_kwargs: Mapping[str, Any] | None,
    ) -> AgentResponse:
        (
            target,
            target_messages,
            target_session,
            conversation_messages,
            participant,
        ) = await self._prepare_target(messages, session=session)
        response = await self._invoke_target_buffered(
            target,
            target_messages,
            target_session,
            function_invocation_kwargs=function_invocation_kwargs,
            client_kwargs=client_kwargs,
        )
        self._update_pending_approval(
            session,
            participant,
            target_session,
            response,
        )
        self._persist_history(session, conversation_messages, response.messages)
        return response

    @staticmethod
    async def _invoke_target_buffered(
        target: Any,
        messages: list[Message],
        session: AgentSession | None,
        *,
        function_invocation_kwargs: Mapping[str, Any] | None,
        client_kwargs: Mapping[str, Any] | None,
    ) -> AgentResponse:
        effective_client_kwargs = platform_client_kwargs(client_kwargs)
        stream = target.run(
            messages=messages,
            stream=True,
            session=session,
            function_invocation_kwargs=function_invocation_kwargs,
            client_kwargs=effective_client_kwargs,
        )
        streamed_text = []
        async for update in stream:
            if update.text:
                streamed_text.append(update.text)
        response = await stream.get_final_response()
        final_text = response.text.strip()
        if not final_text and streamed_text:
            final_text = max(streamed_text, key=len)
        return _publishable_response(
            response,
            target.name,
            text=final_text,
        )

    async def _prepare_target(
        self,
        messages: list[Message],
        *,
        session: AgentSession | None,
    ) -> tuple[Any, list[Message], AgentSession | None, list[Message], ParticipantName]:
        await self.open()
        conversation_messages = [*self._load_history(session), *messages]
        approval_responses = [
            content
            for message in messages
            for content in message.contents
            if content.type == "function_approval_response"
        ]
        pending_approval = self._load_pending_approval(session)
        if approval_responses:
            if pending_approval is None:
                raise ValueError("The approval response does not match a pending operation.")
            participant, target_session = pending_approval
            if participant == "orchestrator":
                raise ValueError("The orchestrator cannot resume a specialist approval.")
            return (
                self._specialists[participant],
                messages,
                target_session,
                conversation_messages,
                participant,
            )
        if pending_approval is not None:
            raise ValueError(
                "Approve or reject the pending operation before starting another request."
            )

        decision = self._policy.apply(
            await self._router.decide(
                build_decision_state(
                    conversation_messages,
                    max_messages=self._max_context_messages,
                )
            )
        )

        logger.info(
            "Mesh route selected participant=%s requested=%s confidence=%.3f margin=%.3f "
            "clarification=%.3f mutation=%.3f fallback=%s",
            decision.participant,
            decision.requested_participant,
            decision.confidence,
            decision.margin,
            decision.needs_clarification,
            decision.changes_external_state,
            decision.fallback_reason,
        )

        if decision.participant == "orchestrator":
            control_message = _orchestrator_control_message(decision)
            target_messages = [
                *conversation_messages[-self._max_context_messages :],
                control_message,
            ]
            return (
                self._orchestrator,
                target_messages,
                session,
                conversation_messages,
                "orchestrator",
            )

        specialist = self._specialists[decision.participant]
        envelope = build_handoff_envelope(
            conversation_messages,
            decision,
            correlation_id=uuid4().hex,
            max_context_messages=min(self._max_context_messages, 3),
        )
        return (
            specialist,
            [handoff_message(envelope)],
            AgentSession(),
            conversation_messages,
            decision.participant,
        )

    @staticmethod
    def _load_history(session: AgentSession | None) -> list[Message]:
        if session is None:
            return []
        stored = session.state.get(HISTORY_STATE_KEY, [])
        if not isinstance(stored, list):
            raise ValueError("Stored Specialist Mesh history is invalid.")
        history = []
        for item in stored:
            if not isinstance(item, dict):
                raise ValueError("Stored Specialist Mesh history entry is invalid.")
            role = item.get("role")
            text = item.get("text")
            if role not in {"user", "assistant"} or not isinstance(text, str):
                raise ValueError("Stored Specialist Mesh history entry is invalid.")
            author = item.get("author")
            history.append(
                Message(
                    role,
                    [text],
                    author_name=author if isinstance(author, str) else None,
                )
            )
        return history

    @staticmethod
    def _persist_history(
        session: AgentSession | None,
        conversation_messages: list[Message],
        response_messages: list[Message],
    ) -> None:
        if session is None:
            return
        messages = [*conversation_messages, *response_messages]
        session.state[HISTORY_STATE_KEY] = [
            {
                "role": message.role,
                "author": message.author_name,
                "text": message.text,
            }
            for message in messages
            if message.role in {"user", "assistant"} and message.text.strip()
        ][-12:]

    @staticmethod
    def _load_pending_approval(
        session: AgentSession | None,
    ) -> tuple[ParticipantName, AgentSession] | None:
        if session is None:
            return None
        stored = session.state.get(PENDING_APPROVAL_STATE_KEY)
        if stored is None:
            return None
        if not isinstance(stored, dict):
            raise ValueError("Stored Specialist Mesh approval state is invalid.")
        participant = stored.get("participant")
        serialized_session = stored.get("session")
        if participant not in {
            "orchestrator",
            "billing_specialist",
            "iam_specialist",
            "ticket_specialist",
            "knowledge_specialist",
        } or not isinstance(serialized_session, dict):
            raise ValueError("Stored Specialist Mesh approval state is invalid.")
        try:
            target_session = AgentSession.from_dict(serialized_session)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Stored Specialist Mesh approval session is invalid.") from exc
        return participant, target_session

    @staticmethod
    def _update_pending_approval(
        session: AgentSession | None,
        participant: ParticipantName,
        target_session: AgentSession | None,
        response: AgentResponse,
    ) -> None:
        if session is None:
            return
        approval_requests = [
            request
            for request in response.user_input_requests
            if request.type == "function_approval_request"
        ]
        if approval_requests:
            if participant == "orchestrator" or target_session is None:
                raise ValueError("The approval request is not bound to a specialist session.")
            session.state[PENDING_APPROVAL_STATE_KEY] = {
                "participant": participant,
                "session": target_session.to_dict(),
            }
            return
        session.state.pop(PENDING_APPROVAL_STATE_KEY, None)


def _orchestrator_control_message(decision: RoutingDecision) -> Message:
    details = {
        "requested_participant": decision.requested_participant,
        "fallback_reason": decision.fallback_reason,
        "confidence": decision.confidence,
        "needs_clarification": decision.needs_clarification,
        "changes_external_state": decision.changes_external_state,
    }
    if (
        decision.participant == "orchestrator"
        and decision.fallback_reason is None
        and decision.requested_participant == "orchestrator"
    ):
        instruction = (
            "Answer the general or capability request directly. Do not route it to a specialist."
        )
    elif decision.fallback_reason == "mutating_operation_blocked":
        instruction = (
            "The requested operation is mutating and is blocked by deployment policy. "
            "State that no external change was performed."
        )
    elif decision.fallback_reason == "required_information_missing":
        instruction = "Ask one concise question for the essential missing information."
    else:
        instruction = (
            "Routing is uncertain. Ask the user to disambiguate the domain or answer the request "
            "only when it is clearly a greeting or a general capabilities question."
        )
    return Message(
        role="system",
        contents=[(f"ORCHESTRATOR_POLICY={details}\nRequired behavior: {instruction}")],
        author_name="mesh_policy",
    )


def _publishable_response(
    response: AgentResponse,
    author_name: str | None,
    *,
    text: str | None = None,
) -> AgentResponse:
    approval_requests = [
        request
        for request in response.user_input_requests
        if request.type == "function_approval_request"
    ]
    if approval_requests:
        contents = approval_requests
        return AgentResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=contents,
                    author_name=author_name or "specialist-mesh",
                )
            ],
            response_id=response.response_id,
            agent_id=response.agent_id,
            created_at=response.created_at,
            finish_reason=response.finish_reason,
            usage_details=response.usage_details,
        )

    text = (text or response.text).strip()
    if not text:
        raise RuntimeError("The selected agent completed without user-facing text.")
    return AgentResponse(
        messages=[
            Message(
                role="assistant",
                contents=[text],
                author_name=author_name or "specialist-mesh",
            )
        ],
        response_id=response.response_id,
        agent_id=response.agent_id,
        created_at=response.created_at,
        finish_reason=response.finish_reason,
        usage_details=response.usage_details,
    )


def create_mesh_agent(
    credential: TokenCredential | None = None,
) -> SpecialistMeshAgent:
    token_credential = credential or DefaultAzureCredential()
    project_endpoint = _required_environment("FOUNDRY_PROJECT_ENDPOINT")
    model = _required_environment("AZURE_AI_MODEL_DEPLOYMENT_NAME")

    response_client = FoundryChatClient(
        project_endpoint=project_endpoint,
        model=model,
        credential=token_credential,
    )
    orchestrator = Agent(
        client=response_client,
        name="orchestrator",
        description="Handles general, ambiguous, and policy-gated requests.",
        instructions=ORCHESTRATOR_INSTRUCTIONS,
        default_options={"store": False},
    )

    specialists = {
        "billing_specialist": _create_foundry_specialist(
            project_endpoint,
            token_credential,
            prefix="BILLING",
            fallback_name="billing-agent",
        ),
        "iam_specialist": _create_foundry_specialist(
            project_endpoint,
            token_credential,
            prefix="IAM",
            fallback_name="iam-agent",
        ),
        "ticket_specialist": _create_foundry_specialist(
            project_endpoint,
            token_credential,
            prefix="TICKETING",
            fallback_name="ticket-agent",
        ),
        "knowledge_specialist": _create_foundry_specialist(
            project_endpoint,
            token_credential,
            prefix="KNOWLEDGE_BASE",
            fallback_name="knowledge-agent",
        ),
    }

    return SpecialistMeshAgent(
        router=DecisionRouter.from_environment(token_credential),
        policy=RoutingPolicy.from_environment(),
        orchestrator=orchestrator,
        specialists=specialists,
        credential=token_credential if credential is None else None,
        max_context_messages=int(os.environ.get("ROUTING_MAX_CONTEXT_MESSAGES", "6")),
    )


def _create_foundry_specialist(
    project_endpoint: str,
    credential: TokenCredential,
    *,
    prefix: str,
    fallback_name: str,
) -> FoundryAgent:
    name = os.environ.get(f"{prefix}_AGENT_NAME", fallback_name).strip()
    # Foundry injects FOUNDRY_AGENT_VERSION for the hosting mesh itself. Passing an
    # explicit empty string prevents each child agent from inheriting that value.
    version = os.environ.get(f"{prefix}_AGENT_VERSION", "").strip()
    return FoundryAgent(
        project_endpoint=project_endpoint,
        agent_name=name,
        agent_version=version,
        credential=credential,
        allow_preview=True,
        name=name,
    )


def _required_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required.")
    return value

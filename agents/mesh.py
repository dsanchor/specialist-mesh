from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Callable, Collection, Mapping
from typing import Any
from uuid import uuid4

from agent_framework import (
    Agent,
    AgentResponse,
    AgentResponseUpdate,
    AgentRunInputs,
    AgentSession,
    BaseAgent,
    Content,
    Message,
    ResponseStream,
    normalize_messages,
)
from agent_framework._tools import (  # pyright: ignore[reportPrivateUsage]
    _store_pending_approval_requests,
)
from agent_framework.foundry import FoundryAgent, FoundryChatClient, FoundryToolbox
from azure.core.credentials import TokenCredential
from azure.identity import DefaultAzureCredential

from .billing import (
    MUTATING_TOOLS as BILLING_MUTATING_TOOLS,
)
from .billing import (
    READ_TOOLS as BILLING_READ_TOOLS,
)
from .context import (
    build_decision_state,
    build_handoff_envelope,
    extract_entities,
    handoff_message,
    latest_user_message,
)
from .decision import DecisionRouter, RoutingPolicy
from .iam import (
    MUTATING_TOOLS as IAM_MUTATING_TOOLS,
)
from .iam import (
    READ_TOOLS as IAM_READ_TOOLS,
)
from .models import ParticipantName, RoutingDecision
from .request_context import platform_client_kwargs
from .ticket import MUTATING_TOOLS as TICKET_MUTATING_TOOLS
from .warmup import WARMUP_REQUEST, WARMUP_RESPONSE, is_warmup_request

logger = logging.getLogger(__name__)
HISTORY_STATE_KEY = "specialist_mesh.conversation"
PENDING_APPROVAL_STATE_KEY = "specialist_mesh.pending_approval"
SPECIALIST_HOSTED_SESSIONS_STATE_KEY = "specialist_mesh.specialist_hosted_sessions"
FOUNDRY_HOSTED_SESSION_ID_STATE_KEY = "foundry_hosted_agent_session_id"
WARMUP_TIMEOUT_SECONDS = 30.0
WARMUP_SESSION_TTL_SECONDS = 20 * 60

MUTATION_PATTERN = re.compile(
    r"\b(?:"
    r"actualizar|actualiza|aplicar|aplica|asignar|asigna|anular|anula|"
    r"borrar|borra|cambiar|cambia|cancelar|cancela|cerrar|cierra|crear|crea|"
    r"desactivar|desactiva|deshabilitar|deshabilita|eliminar|elimina|"
    r"habilitar|habilita|modificar|modifica|pagar|paga|reembolsar|reembolsa|"
    r"resetear|restablecer|revocar|revoca|"
    r"apply|assign|cancel|change|close|create|delete|disable|enable|modify|"
    r"pay|refund|reset|revoke|update"
    r")\b",
    re.IGNORECASE,
)
READ_ONLY_PAYMENT_PHRASES = re.compile(
    r"\b(?:impag(?:a|as|o|os)|no pagad(?:a|as|o|os)|por pagar|sin pagar|unpaid|overdue)\b",
    re.IGNORECASE,
)
ALL_CLIENTS_FOLLOWUPS = frozenset(
    {
        "cualquiera",
        "de cualquiera",
        "todos",
        "todas",
        "de todos",
        "todos los clientes",
        "de todos los clientes",
        "all",
        "all customers",
    }
)


def _looks_mutating(text: str) -> bool:
    read_only_text = READ_ONLY_PAYMENT_PHRASES.sub("", text)
    return MUTATION_PATTERN.search(read_only_text) is not None


def _normalized_followup(text: str) -> str:
    stripped = text.casefold().strip(" \t\r\n¿?¡!.;,")
    return " ".join(stripped.split())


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


class ToolboxExecutor:
    def __init__(
        self,
        credential: TokenCredential,
        *,
        project_endpoint: str,
        toolbox_name: str,
        allowed_tools: Collection[str],
    ) -> None:
        self._credential = credential
        self._project_endpoint = project_endpoint.rstrip("/")
        self._toolbox_name = toolbox_name
        self._allowed_tools = frozenset(name.casefold() for name in allowed_tools)

    async def execute(self, function_call: Content) -> Any:
        function_name = function_call.name
        normalized_name = (
            function_name.casefold().rsplit("___", 1)[-1]
            if isinstance(function_name, str)
            else ""
        )
        if (
            not isinstance(function_name, str)
            or normalized_name not in self._allowed_tools
        ):
            raise ValueError(f"Tool {function_name!r} is not allowed for this specialist.")
        arguments = function_call.parse_arguments() or {}
        toolbox = FoundryToolbox(
            self._credential,
            name=self._toolbox_name,
            url=(
                f"{self._project_endpoint}/toolboxes/{self._toolbox_name}"
                "/mcp?api-version=v1"
            ),
            approval_mode="never_require",
            load_prompts=False,
        )
        await toolbox.connect()
        try:
            function = next(
                (
                    candidate
                    for candidate in toolbox.functions
                    if candidate.name.casefold() == function_name.casefold()
                ),
                None,
            )
            if function is None:
                raise ValueError(
                    f"Tool {function_name!r} is not available in "
                    f"{self._toolbox_name!r}."
                )
            result = await function.invoke(
                arguments=arguments,
                tool_call_id=function_call.call_id,
            )
            if isinstance(result, list):
                return [
                    item.to_dict() if hasattr(item, "to_dict") else item
                    for item in result
                ]
            if hasattr(result, "to_dict"):
                return result.to_dict()
            return result
        finally:
            await toolbox.close()


class SpecialistMeshAgent(BaseAgent):
    def __init__(
        self,
        *,
        router: DecisionRouter,
        policy: RoutingPolicy,
        orchestrator: Agent,
        specialists: Mapping[ParticipantName, Any],
        approval_executors: Mapping[ParticipantName, ToolboxExecutor] | None = None,
        read_executors: Mapping[ParticipantName, ToolboxExecutor] | None = None,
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
        self._approval_executors = dict(approval_executors or {})
        self._read_executors = dict(read_executors or {})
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
            if is_warmup_request(normalized):
                return self._run_warmup(
                    session=session,
                    function_invocation_kwargs=function_invocation_kwargs,
                    client_kwargs=client_kwargs,
                )
            return self._run_non_streaming(
                normalized,
                session=session,
                function_invocation_kwargs=function_invocation_kwargs,
                client_kwargs=client_kwargs,
            )

        async def get_stream() -> ResponseStream:
            if is_warmup_request(normalized):
                response = await self._run_warmup(
                    session=session,
                    function_invocation_kwargs=function_invocation_kwargs,
                    client_kwargs=client_kwargs,
                )
                return self._response_stream(response)

            if _approval_responses(normalized):
                response, conversation_messages = await self._handle_approval(
                    normalized,
                    session=session,
                    function_invocation_kwargs=function_invocation_kwargs,
                    client_kwargs=client_kwargs,
                )
                self._persist_history(session, conversation_messages, response.messages)

                async def emit_approval_result():
                    for message in response.messages:
                        yield AgentResponseUpdate(
                            contents=message.contents,
                            role=message.role,
                            author_name=message.author_name,
                            agent_id=response.agent_id,
                            response_id=response.response_id,
                        )

                return ResponseStream(
                    emit_approval_result(),
                    finalizer=lambda _updates: response,
                )

            (
                target,
                target_messages,
                target_session,
                conversation_messages,
                participant,
                read_fast_path,
            ) = await self._prepare_target(
                normalized,
                session=session,
            )

            if read_fast_path is not None:
                response, conversation_messages = await self._invoke_read_fast_path(
                    read_fast_path,
                    conversation_messages=conversation_messages,
                )
                self._persist_history(session, conversation_messages, response.messages)
                return self._response_stream(response)

            def persist_final_response(response: AgentResponse) -> None:
                self._persist_specialist_hosted_session(
                    session,
                    participant,
                    target_session,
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

            return self._invoke_target_streaming(
                target,
                target_messages,
                target_session,
                function_invocation_kwargs=function_invocation_kwargs,
                client_kwargs=client_kwargs,
                on_final=persist_final_response,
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
        if _approval_responses(messages):
            response, conversation_messages = await self._handle_approval(
                messages,
                session=session,
                function_invocation_kwargs=function_invocation_kwargs,
                client_kwargs=client_kwargs,
            )
            self._persist_history(session, conversation_messages, response.messages)
            return response

        (
            target,
            target_messages,
            target_session,
            conversation_messages,
            participant,
            read_fast_path,
        ) = await self._prepare_target(messages, session=session)
        if read_fast_path is not None:
            response, conversation_messages = await self._invoke_read_fast_path(
                read_fast_path,
                conversation_messages=conversation_messages,
            )
            self._persist_history(session, conversation_messages, response.messages)
            return response

        response = await self._invoke_target_buffered(
            target,
            target_messages,
            target_session,
            function_invocation_kwargs=function_invocation_kwargs,
            client_kwargs=client_kwargs,
        )
        self._persist_specialist_hosted_session(
            session,
            participant,
            target_session,
        )
        self._update_pending_approval(
            session,
            participant,
            target_session,
            response,
        )
        self._persist_history(session, conversation_messages, response.messages)
        return response

    async def _run_warmup(
        self,
        *,
        session: AgentSession | None,
        function_invocation_kwargs: Mapping[str, Any] | None,
        client_kwargs: Mapping[str, Any] | None,
    ) -> AgentResponse:
        if session is None:
            raise ValueError("A hosted-agent warmup requires an active conversation session.")
        await self.open()

        async def warm_participant(
            participant: ParticipantName,
            specialist: Any,
        ) -> tuple[ParticipantName, str]:
            target_session = self._load_specialist_hosted_session(session, participant)
            existing_id = target_session.state.get(FOUNDRY_HOSTED_SESSION_ID_STATE_KEY)
            if isinstance(existing_id, str) and existing_id:
                return participant, existing_id

            stream = specialist.run(
                messages=WARMUP_REQUEST,
                stream=True,
                session=target_session,
                function_invocation_kwargs=function_invocation_kwargs,
                client_kwargs=platform_client_kwargs(client_kwargs),
            )
            async for _update in stream:
                pass
            await stream.get_final_response()
            hosted_id = target_session.state.get(
                FOUNDRY_HOSTED_SESSION_ID_STATE_KEY
            )
            if not isinstance(hosted_id, str) or not hosted_id:
                raise RuntimeError(
                    f"{participant!r} did not return a hosted-agent session ID."
                )
            return participant, hosted_id

        timeout = float(
            os.environ.get(
                "AGENT_WARMUP_TIMEOUT_SECONDS",
                str(WARMUP_TIMEOUT_SECONDS),
            )
        )
        tasks = [
            asyncio.wait_for(
                warm_participant(participant, specialist),
                timeout=timeout,
            )
            for participant, specialist in self._specialists.items()
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        failed: list[str] = []
        for participant, result in zip(self._specialists, results, strict=True):
            if isinstance(result, BaseException):
                failed.append(participant)
                logger.warning(
                    "Hosted agent warmup failed participant=%s error=%s",
                    participant,
                    result,
                )
                continue
            warmed_participant, hosted_id = result
            self._persist_specialist_hosted_session_id(
                session,
                warmed_participant,
                hosted_id,
            )

        logger.info(
            "Hosted agent warmup completed ready=%d failed=%d",
            len(self._specialists) - len(failed),
            len(failed),
        )
        return AgentResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=[WARMUP_RESPONSE],
                    author_name="specialist-mesh",
                )
            ]
        )

    @staticmethod
    def _invoke_target_streaming(
        target: Any,
        messages: list[Message],
        session: AgentSession | None,
        *,
        function_invocation_kwargs: Mapping[str, Any] | None,
        client_kwargs: Mapping[str, Any] | None,
        on_final: Callable[[AgentResponse], None],
    ) -> ResponseStream:
        effective_client_kwargs = platform_client_kwargs(client_kwargs)
        stream = target.run(
            messages=messages,
            stream=True,
            session=session,
            function_invocation_kwargs=function_invocation_kwargs,
            client_kwargs=effective_client_kwargs,
        )
        final_response: AgentResponse | None = None

        async def emit_target_updates():
            nonlocal final_response
            streamed_text: list[str] = []
            published_text = ""
            async for update in stream:
                if not update.text:
                    continue
                update_text = update.text
                if (
                    len(published_text) >= 32
                    and update_text == published_text
                ):
                    continue
                streamed_text.append(update.text)
                published_text += update_text
                yield AgentResponseUpdate(
                    contents=[Content.from_text(update_text)],
                    role=update.role or "assistant",
                    author_name=target.name,
                    agent_id=update.agent_id,
                    response_id=update.response_id,
                )

            response = await stream.get_final_response()
            final_text = response.text.strip()
            if not final_text and streamed_text:
                final_text = max(streamed_text, key=len)
            final_response = _publishable_response(
                response,
                target.name,
                text=final_text if final_text else None,
            )
            on_final(final_response)

            if final_response.user_input_requests or not streamed_text:
                for message in final_response.messages:
                    yield AgentResponseUpdate(
                        contents=message.contents,
                        role=message.role,
                        author_name=message.author_name,
                        agent_id=final_response.agent_id,
                        response_id=final_response.response_id,
                    )

        def finalize(_updates):
            if final_response is None:
                raise RuntimeError("The selected agent stream ended without a final response.")
            return final_response

        return ResponseStream(
            emit_target_updates(),
            finalizer=finalize,
        )

    async def _handle_approval(
        self,
        messages: list[Message],
        *,
        session: AgentSession | None,
        function_invocation_kwargs: Mapping[str, Any] | None,
        client_kwargs: Mapping[str, Any] | None,
    ) -> tuple[AgentResponse, list[Message]]:
        await self.open()
        if session is None:
            raise ValueError("A specialist approval requires an active conversation session.")
        pending = self._load_pending_approval(session)
        if pending is None:
            raise ValueError("The approval response does not match a pending operation.")
        participant, _target_session = pending
        responses = _approval_responses(messages)
        if len(responses) != 1:
            raise ValueError("Resolve one specialist operation at a time.")
        approval_response = responses[0]
        function_call = approval_response.function_call
        if function_call is None:
            raise ValueError("The approval response is missing its operation.")

        conversation_messages = [*self._load_history(session), *messages]
        session.state.pop(PENDING_APPROVAL_STATE_KEY, None)
        if approval_response.approved is not True:
            logger.info(
                "Approved operation rejected participant=%s tool=%s",
                participant,
                function_call.name,
            )
            return (
                AgentResponse(
                    messages=[
                        Message(
                            "assistant",
                            [
                                (
                                    f"La aprobación de {function_call.name!r} fue rechazada. "
                                    "No se realizó ningún cambio."
                                )
                            ],
                            author_name="specialist-mesh",
                        )
                    ]
                ),
                conversation_messages,
            )

        executor = self._approval_executors.get(participant)
        if executor is None:
            raise ValueError(
                f"No approved operation executor is configured for {participant!r}."
            )
        logger.info(
            "Executing approved operation participant=%s tool=%s",
            participant,
            function_call.name,
        )
        result = await executor.execute(function_call)
        approval_result = json.dumps(
            {
                "participant": participant,
                "tool": function_call.name,
                "result": result,
            },
            ensure_ascii=False,
            default=str,
        )
        control = Message(
            role="system",
            contents=[
                (
                    "APPROVED_OPERATION_RESULT="
                    f"{approval_result}\n"
                    "Required behavior: Explain the completed operation in the user's language. "
                    "Use only the returned result, identify the affected business identifiers, "
                    "and state that the human approval was applied. Do not repeat secrets."
                )
            ],
            author_name="mesh_approval",
        )
        summary_messages = [
            message
            for message in conversation_messages[-self._max_context_messages :]
            if message.text.strip()
        ]
        summary_messages.append(control)
        response = await self._invoke_target_buffered(
            self._orchestrator,
            summary_messages,
            None,
            function_invocation_kwargs=function_invocation_kwargs,
            client_kwargs=client_kwargs,
        )
        return response, conversation_messages

    @staticmethod
    def _response_stream(response: AgentResponse) -> ResponseStream:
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

    async def _invoke_read_fast_path(
        self,
        fast_path: tuple[ParticipantName, str, dict[str, Any]],
        *,
        conversation_messages: list[Message],
    ) -> tuple[AgentResponse, list[Message]]:
        participant, tool_name, arguments = fast_path
        executor = self._read_executors.get(participant)
        if executor is None:
            raise ValueError(f"No read executor is configured for {participant!r}.")
        call_id = uuid4().hex
        function_call = Content.from_function_call(
            call_id,
            tool_name,
            id=call_id,
            arguments=arguments,
        )
        logger.info(
            "Executing deterministic read fast path participant=%s tool=%s",
            participant,
            tool_name,
        )
        result = await executor.execute(function_call)
        payload = _decode_tool_result(result)
        text = _format_read_result(
            tool_name,
            payload,
            latest_user_message(conversation_messages).text,
        )
        response = AgentResponse(
            messages=[
                Message(
                    "assistant",
                    [text],
                    author_name="specialist-mesh",
                )
            ]
        )
        return response, conversation_messages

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
    ) -> tuple[
        Any,
        list[Message],
        AgentSession | None,
        list[Message],
        ParticipantName,
        tuple[ParticipantName, str, dict[str, Any]] | None,
    ]:
        await self.open()
        conversation_messages = [*self._load_history(session), *messages]
        pending_approval = self._load_pending_approval(session)
        if pending_approval is not None:
            raise ValueError(
                "Approve or reject the pending operation before starting another request."
            )

        direct_read_fast_path = self._match_direct_read_fast_path(
            conversation_messages
        )
        if direct_read_fast_path is not None:
            participant, _tool_name, _arguments = direct_read_fast_path
            logger.info(
                "Mesh deterministic read selected participant=%s tool=%s",
                participant,
                _tool_name,
            )
            return (
                self._orchestrator,
                [],
                None,
                conversation_messages,
                participant,
                direct_read_fast_path,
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
                AgentSession(),
                conversation_messages,
                "orchestrator",
                None,
            )

        specialist = self._specialists[decision.participant]
        request_text = latest_user_message(conversation_messages).text
        read_fast_path = self._match_read_fast_path(decision, request_text)
        if read_fast_path is not None:
            return (
                self._orchestrator,
                [],
                None,
                conversation_messages,
                decision.participant,
                read_fast_path,
            )
        target_session = self._load_specialist_hosted_session(
            session,
            decision.participant,
        )
        envelope = build_handoff_envelope(
            conversation_messages,
            decision,
            correlation_id=uuid4().hex,
            max_context_messages=min(self._max_context_messages, 3),
        )
        return (
            specialist,
            [handoff_message(envelope)],
            target_session,
            conversation_messages,
            decision.participant,
            read_fast_path,
        )

    def _match_direct_read_fast_path(
        self,
        conversation_messages: list[Message],
    ) -> tuple[ParticipantName, str, dict[str, Any]] | None:
        latest = latest_user_message(conversation_messages).text
        direct = self._match_read_request(None, latest)
        if direct is not None and direct[0] in self._read_executors:
            return direct

        if _normalized_followup(latest) not in ALL_CLIENTS_FOLLOWUPS:
            return None
        latest_index = next(
            (
                index
                for index in range(len(conversation_messages) - 1, -1, -1)
                if conversation_messages[index].role == "user"
                and conversation_messages[index].text.strip() == latest.strip()
            ),
            len(conversation_messages) - 1,
        )
        for message in reversed(conversation_messages[:latest_index]):
            if message.role != "user" or not message.text.strip():
                continue
            prior = self._match_read_request(
                "billing_specialist",
                message.text,
            )
            if (
                prior is not None
                and prior[1] == "billing___listCustomersWithPendingInvoices"
                and prior[0] in self._read_executors
            ):
                return prior
        return None

    def _match_read_fast_path(
        self,
        decision: RoutingDecision,
        request_text: str,
    ) -> tuple[ParticipantName, str, dict[str, Any]] | None:
        if decision.changes_external_state >= self._policy.mutation_threshold:
            return None
        if decision.participant not in self._read_executors:
            return None
        return self._match_read_request(decision.participant, request_text)

    @staticmethod
    def _match_read_request(
        participant: ParticipantName | None,
        request_text: str,
    ) -> tuple[ParticipantName, str, dict[str, Any]] | None:
        if _looks_mutating(request_text):
            return None
        lowered = request_text.casefold()
        entities = extract_entities(request_text)
        customer_id = entities.get("customer_id")
        invoice_id = entities.get("invoice_id")
        user_id = entities.get("user_id")

        if participant in (None, "billing_specialist"):
            asks_for_customers = any(
                term in lowered
                for term in ("clientes", "customers", "qué cliente", "que cliente")
            )
            asks_for_pending = any(
                term in lowered
                for term in (
                    "abierta",
                    "impag",
                    "moros",
                    "open",
                    "outstanding",
                    "overdue",
                    "pendiente",
                    "por pagar",
                    "sin pagar",
                    "unpaid",
                    "vencid",
                )
            )
            has_invoice_domain = any(
                term in lowered for term in ("factura", "invoice", "billing")
            )
            if (
                asks_for_customers
                and asks_for_pending
                and has_invoice_domain
                and customer_id is None
            ):
                return (
                    "billing_specialist",
                    "billing___listCustomersWithPendingInvoices",
                    {},
                )
            if invoice_id and any(term in lowered for term in ("factura", "invoice")):
                return (
                    "billing_specialist",
                    "billing___getInvoice",
                    {"invoice_id": invoice_id},
                )
            if customer_id and any(
                term in lowered
                for term in ("saldo", "balance", "cantidad pendiente")
            ):
                return (
                    "billing_specialist",
                    "billing___getAccountBalance",
                    {"customer_id": customer_id},
                )
            if customer_id and any(
                term in lowered for term in ("historial", "actividad", "history", "activity")
            ):
                return (
                    "billing_specialist",
                    "billing___getBillingHistory",
                    {"customer_id": customer_id},
                )
            if customer_id and any(
                term in lowered
                for term in ("facturas", "invoices")
            ):
                arguments: dict[str, Any] = {"customer_id": customer_id}
                if asks_for_pending:
                    arguments["status"] = "open"
                return (
                    "billing_specialist",
                    "billing___listInvoices",
                    arguments,
                )

        if participant in (None, "iam_specialist") and user_id:
            if any(
                term in lowered
                for term in ("permisos", "permissions", "roles")
            ):
                return (
                    "iam_specialist",
                    "iam___getUserPermissions",
                    {"user_id": user_id},
                )
            if any(
                term in lowered
                for term in ("usuario", "user", "perfil", "profile", "muestra")
            ):
                return (
                    "iam_specialist",
                    "iam___getUser",
                    {"user_id": user_id},
                )

        return None

    @staticmethod
    def _load_specialist_hosted_session(
        session: AgentSession | None,
        participant: ParticipantName,
    ) -> AgentSession:
        target_session = AgentSession()
        if session is None:
            return target_session
        stored = session.state.get(SPECIALIST_HOSTED_SESSIONS_STATE_KEY, {})
        if not isinstance(stored, dict):
            raise ValueError("Stored Specialist Mesh hosted sessions are invalid.")
        record = stored.get(participant)
        if record is None:
            return target_session
        if not isinstance(record, dict):
            raise ValueError("Stored Specialist Mesh hosted session is invalid.")
        hosted_id = record.get("agent_session_id")
        warmed_at = record.get("warmed_at")
        if (
            not isinstance(hosted_id, str)
            or not hosted_id
            or not isinstance(warmed_at, int | float)
        ):
            raise ValueError("Stored Specialist Mesh hosted session is invalid.")
        ttl = float(
            os.environ.get(
                "AGENT_WARMUP_SESSION_TTL_SECONDS",
                str(WARMUP_SESSION_TTL_SECONDS),
            )
        )
        if time.time() - warmed_at > ttl:
            return target_session
        target_session.state[FOUNDRY_HOSTED_SESSION_ID_STATE_KEY] = hosted_id
        return target_session

    @classmethod
    def _persist_specialist_hosted_session(
        cls,
        session: AgentSession | None,
        participant: ParticipantName,
        target_session: AgentSession | None,
    ) -> None:
        if (
            session is None
            or target_session is None
            or participant == "orchestrator"
        ):
            return
        hosted_id = target_session.state.get(
            FOUNDRY_HOSTED_SESSION_ID_STATE_KEY
        )
        if isinstance(hosted_id, str) and hosted_id:
            cls._persist_specialist_hosted_session_id(
                session,
                participant,
                hosted_id,
            )

    @staticmethod
    def _persist_specialist_hosted_session_id(
        session: AgentSession,
        participant: ParticipantName,
        hosted_id: str,
    ) -> None:
        stored = session.state.get(SPECIALIST_HOSTED_SESSIONS_STATE_KEY, {})
        if not isinstance(stored, dict):
            raise ValueError("Stored Specialist Mesh hosted sessions are invalid.")
        session.state[SPECIALIST_HOSTED_SESSIONS_STATE_KEY] = {
            **stored,
            participant: {
                "agent_session_id": hosted_id,
                "warmed_at": time.time(),
            },
        }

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
            _store_pending_approval_requests(session, approval_requests)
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


def _decode_tool_result(result: Any) -> Any:
    if not isinstance(result, list) or not result:
        return result
    content = result[0]
    if not isinstance(content, Mapping):
        return result
    text = content.get("text")
    if not isinstance(text, str):
        return result
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _format_read_result(tool_name: str, payload: Any, request: str) -> str:
    if not isinstance(payload, Mapping):
        raise ValueError(f"Read tool {tool_name!r} returned an unexpected result shape.")
    spanish = _uses_spanish(request)
    normalized_tool = tool_name.rsplit("___", 1)[-1]

    if normalized_tool == "listCustomersWithPendingInvoices":
        customers = payload.get("customers")
        if not isinstance(customers, list):
            raise ValueError("Pending-customer result is missing its customer list.")
        if not customers:
            return (
                "No hay clientes con facturas pendientes."
                if spanish
                else "There are no customers with pending invoices."
            )
        customer_count = len(customers)
        if spanish:
            customer_label = "cliente" if customer_count == 1 else "clientes"
            header = (
                f"Hay **{customer_count} {customer_label}** con facturas pendientes:"
            )
        else:
            customer_label = "customer" if customer_count == 1 else "customers"
            verb = "is" if customer_count == 1 else "are"
            header = (
                f"There {verb} **{customer_count} {customer_label}** "
                "with pending invoices:"
            )
        lines = [header]
        for customer in customers:
            if not isinstance(customer, Mapping):
                raise ValueError("Pending-customer result contains an invalid customer.")
            customer_id = str(customer.get("customer_id", ""))
            totals = customer.get("outstanding_totals")
            if not isinstance(totals, Mapping):
                raise ValueError("Pending-customer result is missing outstanding totals.")
            invoices = customer.get("invoices")
            invoice_ids = (
                [str(item.get("invoice_id", "")) for item in invoices]
                if isinstance(invoices, list)
                else []
            )
            due_dates = (
                [
                    _display_date(item.get("due_date"), spanish)
                    for item in invoices
                    if isinstance(item, Mapping) and item.get("due_date")
                ]
                if isinstance(invoices, list)
                else []
            )
            total_text = ", ".join(
                f"**{_format_amount(amount, spanish)} {currency}**"
                for currency, amount in totals.items()
            )
            count = int(customer.get("pending_invoice_count", len(invoices or [])))
            if spanish:
                noun = "factura pendiente" if count == 1 else "facturas pendientes"
                detail = f"{count} {noun} por {total_text}"
            else:
                noun = "pending invoice" if count == 1 else "pending invoices"
                detail = f"{count} {noun} totaling {total_text}"
            references = ", ".join(
                _inline_code(invoice_id)
                for invoice_id in invoice_ids
                if invoice_id
            )
            if references:
                detail += f" ({references})"
            if due_dates:
                prefix = "vence" if spanish and len(due_dates) == 1 else "vencen"
                if not spanish:
                    prefix = "due"
                detail += f"; {prefix} {', '.join(due_dates)}"
            lines.append(f"- **{customer_id}**: {detail}.")
        return "\n".join(lines)

    if normalized_tool == "getAccountBalance":
        customer_id = _required_result_string(payload, "customer_id")
        amount = _format_amount(payload.get("balance"), spanish)
        currency = str(payload.get("currency", ""))
        if spanish:
            return f"El saldo de **{customer_id}** es de **{amount} {currency}**."
        return f"The balance for **{customer_id}** is **{amount} {currency}**."

    if normalized_tool == "getInvoice":
        invoice_id = _required_result_string(payload, "invoice_id")
        customer_id = _required_result_string(payload, "customer_id")
        amount = _format_amount(payload.get("amount"), spanish)
        currency = str(payload.get("currency", ""))
        status = _display_status(str(payload.get("status", "")), spanish)
        details = [
            f"**{invoice_id}**",
            (
                f"cliente **{customer_id}**, importe **{amount} {currency}**, estado {status}"
                if spanish
                else f"customer **{customer_id}**, amount **{amount} {currency}**, status {status}"
            ),
        ]
        if payload.get("due_date"):
            due_date = _display_date(payload["due_date"], spanish)
            details.append(("vencimiento" if spanish else "due date") + f" {due_date}")
        separator = ": " if len(details) > 1 else ""
        return separator.join(details[:2]) + (f" ({details[2]})." if len(details) > 2 else ".")

    if normalized_tool == "listInvoices":
        customer_id = _required_result_string(payload, "customer_id")
        invoices = payload.get("invoices")
        if not isinstance(invoices, list):
            raise ValueError("Invoice-list result is missing its invoices.")
        if not invoices:
            return (
                f"No hay facturas para **{customer_id}**."
                if spanish
                else f"There are no invoices for **{customer_id}**."
            )
        header = (
            f"**{customer_id}** tiene {len(invoices)} factura(s):"
            if spanish
            else f"**{customer_id}** has {len(invoices)} invoice(s):"
        )
        lines = [header]
        for invoice in invoices:
            if not isinstance(invoice, Mapping):
                raise ValueError("Invoice-list result contains an invalid invoice.")
            invoice_id = _required_result_string(invoice, "invoice_id")
            amount = _format_amount(invoice.get("amount"), spanish)
            currency = str(invoice.get("currency", ""))
            status = _display_status(str(invoice.get("status", "")), spanish)
            due_date = invoice.get("due_date")
            due_text = ""
            if due_date:
                label = "vence" if spanish else "due"
                due_text = f", {label} {_display_date(due_date, spanish)}"
            lines.append(
                f"- **{invoice_id}**: **{amount} {currency}**, {status}{due_text}."
            )
        return "\n".join(lines)

    if normalized_tool == "getBillingHistory":
        customer_id = _required_result_string(payload, "customer_id")
        events = payload.get("events")
        if not isinstance(events, list):
            raise ValueError("Billing-history result is missing its events.")
        if not events:
            return (
                f"No hay actividad reciente para **{customer_id}**."
                if spanish
                else f"There is no recent activity for **{customer_id}**."
            )
        lines = [
            (
                f"Actividad reciente de **{customer_id}**:"
                if spanish
                else f"Recent activity for **{customer_id}**:"
            )
        ]
        for event in events:
            if not isinstance(event, Mapping):
                raise ValueError("Billing-history result contains an invalid event.")
            event_type = _inline_code(str(event.get("event_type", "")))
            occurred_at = _display_date(event.get("occurred_at"), spanish)
            lines.append(f"- {event_type} ({occurred_at}).")
        return "\n".join(lines)

    if normalized_tool == "getUserPermissions":
        user_id = _required_result_string(payload, "user_id")
        roles = _string_list(payload.get("roles"))
        permissions = _string_list(payload.get("permissions"))
        role_text = ", ".join(_inline_code(role) for role in roles) or "-"
        permission_text = ", ".join(_inline_code(item) for item in permissions) or "-"
        if spanish:
            return (
                f"**{user_id}** tiene los roles {role_text} "
                f"y estos permisos: {permission_text}."
            )
        return (
            f"**{user_id}** has roles {role_text} "
            f"and these permissions: {permission_text}."
        )

    if normalized_tool == "getUser":
        user_id = _required_result_string(payload, "user_id")
        display_name = _inline_code(str(payload.get("display_name", ""))) or user_id
        email = _inline_code(str(payload.get("email", "")))
        status = _display_status(str(payload.get("status", "")), spanish)
        roles = _string_list(payload.get("roles"))
        role_text = ", ".join(_inline_code(role) for role in roles) or "-"
        if spanish:
            return (
                f"**{user_id}** ({display_name}): {email}, estado {status}, "
                f"roles {role_text}."
            )
        return (
            f"**{user_id}** ({display_name}): {email}, status {status}, "
            f"roles {role_text}."
        )

    raise ValueError(f"Unsupported read fast-path tool {tool_name!r}.")


def _uses_spanish(request: str) -> bool:
    lowered = request.casefold()
    return "¿" in request or any(
        marker in lowered
        for marker in (
            " qué ",
            "qué ",
            "cual",
            "cuál",
            "factura",
            "pendiente",
            "saldo",
            "permisos",
            "usuario",
            "historial",
        )
    )


def _format_amount(value: Any, spanish: bool) -> str:
    try:
        formatted = f"{float(value):,.2f}"
    except (TypeError, ValueError) as exc:
        raise ValueError("Read result contains an invalid amount.") from exc
    if formatted.endswith(".00"):
        formatted = formatted[:-3]
    if spanish:
        return formatted.replace(",", "X").replace(".", ",").replace("X", ".")
    return formatted


def _display_date(value: Any, spanish: bool) -> str:
    text = str(value or "")
    date_part = text.split("T", 1)[0]
    pieces = date_part.split("-")
    if spanish and len(pieces) == 3:
        return f"{pieces[2]}/{pieces[1]}/{pieces[0]}"
    return date_part


def _display_status(value: str, spanish: bool) -> str:
    if not spanish:
        return value
    return {
        "active": "activo",
        "disabled": "deshabilitado",
        "open": "abierta",
        "paid": "pagada",
        "canceled": "cancelada",
    }.get(value, value)


def _inline_code(value: str) -> str:
    safe = value.replace("\n", " ").replace("`", "'")
    return f"`{safe}`" if safe else ""


def _required_result_string(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Read result is missing {key!r}.")
    return value


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("Read result contains an invalid string list.")
    return [str(item) for item in value]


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


def _approval_responses(messages: list[Message]) -> list[Content]:
    return [
        content
        for message in messages
        for content in message.contents
        if content.type == "function_approval_response"
    ]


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
        approval_executors={
            "billing_specialist": ToolboxExecutor(
                token_credential,
                project_endpoint=project_endpoint,
                toolbox_name="billing-toolbox",
                allowed_tools=BILLING_MUTATING_TOOLS,
            ),
            "iam_specialist": ToolboxExecutor(
                token_credential,
                project_endpoint=project_endpoint,
                toolbox_name="iam-toolbox",
                allowed_tools=IAM_MUTATING_TOOLS,
            ),
            "ticket_specialist": ToolboxExecutor(
                token_credential,
                project_endpoint=project_endpoint,
                toolbox_name="ticket-toolbox",
                allowed_tools=TICKET_MUTATING_TOOLS,
            ),
        },
        read_executors={
            "billing_specialist": ToolboxExecutor(
                token_credential,
                project_endpoint=project_endpoint,
                toolbox_name="billing-toolbox",
                allowed_tools=BILLING_READ_TOOLS,
            ),
            "iam_specialist": ToolboxExecutor(
                token_credential,
                project_endpoint=project_endpoint,
                toolbox_name="iam-toolbox",
                allowed_tools=IAM_READ_TOOLS,
            ),
        },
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

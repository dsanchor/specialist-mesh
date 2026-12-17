from __future__ import annotations

import os
from collections.abc import Callable, Collection, Sequence
from typing import Any, Literal

from agent_framework import (
    Agent,
    AgentContext,
    AgentMiddleware,
    AgentResponse,
    AgentResponseUpdate,
    FunctionInvocationContext,
    FunctionMiddleware,
    Message,
    MiddlewareTermination,
)
from agent_framework.foundry import FoundryChatClient, FoundryToolbox
from azure.core.credentials import TokenCredential

ApprovalMode = Literal["always_require", "never_require"]


class MutationPolicyMiddleware(FunctionMiddleware):
    def __init__(self, mutating_tools: Sequence[str]) -> None:
        self._mutating_tools = tuple(tool_name.casefold() for tool_name in mutating_tools)

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next,
    ) -> None:
        function_name = context.function.name.casefold()
        if any(tool_name in function_name for tool_name in self._mutating_tools):
            context.result = (
                f"Tool operation {context.function.name!r} was blocked by deployment policy. "
                "ALLOW_MUTATING_OPERATIONS is false; no external change was performed."
            )
            raise MiddlewareTermination()
        await call_next()


class LocalToolApprovalMiddleware(AgentMiddleware):
    async def process(
        self,
        context: AgentContext,
        call_next,
    ) -> None:
        _normalize_approval_messages(context.messages)
        if context.session is not None:
            _normalize_approval_state(context.session.state)
        if context.stream:
            context.stream_update_transforms.append(_normalize_approval_update)
            context.stream_result_transforms.append(_normalize_approval_response)
        await call_next()
        if not context.stream and isinstance(context.result, AgentResponse):
            context.result = _normalize_approval_response(context.result)


def create_toolbox_agent(
    *,
    credential: TokenCredential,
    name: str,
    description: str,
    instructions: str,
    approval_mode: ApprovalMode | None = None,
    mutating_tools: Collection[str] = (),
) -> Agent:
    project_endpoint = _required_environment("FOUNDRY_PROJECT_ENDPOINT")
    model = _required_environment("AZURE_AI_MODEL_DEPLOYMENT_NAME")
    toolbox_name = _required_environment("TOOLBOX_NAME")

    client = FoundryChatClient(
        project_endpoint=project_endpoint,
        model=model,
        credential=credential,
    )
    middleware: list[Any] = []
    if mutating_tools:
        middleware.append(LocalToolApprovalMiddleware())
    if mutating_tools and not _environment_flag(
        "ALLOW_MUTATING_OPERATIONS",
        default=False,
    ):
        middleware.append(MutationPolicyMiddleware(tuple(mutating_tools)))

    toolbox = FoundryToolbox(
        credential,
        name=toolbox_name,
        approval_mode=approval_mode or mutation_approval_policy(mutating_tools),
        load_prompts=False,
    )
    return Agent(
        client=client,
        name=name,
        description=description,
        instructions=instructions,
        tools=toolbox,
        middleware=middleware or None,
        default_options={"store": False},
    )


def mutation_approval_policy(
    mutating_tools: Collection[str],
) -> Callable[[Any], ApprovalMode]:
    names = frozenset(name.casefold() for name in mutating_tools)

    def resolve(item: Any) -> ApprovalMode:
        tool_name = getattr(item, "name", "")
        if not isinstance(tool_name, str):
            return "never_require"
        normalized_name = tool_name.casefold().rsplit("___", 1)[-1]
        return (
            "always_require"
            if any(name in normalized_name for name in names)
            else "never_require"
        )

    return resolve


def _normalize_approval_update(update: AgentResponseUpdate) -> AgentResponseUpdate:
    for content in update.contents:
        _normalize_approval_content(content)
    return update


def _normalize_approval_response(response: AgentResponse) -> AgentResponse:
    _normalize_approval_messages(response.messages)
    return response


def _normalize_approval_messages(messages: Sequence[Message]) -> None:
    for message in messages:
        for content in message.contents:
            _normalize_approval_content(content)


def _normalize_approval_state(value: Any) -> None:
    if isinstance(value, Message):
        _normalize_approval_messages([value])
        return
    if isinstance(value, dict):
        for item in value.values():
            _normalize_approval_state(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _normalize_approval_state(item)
        return
    if hasattr(value, "contents"):
        _normalize_approval_messages(value.contents)
        return
    if hasattr(value, "type"):
        _normalize_approval_content(value)


def _normalize_approval_content(content: Any) -> None:
    if content.type not in {
        "function_approval_request",
        "function_approval_response",
    }:
        return
    function_call = content.function_call
    if function_call is not None:
        function_call.hosted = False


def _required_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required.")
    return value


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

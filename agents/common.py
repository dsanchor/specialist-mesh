from __future__ import annotations

import logging
import os
from collections.abc import Collection, Sequence
from typing import Any, Literal

from agent_framework import (
    Agent,
    BaseAgent,
    Content,
    FunctionInvocationContext,
    FunctionMiddleware,
    MiddlewareTermination,
)
from agent_framework.foundry import FoundryChatClient, FoundryToolbox
from azure.core.credentials import TokenCredential

from .warmup import WarmupAwareAgent

ApprovalMode = Literal["always_require", "never_require"]
logger = logging.getLogger(__name__)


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


class HumanApprovalMiddleware(FunctionMiddleware):
    def __init__(self, mutating_tools: Sequence[str]) -> None:
        self._mutating_tools = frozenset(name.casefold() for name in mutating_tools)

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next,
    ) -> None:
        function_name = context.function.name
        if not self._is_mutating(function_name):
            await call_next()
            return

        approval_response = context.metadata.get("approval_response")
        if approval_response is not None:
            if (
                approval_response.type != "function_approval_response"
                or approval_response.approved is not True
            ):
                raise MiddlewareTermination(
                    result="The human approval was not granted; no external change was performed."
                )
            logger.info("Specialist approval granted for tool=%s", function_name)
            await call_next()
            return

        call_id = context.metadata.get("call_id")
        occurrence_id = context.metadata.get("function_call_occurrence_id")
        if not isinstance(call_id, str) or not call_id:
            raise RuntimeError(f"Tool {function_name!r} is missing its provider call ID.")
        if not isinstance(occurrence_id, str) or not occurrence_id:
            occurrence_id = call_id
        function_call = Content.from_function_call(
            call_id,
            function_name,
            id=occurrence_id,
            arguments=dict(context.arguments),
        )
        context.result = Content.from_function_approval_request(
            occurrence_id,
            function_call,
        )

    def _is_mutating(self, tool_name: str) -> bool:
        normalized_name = tool_name.casefold().rsplit("___", 1)[-1]
        return any(name in normalized_name for name in self._mutating_tools)


def create_toolbox_agent(
    *,
    credential: TokenCredential,
    name: str,
    description: str,
    instructions: str,
    approval_mode: ApprovalMode | None = None,
    mutating_tools: Collection[str] = (),
) -> BaseAgent:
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
        if not _environment_flag(
            "ALLOW_MUTATING_OPERATIONS",
            default=False,
        ):
            middleware.append(MutationPolicyMiddleware(tuple(mutating_tools)))
        else:
            middleware.append(HumanApprovalMiddleware(tuple(mutating_tools)))

    toolbox = FoundryToolbox(
        credential,
        name=toolbox_name,
        approval_mode=approval_mode or "never_require",
        load_prompts=False,
    )
    return WarmupAwareAgent(
        Agent(
            client=client,
            name=name,
            description=description,
            instructions=instructions,
            tools=toolbox,
            middleware=middleware or None,
            default_options={"store": False},
        )
    )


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

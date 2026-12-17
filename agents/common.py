from __future__ import annotations

import os
from collections.abc import Callable, Collection, Sequence
from typing import Any, Literal

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    FunctionMiddleware,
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
    middleware = None
    if mutating_tools and not _environment_flag(
        "ALLOW_MUTATING_OPERATIONS",
        default=False,
    ):
        middleware = [MutationPolicyMiddleware(tuple(mutating_tools))]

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
        middleware=middleware,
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

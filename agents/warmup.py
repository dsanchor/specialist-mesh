from __future__ import annotations

from typing import Any

from agent_framework import (
    AgentResponse,
    AgentResponseUpdate,
    AgentRunInputs,
    AgentSession,
    BaseAgent,
    Message,
    ResponseStream,
    normalize_messages,
)

WARMUP_REQUEST = "__SPECIALIST_MESH_HOSTED_AGENT_WARMUP_V1__"
WARMUP_RESPONSE = "__SPECIALIST_MESH_HOSTED_AGENT_READY_V1__"


def is_warmup_request(messages: AgentRunInputs | None) -> bool:
    normalized = normalize_messages(messages)
    return (
        len(normalized) == 1
        and normalized[0].role == "user"
        and normalized[0].text.strip() == WARMUP_REQUEST
    )


class WarmupAwareAgent(BaseAgent):
    def __init__(self, inner: Any) -> None:
        name = getattr(inner, "name", "specialist")
        super().__init__(
            id=f"{getattr(inner, 'id', name)}-warmup-aware",
            name=name,
            description=getattr(inner, "description", "Warmup-aware hosted agent."),
        )
        self._inner = inner

    async def open(self) -> WarmupAwareAgent:
        open_method = getattr(self._inner, "open", None)
        if open_method is not None:
            await open_method()
        return self

    async def close(self) -> None:
        close_method = getattr(self._inner, "close", None)
        if close_method is not None:
            await close_method()

    def run(
        self,
        messages: AgentRunInputs | None = None,
        *,
        stream: bool = False,
        session: AgentSession | None = None,
        **kwargs: Any,
    ) -> Any:
        if not is_warmup_request(messages):
            return self._inner.run(
                messages,
                stream=stream,
                session=session,
                **kwargs,
            )

        response = AgentResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=[WARMUP_RESPONSE],
                    author_name=self.name,
                )
            ]
        )
        if not stream:

            async def respond() -> AgentResponse:
                return response

            return respond()

        return _response_stream(response)


def _response_stream(response: AgentResponse) -> ResponseStream:
    async def emit():
        for message in response.messages:
            yield AgentResponseUpdate(
                contents=message.contents,
                role=message.role,
                author_name=message.author_name,
                agent_id=response.agent_id,
                response_id=response.response_id,
            )

    return ResponseStream(emit(), finalizer=lambda _updates: response)

from types import SimpleNamespace

import pytest
from agent_framework import AgentResponse, Content, Message, MiddlewareTermination

from agents.common import (
    HumanApprovalMiddleware,
    MutationPolicyMiddleware,
)
from agents.mesh import ToolboxExecutor
from agents.warmup import WARMUP_REQUEST, WARMUP_RESPONSE, WarmupAwareAgent


async def test_warmup_aware_agent_skips_model_only_for_internal_control():
    class FakeInner:
        id = "inner-agent"
        name = "inner-agent"
        description = "test agent"

        def __init__(self) -> None:
            self.calls = []

        def run(self, messages, **kwargs):
            self.calls.append((messages, kwargs))

            async def respond():
                return AgentResponse(
                    messages=[Message("assistant", ["normal"], author_name=self.name)]
                )

            return respond()

    inner = FakeInner()
    agent = WarmupAwareAgent(inner)

    warmup = await agent.run(WARMUP_REQUEST)
    stream = agent.run(WARMUP_REQUEST, stream=True)
    updates = [update async for update in stream]
    streamed = await stream.get_final_response()
    normal = await agent.run("Normal request")

    assert warmup.text == WARMUP_RESPONSE
    assert "".join(update.text for update in updates) == WARMUP_RESPONSE
    assert streamed.text == WARMUP_RESPONSE
    assert normal.text == "normal"
    assert [call[0] for call in inner.calls] == ["Normal request"]


async def test_mutation_middleware_stops_matching_tool_before_execution():
    middleware = MutationPolicyMiddleware(("createInvoice", "cancelInvoice"))
    context = SimpleNamespace(
        function=SimpleNamespace(name="billing___createInvoice"),
        result=None,
    )
    called = False

    async def call_next():
        nonlocal called
        called = True

    with pytest.raises(MiddlewareTermination):
        await middleware.process(context, call_next)

    assert not called
    assert "blocked by deployment policy" in context.result


async def test_mutation_middleware_allows_read_tools():
    middleware = MutationPolicyMiddleware(("createInvoice", "cancelInvoice"))
    context = SimpleNamespace(
        function=SimpleNamespace(name="billing___getInvoice"),
        result=None,
    )
    called = False

    async def call_next():
        nonlocal called
        called = True

    await middleware.process(context, call_next)

    assert called


async def test_human_approval_middleware_pauses_mutating_tool():
    context = SimpleNamespace(
        function=SimpleNamespace(name="billing___cancelInvoice"),
        arguments={"invoice_id": "inv_001"},
        metadata={
            "call_id": "call-id",
            "function_call_occurrence_id": "approval-id",
        },
        result=None,
    )
    called = False

    async def call_next():
        nonlocal called
        called = True

    await HumanApprovalMiddleware(("cancelInvoice",)).process(context, call_next)

    assert not called
    assert context.result.type == "function_approval_request"
    assert context.result.id == "approval-id"
    assert context.result.function_call.call_id == "call-id"


async def test_human_approval_middleware_executes_after_approval():
    function_call = Content.from_function_call(
        "call-id",
        "billing___cancelInvoice",
        id="approval-id",
        arguments={"invoice_id": "inv_001"},
    )
    request = Content.from_function_approval_request("approval-id", function_call)
    context = SimpleNamespace(
        function=SimpleNamespace(name="billing___cancelInvoice"),
        arguments={"invoice_id": "inv_001"},
        metadata={"approval_response": request.to_function_approval_response(True)},
        result=None,
    )
    called = False

    async def call_next():
        nonlocal called
        called = True

    await HumanApprovalMiddleware(("cancelInvoice",)).process(context, call_next)

    assert called


async def test_toolbox_executor_allows_approved_tool_name_fragment(monkeypatch):
    calls = []
    function_call = Content.from_function_call(
        "call-id",
        "github_issues___issue_write",
        id="approval-id",
        arguments={
            "method": "create",
            "owner": "dsanchor",
            "repo": "specialist-mesh",
            "title": "[SMOKE TEST] Approval regression",
            "body": "HITL execution test",
            "labels": ["identity"],
        },
    )

    class FakeFunction:
        name = "github_issues___issue_write"

        async def invoke(self, *, arguments, tool_call_id):
            calls.append((arguments, tool_call_id))
            return {"number": 123}

    class FakeToolbox:
        def __init__(self, *args, **kwargs) -> None:
            self.functions = [FakeFunction()]

        async def connect(self):
            return None

        async def close(self):
            return None

    monkeypatch.setattr("agents.mesh.FoundryToolbox", FakeToolbox)
    executor = ToolboxExecutor(
        object(),
        project_endpoint="https://example.test/api/projects/demo",
        toolbox_name="ticket-toolbox",
        allowed_tools=("create", "update", "write"),
    )

    result = await executor.execute(function_call)

    assert result == {"number": 123}
    assert calls == [
        (
            {
                "method": "create",
                "owner": "dsanchor",
                "repo": "specialist-mesh",
                "title": "[SMOKE TEST] Approval regression",
                "body": "HITL execution test",
                "labels": ["identity"],
            },
            "call-id",
        )
    ]



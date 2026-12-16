from types import SimpleNamespace

import pytest
from agent_framework import MiddlewareTermination

from agents.common import MutationPolicyMiddleware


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

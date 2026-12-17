from types import SimpleNamespace

import pytest
from agent_framework import MiddlewareTermination

from agents.common import MutationPolicyMiddleware, mutation_approval_policy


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


def test_mutating_tools_require_approval_while_reads_do_not():
    policy = mutation_approval_policy(("createInvoice", "cancelInvoice", "create"))

    assert policy(SimpleNamespace(name="billing___cancelInvoice")) == "always_require"
    assert policy(SimpleNamespace(name="github_issues___create_issue")) == "always_require"
    assert policy(SimpleNamespace(name="billing___getInvoice")) == "never_require"

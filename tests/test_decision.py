from types import SimpleNamespace

from agents.decision import DecisionRouter, RoutingPolicy


class FakeDecisionClient:
    def __init__(self, response) -> None:
        self.response = response
        self.closed = False
        self.calls = []

    async def system_one(self, *, state, questions):
        self.calls.append((state, questions))
        return self.response

    async def aclose(self) -> None:
        self.closed = True


async def test_decision_router_returns_structured_choice_and_auxiliary_probabilities():
    response = SimpleNamespace(
        choices={
            "participant": SimpleNamespace(
                choice="billing_specialist",
                confidence=0.91,
                probabilities={
                    "billing_specialist": 0.91,
                    "knowledge_specialist": 0.04,
                    "orchestrator": 0.03,
                    "iam_specialist": 0.01,
                    "ticket_specialist": 0.01,
                    "cannot_tell": 0.0,
                },
            )
        },
        nouls={
            "needs_clarification": SimpleNamespace(noul=0.02),
            "changes_external_state": SimpleNamespace(noul=0.81),
        },
    )
    client = FakeDecisionClient(response)

    decision = await DecisionRouter(client).decide({"latest_user_message": "pay invoice"})

    assert decision.requested_participant == "billing_specialist"
    assert decision.top_probability == 0.91
    assert decision.margin > 0.8
    assert decision.needs_clarification == 0.02
    assert decision.changes_external_state == 0.81


async def test_low_margin_routes_to_orchestrator():
    response = SimpleNamespace(
        choices={
            "participant": SimpleNamespace(
                choice="billing_specialist",
                confidence=0.31,
                probabilities={
                    "billing_specialist": 0.43,
                    "knowledge_specialist": 0.39,
                    "orchestrator": 0.08,
                    "iam_specialist": 0.04,
                    "ticket_specialist": 0.03,
                    "cannot_tell": 0.03,
                },
            )
        },
        nouls={
            "needs_clarification": SimpleNamespace(noul=0.1),
            "changes_external_state": SimpleNamespace(noul=0.1),
        },
    )
    policy = RoutingPolicy(
        minimum_confidence=0.3,
        minimum_margin=0.15,
    )

    raw = await DecisionRouter(FakeDecisionClient(response)).decide({})
    final = policy.apply(raw)

    assert final.participant == "orchestrator"
    assert final.fallback_reason == "decision_model_low_margin"


async def test_mutation_policy_blocks_specialist_execution():
    response = SimpleNamespace(
        choices={
            "participant": SimpleNamespace(
                choice="ticket_specialist",
                confidence=0.95,
                probabilities={
                    "ticket_specialist": 0.95,
                    "orchestrator": 0.02,
                    "billing_specialist": 0.01,
                    "iam_specialist": 0.01,
                    "knowledge_specialist": 0.01,
                    "cannot_tell": 0.0,
                },
            )
        },
        nouls={
            "needs_clarification": SimpleNamespace(noul=0.0),
            "changes_external_state": SimpleNamespace(noul=0.92),
        },
    )

    raw = await DecisionRouter(FakeDecisionClient(response)).decide({})
    final = RoutingPolicy(allow_mutating_operations=False).apply(raw)

    assert final.participant == "orchestrator"
    assert final.fallback_reason == "mutating_operation_blocked"

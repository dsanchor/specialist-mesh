from agent_framework import AgentResponse, AgentResponseUpdate, Message, ResponseStream
from agent_framework.foundry import ResponsesHostServer

import agents.mesh as mesh_module
from agents.decision import RoutingPolicy
from agents.mesh import SpecialistMeshAgent, _create_foundry_specialist
from agents.models import RoutingDecision


class FakeRouter:
    def __init__(self, decision: RoutingDecision) -> None:
        self.decision = decision
        self.closed = False

    async def decide(self, state):
        return self.decision

    async def close(self) -> None:
        self.closed = True


class FakeAgent:
    def __init__(self, name: str) -> None:
        self.name = name
        self.messages = []
        self.opened = False
        self.closed = False

    async def open(self):
        self.opened = True
        return self

    async def close(self):
        self.closed = True

    def run(self, messages=None, **kwargs):
        self.messages.extend(messages or [])

        async def respond():
            return AgentResponse(
                messages=[
                    Message(
                        "assistant",
                        [f"{self.name} handled the request"],
                        author_name=self.name,
                    )
                ]
            )

        if kwargs.get("stream"):
            final = AgentResponse(
                messages=[
                    Message(
                        "assistant",
                        [f"{self.name} handled the request"],
                        author_name=self.name,
                    )
                ]
            )

            async def updates():
                update_message = Message(
                    "assistant",
                    [f"{self.name} handled the request"],
                    author_name=self.name,
                )
                yield AgentResponseUpdate(
                    role="assistant",
                    contents=update_message.contents,
                    author_name=self.name,
                )

            return ResponseStream(updates(), finalizer=lambda _: final)
        return respond()


def routing_decision(
    *,
    participant: str = "billing_specialist",
    mutation: float = 0.0,
) -> RoutingDecision:
    return RoutingDecision(
        requested_participant=participant,
        participant="orchestrator",
        confidence=0.95,
        top_probability=0.95,
        margin=0.85,
        probabilities={participant: 0.95, "cannot_tell": 0.01},
        needs_clarification=0.01,
        changes_external_state=mutation,
    )


def test_specialist_does_not_inherit_host_agent_version(monkeypatch):
    captured = {}

    class FakeFoundryAgent:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("FOUNDRY_AGENT_VERSION", "2")
    monkeypatch.delenv("KNOWLEDGE_BASE_AGENT_VERSION", raising=False)
    monkeypatch.setattr(mesh_module, "FoundryAgent", FakeFoundryAgent)

    _create_foundry_specialist(
        "https://example.services.ai.azure.com/api/projects/example",
        object(),
        prefix="KNOWLEDGE_BASE",
        fallback_name="knowledge-agent",
    )

    assert captured["agent_version"] == ""
    assert captured["allow_preview"] is True


def test_specialist_can_pin_an_explicit_version(monkeypatch):
    captured = {}

    class FakeFoundryAgent:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("FOUNDRY_AGENT_VERSION", "2")
    monkeypatch.setenv("KNOWLEDGE_BASE_AGENT_VERSION", "1")
    monkeypatch.setattr(mesh_module, "FoundryAgent", FakeFoundryAgent)

    _create_foundry_specialist(
        "https://example.services.ai.azure.com/api/projects/example",
        object(),
        prefix="KNOWLEDGE_BASE",
        fallback_name="knowledge-agent",
    )

    assert captured["agent_version"] == "1"


async def test_mesh_calls_only_selected_specialist_with_handoff():
    orchestrator = FakeAgent("orchestrator")
    billing = FakeAgent("billing_specialist")
    specialists = {
        "billing_specialist": billing,
        "iam_specialist": FakeAgent("iam_specialist"),
        "ticket_specialist": FakeAgent("ticket_specialist"),
        "knowledge_specialist": FakeAgent("knowledge_specialist"),
    }
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision()),
        policy=RoutingPolicy(),
        orchestrator=orchestrator,
        specialists=specialists,
    )

    response = await mesh.run("Show inv_001 for cust_acme.")

    assert response.text == "billing_specialist handled the request"
    assert len(billing.messages) == 1
    assert billing.messages[0].role == "user"
    assert "cust_acme" in billing.messages[0].text
    assert not orchestrator.messages
    await mesh.close()


async def test_mesh_blocks_mutation_before_specialist_call():
    orchestrator = FakeAgent("orchestrator")
    billing = FakeAgent("billing_specialist")
    specialists = {
        "billing_specialist": billing,
        "iam_specialist": FakeAgent("iam_specialist"),
        "ticket_specialist": FakeAgent("ticket_specialist"),
        "knowledge_specialist": FakeAgent("knowledge_specialist"),
    }
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision(mutation=0.99)),
        policy=RoutingPolicy(allow_mutating_operations=False),
        orchestrator=orchestrator,
        specialists=specialists,
    )

    await mesh.run("Cancel invoice inv_001.")

    assert not billing.messages
    assert orchestrator.messages[-1].role == "system"
    assert "no external change was performed" in orchestrator.messages[-1].text
    await mesh.close()


async def test_mesh_persists_bounded_history_for_agent_managed_sessions():
    billing = FakeAgent("billing_specialist")
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision()),
        policy=RoutingPolicy(),
        orchestrator=FakeAgent("orchestrator"),
        specialists={
            "billing_specialist": billing,
            "iam_specialist": FakeAgent("iam_specialist"),
            "ticket_specialist": FakeAgent("ticket_specialist"),
            "knowledge_specialist": FakeAgent("knowledge_specialist"),
        },
    )
    session = mesh.create_session()

    await mesh.run("Get invoice inv_001.", session=session)
    await mesh.run("And its balance for cust_acme?", session=session)

    stored = session.state["specialist_mesh.conversation"]
    assert [item["role"] for item in stored] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert "inv_001" in billing.messages[-1].text
    assert "cust_acme" in billing.messages[-1].text
    await mesh.close()


async def test_mesh_strips_non_text_child_content_before_publishing():
    class NoisyAgent(FakeAgent):
        def run(self, messages=None, **kwargs):
            self.messages.extend(messages or [])
            final = AgentResponse(
                messages=[
                    Message(
                        "assistant",
                        [
                            {"type": "text_reasoning", "text": ""},
                            "Useful final text",
                        ],
                        author_name=self.name,
                    )
                ]
            )

            async def updates():
                yield AgentResponseUpdate(
                    role="assistant",
                    contents=final.messages[0].contents,
                    author_name=self.name,
                )

            return ResponseStream(updates(), finalizer=lambda _updates: final)

    knowledge = NoisyAgent("knowledge_specialist")
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision(participant="knowledge_specialist")),
        policy=RoutingPolicy(),
        orchestrator=FakeAgent("orchestrator"),
        specialists={
            "billing_specialist": FakeAgent("billing_specialist"),
            "iam_specialist": FakeAgent("iam_specialist"),
            "ticket_specialist": FakeAgent("ticket_specialist"),
            "knowledge_specialist": knowledge,
        },
    )

    stream = mesh.run("Summarize KYC.", stream=True)
    final = await stream.get_final_response()

    assert final.text == "Useful final text"
    assert [content.type for content in final.messages[0].contents] == ["text"]
    await mesh.close()


async def test_mesh_preserves_streaming_from_selected_specialist():
    orchestrator = FakeAgent("orchestrator")
    billing = FakeAgent("billing_specialist")
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision()),
        policy=RoutingPolicy(),
        orchestrator=orchestrator,
        specialists={
            "billing_specialist": billing,
            "iam_specialist": FakeAgent("iam_specialist"),
            "ticket_specialist": FakeAgent("ticket_specialist"),
            "knowledge_specialist": FakeAgent("knowledge_specialist"),
        },
    )

    stream = mesh.run("Get inv_001.", stream=True)
    updates = [update async for update in stream]
    final = await stream.get_final_response()

    assert updates[0].text == "billing_specialist handled the request"
    assert final.text == "billing_specialist handled the request"
    await mesh.close()


def test_mesh_can_be_hosted_in_agent_managed_mode():
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision()),
        policy=RoutingPolicy(),
        orchestrator=FakeAgent("orchestrator"),
        specialists={
            "billing_specialist": FakeAgent("billing_specialist"),
            "iam_specialist": FakeAgent("iam_specialist"),
            "ticket_specialist": FakeAgent("ticket_specialist"),
            "knowledge_specialist": FakeAgent("knowledge_specialist"),
        },
    )

    server = ResponsesHostServer(mesh, history_source="agent_managed")

    assert server is not None


async def test_mesh_allows_orchestrator_to_answer_general_request_directly():
    orchestrator = FakeAgent("orchestrator")
    mesh = SpecialistMeshAgent(
        router=FakeRouter(routing_decision(participant="orchestrator")),
        policy=RoutingPolicy(),
        orchestrator=orchestrator,
        specialists={
            "billing_specialist": FakeAgent("billing_specialist"),
            "iam_specialist": FakeAgent("iam_specialist"),
            "ticket_specialist": FakeAgent("ticket_specialist"),
            "knowledge_specialist": FakeAgent("knowledge_specialist"),
        },
    )

    await mesh.run("What can Specialist Mesh do?")

    assert "Answer the general or capability request directly" in orchestrator.messages[-1].text
    await mesh.close()

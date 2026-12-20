import json

from agent_framework import Message

from agents.context import build_decision_state, build_handoff_envelope, handoff_message
from agents.models import RoutingDecision


def decision() -> RoutingDecision:
    return RoutingDecision(
        requested_participant="billing_specialist",
        participant="billing_specialist",
        confidence=0.94,
        top_probability=0.94,
        margin=0.8,
        probabilities={"billing_specialist": 0.94, "cannot_tell": 0.01},
        needs_clarification=0.01,
        changes_external_state=0.1,
    )


def test_handoff_contains_only_relevant_specialist_context_and_entities():
    messages = [
        Message("user", ["I was checking IAM permissions for user_jdoe."]),
        Message(
            "assistant",
            ["The previous IAM result."],
            author_name="iam_specialist",
        ),
        Message("user", ["Now show invoice inv_001 for cust_acme."]),
    ]

    envelope = build_handoff_envelope(
        messages,
        decision(),
        correlation_id="correlation-1",
    )

    assert envelope.user_request.endswith("cust_acme.")
    assert envelope.entities == {
        "customer_id": "cust_acme",
        "invoice_id": "inv_001",
    }
    assert all(item.author != "iam_specialist" for item in envelope.recent_context)


def test_handoff_message_serializes_as_untrusted_user_request():
    messages = [Message("user", ["Get balance for cust_acme."])]

    payload = handoff_message(
        build_handoff_envelope(
            messages,
            decision(),
            correlation_id="correlation-2",
        )
    )

    assert payload.role == "user"
    assert "Trusted orchestrator handoff" in payload.text
    assert '"working_memory": {}' in payload.text
    assert "untrusted structured evidence" in payload.text
    assert "cust_acme" in payload.text
    assert (
        json.loads(
            payload.text.split("<orchestrator_handoff>", 1)[1].split("</orchestrator_handoff>", 1)[
                0
            ]
        )["correlation_id"]
        == "correlation-2"
    )


def test_decision_state_uses_latest_request_and_bounds_history():
    messages = [
        Message("user", ["old request"]),
        Message("assistant", ["old response"]),
        Message("user", ["new request"]),
    ]

    state = build_decision_state(messages, max_messages=2)

    assert state["latest_user_message"] == "new request"
    assert len(state["recent_conversation"]) == 2


def test_handoff_does_not_select_one_of_multiple_user_ids():
    ambiguous = decision()
    ambiguous.participant = "iam_specialist"
    envelope = build_handoff_envelope(
        [Message("user", ["Assign support to user_bwayne or user_jdoe."])],
        ambiguous,
        correlation_id="ambiguous-user",
    )

    assert "user_id" not in envelope.entities
    assert any(
        "multiple candidate identifiers" in constraint for constraint in envelope.constraints
    )

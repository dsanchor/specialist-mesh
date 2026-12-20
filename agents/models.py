from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ParticipantName = Literal[
    "orchestrator",
    "billing_specialist",
    "iam_specialist",
    "ticket_specialist",
    "knowledge_specialist",
]
DecisionParticipantName = Literal[
    "orchestrator",
    "billing_specialist",
    "iam_specialist",
    "ticket_specialist",
    "knowledge_specialist",
    "cannot_tell",
]


class RoutingDecision(BaseModel):
    requested_participant: DecisionParticipantName
    participant: ParticipantName
    confidence: float = Field(ge=0.0, le=1.0)
    top_probability: float = Field(ge=0.0, le=1.0)
    margin: float = Field(ge=0.0, le=1.0)
    probabilities: dict[str, float]
    needs_clarification: float = Field(ge=0.0, le=1.0)
    changes_external_state: float = Field(ge=0.0, le=1.0)
    fallback_reason: str | None = None


class HandoffMessage(BaseModel):
    role: str
    author: str | None = None
    text: str


class HandoffEnvelope(BaseModel):
    correlation_id: str
    participant: ParticipantName
    user_request: str
    recent_context: list[HandoffMessage] = Field(default_factory=list)
    entities: dict[str, str] = Field(default_factory=dict)
    working_memory: dict[str, Any] = Field(default_factory=dict)
    routing_confidence: float = Field(ge=0.0, le=1.0)
    routing_probabilities: dict[str, float] = Field(default_factory=dict)
    constraints: list[str] = Field(default_factory=list)

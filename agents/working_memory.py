from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from .models import ParticipantName

WORKING_MEMORY_SCHEMA_VERSION = 2
WORKING_MEMORY_BUCKETS = ("global", "billing", "iam", "knowledge", "ticket")
PARTICIPANT_BUCKETS: dict[ParticipantName, str] = {
    "orchestrator": "global",
    "billing_specialist": "billing",
    "iam_specialist": "iam",
    "ticket_specialist": "ticket",
    "knowledge_specialist": "knowledge",
}
_LEGACY_PARTICIPANTS = {
    "global": "orchestrator",
    "billing": "billing_specialist",
    "iam": "iam_specialist",
    "knowledge": "knowledge_specialist",
    "ticket": "ticket_specialist",
}
_INTERNAL_BUCKET_KEYS = frozenset(
    {
        "invoice_customers",
        "pending_read",
        "pending_clarification",
    }
)
_SENSITIVE_KEY_PATTERN = re.compile(
    r"password|passwd|secret|token|credential|authorization|"
    r"api[_-]?key|access[_-]?key|private[_-]?key|signing[_-]?key|hash",
    re.IGNORECASE,
)
MAX_RECENT_OPERATIONS = 3
_MAX_MAPPING_ITEMS = 24
_MAX_SEQUENCE_ITEMS = 12
_MAX_STRING_LENGTH = 1_500
_MAX_DEPTH = 8


def normalize_working_memory(stored: Any) -> dict[str, Any]:
    if stored is None:
        stored = {}
    if not isinstance(stored, Mapping):
        raise ValueError("Stored Specialist Mesh working memory is invalid.")
    version = stored.get("schema_version")
    if version is not None and version not in {
        1,
        WORKING_MEMORY_SCHEMA_VERSION,
    }:
        raise ValueError(f"Unsupported Specialist Mesh working memory version {version!r}.")

    memory: dict[str, Any] = {
        "schema_version": WORKING_MEMORY_SCHEMA_VERSION,
    }
    for bucket in WORKING_MEMORY_BUCKETS:
        current = stored.get(bucket)
        if not isinstance(current, Mapping):
            legacy = _LEGACY_PARTICIPANTS[bucket]
            current = stored.get(legacy)
        if current is None:
            current = {}
        if not isinstance(current, Mapping):
            raise ValueError(f"Stored Specialist Mesh {bucket!r} memory bucket is invalid.")
        memory[bucket] = dict(current)
    return memory


def participant_bucket(
    memory: Mapping[str, Any],
    participant: ParticipantName,
) -> dict[str, Any]:
    bucket = PARTICIPANT_BUCKETS[participant]
    current = memory.get(bucket, {})
    return dict(current) if isinstance(current, Mapping) else {}


def working_memory_for(
    memory: Mapping[str, Any],
    participant: ParticipantName,
) -> dict[str, Any]:
    visible = {
        "schema_version": WORKING_MEMORY_SCHEMA_VERSION,
        "global": _visible_bucket(memory.get("global", {})),
    }
    if participant == "ticket_specialist":
        names = WORKING_MEMORY_BUCKETS[1:]
    else:
        names = (PARTICIPANT_BUCKETS[participant],)
    for name in dict.fromkeys(names):
        if name != "global":
            visible[name] = _visible_bucket(memory.get(name, {}))
    return _sanitize_memory_value(visible)


def append_recent_operation(
    bucket: dict[str, Any],
    *,
    tool_name: str,
    arguments: Mapping[str, Any],
    result: Any,
    status: str,
) -> dict[str, Any]:
    event = {
        "tool": tool_name,
        "status": status,
        "arguments": _sanitize_memory_value(dict(arguments)),
        "result": _sanitize_memory_value(result),
        "recorded_at": time.time(),
    }
    existing = bucket.get("recent_operations", [])
    operations = list(existing) if isinstance(existing, list) else []
    operations.append(event)
    bounded = operations[-MAX_RECENT_OPERATIONS:]
    return {
        **bucket,
        "last_operation": event,
        "recent_operations": bounded,
    }


def append_recent_evidence(
    bucket: dict[str, Any],
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    existing = bucket.get("recent_evidence", [])
    entries = list(existing) if isinstance(existing, list) else []
    sanitized = _sanitize_memory_value(dict(evidence))
    if (
        entries
        and {key: value for key, value in entries[-1].items() if key != "recorded_at"} == sanitized
    ):
        entries[-1] = {
            **sanitized,
            "recorded_at": time.time(),
        }
    else:
        entries.append(
            {
                **sanitized,
                "recorded_at": time.time(),
            }
        )
    bounded = entries[-MAX_RECENT_OPERATIONS:]
    return {
        **bucket,
        "recent_evidence": bounded,
    }


def sanitize_memory_value(value: Any) -> Any:
    return _sanitize_memory_value(value)


def _visible_bucket(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    return {key: item for key, item in value.items() if key not in _INTERNAL_BUCKET_KEYS}


def _sanitize_memory_value(value: Any, depth: int = 0) -> Any:
    if depth >= _MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for key, item in list(value.items())[:_MAX_MAPPING_ITEMS]:
            key_text = str(key)
            if _SENSITIVE_KEY_PATTERN.search(key_text):
                sanitized[key_text] = "[redacted]"
            else:
                sanitized[key_text] = _sanitize_memory_value(item, depth + 1)
        return sanitized
    if isinstance(value, Sequence) and not isinstance(
        value,
        (str, bytes, bytearray),
    ):
        return [
            _sanitize_memory_value(item, depth + 1) for item in list(value)[:_MAX_SEQUENCE_ITEMS]
        ]
    if isinstance(value, str):
        return value[:_MAX_STRING_LENGTH]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:_MAX_STRING_LENGTH]

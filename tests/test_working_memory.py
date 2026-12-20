from agents.working_memory import (
    MAX_RECENT_OPERATIONS,
    append_recent_operation,
    normalize_working_memory,
    working_memory_for,
)


def test_normalize_working_memory_migrates_legacy_participant_buckets():
    migrated = normalize_working_memory(
        {
            "iam_specialist": {"user_id": "user_bwayne"},
            "billing_specialist": {"customer_id": "cust_acme"},
        }
    )

    assert migrated["schema_version"] == 2
    assert migrated["iam"] == {"user_id": "user_bwayne"}
    assert migrated["billing"] == {"customer_id": "cust_acme"}
    assert "iam_specialist" not in migrated

    version_one = normalize_working_memory(
        {
            "schema_version": 1,
            "iam": {"user_id": "user_jdoe"},
        }
    )
    assert version_one["schema_version"] == 2
    assert version_one["iam"]["user_id"] == "user_jdoe"


def test_working_memory_for_specialists_isolated_and_ticket_can_see_all():
    memory = normalize_working_memory(
        {
            "global": {"active_domain": "iam"},
            "iam": {"user_id": "user_bwayne"},
            "billing": {"customer_id": "cust_acme"},
            "knowledge": {"citations": ["https://example.test/doc"]},
            "ticket": {"issue_number": "27"},
        }
    )

    iam = working_memory_for(memory, "iam_specialist")
    billing = working_memory_for(memory, "billing_specialist")
    knowledge = working_memory_for(memory, "knowledge_specialist")
    ticket = working_memory_for(memory, "ticket_specialist")

    assert set(iam) == {"schema_version", "global", "iam"}
    assert set(billing) == {"schema_version", "global", "billing"}
    assert set(knowledge) == {"schema_version", "global", "knowledge"}
    assert set(ticket) == {
        "schema_version",
        "global",
        "billing",
        "iam",
        "knowledge",
        "ticket",
    }


def test_working_memory_redacts_sensitive_arguments_and_internal_fields():
    memory = normalize_working_memory(
        {
            "iam": {
                "user_id": "user_bwayne",
                "pending_clarification": {
                    "participant": "ticket_specialist",
                    "missing_entity": "user_id",
                },
                "pending_read": {"tool": "iam___getUser"},
                "recent_operations": [
                    {
                        "tool": "iam___changePassword",
                        "arguments": {
                            "user_id": "user_bwayne",
                            "old_password": "secret",
                            "new_password": "secret",
                            "private_key": "private",
                            "signing_key": "signing",
                            "access_token": "token",
                        },
                    }
                ],
            }
        }
    )

    visible = working_memory_for(memory, "iam_specialist")["iam"]

    assert "pending_read" not in visible
    assert "pending_clarification" not in visible
    assert visible["recent_operations"][0]["arguments"] == {
        "user_id": "user_bwayne",
        "old_password": "[redacted]",
        "new_password": "[redacted]",
        "private_key": "[redacted]",
        "signing_key": "[redacted]",
        "access_token": "[redacted]",
    }


def test_recent_operations_are_bounded():
    bucket: dict[str, object] = {}
    for number in range(6):
        bucket = append_recent_operation(
            bucket,
            tool_name=f"tool_{number}",
            arguments={"number": number},
            result={"ok": True},
            status="completed",
        )

    assert len(bucket["recent_operations"]) == MAX_RECENT_OPERATIONS
    assert [item["tool"] for item in bucket["recent_operations"]] == [
        "tool_3",
        "tool_4",
        "tool_5",
    ]


def test_duplicate_recent_evidence_does_not_replay_grow_memory():
    from agents.working_memory import append_recent_evidence

    bucket: dict[str, object] = {}
    evidence = {
        "source": "ticket_specialist",
        "summary": "¿Qué identificador de usuario debe incluir el ticket?",
        "status": "completed",
    }
    bucket = append_recent_evidence(bucket, evidence)
    first_recorded_at = bucket["recent_evidence"][-1]["recorded_at"]
    bucket = append_recent_evidence(bucket, evidence)

    assert len(bucket["recent_evidence"]) == 1
    assert bucket["recent_evidence"][-1]["recorded_at"] >= first_recorded_at

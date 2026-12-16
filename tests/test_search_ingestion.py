from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_ingestion_module():
    path = ROOT / "scripts/ingest_knowledge.py"
    spec = importlib.util.spec_from_file_location("ingest_knowledge_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_semantic_config_uses_azure_ai_search_2024_schema():
    module = load_ingestion_module()

    definition = module.index_definition("specialist-mesh-kb")
    prioritized = definition["semantic"]["configurations"][0]["prioritizedFields"]

    assert prioritized["titleField"] == {"fieldName": "title"}
    assert prioritized["prioritizedContentFields"] == [{"fieldName": "content"}]
    assert prioritized["prioritizedKeywordsFields"] == [{"fieldName": "tags"}]
    assert "contentFields" not in prioritized
    assert "keywordsFields" not in prioritized


def test_search_result_accepts_current_status_boolean():
    module = load_ingestion_module()

    failures = module.failed_indexing_results(
        {
            "value": [
                {"key": "ok", "status": True, "statusCode": 201},
                {"key": "bad", "status": False, "statusCode": 400},
            ]
        }
    )

    assert failures == [{"key": "bad", "status": False, "statusCode": 400}]

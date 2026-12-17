from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def load_service(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def billing_client(monkeypatch):
    monkeypatch.setenv("TOOL_API_KEY", "test-tool-key")
    module = load_service("billing_tools_test", ROOT / "billing-tools/main.py")
    with TestClient(module.app) as client:
        yield client


@pytest.fixture
def iam_client(monkeypatch):
    monkeypatch.setenv("TOOL_API_KEY", "test-tool-key")
    module = load_service("iam_tools_test", ROOT / "iam-tools/main.py")
    with TestClient(module.app) as client:
        yield client


def test_health_is_public_but_business_endpoints_require_api_key(billing_client):
    assert billing_client.get("/health").status_code == 200
    assert billing_client.get("/invoices/inv_001").status_code == 401
    assert billing_client.post("/mcp", json={}).status_code == 401

    initialized = billing_client.post(
        "/mcp",
        headers={
            "X-Tool-Key": "test-tool-key",
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
    )
    assert initialized.status_code == 200
    assert initialized.json()["result"]["serverInfo"]["name"] == "billing-tools"


def test_billing_uses_real_http_errors_and_preserves_ids(billing_client):
    response = billing_client.get(
        "/invoices/inv_001",
        headers={"X-Tool-Key": "test-tool-key"},
    )
    assert response.status_code == 200
    assert response.json()["customer_id"] == "cust_acme"

    missing = billing_client.get(
        "/invoices/inv_missing",
        headers={"X-Tool-Key": "test-tool-key"},
    )
    assert missing.status_code == 404


def test_canceling_non_open_invoice_is_a_conflict(billing_client):
    response = billing_client.post(
        "/invoices/inv_001/cancel",
        headers={"X-Tool-Key": "test-tool-key"},
        json={"reason": "demo"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "canceled"

    conflict = billing_client.post(
        "/invoices/inv_001/cancel",
        headers={"X-Tool-Key": "test-tool-key"},
        json={"reason": "again"},
    )
    assert conflict.status_code == 409


async def test_billing_mcp_server_exposes_read_and_write_tools(monkeypatch):
    monkeypatch.setenv("TOOL_API_KEY", "test-tool-key")
    module = load_service("billing_mcp_test", ROOT / "billing-tools/main.py")

    tools = await module.mcp_server.list_tools()
    names = {tool.name for tool in tools}
    result = await module.mcp_server.call_tool(
        "getAccountBalance",
        {"customer_id": "cust_acme"},
    )

    assert {
        "getAccountBalance",
        "listCustomersWithPendingInvoices",
        "createInvoice",
        "cancelInvoice",
        "applyPayment",
    } <= names
    assert result.is_error is False
    assert result.structured_content["customer_id"] == "cust_acme"


def test_billing_lists_customers_with_pending_invoices(billing_client):
    response = billing_client.get(
        "/customers/pending-invoices",
        headers={"X-Tool-Key": "test-tool-key"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["customer_count"] == 3
    assert {
        customer["customer_id"] for customer in payload["customers"]
    } == {"cust_acme", "cust_globex", "cust_wayne"}
    assert all(
        invoice["status"] == "open"
        for customer in payload["customers"]
        for invoice in customer["invoices"]
    )
    assert all(customer["pending_invoice_count"] > 0 for customer in payload["customers"])


async def test_billing_mcp_lists_all_pending_customers(monkeypatch):
    monkeypatch.setenv("TOOL_API_KEY", "test-tool-key")
    module = load_service("billing_pending_mcp_test", ROOT / "billing-tools/main.py")

    result = await module.mcp_server.call_tool(
        "listCustomersWithPendingInvoices",
        {},
    )

    assert result.is_error is False
    assert result.structured_content["customer_count"] == 3


def test_iam_profile_never_exposes_password_fields(iam_client):
    response = iam_client.get(
        "/users/user_jdoe",
        headers={"X-Tool-Key": "test-tool-key"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["user_id"] == "user_jdoe"
    assert "password" not in payload
    assert "password_hash" not in payload


async def test_iam_mcp_server_exposes_read_and_write_tools(monkeypatch):
    monkeypatch.setenv("TOOL_API_KEY", "test-tool-key")
    module = load_service("iam_mcp_test", ROOT / "iam-tools/main.py")

    tools = await module.mcp_server.list_tools()
    names = {tool.name for tool in tools}
    result = await module.mcp_server.call_tool(
        "getUser",
        {"user_id": "user_jdoe"},
    )

    assert {"getUser", "createUser", "resetPassword", "assignRole", "revokeRole"} <= names
    assert result.is_error is False
    assert result.structured_content["user_id"] == "user_jdoe"


def test_password_reset_returns_status_without_secret(iam_client):
    response = iam_client.post(
        "/users/user_jdoe/reset-password",
        headers={"X-Tool-Key": "test-tool-key"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "reset_initiated"
    assert payload["delivery"] == "out_of_band_demo"
    assert "temporary_password" not in payload

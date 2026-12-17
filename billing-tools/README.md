# Billing Tools API

FastAPI and Streamable HTTP MCP service for the synthetic Billing Toolbox.

The service is deployed by the root [deploy-azure.sh](../deploy-azure.sh) as an Azure Container App.
It requires `TOOL_API_KEY`; the MCP endpoint and protected REST requests use the `X-Tool-Key`
header. Foundry calls `/mcp`; REST routes are retained for local testing and health checks.

## Local run

```bash
TOOL_API_KEY=local-demo-key uv run --with-requirements billing-tools/requirements.txt \
  uvicorn main:app --app-dir billing-tools --host 0.0.0.0 --port 8091
```

Endpoints:

```text
GET  /health
POST /mcp
POST /invoices
GET  /invoices/{invoice_id}
POST /invoices/{invoice_id}/cancel
GET  /customers/pending-invoices
GET  /customers/{customer_id}/invoices?status=open
PUT  /customers/{customer_id}/billing-address
GET  /customers/{customer_id}/balance
POST /customers/{customer_id}/payments
POST /customers/{customer_id}/statement
PUT  /customers/{customer_id}/payment-method
GET  /customers/{customer_id}/billing-history?limit=20
```

The OpenAPI document is served at `/openapi.json`. Checked-in JSON and YAML snapshots are regenerated
from the root:

```bash
uv run python scripts/export_tool_openapi.py
```

All data is synthetic and stored in memory. Restarting the container resets it.

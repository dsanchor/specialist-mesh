# IAM Tools API

FastAPI and Streamable HTTP MCP service for the synthetic IAM Toolbox.

The service is deployed by the root [deploy-azure.sh](../deploy-azure.sh) as an Azure Container App.
It requires `TOOL_API_KEY`; the MCP endpoint and protected REST requests use the `X-Tool-Key`
header. Foundry calls `/mcp`; REST routes are retained for local testing and health checks.

## Local run

```bash
TOOL_API_KEY=local-demo-key uv run --with-requirements iam-tools/requirements.txt \
  uvicorn main:app --app-dir iam-tools --host 0.0.0.0 --port 8090
```

Endpoints:

```text
GET    /health
POST   /mcp
GET    /users/{user_id}
GET    /users/{user_id}/permissions
POST   /users
POST   /users/{user_id}/reset-password
POST   /users/{user_id}/change-password
POST   /users/{user_id}/disable
POST   /users/{user_id}/enable
POST   /users/{user_id}/roles/{role}
DELETE /users/{user_id}/roles/{role}
```

The API never returns a password or password hash. Reset operations return only an out-of-band demo
status. All data is synthetic and stored in memory.

The OpenAPI document is served at `/openapi.json`; regenerate checked-in snapshots from the root:

```bash
uv run python scripts/export_tool_openapi.py
```

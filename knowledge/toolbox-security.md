---
title: Toolbox security model
domain: product
locale: en
doc_type: security-guidance
version: 2.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/toolbox-security.md
tags: toolbox,connections,secrets,openapi,mcp,managed-identity
---

# Toolbox security model

Each specialist receives a different Foundry Toolbox:

- Billing Toolbox: Billing OpenAPI operations.
- IAM Toolbox: IAM OpenAPI operations.
- Ticket Toolbox: GitHub MCP.
- Knowledge Toolbox: Azure AI Search.

Credentials are held in Foundry project connections. Agent containers receive a toolbox name, not
the GitHub token, Search admin key, or tool API key.

The Billing and IAM demos use an `X-Tool-Key` stored as a Container App secret and in custom-key
Foundry connections. A production implementation should prefer managed identity and private
networking where supported.

The GitHub MCP connection uses a PAT for this demo. Restrict it to the target repository and the
minimum Issues permissions. The mesh's route policy and the specialists' function-invocation
middleware block mutating operations while `ALLOW_MUTATING_OPERATIONS=false`.

Azure AI Search content is read through a separate connection. Only synthetic Markdown is included
in this repository. Do not ingest secrets, passwords, tokens, or customer production data.

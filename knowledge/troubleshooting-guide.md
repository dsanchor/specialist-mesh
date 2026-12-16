---
title: Troubleshooting Specialist Mesh
domain: product
locale: en
doc_type: troubleshooting
version: 2.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/troubleshooting-guide.md
tags: troubleshooting,401,403,404,409,422,503,timeout,toolbox
---

# Troubleshooting Specialist Mesh

## Common tool responses

- `401`: The `X-Tool-Key` credential is missing or invalid. Recreate the Foundry connection and
  confirm that the Container App secret is set.
- `404`: The requested synthetic record does not exist.
- `409`: The requested transition conflicts with current state, for example canceling an already
  canceled or paid invoice.
- `422`: Input failed validation, such as a non-positive amount or unsupported role.
- `503`: The service is missing `TOOL_API_KEY` or an external dependency is unavailable.

## Decision model routing

If a request goes to the orchestrator unexpectedly, inspect the routing telemetry:

- confidence below `ROUTING_MIN_CONFIDENCE`;
- margin below `ROUTING_MIN_MARGIN`;
- clarification probability above its threshold;
- mutating operation blocked by policy;
- `cannot_tell` selected by the model.

The decision model returns a probability distribution, not generated rationale. A low-confidence
route must be resolved by policy, not by forcing the highest option.

## Search has no relevant citation

Confirm that the Azure AI Search index exists, the document upload completed, and the Knowledge
Toolbox uses the correct project connection and index name. The Knowledge specialist must state
that no sufficient indexed source was found instead of inventing an answer.

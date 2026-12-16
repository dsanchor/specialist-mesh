---
title: Specialist Mesh capabilities
domain: shared
locale: en
doc_type: overview
version: 2.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/specialist-mesh-capabilities.md
tags: capabilities,routing,billing,iam,ticketing,knowledge
---

# Specialist Mesh capabilities

Specialist Mesh is a synthetic multi-agent support scenario. A decision model selects one
specialist according to the user's primary goal:

- **Billing** handles invoices, balances, payments, statements, addresses, and billing history.
- **IAM** handles users, account state, roles, permissions, and password reset workflows.
- **Ticketing** creates and updates issues in the configured GitHub repository.
- **Knowledge** answers product and procedure questions using this indexed documentation.
- **Orchestrator** handles greetings, ambiguous requests, missing information, and blocked actions.

The mesh does not expose one specialist's conversation context to all other specialists. It
creates a minimal handoff containing the current request, a small amount of relevant history,
validated identifiers, and policy constraints.

## Routing examples

- "What invoices are open for cust_acme?" routes to Billing.
- "Which roles does user_jdoe have?" routes to IAM.
- "Create a bug issue for the invoice timeout" routes to Ticketing.
- "How do I cancel an invoice?" routes to Knowledge.
- "Hello, what can you do?" is answered by the orchestrator.

## Demo limitations

The Billing and IAM systems store state in memory. Restarting a tool service resets its synthetic
data. This repository is suitable for demonstrations and integration tests, not as a financial or
identity system of record.

---
title: Ticketing playbook
domain: ticketing
locale: en
doc_type: procedure
version: 2.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/ticketing-playbook.md
tags: tickets,github,issues,labels,bug,enhancement
---

# Ticketing playbook

The Ticket specialist manages issues only in the repository configured for the deployment. The
default synthetic repository is `dsanchor/specialist-mesh`.

## Ticket body

A useful issue includes only relevant context:

1. Short problem summary.
2. Reproduction or triggering steps.
3. Observed behavior.
4. Expected behavior.
5. Relevant identifiers and errors.
6. Proposed impact or acceptance criteria when applicable.

The agent must not paste unrelated conversation history into an issue.

## Labels

Use labels only when the request provides a clear signal:

- `billing`: invoices, payments, balances, or refunds.
- `identity`: users, roles, permissions, passwords, or access.
- `documentation`: missing or incorrect guidance.
- `security`: access risk, secrets, vulnerabilities, or suspicious activity.
- `compliance`: audit or policy concerns.
- `bug`: broken behavior or a regression.
- `enhancement`: a requested capability.

The agent must not invent custom labels.

## Mutating GitHub operations

Issue creation, edits, labeling, and closure are mutating operations. The mesh blocks these calls in
function-invocation middleware while `ALLOW_MUTATING_OPERATIONS=false`. Enable writes only in a
controlled demo environment. The model must report the issue number, title, URL, state, and labels
returned by GitHub.

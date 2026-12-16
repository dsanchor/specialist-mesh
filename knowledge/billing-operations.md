---
title: Synthetic Billing operations
domain: billing
locale: en
doc_type: procedure
version: 2.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/billing-operations.md
tags: billing,invoices,payments,balance,statement,cancel
---

# Synthetic Billing operations

The Billing specialist can query and mutate synthetic billing records through the Billing Toolbox.

## Common identifiers

- Customer IDs begin with `cust_`, for example `cust_acme`.
- Invoice IDs begin with `inv_`, for example `inv_001`.
- Payment references begin with `pay_`.

An operation should preserve these identifiers exactly in the response.

## Invoice lifecycle

A new invoice starts as `open`. An open invoice can be canceled. A canceled invoice does not return
to `open`. A paid invoice cannot be canceled by the synthetic service.

The Billing specialist can:

1. Create an invoice.
2. Retrieve an invoice by ID.
3. List a customer's invoices and optionally filter by status.
4. Cancel an open invoice.
5. Read an account balance.
6. Apply a payment.
7. Generate a statement.
8. Update a billing address.
9. Replace a payment method token.
10. Read billing history.

## Required information

- `create invoice`: customer ID and positive amount.
- `get invoice`: invoice ID.
- `list invoices`: customer ID.
- `cancel invoice`: invoice ID.
- `apply payment`: customer ID, positive amount, and payment reference.
- `update billing address`: customer ID and the new address.

Payment method responses expose only the last four characters. The complete token is never returned
to a specialist or user.

## Deployment policy

Mutating operations are blocked by the mesh when `ALLOW_MUTATING_OPERATIONS=false`. The Billing
agent then explains that no external change was performed.

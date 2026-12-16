---
title: Synthetic IAM operations
domain: iam
locale: en
doc_type: procedure
version: 2.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/iam-operations.md
tags: iam,users,passwords,roles,permissions,identity
---

# Synthetic IAM operations

The IAM specialist uses the IAM Toolbox for synthetic user and role operations.

## User profiles

User IDs begin with `user_`. A profile contains:

- user ID;
- email address;
- display name;
- active or disabled state;
- assigned roles;
- creation timestamp.

Passwords and password hashes are not returned by any endpoint.

## Roles

Supported synthetic roles are:

- `admin`: user creation, disabling, role assignment, and role revocation.
- `billing-admin`: billing read, write, and refund permissions.
- `support`: ticket read and write permissions.
- `reader`: knowledge read permission.

The IAM API calculates effective permissions from assigned roles.

## Password resets

A password reset starts an out-of-band demo workflow. The API returns a status and timestamp, but
never returns a temporary password or password hash.

A password change requires the old password and a new password of at least twelve characters. In a
real identity implementation, these operations should be delegated to the identity provider instead
of handling passwords in application code.

## Required information

- profile or permissions: user ID;
- account enable or disable: user ID;
- role assignment or revocation: user ID and supported role;
- password reset: user ID.

# 2. Signed development tokens until Keycloak

Date: 2026-12-16 · Status: accepted, to be replaced in M4

## Context

The spec wants `tenant_id` to come only from a verified token (§7.2), but Keycloak arrives
in M4. Leaving M0 without authentication would mean reworking every query later.

## Decision

The API already requires a signed JWT with `sub`, `tenant_id`, `roles`, `aud`, `iss` and
`exp`. Until M4 it is signed with a local secret (HS256) and printed by `make token`. That
command refuses to run when `SFAI_ENVIRONMENT=production`.

## Consequences

- Tenant isolation is real and tested from the first endpoint.
- M4 changes only `sfai_api/auth.py`: Keycloak's public keys replace the shared secret.
- Anyone with the local `.env` can create tokens, which is fine only on a laptop.

# 20. Keycloak: real sign-in, tenants and roles

Date: 2026-12-21 · Status: accepted (M4 part 3 of ADR 19)

## Context

Spec §7.1 and §7.2: the portal signs in through Keycloak (OIDC with PKCE), tenants are
Keycloak organizations, and the API validates Keycloak's JWTs, taking `tenant_id` from the
token only. Until now the API accepted only local HS256 tokens (`make token`, ADR 2).

## Decision

### Keycloak in Compose

- Keycloak 26.8.4, pinned by digest, in dev mode (`start-dev`), with its data in a file on
  the `keycloak` volume.
- It runs at `http://localhost:18180`, with a 768 MB limit (about 530 MB in use).
- `KC_HOSTNAME` fixes the issuer, so every token states
  `http://localhost:18180/realms/sfai` whoever asks.
- The admin password and the demo users' password are in `.env`, created by
  `scripts/bootstrap-env.sh`.

### The `sfai` realm

It lives in `platform/keycloak/realm-sfai.json` and is imported once.

- **Roles:** the realm roles of spec §4, `client_requester`, `client_admin` and
  `factory_dev`.
- **Clients:**
  - `sfai-portal`: public, authorization code with PKCE (S256), redirects to
    `http://localhost:13100` (the portal, part 4).
  - `sfai-dev-cli`: public, password grant, for scripts and checks on this machine. It is
    not meant for any other environment.
- **What both clients put in the token:** the audience `sfai-api`, `tenant_id`, and the
  realm roles as a flat `roles` claim.
- **Users:**
  - `cliente`: `client_requester` and `client_admin`, with the same id as the dev tokens'
    demo user, so what that user created stays theirs.
  - `dev`: `factory_dev`.
  - Both are in the demo tenant.
- **The tenant is a user attribute, `tenant_id`, not an Organization.**
  - It is not declared in the user profile, and the realm's policy for undeclared
    attributes is `ADMIN_EDIT`. So a user cannot see or change it, and only an admin can
    set it.
  - Organizations would give self-service tenants, which no milestone before M6 needs. The
    API reads one claim either way.

### The API

- **Keycloak's tokens** are checked against the realm's public keys (JWKS, cached for 10
  minutes):
  - RS256 only.
  - Issuer and audience must match, and `exp`, `sub`, `aud` and `iss` are required.
  - `sub` is the user, `tenant_id` the tenant, `roles` the roles.
- **Dev tokens** (HS256) still work for tests and `make token`. `SFAI_DEV_TOKENS=false`
  turns them off, and production refuses to start with them on.
- **Any other algorithm**, `none` included, is refused.
- `make token ARGS=--keycloak` (or `ARGS="--user dev"`) prints a real Keycloak token.

## Consequences

- `make up` starts Keycloak too: about 0.5 GB more on the laptop.
- Tests do not need Keycloak: a key made in the test plays the realm's. They cover:
  - a good token
  - the wrong audience or issuer
  - an expired token
  - another key
  - `alg: none`
  - roles
  - turning dev tokens off
  - the production rule
- **Checked live:**
  - The client user's real token lists the demo tenant's Work Items and starts an intake
    session.
  - `factory_dev` cannot create a Work Item.
  - A tampered token is refused.
- **Not done yet:**
  - The realm is imported only once: later changes to the file need the volume removed, or
    the change made through the admin console.
  - Tenants as Organizations, and users signing themselves up, wait for M6.
  - Real e-mail (password resets, verification) is off.

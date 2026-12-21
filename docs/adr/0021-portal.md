# 21. The portal

Date: 2026-12-21 · Status: accepted (M4 part 4 of ADR 19)

## Context

Spec §7.1 wants a portal (Next.js, TypeScript, Tailwind, shadcn/ui) with Keycloak sign-in
and these pages:

- the Work Items list
- a Work Item's detail: timeline, Spec, questions, PR, preview, QA evidence, the trace for
  the factory, cost
- a page to start a call
- the factory inbox

It should get live updates over SSE. The intake (ADR 19) and Keycloak (ADR 20) exist.

## Decision

### The app

- `apps/web`: Next.js 16.5 (App Router), React 19, TypeScript and Tailwind 4, on
  `http://localhost:13100`.
- The interface is in Spanish, like the clients. The code is in English.
- **No shadcn/ui:** a few small components with Tailwind are enough for four pages.
- **Rendered in the browser:**
  - **Sign-in** happens in the browser, with `oidc-client-ts`: Keycloak's `sfai-portal`
    client, authorization code with PKCE, no secret. The session lives in `sessionStorage`
    and the access token renews itself while the tab is open.
  - **The token** goes straight from the browser to the API. No server of our own sits in
    between holding sessions.
- **Types:** imported as types only from `packages/schemas/ts` (`@sfai/schemas`), which is
  generated from the Pydantic models. The intake's replies are typed in the portal, as the
  API defines them.

### Pages

| Page | What it shows |
| --- | --- |
| `/workitems` | The list |
| `/workitems/[id]` | The detail, followed live: confirm, cancel, approve scope (factory). The trace link only for `factory_dev` |
| `/intake` | The chat with the intake: the client's "yes" sends the request to the team |
| `/inbox` | `factory_dev` only: scope approvals, escalated, failed, PRs ready |

### What the API adds

- **CORS** for the portal's origin (`SFAI_CORS_ORIGINS`), and no other origin.
- **`GET /workitems/{id}/runs`:** each Developer and QA run, with tests, the Developer's
  summary, QA's verdict and its evidence criterion by criterion. It uses a new schema,
  `AgentRunSummary`.
- **`GET /workitems/{id}/events`**, over SSE:
  - It sends the Work Item when it changes, and each new audit event, every 2 s.
  - It ends after 10 minutes, and the browser reconnects.
  - It reads the database. No Redis or queue: one laptop, a few viewers.
  - `EventSource` cannot send a token, so the portal reads the stream with `fetch`.
- **`GET /repositories`:** the tenant's repositories, for a new request.

### Other changes

- **QA writes in the client's language:** its evidence and failures now follow the
  request's language, because clients read them in the portal.
- **The end-to-end test** (`make web-e2e`): Playwright signs in through the real Keycloak
  as `cliente` and as `dev`, and walks the pages.
  - It runs in the sandbox image, which has Playwright 1.66 and its Chromium, so no browser
    is downloaded.
  - The password comes from `.env` and is never printed.

## Consequences

- **What was checked:**
  - Lint, types and build, in CI too.
  - The API's new endpoints, in tests: tenant isolation, the SSE stream, CORS only for the
    portal.
  - The end-to-end test on the running stack, which passes:
    - The client signs in.
    - They see the M3 demo's Work Item, with its live timeline: QA fails, then passes.
    - They start a request.
    - They don't see the trace or the inbox.
    - The factory developer sees both.
- **Not done yet:**
  - **"Start call"** comes with voice (part 5).
  - **Agents' questions to the client** (`needs_input`) are not in M4 (ADR 19).
  - **Editing a Spec** in the portal: the intake's read-back replaces it for now.
  - **The Developer's summary** is shown as plain text, so its Markdown shows as marks.
  - **The portal is not containerized** (`npm run dev`). That comes with Kubernetes in M5.
- **Risks taken knowingly:**
  - A token in `sessionStorage` can be read by a script that runs in the page (XSS). React
    escapes what it shows, and nothing is rendered as raw HTML.
  - A server-side session (a backend for the frontend) would avoid this. It can come when
    there is a production deployment.

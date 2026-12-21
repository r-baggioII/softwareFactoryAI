# Portal

The clients' and the factory's web app (spec §7.1, ADR 21): Next.js 16, TypeScript,
Tailwind. In Spanish, like the clients.

| Page | What it shows |
| --- | --- |
| `/workitems` | The tenant's Work Items: state, type, created, cost |
| `/workitems/[id]` | State, timeline (live), Spec, PR, preview, what each agent did with QA's evidence, notes, cost. Buttons: confirm, cancel, approve scope (factory). Trace link for the factory |
| `/intake` | A new request: the chat with the intake (ADR 19) |
| `/inbox` | `factory_dev` only: what waits on the factory (scope approval, escalated, failed, PR ready) |

It renders in the browser:

- **Sign-in:** Keycloak (`sfai-portal`, authorization code with PKCE, no secret). The
  session lives in `sessionStorage`.
- **API calls:** from the browser, with the user's token. The API allows the portal's
  origin (CORS).
- **Live updates:** `GET /workitems/{id}/events` (SSE), read with `fetch` because
  `EventSource` cannot send a token.
- **Types:** from `packages/schemas/ts`, the generated types (`@sfai/schemas`).

```bash
make up api   # Keycloak and the API
make web      # http://localhost:13100; sign in as cliente or dev (SFAI_KEYCLOAK_DEMO_PASSWORD in .env)
make web-e2e  # Playwright signs in through Keycloak and walks the pages, in the sandbox image
```

`npm run lint`, `npm run typecheck` and `npm run build` run in CI. Settings are in
`.env.example`.

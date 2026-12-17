# Software Factory AI

Read [PROJECT_SPEC.md](PROJECT_SPEC.md) before any task; §20 has the working rules. Decisions made
since are in `docs/adr/`, and they win where they differ from the spec.

**Current milestone: M0 done, M1 not started.** Do not build later milestones early.

## Commands

- `make check`: lint, types and tests. Needs `make up`. Run it before saying something is done.
- `make schemas`: after any change in `packages/schemas`.
- `make demo`: end-to-end check of M0. Needs `make api` running.
- Python tools run through `.tools/bin/uv run`; `uv` is not installed globally.

## Rules that are easy to break

- **Gemini quota is tiny.** Never call `small`, `medium` or `frontier` from tests or loops. Use
  `classifier` (local, free) to try things, and ask before a run that makes many calls.
- Ask LiteLLM for a tier, never for a provider's model name.
- **Never build or run Medusa's Enterprise packages** (`modules/rbac`, `modules/audit`,
  `providers/auth-oidc`), nor `@medusajs/medusa` as a whole, which includes them. See ADR 1.
- Never show an agent `hidden_tests`, `fix_commit` or `expected.json` from the eval dataset.
- Take `tenant_id` from the token only, and filter every query by it.
- `.env` holds secrets: never print it, commit it or mount it in a sandbox.
- The laptop has 15 GB of RAM and no GPU. Stop the stack before heavy Medusa builds.

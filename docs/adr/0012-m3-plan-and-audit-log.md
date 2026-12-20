# 12. M3 in slices, starting with a hash-chained audit log

Date: 2026-12-20 · Status: accepted

## Context

M3 (spec §19) adds the Orchestrator (Temporal, §9), the QA Agent (§7.6) on a preview, A2A
for both agents (§10), three MCP servers (§7.7) and the audit log (§7.10). Its "done when":
Dev → QA fails → Dev → QA passes → PR ready, as one trace, and QA catches injected bugs.
That is too much for one change, and §20 asks for small changes with one concern each.

## Decision

M3 is built in this order. Each slice is one commit, passes `make check`, and updates
`docs/status.md`:

1. **Audit log** (this ADR). Every later slice writes to it.
2. **Orchestrator**: Temporal's dev server in Compose, one workflow per Work Item for §9,
   with the Developer as an activity (in process at first). `POST /workitems/{id}/confirm`
   starts it; `sfai-dev-run` stops driving states.
3. **Preview**: a Compose service per branch from a per-repository preview config.
4. **QA Agent**: its own sandbox and prompt; writes tests under the repository's test paths
   only; runs them, the suite and Playwright MCP on the preview; returns the §10 report.
   Its eval: on `whiteboard-v1`, QA must fail the starting tree of each task and pass the
   reference solution.
5. **A2A**: the Developer and QA as A2A servers with Agent Cards; the workflow calls them.
6. **MCP servers**: `workitems`, `code-search` (the Expander's retrieval), `docs`.
7. **The "done when" demo**, which needs real model calls: the owner's OK first.

### The audit log

- Table `audit_events`, one row per event, as `AuditEvent` in `packages/schemas`.
- **One chain per tenant.** A tenant's chain can be checked, exported or handed over without
  reading another tenant's rows, and tenants never wait on each other's lock.
- `hash = sha256(canonical JSON of tenant, actor, action, target, payload, trace id, time and
  prev_hash)`. Canonical: sorted keys, no spaces, UTF-8. The first event of a tenant has
  `prev_hash` = 64 zeros. The payload is stored as it was hashed (normalised through the
  same JSON), so a check recomputes exactly.
- Appends take a transaction-scoped advisory lock on the tenant, read the last hash and
  insert in the same transaction as the change they record: an event exists if and only if
  the change was committed.
- **Append-only in the database**: triggers refuse `UPDATE`, `DELETE` and `TRUNCATE` on the
  table, whatever the code does. Migrations can still drop the triggers; that is a human act
  and visible in Git.
- `sfai-audit-verify` (`make audit-verify`) walks each tenant's chain and reports the first
  broken link.
- Events now: `workitem.created` (user), `workitem.state_changed` and `developer.run_finished`
  (agent), `pr.opened` (agent). Later slices add theirs.

## Consequences

- The chain shows tampering by anyone who can write SQL but cannot recompute every later
  hash in a tenant's chain. Someone with full database access can rewrite a whole chain;
  anchoring the latest hash outside the database (for example in the PR or a signed log) is
  left for M5.
- Every writer serialises on its tenant's lock for the length of its transaction: keep the
  transactions that append short.
- The one database role can still drop the triggers. A separate role without `UPDATE` and
  `DELETE` on the table comes with M5's hardening.

# 13. The Orchestrator: one Temporal workflow per Work Item

Date: 2026-12-20 · Status: accepted (M3 slice 2 of ADR 12)

## Context

Until now `sfai-dev-run` moved a Work Item's states itself. Spec §7.4 wants a Temporal
workflow per Work Item that owns the state machine (§9), triage, the iteration and budget
caps, and the calls to the agents. The laptop has 15 GB of RAM and runs everything else.

## Decision

- **Temporal's single-binary dev server** (`temporal server start-dev`) in Compose, history
  in SQLite on a volume, namespace `sfai`, capped at 1 CPU and 512 MB. A production
  deployment (Postgres-backed, in Kubernetes) is M5's.
- **`orchestrator/` (`sfai-orchestrator`)** holds the workflow and its activities. The
  workflow only decides; `move`, `triage`, `run_developer` and `mark_pr_ready` do the work.
  Every activity reads the Work Item by id *and* tenant (the tenant came from the token
  when the client confirmed).
- **The contract lives in `packages/schemas`** (`orchestration.py`): workflow and queue
  names, `WorkflowInput`, the signal names, `HumanAction`, `QAReport`, and `TRANSITIONS`, the
  §9 table every state change is checked against (`sfai_api.states.change_state`). The API
  starts and signals workflows by name, so it carries no workflow code.
- **The API**: `POST /workitems/{id}/confirm` (client) moves a draft to `spec_confirmed` and
  starts the workflow; confirming again is safe and starts it if the first try could not
  reach Temporal. `approve-scope` (factory_dev) and `cancel` (client or factory_dev) signal
  it. Each is audited with the person who did it.
- **The flow**: triage → (feature and L: wait for scope approval) → developing →
  `run_developer` → `qa` on green tests, else `escalated` or `failed` → the QA verdict →
  on fail, back to the Developer with the report while iterations < N (3) and budget
  remains, else `escalated` → on pass, the PR is marked ready → `pr_ready` → changes
  requested go back to the Developer under the same caps → merged → accepted → done.
- **Until the QA Agent exists (slice 4)** the verdict is a signal, which a factory_dev sends
  with `sfai-orchestrator qa`. Merges and acceptance are signals too, until a GitHub webhook
  and the portal (M4) send them.
- **The Developer runs in process**, in the worker's thread pool, through
  `sfai_developer.service` (shared with `sfai-dev-run`). One run at a time. It is never
  retried by Temporal: a run costs money; the cascade already retries inside it. A2A
  replaces the in-process call in slice 5.
- **Later iterations continue the branch**: the run checks out `ai/<id>` with the previous
  iteration's commits, and the prompt gets QA's report fenced as data.
- **Marking ready** is a new Git proxy endpoint (`POST /pull-requests/ready`), admin only,
  for `ai/<uuid>` branches only, through GitHub's GraphQL `markPullRequestReadyForReview`.
  The proxy still has no way to merge.
- `sfai-dev-run` stays for manual runs, and only on Work Items no workflow drives:
  `draft`, `escalated` or `failed`.

## Consequences

- `make up` starts Temporal too; `make orchestrator` runs the worker; the workflow tests need
  the dev server (CI starts one with `docker run`).
- Cancelling stops the workflow at its next step; a Developer run in progress finishes
  first (it has no cancellation hook yet).
- Human waits (scope approval, QA by hand, review, acceptance) have no timers or reminders
  yet (spec §7.4 wants them).
- Triage calls the local Classifier on the Spec alone, without the Expander's context: it is
  fast and free; the Developer classifies again with context when it runs.
- Spans of the activities join the Work Item's trace (ADR 5); the workflow itself is not
  traced, only its activities.

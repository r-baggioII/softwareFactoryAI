# Orchestrator

One Temporal workflow per Work Item: the state machine of spec §9 (ADR 13). The workflow only
decides; its activities do the work, each one filtered by the Work Item's tenant:

| Activity | What it does |
| --- | --- |
| `move` | Changes the state, checked against `sfai_schemas.TRANSITIONS`, with an audit event |
| `triage` | Classifies the Spec, sets the budget by complexity (S $2, M $8, L $25) |
| `run_qa` | One QA Agent run on the preview (ADR 15), over A2A; shares the one sandbox slot with the Developer |
| `run_developer` | One Developer run over A2A (books and records it with `sfai_developer.service`), with QA's report on later iterations; never retried |
| `mark_pr_ready` | Takes the PR out of draft through the Git proxy, after QA passes |
| `deploy_preview` | Serves the branch in a hardened container on the internal preview network (ADR 14) |
| `remove_preview` | Removes it when the workflow ends |
| `inject_fault` | Demo only (ADR 18): undoes the Developer's first code change, keeping its tests |

```bash
make up            # Temporal's dev server is in Compose: gRPC 17233, UI http://localhost:18233
make agents        # the Developer and QA Agents' A2A servers (ADR 16): 18110, 18111
make orchestrator  # the worker
```

The agents are A2A servers, and the worker is their only client. `SFAI_A2A_TOKEN` (in
`.env`, from `scripts/bootstrap-env.sh`) authenticates it. Their Agent Cards are at
`http://127.0.0.1:18110/.well-known/agent-card.json` and `:18111`. The worker refuses an
agent whose card lacks the skill or whose schemas differ from its own.

A preview is at `http://<work item id, 32 hex>.preview.localhost:18090` (the Work Item's
`preview_url`), through the `preview-proxy` gateway.

`POST /workitems/{id}/confirm` starts a workflow; `approve-scope` and `cancel` signal it.
The QA Agent gives the verdict. Until the portal (M4) exists, a factory_dev sends the other
signals by hand (and the QA verdict too, for a workflow started with `qa="human"`):

```bash
.tools/bin/uv run sfai-orchestrator qa <workitem-id> fail --failure "the badge says 0"
.tools/bin/uv run sfai-orchestrator qa <workitem-id> pass
.tools/bin/uv run sfai-orchestrator request-changes <workitem-id> --note "..."
.tools/bin/uv run sfai-orchestrator merged <workitem-id>
.tools/bin/uv run sfai-orchestrator accept <workitem-id>
```

Tests: the workflow runs on the Compose Temporal server with fake activities; the
activities run on the test database with a fake Developer, Classifier and Git proxy; the
A2A clients run against the agents' real skills and cards with fake runs.

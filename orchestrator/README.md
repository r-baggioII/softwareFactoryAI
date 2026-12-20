# Orchestrator

One Temporal workflow per Work Item: the state machine of spec §9 (ADR 13). The workflow only
decides; its activities do the work, each one filtered by the Work Item's tenant:

| Activity | What it does |
| --- | --- |
| `move` | Changes the state, checked against `sfai_schemas.TRANSITIONS`, with an audit event |
| `triage` | Classifies the Spec, sets the budget by complexity (S $2, M $8, L $25) |
| `run_developer` | One Developer run (`sfai_developer.service`), with QA's report on later iterations; never retried |
| `mark_pr_ready` | Takes the PR out of draft through the Git proxy, after QA passes |

```bash
make up            # Temporal's dev server is in Compose: gRPC 17233, UI http://localhost:18233
make orchestrator  # the worker
```

`POST /workitems/{id}/confirm` starts a workflow; `approve-scope` and `cancel` signal it.
Until the QA Agent (M3 slice 4) and the portal (M4) exist, a factory_dev sends the other
signals by hand:

```bash
.tools/bin/uv run sfai-orchestrator qa <workitem-id> fail --failure "the badge says 0"
.tools/bin/uv run sfai-orchestrator qa <workitem-id> pass
.tools/bin/uv run sfai-orchestrator request-changes <workitem-id> --note "..."
.tools/bin/uv run sfai-orchestrator merged <workitem-id>
.tools/bin/uv run sfai-orchestrator accept <workitem-id>
```

Tests: the workflow runs on the Compose Temporal server with fake activities; the
activities run on the test database with a fake Developer, Classifier and Git proxy.

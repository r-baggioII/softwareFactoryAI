# Developer Agent

Runs one Work Item: a sandbox container, OpenCode inside it, the repo's tests, a push to
`ai/<workitem-id>` through the Git proxy and a draft PR. M1 has the executor and the
verification step; the Expander and the Classifier come in M2. Design: [ADR 8](../../docs/adr/0008-developer-runner-and-git-proxy.md).

```bash
make up sandbox-image
.tools/bin/uv run sfai-dev-run <workitem-id> --tier small --base-branch main
```

The command moves the Work Item to `developing`, records the run in `agent_runs`, and
ends in `qa` (pushed and tests green), `escalated` (anything else) or `failed` (an error).
It calls Gemini many times: see the quota rules in `CLAUDE.md`.

| Module | Role |
| --- | --- |
| `run.py` | The run, step by step, and its cleanup |
| `sandbox.py` | Docker container with the hardening flags |
| `opencode.py` | Client for `opencode serve` |
| `llm_keys.py` | Per-run LiteLLM virtual keys |
| `git_proxy.py` | Client for the Git proxy's admin API |
| `prompt.py`, `pr.py` | The task text and the PR text |
| `testing.py` | Runs Playwright and reads its JSON report |

Tests use fakes for the sandbox, OpenCode and the gateways: `make test`.

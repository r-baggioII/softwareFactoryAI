# Developer Agent

Runs one Work Item (spec §7.5):

1. **Expander**: indexes the repo (tree-sitter chunks, local embeddings in pgvector) and ranks
   the files to read, by meaning, by exact text and by symbol name.
2. **Classifier**: a small local model plus deterministic risk rules pick the model tier
   and whether a human must review.
3. **Executor**: OpenCode in a sandbox container, with the context in its prompt.
4. **Verification**: the repository's test command, read through its JUnit XML report
   (ADR 11). If tests fail, the **cascade** tries once more on the next tier from a clean
   tree.
5. A push to `ai/<workitem-id>` through the Git proxy and a draft PR.

Design: [ADR 8](../../docs/adr/0008-developer-runner-and-git-proxy.md) (sandbox, Git proxy) and
[ADR 9](../../docs/adr/0009-developer-pipeline-expander-classifier-cascade.md) (pipeline, evals).

```bash
make up classifier-up sandbox-image
.tools/bin/uv run sfai-dev-run <workitem-id> --base-branch main            # the Classifier picks the tier
.tools/bin/uv run sfai-dev-run <workitem-id> --baseline --tier small       # plain OpenCode
```

The command moves the Work Item to `developing`, records the run in `agent_runs`, and
ends in `qa` (pushed and tests green), `escalated` (anything else) or `failed` (an error).
It calls Gemini many times: see the quota rules in `CLAUDE.md`.

The Orchestrator does not run it in process: `make developer-agent` serves it as an A2A
server (`agent_server.py`, skill `develop`, port 18110; ADR 16). `sfai-dev-run` and the
evals still run it in process. A booked run gets the MCP servers `workitems`,
`code-search` and `docs` (ADR 17) with a token for that run.

| Module | Role |
| --- | --- |
| `run.py` | The run, step by step, the cascade, and its cleanup |
| `expander/` | Chunker, code index (pgvector), embeddings client, retrieval and context pack |
| `classifier.py`, `risk_rules.py` | Complexity and risk; the rules can only raise a risk |
| `sandbox.py` | Docker container with the hardening flags |
| `opencode.py` | Client for `opencode serve` |
| `llm_keys.py` | Per-run LiteLLM virtual keys |
| `git_proxy.py` | Client for the Git proxy's admin API |
| `prompt.py`, `pr.py` | The task text and the PR text |
| `testing.py` | Runs the repository's test command and reads its JUnit XML report (ADR 11) |

Tests use fakes for the sandbox, OpenCode and the gateways: `make test`.

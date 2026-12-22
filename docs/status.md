# Project status

Last updated 2026-12-22: M4 done (ADR 23). M5 in progress (plan: ADR 24): parts 1–2, the
cluster's base and the gateways in it, are built (ADR 25, 26).
Read this with [PROJECT_SPEC.md](../PROJECT_SPEC.md) and the [ADRs](adr/), which win where
they differ from the spec.

## Where the project is

| Milestone | State |
| --- | --- |
| M0 Foundations | Done |
| M1 Walking skeleton | Done: 2 draft PRs with green tests out of 5 Specs (ADR 8) |
| M2 Developer pipeline and evals | Done: see the results below and ADR 9 |
| M3 Orchestrator, QA Agent, MCP | Done: Dev → QA fails → Dev → QA passes → PR ready in one trace (`make demo-m3`, ADR 18) |
| M4 Portal and voice | Done: a recorded call → a confirmed Spec → PR #5 ready, in one trace (`make demo-m4`, ADR 23) |
| M5 Kubernetes and hardening | In progress, in parts (ADR 24): 1–2 done (the cluster's base, the gateways); 3. sandboxes next |
| M6 Autonomy | Not started |

## What exists

### Platform (`docker-compose.yml`, project `sfai`)

| Service | Role | Port on the host |
| --- | --- | --- |
| `postgres` (pgvector, pg17) | API data, LiteLLM, Langfuse metadata, code index | 15432 |
| `langfuse-web`, `-worker`, `clickhouse`, `redis`, `minio` | Traces | 13000 (UI) |
| `litellm` | The only way to a model: tiers, per-run keys, budgets | 14000 |
| `git-proxy` | The only holder of the GitHub token | 18081 |
| `temporal` | The Orchestrator's workflow engine (dev server, SQLite) | 17233, 18233 (UI) |
| `preview-proxy` | The one way into previews of agent branches (ADR 14) | 18090 |
| `mcp` | The MCP servers `workitems`, `code-search`, `docs` (ADR 17) | 18083 |
| `keycloak` | Sign-in: realm `sfai`, roles, the tenant claim (ADR 20) | 18180 |
| `livekit` | Voice calls (ADR 22), host network on 127.0.0.1 | 17880–17882 |
| `classifier`, `embedder` (profile `classifier`) | Local llama.cpp models | 18080, 18082 |

Networks: `default`, `sandbox` (Docker name `sfai_sandbox`) and `preview` (`sfai_preview`),
both internal: no internet. Sandboxes join `sandbox`, where only `litellm` and `git-proxy`
are; previews join `preview`, where only `preview-proxy` is. The API runs on the
host (`make api`, port 18000), not in Compose, and so does the Orchestrator's worker
(`make orchestrator`).

### Code

| Path | What it is |
| --- | --- |
| `packages/schemas` | Pydantic contracts (Spec, WorkItem, Classification, ContextPack, DeveloperResult, AgentRun, AuditEvent, TestConfig); TS types are generated (`make schemas`) |
| `apps/api` | FastAPI: Work Items per tenant, dev JWTs until Keycloak (ADR 2), OTel, Alembic migrations 0001–0007, hash-chained audit log (`audit.py`, ADR 12) |
| `platform/git-proxy` | Git smart HTTP over bare mirrors; pre-receive hook allows only `ai/<id>` and no blocked paths (`rules.yaml`); opens draft PRs; cannot merge |
| `platform/litellm` | `config.yaml` (tiers, ADR 10), `ci.yaml` (local models only, for the CI evals) |
| `platform/sandbox-images/whiteboard` | Playwright image + OpenCode + the target's test deps; user 1001 |
| `agents/developer` | The Developer Agent: Expander, Classifier, risk rules, OpenCode driver, cascade, tests, push, PR; `service.py` books a run; CLI `sfai-dev-run` for manual runs |
| `agents/qa` | The QA Agent (ADR 15): own sandbox, tests per criterion, Playwright MCP on the preview, runner-decided verdict |
| `orchestrator` | One Temporal workflow per Work Item (§9, ADR 13): triage, Developer runs, QA verdict, caps, PR ready; worker and signal CLI `sfai-orchestrator` |
| `evals` | Dataset `whiteboard-v1` (24 tasks), its validator, the three evals, reports |
| `scripts` | `bootstrap-env.sh`, model downloads, M0/M1 demos, M1 Specs |

### The Developer Agent, end to end

1. The Orchestrator's workflow (or `sfai-dev-run` for a manual run) books the run and moves
   the Work Item to `developing`.
2. The Git proxy registers the run: a token for one repo and branch `ai/<id>`.
3. The Expander indexes the base branch (tree-sitter chunks, local embeddings, pgvector) and
   ranks files by meaning, exact text and symbol names: a context pack of ≤6k tokens.
4. The Classifier (local Qwen3.5-2B, JSON schema) gives complexity and risk; deterministic
   rules raise the risk for auth, access control, security, payments, data model, CI/infra.
   Complexity picks the tier; high risk means human review.
5. A per-run LiteLLM key (only the planned tiers, the Work Item's budget, an expiry).
6. A hardened container (read-only, no capabilities, CPU/memory caps, internal network)
   clones through the proxy and runs `opencode serve`, driven over HTTP from the host.
7. The repo's tests run: the repository's `test_command`, then its JUnit XML report at
   `test_report` (both in `repositories`, ADR 11; any framework that writes JUnit works).
   First, the base branch's files under `test_paths` that the agent changed or deleted are
   put back: the agent may add tests, not rewrite the existing ones.
   If they fail, the cascade resets the tree and tries once more on the next tier, with the
   failing tests in the prompt.
8. Commit, push through the proxy, draft PR with the Spec, summary, tests, classification,
   attempts, cost and trace link. Everything is revoked and removed at the end.
9. The Work Item ends in `qa` (pushed, green), `escalated` or `failed`; `agent_runs` keeps
   the record, and the audit log gets the state changes, the run's outcome and the PR. All
   spans join the Work Item's trace in Langfuse (ADR 5).

Eval runs use the same Developer with `local_repo`: the code goes in as a git bundle, the
change comes back as a patch, nothing is pushed. They run the tests with the same command
and JUnit parser: `tests:` in the dataset's `dataset.yaml` mirrors the repository's row.

## Models (ADR 3, 4, 9, 10)

| Tier | Serves | Backup |
| --- | --- | --- |
| `small` | Gemini 3.5 Flash Lite (free tier) | NVIDIA NIM Nemotron 3.5 Super |
| `medium` | Qwen4-35B-A3B on the owner's GPU (ZeroTier, `REMOTE_LLM_URL`) | same model on NIM |
| `frontier` | NIM Kimi K3.1 Pro | NIM Nemotron 3 Ultra |
| `classifier` | local Qwen3.5-2B | Groq (free, 8k tokens/min) |
| `embedding` | local Qwen3-Embedding-0.6B | none |

`.env` names (never print or commit the values): `GEMINI_API_KEY`, `GROQ_API_KEY`,
`NVIDIA_NIM_API_KEY`, `SFAI_GITHUB_TOKEN` (fine-grained, whiteabord only, contents + PRs),
`REMOTE_LLM_URL`/`REMOTE_LLM_API_KEY`, plus the generated ones from `bootstrap-env.sh`.

## Target application (ADR 7)

`r-baggioII/whiteabord`, the owner's repo. `main` is protected (PR and the `web` check
required, no force push). Its tests run with Playwright's JUnit reporter (command in
`sfai_api.dev.WHITEABORD_TESTS`, report at `test-results/junit.xml`, ADR 11); the names it
gives are those of `expected.json`. Open there:

- PR #1 `add-test-suite`, the Playwright suite the factory relies on, is merged: runs start
  from `main`, the repository's default branch (`make seed` sets it on the demo row).
- PRs #2 and #3: M1's draft PRs. #2 passes the tests but does not meet its Spec (it never
  shows the count): the kind of miss the QA Agent of M3 must catch.

## Eval results

| Eval | Result | Report |
| --- | --- | --- |
| Expander, 24 tasks | recall@1 0.60, @3 0.83, @5 0.92 | `evals/reports/expander-whiteboard-v1.md` |
| Classifier, 24 tasks | complexity 0.83–0.88, risk 0.92, high-risk recall 1.0, no under-estimation | `evals/reports/classifier-whiteboard-v1.md` |
| Developer, baseline vs. pipeline (Qwen4 as `small`, 24 tasks each) | both 24/24 resolved; pipeline uses ~10 % fewer input tokens, same time | `evals/reports/developer-whiteboard-v1.md` |

The comparison ran both modes on the owner's Qwen4 with the pipeline capped at `small`, so
it measures the Expander only. Every task was resolved in both modes: the dataset is too
easy for this model to show a difference in resolve rate. Details in ADR 9.

CI (`.github/workflows/ci.yml`) runs lint, types, tests, the schema check, the Compose check,
and the Expander and Classifier evals on local models (gates: recall@3 ≥ 0.75, high-risk
recall 1.0).

## Known issues and loose ends

- The first index of a repo takes ~30 minutes (CPU embeddings, ~150–200 tokens/s). Later
  commits re-embed only changed chunks.
- The `embedder` container restarted once during indexing for no clear reason; the client
  retries and vectors are stored per batch, so no work is lost.
- The Expander ranks generic files (`index.html`, `README.md`) too high on some tasks.
- Costs of free models are recorded as 0; compare tiers by tokens.
- LiteLLM sends `small` to NIM after about 2 Gemini requests a minute, not the 5 set as
  `rpm` (ADR 10).
- The NIM free tier is uneven (overloaded, slow first answers); its quotas are unknown.
- Spec §15 wants eval results stored in Langfuse datasets: they are files in
  `evals/reports/` for now.
- The dataset is small, lopsided (22 of 24 tasks are complexity S; the labels are ours) and
  too easy: plain OpenCode on Qwen4 resolves all of it. M3+ needs harder tasks to measure
  the pipeline, the Classifier's routing and the cascade.
- The owner's GPU server is one machine: it went down once during the comparison. ADR 10
  gives `medium` a NIM fallback for that.
- The sandbox image is still one for the whole platform (`SFAI_SANDBOX_IMAGE`, the
  whiteabord image with Node and Playwright): a repository with another toolchain needs its
  own image, which nothing picks per repository yet. The runner also still links the image's
  `node_modules` when the image has one.
- Repositories other than whiteabord need `test_command` and `test_report` set by hand (no
  API for repositories yet). The dev database's old `r-baggioII/medusa` row got the default
  report path, which `yarn test` does not write.
- Lint and type checks are not run yet (spec §7.5); ADR 11 leaves room for more commands.
- The audit chain can be rewritten whole by someone with full database access, and the one
  database role can drop the triggers: anchoring the head hash elsewhere and a separate role
  come with M5 (ADR 12). The events `sfai-dev-run` writes have no automated test (it needs
  the database and a Developer run); the audit functions themselves are tested.
- The MCP servers search the latest commit the Expander indexed for the tenant; a
  repository no run has indexed has no code search yet. Tool descriptions are not pinned by
  hash and the Voice Agent is not in the tool table: both wait for agentgateway and M4.
- A2A tasks live in the agent servers' memory: restarting one ends its runs in progress as
  errors. Agents cannot ask the client a question yet (`input-required`, spec §5 step 9),
  and tasks cannot be cancelled (ADR 16). The A2A spans now join the Work Item's trace (seen
  live in M4's demo).
- The Orchestrator cannot interrupt a Developer run in progress (a cancel waits for it), and
  its human waits have no timers or reminders yet (spec §7.4). The workflow is tested on the
  dev server with fake activities; no end-to-end run with a real Developer yet (slice 7).
- After pulling, rebuild the images (`docker compose up -d --build git-proxy mcp`): the
  Git proxy has mark-ready, archive and file endpoints, and `mcp` is new. Run
  `scripts/bootstrap-env.sh` for `SFAI_A2A_TOKEN` and `SFAI_MCP_TOKEN_SECRET`.
- The QA eval has run on 2 of 24 tasks (wb-001, wb-002 with Qwen4: 4 of 4 verdicts right,
  both bugs caught with the right cause, no false alarm; `evals/reports/qa-whiteboard-v1.md`).
  That is a smoke test, not yet a measure of the agent.
- A preview is one container: a target that needs a database or other services for its
  preview needs a Compose project per preview (ADR 14). The real-preview test skips where
  the sandbox image is missing, as in CI.

## M3 (spec §19): the slices of ADR 12

1. **Audit log: done.** Table `audit_events`, one hash chain per tenant, appended in the same
   transaction as the change it records; triggers refuse `UPDATE`, `DELETE`, `TRUNCATE`.
   Events: `workitem.created`, `workitem.state_changed`, `developer.run_finished`,
   `pr.opened`. Read them at `GET /workitems/{id}/audit`; check every chain with
   `make audit-verify`.
2. **Orchestrator: done (ADR 13).** Temporal dev server in Compose; `make orchestrator` runs
   the worker. `POST /workitems/{id}/confirm` starts a workflow per Work Item: triage (local
   Classifier, budget by complexity, scope approval for large features), Developer runs in
   process, the QA verdict, back to the Developer with QA's report within 3 iterations and
   the budget, PR marked ready through the Git proxy, then merged → accepted → done.
   `approve-scope` and `cancel` are API calls; the QA verdict, change requests, merges and
   acceptance are `sfai-orchestrator` signals a factory_dev sends until slice 4 and M4.
3. **Previews: done (ADR 14).** After a green Developer run the workflow serves the branch
   in a hardened container on the internal `sfai_preview` network (code from the Git
   proxy's `GET /archive`, mounted read-only); reviewers open
   `http://<id hex>.preview.localhost:18090` through `preview-proxy`. Per repository:
   `preview_command` (whiteabord: the platform's static server on `web/`). Removed when the
   workflow ends.
4. **QA Agent: done (ADR 15).** Decided with the owner: the same LiteLLM tiers as the
   Developer (the one triage gave), and never at the same time as a Developer run (one
   sandbox slot per worker). Its own sandbox joins the preview network; Playwright MCP
   (in the image, limited to the preview's origin) checks the preview; QA writes tests in
   new files only, and the runner undoes anything else, runs the suite and decides the
   verdict. QA's tests are pushed to the branch, and the Developer may not edit them later.
   No verdict (no report, timeout, no budget) escalates. `make eval-qa` (real models):
   fail each task's buggy tree, pass its fix.
5. **A2A: done (ADR 16).** The Developer and QA Agents are A2A servers (`a2a-sdk` 1.4.1,
   JSON-RPC; `make agents`, on 127.0.0.1:18110 and :18111), each with an Agent Card that
   publishes its skill (`develop`, `judge`), a bearer scheme and the JSON Schemas of its
   input and output. The worker's activities still book and record each run, and call the
   agent over A2A in between: JSON as text, polling `GetTask`, a Temporal heartbeat per
   poll, W3C trace context in the message. The client refuses an agent whose card or
   schemas differ from its own. Auth is one token (`SFAI_A2A_TOKEN`) until agentgateway
   (M5).
6. **MCP servers: done (ADR 17).** `workitems`, `code-search` and `docs` in one Compose
   service (`mcp`), on the sandbox network. Each agent run gets a token signed by the
   runner; it names the run, Work Item, tenant, repository and agent, and stops working
   when the run is recorded finished. Each agent sees only its tools (`MCP_TOOLS`: QA gets
   no `docs` and no related Work Items), every call is audited (`mcp.call`) and traced.
   Code search uses the Expander's index; `read_file` reads through a new Git proxy
   endpoint; agents' notes are at `GET /workitems/{id}/notes`. Checked live: OpenCode in a
   sandbox connects to all three.
7. **The "done when" demo: passed (ADR 18).** `make demo-m3` creates and confirms
   a Work Item through the API (the board search Spec, `scripts/m3-demo/spec.json`), with
   both agents on `medium` (Qwen4) and the demo's fault injection: after the first green
   Developer run the platform undoes its code changes, keeping its tests, so QA must catch
   it and the Developer must fix it with QA's report. It follows the Work Item to
   `pr_ready` and prints the trace, cost, PR and audit log. `--check` starts and checks
   everything without models. Running it calls models and opens a draft PR on whiteabord:
   ask the owner first.

   **The run of 2026-12-20** (Work Item `41735c9e`, 17 minutes, $0 on Qwen4):

   | Step | What happened |
   | --- | --- |
   | Triage | M, low risk, `medium`, $8 budget |
   | Developer 1 | 4 minutes, tests green (39), draft [PR #4](https://github.com/r-baggioII/whiteabord/pull/4) |
   | Fault | The platform undid `web/index.html`, `web/js/shell.js`, `web/css/styles.css` |
   | QA 1 | Fail: all four criteria, with browser evidence on the preview ("no #board-search anywhere") and the cause (the input and the filter are gone); its 4 new tests and the Developer's 4 fail |
   | Developer 2 | 1 minute with QA's report: the feature back, 43 tests green; QA's test file untouched |
   | QA 2 | Pass: 50 tests green, each criterion seen working on the preview |
   | End | PR #4 marked ready for review; not merged |

   One Langfuse trace holds the whole run: 182 spans, 64 model calls through LiteLLM. The
   A2A spans were in traces of their own; fixed after the run (the call now joins the Work
   Item's trace, tested, not yet seen live). The audit chain checks out (31 events). The
   agents made 2 MCP calls (QA: `get_spec`, a `read_file` of a missing file) and left no
   notes: the tools are there, the agents barely use them.

## M4 (spec §19): the parts of ADR 19

1. **Intake in text: built.** A conversation becomes a confirmed Spec in two steps with one
   model (`SFAI_INTAKE_TIER`, `medium`): the agent asks until it can write the request in a
   few paragraphs; a structured-output call turns them into the Spec's other fields
   (`description` is the paragraphs word for word). Checks are deterministic (the schema and
   a few limits). The platform reads the summary and the criteria back; the client's "yes"
   creates the Work Item in the session's trace and confirms it, so the M3 flow takes over.
   `/intake/sessions` in the API, `make intake` in a terminal. Tried on Qwen4: 4 conversations
   (a feature, a bug, a vague aesthetic change) reached faithful proposals in 3–4 turns, at
   3–23 s a turn; three prompt fixes followed (ADR 19, "First conversations"). None was
   confirmed: the confirm path is tested with fakes.
2. **Simulated-client eval: done.** `make eval-intake` (real model calls: ask first). On
   Qwen4, 24/24 tasks reached a confirmed Spec in 5.5 turns, covering 95 % of the original
   criteria; 1 misunderstanding (wb-017), 2 details never asked for. The Spec type was
   wrong in 4 tasks until a writer fix, checked on their saved summaries.
3. **Keycloak: done (ADR 20).** Realm `sfai` in Compose: roles `client_requester`,
   `client_admin`, `factory_dev`; clients `sfai-portal` (PKCE) and `sfai-dev-cli` (local
   password grant); users `cliente` and `dev` (password in `.env`). Tokens carry `tenant_id`
   (a user attribute only an admin can edit) and `roles`. The API checks them against the
   realm's keys; dev tokens still work, and production refuses them.
   `make token ARGS=--keycloak` prints a real one.
4. **Portal: done (ADR 21).** `apps/web` (Next.js 16, Tailwind, in Spanish) on
   `localhost:13100`, signing in through Keycloak (PKCE): the Work Items list; the detail
   with its timeline live over SSE, Spec, PR, preview, what each agent did with QA's
   evidence, notes, cost, and confirm, cancel or approve; the intake chat; the factory's
   inbox; the trace for `factory_dev` only. The API adds CORS, `/runs`, `/events` and
   `/repositories`. `make web`; `make web-e2e` signs in for real and walks the pages
   (passes).
5. **Voice: done (ADR 22).** LiveKit in Compose; `POST /voice/sessions` opens an intake
   session and a room whose token dispatches the worker (`make voice`, LiveKit Agents
   1.9.6) with a per-call token for that session only. The worker transcribes with Cartesia
   Ink, sends each turn to the intake and speaks the reply with Cartesia Sonic ("Ximena");
   turn handling is local (VAD, 1.2 s of silence), never LiveKit Cloud. The portal's
   "Hablar" page calls from the browser. A real call with the simulated caller
   (`sfai-voice-caller`) on Qwen4 reached a faithful proposal in 3 spoken turns.
6. **The demo: passed (ADR 23).** `make demo-m4` starts the API, the agents, the
   Orchestrator's worker and the voice worker, signs in as `cliente` through Keycloak, and
   has the simulated caller say `scripts/m4-demo/lines.txt` (a sort order for the board
   list), recorded as a stereo WAV. The run of 2026-12-22 (the second; the first lost the
   caller's "sí" in speech-to-text): a 4-minute call, 5 turns, a confirmed Spec with 4
   criteria; the Developer in 6 minutes, QA passed in 4 with evidence in Spanish;
   [PR #5](https://github.com/r-baggioII/whiteabord/pull/5) ready, not merged; one trace
   with the call and the A2A spans; $0 on Qwen4. Spanish speech-to-text (`ink-whisper`)
   still loses words. Running it uses Cartesia credits, models and a draft PR on whiteabord:
   ask the owner first.

## M5 (spec §19): the parts of ADR 24

The cluster is local: k3d on this laptop. Agents, sandboxes, gateways, voice and previews go
into it; Postgres, Redis, Langfuse, Keycloak, Temporal and the local models stay in Compose.

1. **The cluster's base: done (ADR 25).** `make cluster` downloads k3d, kubectl and Helm
   (pinned, checked by hash) and creates the k3d cluster `sfai`: one k3s 1.37.4 node, 9 GB,
   6 CPUs, API on 127.0.0.1:16443, kubeconfig in `.work/kubeconfig`. The node joins
   Compose's network `sfai_default`, now created by `make up` so `docker compose down` keeps
   it. Chart `deploy/charts/cluster-base`: the namespaces of spec §14 plus
   `sandboxes-<tenant id>` and `external`, all with Pod Security `restricted` and default-deny
   NetworkPolicies (DNS apart); Compose services as Services in `external` with the
   containers' IPs (`make cluster-sync` after a container is recreated), reachable only from
   the namespaces listed for each; internet egress for `gateways` only.
   `make cluster-check` proves it with throwaway pods (21 checks, passed).
2. **The gateways: done (ADR 26).** `make cluster-gateways` builds and imports the images
   and deploys chart `deploy/charts/gateways`: LiteLLM, the Git proxy and MCP in `gateways`,
   each `restricted` with a read-only root, their Secrets written from `.env` (nothing
   printed), Compose's names as ExternalName Services so configuration is unchanged. The Git
   proxy now serves git on 8080 and admin on 8081 when `SFAI_GIT_PROXY_ADMIN_PORT` is set
   (Compose keeps one port): sandboxes reach LiteLLM, MCP and git only; the platform reaches
   LiteLLM and admin only; internet only for LiteLLM and the Git proxy. `make cluster-check`
   has 32 checks (passed). Checked by hand on local models: LiteLLM answers `classifier` and
   `embedding`; the Git proxy mirrors whiteabord and serves a run's clone. **Not verified:**
   LiteLLM in the cluster reaching the GPU server (`medium`) over ZeroTier: the server was
   off; one `medium` call when it is on settles it. Compose's copies of the three stay for
   the Docker path.
3. **Next: sandboxes** (Agent Sandbox, gVisor, `KubeSandbox`, quotas, Kueue).

## How to work here

- `CLAUDE.md` has the rules that are easy to break: model quotas, tiers not model names,
  hidden eval data, tenant filtering, secrets, the target repo's `main`.
- Start: `make up`, `make classifier-up`, `make migrate`, `make api`, `make agents`,
  `make orchestrator`.
- Before saying something is done: `make check` (needs `make up`).
- Real coding runs cost quota: `make demo-m1`, `make eval-developer` need the owner's OK.
- The owner reads Spanish; the repo's docs and code are in English.
- Milestones end with a commit and push to `main` of this repo (no PRs here).

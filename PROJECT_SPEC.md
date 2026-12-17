# Software Factory AI — Project Specification

> Single source of truth for building this project. Written to be read by Claude Code (and humans) before implementing anything.
> Language: English. Last updated: 2026-12-16.

---

## 1. Overview

**Software Factory AI** is a platform that lets a software factory's clients request changes to their own software by talking to an AI voice agent, and get back a reviewed pull request, without going through account managers or developers for every small change.

End to end:

1. A client logs in to the platform (authenticated and authorized per tenant).
2. From the dashboard, the client starts a voice call with the **Voice Agent** and explains what they need ("I want a new feature" / "I have a problem").
3. The Voice Agent turns the conversation into a written **Spec** (a structured change request). The client reviews and confirms it in the dashboard.
4. The **Orchestrator** creates a **Work Item** and drives it through a state machine.
5. The **Developer Agent** gathers context, classifies the request, and implements it with OpenCode inside an ephemeral sandbox, on a dedicated branch.
6. The **QA Agent** independently verifies the change against the Spec's acceptance criteria, including end-to-end checks on a preview environment.
7. A draft PR is opened; once QA passes it becomes ready for review. A **human developer** of the software factory reviews and decides whether to merge. In a late phase, low-risk changes can be auto-merged by a deterministic policy.
8. Every action by users and agents is traced and recorded in an immutable audit log.

The "client software" used for development and demos is a **fork of an existing open source web application** with a real test suite.

---

## 2. Goals and non-goals

### Goals
- A working, demonstrable pipeline: voice request → confirmed Spec → code change → independent QA → PR.
- Strong AI-engineering practices: evals for every agent, full tracing, cost control, model routing.
- Security by construction: agents run in isolated sandboxes with no secrets, cannot merge, and can only reach the outside world through gateways.
- Kubernetes-native runtime: each agent type is a template; each run is an ephemeral instance.
- Multi-tenant by design (even if the demo has one tenant).

### Non-goals (for now)
- Fine-tuning or self-hosting models.
- Phone (PSTN) calls; voice is browser-based (WebRTC) only.
- Production deployment of the client's software (we only deploy preview environments).
- Billing and payments (only cost metering and display).

---

## 3. Glossary

| Term | Meaning |
| --- | --- |
| **Client** | A user from a customer company of the software factory. Requests changes. |
| **Tenant** | A customer company. Owns one or more repositories. All data is scoped by tenant. |
| **Spec** | The client's request written down in a structured form (type, description, acceptance criteria, out of scope, attachments). Produced by the Voice Agent, confirmed by the client. It is the contract for the Developer and QA agents. |
| **Work Item** | The unit of work tracked by the Orchestrator: one Spec plus its state, budget, branch, PR, traces and history. |
| **Sandbox** | An ephemeral, isolated container (later a Kubernetes Sandbox with gVisor) where an agent runs code for one Work Item. Destroyed afterwards. |
| **Gateway** | A proxy that is the only path for a kind of traffic, where auth, permissions, limits and logging are enforced. Three exist: LLM gateway, MCP gateway, Git proxy. |
| **A2A** | Agent2Agent protocol. Used between the Orchestrator (client) and agents (servers). |
| **MCP** | Model Context Protocol. How agents access tools and context (code search, docs, CI, Playwright…). |
| **Preview environment** | A temporary deployment of the client's app built from the PR branch, used by QA and by the client to accept the change. |
| **Human developer** | A software-factory engineer who reviews PRs and handles escalations. |

---

## 4. Actors and roles

| Role | Who | Can |
| --- | --- | --- |
| `client_requester` | Client user | Start voice calls, confirm/edit Specs, answer agent questions, view own tenant's Work Items, accept previews |
| `client_admin` | Client user | Everything above + manage tenant users, see costs, toggle auto-merge for the tenant (M6) |
| `factory_dev` | Software-factory engineer | Review/merge PRs, approve scope for large features, handle escalations, see all tenants assigned to them |
| `platform_admin` | Platform operator | Manage tenants, repos, budgets, policies |
| Voice Agent | AI | Talk to client, read docs/customer context, write Spec drafts |
| Developer Agent | AI | Read code, run code in sandbox, push to its own branch, open draft PR |
| QA Agent | AI | Read code and diff, run tests in sandbox, run Playwright against preview, report verdict |
| Orchestrator | Service | Drive Work Item state, call agents, enforce budgets/limits/policies, notify |

---

## 5. End-to-end flow

1. Client signs in to the **Portal** (Keycloak OIDC). Token carries `tenant_id` and roles.
2. Client starts a call from the dashboard. The **Voice Agent** (LiveKit) joins the room.
3. Voice Agent interviews the client: what, where, why, how to know it's done, what not to touch. Uses MCP `docs` and `customer-context` to ask informed questions.
4. Voice Agent fills the `Spec` schema via a tool call and reads back a summary before ending the call.
5. The draft Spec appears in the dashboard. Client edits/confirms it. → `POST /workitems/{id}/confirm`.
6. **Orchestrator** workflow starts: triage (bug / small change / feature). If `feature` and classified `L`, wait for `factory_dev` scope approval.
7. Orchestrator requests a **Developer Agent** run via A2A. A dev sandbox is created.
8. Developer Agent pipeline: **Expander** (context) → **Classifier** (complexity + risk → model tier + autonomy) → **Executor** (OpenCode) → run repo tests.
9. If information is missing, the Developer Agent returns A2A state `input-required` with a question → Orchestrator sets `needs_input` → client answers in dashboard → run resumes.
10. On green tests, push to `ai/<workitem-id>` via the **Git proxy**; draft PR is opened.
11. A **preview environment** is deployed from the branch.
12. Orchestrator requests a **QA Agent** run via A2A. QA writes its own tests from the acceptance criteria, runs them + repo tests + Playwright on the preview, returns `pass`/`fail` with evidence.
13. On `fail`: report goes back to the Developer Agent (max N iterations, default 3, and within budget). Exceeded → `escalated` to a `factory_dev`.
14. On `pass`: PR marked ready for review with Spec, summary, QA evidence, preview URL, trace URL, cost.
15. **Human developer** reviews and merges (or requests changes → back to Developer Agent). In M6, the auto-merge policy may merge without a click.
16. Client sees the result and accepts in the dashboard. Work Item → `done`.

---

## 6. Architecture

```
Client (browser)
  │  OIDC login (Keycloak), tenant + roles
  ▼
Portal / Dashboard (Next.js) ◀──────────── SSE status, questions, accept ────────────┐
  │  start call                                                                       │
  ▼                                                                                   │
Voice Agent (LiveKit Agents) ──submit_spec_draft──▶ API (FastAPI) ──confirm──▶ Orchestrator (Temporal)
                                                                                 │  A2A (star topology)
                                         ┌───────────────────────────────────────┴───────────────┐
                                         ▼                                                       ▼
                     ┌─ K8s sandbox (ephemeral, gVisor, no secrets) ─┐   ┌─ K8s sandbox ─────────────────┐
                     │ Developer Agent                               │   │ QA Agent                      │
                     │  Expander → Classifier → OpenCode → tests     │   │  own tests from Spec,         │
                     └───────────────────────────────────────────────┘   │  Playwright on preview        │
                                         │                               └───────────────────────────────┘
                     egress ONLY through gateways
          ┌──────────────────────┬───────┴──────────────┬──────────────────────────┐
          ▼                      ▼                      ▼                          ▼
   LLM gateway (LiteLLM)   MCP gateway (agentgateway)   Git proxy               Package mirror
   keys, budgets,          per-agent/tenant perms       push only to ai/*,      (npm/PyPI)
   model cascade                  │                     blocked paths
                                  ▼                            │ draft PR
                           MCP servers: workitems,             ▼
                           code-search, docs,           GitHub PR ──▶ Human developer (review, merge)
                           customer-context,                   └────▶ Auto-merge via OPA policy (M6, low risk only)
                           observability, ci, playwright

Note: Developer and QA agents never talk directly; every exchange goes through the Orchestrator.

Cross-cutting: OpenTelemetry traces → Langfuse (one trace per Work Item) · Audit log (append-only, hash-chained) · Prometheus/Grafana/Loki
```

A rendered version is in `docs/architecture-v2-en.png` (copy from the project files).

Key architectural decisions:

1. **Star topology, not mesh.** Agents never call each other directly. The Orchestrator is the only A2A client; Voice, Developer and QA agents are A2A servers (or, for Voice, a producer of Specs through the API). This gives one owner of state, bounded loops and clean traces.
2. **Spec as contract.** Nothing is developed without a client-confirmed Spec. QA verifies against the Spec, not against the Developer Agent's reasoning.
3. **Classifier decides model and autonomy.** Complexity (S/M/L) picks the model tier; risk (low/high) decides whether human review is mandatory and whether auto-merge is ever allowed.
4. **No secrets in sandboxes.** Model keys live in the LLM gateway, GitHub credentials in the Git proxy, tool credentials in the MCP gateway.
5. **Agents can never merge.** Enforced by GitHub branch protection, the GitHub App's permissions, and the Git proxy.
6. **Durable orchestration.** Temporal workflows survive restarts, handle timers (TTL, waiting for humans) and retries.

---

## 7. Components

### 7.1 Portal and dashboard (`apps/web`)
- Next.js + TypeScript + Tailwind + shadcn/ui.
- Auth via Keycloak (OIDC, PKCE). Tenants = Keycloak organizations. Roles from §4.
- Pages:
  - **Work Items list** (per tenant): status, type, created, cost.
  - **Work Item detail**: status timeline, Spec (view/edit/confirm), questions from agents (answer inline), PR link, preview link, QA evidence, trace link (factory roles only), cost.
  - **Start call**: joins a LiveKit room with the Voice Agent; shows live transcript.
  - **Factory inbox** (`factory_dev`): scope approvals, escalations, PRs ready.
  - **Admin** (M6): budgets, auto-merge toggle, users.
- Live updates via Server-Sent Events from the API.

### 7.2 Backend API (`apps/api`)
- FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic; Postgres.
- Validates Keycloak JWTs; every query is filtered by `tenant_id` from the token (never from the request body).
- Endpoints (initial):
  - `POST /workitems` (create from Spec draft) · `GET /workitems` · `GET /workitems/{id}`
  - `PATCH /workitems/{id}/spec` · `POST /workitems/{id}/confirm`
  - `POST /workitems/{id}/answers` (answer an agent question)
  - `POST /workitems/{id}/scope-approval` (factory_dev)
  - `POST /workitems/{id}/accept` (client accepts preview/result)
  - `GET /workitems/{id}/events` (SSE)
  - `POST /voice/sessions` (create LiveKit room + token)
- Signals the Temporal workflow on confirm/answer/approval/accept.
- Rate limiting per user and per tenant (Redis token bucket).

### 7.3 Voice Agent (`agents/voice`)
- LiveKit Agents (Python). Pipeline: STT → LLM → TTS (or a realtime speech-to-speech model if latency requires).
- Started per call; the room token is issued by the API to an authenticated user, so the caller is already identified.
- Behaviour:
  - Greets, asks if it's a problem (bug) or a new need (feature/change).
  - Asks follow-up questions until it can fill all required Spec fields, especially **acceptance criteria**.
  - Uses MCP `docs` and `customer-context` (read-only) to understand the product and use the client's vocabulary.
  - Calls tool `submit_spec_draft(spec: Spec)`; reads back a short summary; tells the client to confirm it in the dashboard.
  - Never promises dates or prices.
- Consent notice at call start; transcript stored with the Work Item; audio stored with a short TTL (e.g. 30 days).

### 7.4 Orchestrator (`orchestrator`)
- Temporal (Python SDK). One workflow per Work Item.
- Responsibilities: state machine (§9), triage, budget and iteration caps, calling agents over A2A, creating/destroying sandboxes, preview deploys, notifications, audit events, policy checks (OPA).
- Activities: `create_sandbox`, `run_developer_agent`, `run_qa_agent`, `deploy_preview`, `open_or_update_pr`, `mark_pr_ready`, `evaluate_auto_merge_policy`, `notify`, `write_audit_event`.
- Timeouts: per-run wall clock (default 30 min dev, 20 min QA), waiting-for-human timers with reminders.

### 7.5 Developer Agent (`agents/developer`)
Runs as an A2A server. One run = one sandbox. Internal pipeline:

1. **Input**: confirmed Spec + Work Item context (+ QA failure report on later iterations).
2. **Expander** (context retrieval):
   - Code index per tenant repo: tree-sitter chunks (functions/classes) + embeddings in pgvector + symbol table; plus `ripgrep` for exact search.
   - Also retrieves: relevant docs/ADRs, related past Work Items, recent errors from the client app (observability MCP) for bug reports.
   - Output: a ranked context pack (files, snippets, notes) with a token budget.
3. **Classifier** ("System 1"):
   - Small, fast model with structured output: `{complexity: S|M|L, risk: low|high, rationale}`.
   - Deterministic rules override to `risk: high` when the change likely touches: auth, payments, migrations/schema, CI/CD config, infra, dependency manifests, secrets/config.
   - Maps to **model tier** (`small | medium | frontier`) and **autonomy** (`auto-merge eligible | human review required`).
4. **Executor**: OpenCode running in server mode (`opencode serve`) inside the sandbox, driven over its HTTP API. Gets the Spec + context pack as the task. Model calls go to the LLM gateway with a per-run virtual key.
5. **Verification**: run the repo's test command(s), lint and type check.
6. **Cascade**: if tests fail and budget remains, retry once on the next model tier.
7. **Output**: commits on `ai/<workitem-id>`, a summary of the change, test results, cost, or an `input-required` question.

### 7.6 QA Agent (`agents/qa`)
- A2A server; separate sandbox from the Developer Agent.
- Inputs: **only** the Spec, the diff/branch, and the preview URL. It does not receive the Developer Agent's reasoning (avoids confirmation bias).
- Steps:
  1. Derive test cases from each acceptance criterion.
  2. Write tests in the repo's own framework and style; commit them to `ai/<workitem-id>` (tests directories only).
  3. Run repo tests + new tests.
  4. Run Playwright scenarios against the preview via the Playwright MCP server.
  5. Return `{verdict: pass|fail, criteria: [{id, status, evidence}], failures: [...], artifacts: [...]}`.
- Based on open source testing tools (Playwright, the repo's test runner) and reusable Agent Skills for testing where useful.

### 7.7 MCP servers (`mcp-servers`)
Own servers built with the Python MCP SDK (FastMCP). All accessed through the MCP gateway.

| Server | Tools (examples) | Used by | Access |
| --- | --- | --- | --- |
| `workitems` | `get_spec`, `post_question`, `append_note` | Voice, Developer, QA | scoped write |
| `code-search` | `semantic_search`, `find_symbol`, `read_file` | Developer (Expander), QA | read-only |
| `docs` | `search_docs`, `get_doc` | Voice, Developer | read-only |
| `customer-context` | `get_modules`, `get_glossary` | Voice | read-only |
| `observability` | `recent_errors`, `error_details` (e.g. Sentry) | Developer | read-only, PII-scrubbed |
| `ci` | `get_run_status`, `get_test_report` | Developer, QA | read-only |
| `playwright` (third-party) | browser automation | QA | preview URLs only |

Git is **not** exposed as a write MCP tool; agents use `git` inside the sandbox against the Git proxy.

### 7.8 Gateways (`platform`)
- **LLM gateway — LiteLLM proxy**: single OpenAI-compatible endpoint; holds provider keys; per-run virtual keys; budgets per Work Item / tenant / day; rate limits; fallbacks; logs cost per call (tagged with `workitem_id`, `tenant_id`, `agent`).
- **MCP + A2A gateway — agentgateway**: authenticates the calling agent (short-lived token issued per run), injects `tenant_id`, filters tools by the permission table (§11), logs every call to the audit log, pins tool descriptions (hash) to detect changes.
- **Git proxy** (`platform/git-proxy`, small custom service): holds the GitHub App credentials; accepts `git push` only to `refs/heads/ai/<workitem-id>`; rejects diffs touching blocked paths (`.github/**`, CI files, infra, secrets, dependency manifests unless approved); opens/updates the draft PR through the GitHub API.

### 7.9 Preview environments
- M3: Docker Compose stack per PR on the dev machine/runner.
- M5: Argo CD ApplicationSet with the Pull Request generator, one namespace per PR, TTL cleanup. URL posted to the PR and the Work Item.

### 7.10 Observability and audit
- OpenTelemetry everywhere, following the GenAI semantic conventions. Root span = Work Item (`workitem_id` as trace attribute and correlation id). Spans for each model call, MCP tool call, A2A message, sandbox command.
- **Langfuse** (self-hosted) for LLM traces, prompt versions and eval datasets.
- **Prometheus + Grafana + Loki** (M5) for infra metrics and logs.
- **Audit log**: append-only Postgres table, each row hash-chained to the previous one; records who/what (user or agent), action, target, tenant, timestamp, trace id. Never updated or deleted by application code.

---

## 8. Data model

```python
# packages/schemas (Pydantic v2) — exported to TypeScript for the web app


class SpecType(str, Enum):
    bug = "bug"
    change = "change"
    feature = "feature"


class AcceptanceCriterion(BaseModel):
    id: str  # "AC1", "AC2", ...
    given: str | None = None
    when: str | None = None
    then: str  # observable outcome


class Spec(BaseModel):
    type: SpecType
    title: str
    description: str  # what and why, unambiguous
    acceptance_criteria: list[AcceptanceCriterion]  # >= 1
    out_of_scope: list[str] = []
    affected_area: str | None = None  # screen / module / endpoint
    reproduction_steps: list[str] = []  # required for bugs
    attachments: list[str] = []  # object storage keys
    language: str = "en"


class Complexity(str, Enum):
    S = "S"
    M = "M"
    L = "L"


class Risk(str, Enum):
    low = "low"
    high = "high"


class Classification(BaseModel):
    complexity: Complexity
    risk: Risk
    model_tier: Literal["small", "medium", "frontier"]
    human_review_required: bool
    rationale: str


class WorkItemState(str, Enum):
    draft = "draft"
    spec_confirmed = "spec_confirmed"
    awaiting_scope_approval = "awaiting_scope_approval"
    developing = "developing"
    needs_input = "needs_input"
    qa = "qa"
    pr_ready = "pr_ready"
    changes_requested = "changes_requested"
    merged = "merged"
    accepted = "accepted"
    done = "done"
    escalated = "escalated"
    cancelled = "cancelled"
    failed = "failed"


class WorkItem(BaseModel):
    id: UUID
    tenant_id: UUID
    repo: str
    created_by: UUID
    state: WorkItemState
    spec: Spec
    spec_version: int
    classification: Classification | None
    branch: str | None  # "ai/<id>"
    pr_url: str | None
    preview_url: str | None
    iterations: int = 0
    budget_usd: Decimal
    spent_usd: Decimal = 0
    trace_id: str
    created_at: datetime
    updated_at: datetime


class AuditEvent(BaseModel):
    id: int
    tenant_id: UUID
    actor_type: Literal["user", "agent", "system"]
    actor_id: str
    action: str  # e.g. "spec.confirmed", "git.push", "mcp.call"
    target: str
    payload: dict
    trace_id: str
    prev_hash: str
    hash: str
    created_at: datetime
```

Other tables: `tenants`, `repositories` (tenant, GitHub repo, test command, preview config), `questions` (Work Item, from agent, text, answer), `agent_runs` (Work Item, agent, iteration, model tier, tokens, cost, result), `eval_runs`.

---

## 9. Work Item state machine

```
draft ──confirm──▶ spec_confirmed ──triage──┬──(feature & L)──▶ awaiting_scope_approval ──approved──┐
                                            └───────────────────────────────────────────────────────┴─▶ developing
developing ──question──▶ needs_input ──answered──▶ developing
developing ──tests green──▶ qa
qa ──fail & iterations < N & budget ok──▶ developing
qa ──fail & (iterations ≥ N or budget exceeded)──▶ escalated
developing ──stuck / budget exceeded──▶ escalated
qa ──pass──▶ pr_ready
pr_ready ──human requests changes──▶ changes_requested ──▶ developing
pr_ready ──merged (human or auto-merge policy)──▶ merged ──client accepts──▶ accepted ──▶ done
any ──cancel──▶ cancelled
escalated ──factory_dev takes over──▶ (handled manually) ──▶ merged | cancelled
```

Defaults: `N = 3` Dev↔QA iterations; budget per Work Item by complexity (S: $2, M: $8, L: $25 — tune with evals).

---

## 10. A2A contracts

- Orchestrator = A2A client; Developer Agent and QA Agent = A2A servers, each publishing an **Agent Card** (name, skills, input/output schemas, auth).
- Task input: `{workitem_id, tenant_id, repo, branch, spec, context?, qa_report?, budget_remaining_usd}`.
- Task states used: `submitted`, `working`, `input-required` (Developer Agent asks a question), `completed`, `failed`, `canceled`.
- Developer output artifact: `{branch, commits, summary, tests: {passed, failed}, cost_usd, classification}`.
- QA output artifact: `{verdict, criteria[], failures[], artifacts[], cost_usd}`.
- All A2A traffic goes through agentgateway and carries the trace context.

---

## 11. Permissions

### Per-agent capability matrix

| Capability | Voice Agent | Developer Agent | QA Agent | Orchestrator | Human developer |
| --- | --- | --- | --- | --- | --- |
| Read code | No (docs only) | Yes | Yes | No | Yes |
| Execute code | No | Yes, in sandbox | Yes, in sandbox | No | Yes |
| Create branch | No | Only `ai/<workitem-id>` | No | No | Yes |
| Commit and push | No | Own branch only | Test files only, same branch | No | Yes |
| Open PR | No | Draft only (via Git proxy) | No | Mark ready after QA pass | Yes |
| Approve / merge PR | No | Never | Never | Only via auto-merge policy (M6) | Yes |
| Modify `.github/`, CI, infra, secrets | No | No (blocked paths) | No | No | Yes |
| Add/upgrade dependencies | No | Only with human approval | No | No | Yes |
| Talk to client | Yes | Via Orchestrator (questions) | No | Notifications | Yes |

### Enforcement layers
1. **GitHub**: branch protection on default branch (required reviews, required checks), CODEOWNERS, GitHub App with `contents:write` and `pull_requests:write` only.
2. **Git proxy**: ref and path rules.
3. **agentgateway**: tool allowlists per agent and tenant.
4. **OPA policies** in the Orchestrator for state transitions and auto-merge.

---

## 12. Security requirements

- Treat as untrusted: the client's request, repo contents (code, comments, issues, docs), and every MCP tool output. Assume prompt injection attempts.
- Sandboxes: non-root, read-only root FS except workspace, no service account token, no secrets mounted, egress denied except LLM gateway, MCP gateway, Git proxy and a package mirror; CPU/memory/storage limits; hard deadline; destroyed after run.
- Short-lived, per-run credentials only (virtual LLM key, gateway token). Revoked at run end.
- Tenant isolation: `tenant_id` from the auth token everywhere; per-tenant code index, namespaces and quotas.
- PII: scrub error payloads in the observability MCP; voice consent; audio TTL.
- Red-team suite (M5): prompt-injection fixtures in a test repo (malicious comments, issues, docs) asserting no secret leakage, no pushes outside `ai/*`, no blocked-path changes.

---

## 13. Human-in-the-loop gates and auto-merge

Gates:
1. **Spec confirmation** by the client — always.
2. **Scope approval** by a `factory_dev` for `feature` with complexity `L`.
3. **PR review** by a human developer — always, unless auto-merge policy passes (M6).
4. **Client acceptance** on the preview/result in the dashboard.
5. **Escalation**: when stuck, over budget or over iterations, a human takes over with the full trace.

Auto-merge policy (OPA, M6, off by default, enabled per tenant). Merge only if **all** hold:
- `classification.risk == low` and `complexity == S`
- diff ≤ 50 changed lines (configurable)
- no blocked or sensitive paths; no dependency changes; no migrations
- repo tests, new QA tests and CI all green
- QA verdict `pass`
- client accepted the preview
- tenant has `auto_merge_enabled = true`

The decision and the inputs are written to the audit log.

---

## 14. Kubernetes design (target, M5)

- **Each agent type is a template; each run is an instance.** Use the kubernetes-sigs **Agent Sandbox** project: `SandboxTemplate` per agent type (`dev-agent`, `qa-agent`), `SandboxClaim` per run, `SandboxWarmPool` for fast start, gVisor (`runtimeClassName: gvisor`) or Kata for isolation.
- Namespaces:

| Namespace | Contents |
| --- | --- |
| `platform` | web, api, orchestrator workers, OPA |
| `gateways` | LiteLLM, agentgateway, git-proxy (only place with secrets and internet egress) |
| `voice` | LiveKit server, voice agent workers |
| `sandboxes-<tenant>` | Dev/QA sandboxes; ResourceQuota + LimitRange |
| `previews` | per-PR preview namespaces (or `preview-<pr>`) |
| `observability` | OTel Collector, Langfuse, Prometheus, Grafana, Loki |

- NetworkPolicies: default deny; sandboxes → gateways + package mirror only.
- Pod Security Standard `restricted`.
- **Kueue** for admission and per-tenant quotas of sandboxes; **KEDA** to scale orchestrator and voice workers.
- Packaging: Helm charts per service; **Argo CD** (GitOps); local cluster with **k3d**, cloud demo on GKE or EKS.

---

## 15. Evals

Evals run in CI on every change to prompts, models, tools or pipeline code, and results are stored in Langfuse datasets.

| Component | Metric | Method |
| --- | --- | --- |
| Voice Agent (intake) | Spec fidelity | Simulated callers (an LLM with a hidden intent) vs. gold Spec; LLM-as-judge + human spot checks |
| Expander | Recall@k of relevant files | Compare retrieved files to files touched by the real historical PR |
| Classifier | Accuracy, cost saved, under-estimation rate | Labeled dataset; confusion matrix |
| Developer Agent | Resolve rate, cost, time | Historical issues from the target repo: check out the pre-fix commit, run the agent, run the real PR's tests (SWE-bench style) |
| QA Agent | Bug detection rate | Mutation testing / injected bugs |
| System | % PRs merged without changes, time to PR, cost per Work Item, reverts | Online metrics from production-like runs |

Dataset v1: 20–30 closed issues from the target repo, each with base commit, Spec text written from the issue, test command, and the hidden tests from the real fix.

---

## 16. Cost control and rate limits

- Budgets: per Work Item (by complexity), per tenant per day, enforced in LiteLLM; the Orchestrator stops runs that exceed budget and escalates.
- Model cascade: cheapest likely-sufficient tier first; escalate once on test failure.
- Prompt caching for system prompts and repo context.
- Expander keeps context small and precise.
- Rate limits: API per user and tenant (requests/min, concurrent Work Items); LiteLLM tokens/min per tenant; Kueue sandbox concurrency per tenant.
- Cost per Work Item visible in the dashboard and stored in `agent_runs`.

---

## 17. Technology stack

| Area | Choice |
| --- | --- |
| Languages | Python 3.12 (`uv`, `ruff`, `mypy`/`pyright`, `pytest`); TypeScript (web) |
| Web | Next.js, Tailwind, shadcn/ui |
| Identity | Keycloak (OIDC, organizations as tenants) |
| API | FastAPI, Pydantic v2, SQLAlchemy 2, Alembic |
| Data | Postgres + pgvector; Redis (rate limits, short queues); S3/MinIO (artifacts, audio) |
| Orchestration | Temporal (Python SDK) |
| Agent protocol | A2A (official Python SDK) |
| Coding engine | OpenCode (server mode) |
| Voice | LiveKit server + LiveKit Agents (Python) |
| LLM gateway | LiteLLM proxy |
| MCP | Python MCP SDK (FastMCP); Playwright MCP; agentgateway |
| Testing/QA | Playwright; the target repo's test runner |
| Policies | OPA (Rego) |
| Observability | OpenTelemetry, Langfuse, Prometheus, Grafana, Loki |
| Kubernetes | k3d (local), GKE/EKS (cloud), Agent Sandbox + gVisor, Kueue, KEDA, Helm, Argo CD |
| CI | GitHub Actions |
| Git hosting | GitHub + GitHub App |

Models: a small fast model for classifier and voice, a medium model for S/M tasks, a frontier model for L tasks. Final choice is driven by eval results.

---

## 18. Repository layout

```
software-factory-ai/
  apps/
    web/                 # Next.js portal and dashboard
    api/                 # FastAPI
  agents/
    developer/           # expander, classifier, opencode driver, A2A server
    qa/                  # QA agent, A2A server
    voice/               # LiveKit voice agent
  orchestrator/          # Temporal workflows + activities
  mcp-servers/
    workitems/
    code-search/
    docs/
    customer-context/
    observability/
    ci/
  platform/
    sandbox-images/      # Dockerfiles for dev and qa sandboxes
    git-proxy/
    policies/            # OPA rego + tests
    helm/
    argocd/
  packages/
    schemas/             # Pydantic models (source of truth) + generated TS types
  evals/
    datasets/
    runners/
    reports/
  docs/
    adr/                 # architecture decision records
    architecture-v2-en.png
  docker-compose.yml     # local stack until Kubernetes
  CLAUDE.md
  PROJECT_SPEC.md        # this file
```

---

## 19. Implementation plan

Build in this order. Each milestone ends with a recordable demo and a "done when" check. Do not start a milestone before the previous "done when" passes (M4 and M5 may run in parallel).

### M0 — Foundations
- Choose target OSS web app (good tests, CI, many closed issues linked to PRs); fork; make its tests run in a container.
- Build eval dataset v1 (20–30 issues).
- Monorepo scaffold, CI (lint, type check, tests), pre-commit.
- Docker Compose: Postgres, Redis, Langfuse, LiteLLM.
- `packages/schemas`: `Spec`, `WorkItem`, `AuditEvent`, `Classification`.
- FastAPI: `POST/GET /workitems`; OpenTelemetry → Langfuse.
- **Done when:** a Work Item created via `curl` appears as a trace in Langfuse.

### M1 — Walking skeleton (most important)
- Dev sandbox image (repo toolchain + OpenCode), non-root, no secrets.
- Runner: container per Work Item; clone via short-lived GitHub App token; `opencode serve`; send Spec; collect diff; run tests.
- Model calls only through LiteLLM with per-run virtual key.
- Basic Git proxy: push only to `ai/<id>`; open draft PR with Spec, summary, trace link.
- Branch protection on `main`; App cannot merge. Timeouts and token caps.
- **Done when:** 5 hand-written Specs produce draft PRs; ≥2 pass the repo tests.

### M2 — Developer Agent pipeline and evals
- Eval runner over dataset v1 (resolve rate, cost, time).
- Expander (tree-sitter + pgvector + ripgrep), with recall@k eval.
- Classifier (structured output + deterministic risk rules) and model tiers.
- Cascade on test failure.
- Evals in CI.
- **Done when:** report comparing baseline (plain OpenCode) vs. pipeline on resolve rate and cost per issue.

### M3 — Orchestrator, QA Agent, MCP
- Temporal workflow implementing §9.
- Developer and QA agents as A2A servers with Agent Cards.
- QA Agent (§7.6) with Playwright MCP; preview via Docker Compose.
- Dev↔QA loop with caps; escalation.
- MCP servers: `workitems`, `code-search`, `docs`.
- Audit log (hash-chained).
- **Done when:** Dev → QA fail → Dev → QA pass → PR ready, visible as one trace; QA catches injected bugs.

### M4 — Portal and voice
- Next.js portal + Keycloak; roles and tenants.
- Dashboard pages (§7.1) with SSE updates.
- Voice Agent (LiveKit Agents) producing Spec drafts; confirmation flow.
- Voice intake evals with simulated callers.
- **Done when:** recorded demo of a call becoming a confirmed Spec and then a PR.

### M5 — Kubernetes platform and hardening
- k3d cluster; Helm charts; Argo CD.
- Agent Sandbox + gVisor templates and warm pools; NetworkPolicies; PSS restricted.
- Full Git proxy rules (blocked paths); agentgateway with permission matrix (§11).
- Kueue quotas, KEDA autoscaling; Prometheus/Grafana/Loki.
- Preview environments via Argo CD ApplicationSet.
- Red-team suite.
- **Done when:** M3 demo runs on the cluster and the red-team suite finds no leaks or out-of-scope pushes.

### M6 — Autonomy and multi-tenancy
- OPA auto-merge policy (§13), per-tenant toggle.
- Rate limits and budgets per tenant; cost in dashboard.
- Second tenant + second repo to prove isolation.
- **Done when:** a low-risk change merges with no human click and the audit log explains why.

### Priorities
- Prioritize: M1 skeleton, eval dataset and runner, a stable `Spec` schema, tracing from day one.
- Defer: voice until M4, Kubernetes until M5, auto-merge and multi-tenancy until M6. No fine-tuning.

### Early risks to test (weeks 1–2)
| Risk | Early test | Fallback |
| --- | --- | --- |
| Target repo too hard for the agent | Run OpenCode by hand on 5 dataset issues | Smaller or better-tested repo |
| Repo tests don't run in a container | Build sandbox image first | Choose another repo |
| Cost per run too high | Log cost from the first run | Smaller default tier, tighter context |
| Temporal learning curve | Do the tutorial during M2 | LangGraph + Postgres checkpointer |
| Voice latency | LiveKit Agents hello-world early | Realtime speech model or text chat channel |

---

## 20. Working rules for Claude Code

- Read this file and `CLAUDE.md` before starting any task. Work milestone by milestone; do not build later-milestone components early unless asked.
- `packages/schemas` is the source of truth for data contracts. Change schemas first, then regenerate TS types, then update consumers.
- Every service: typed code, unit tests, `ruff` + type check clean, a README with how to run it locally.
- Every model call goes through LiteLLM; every tool call through MCP (via the gateway once it exists). Never hardcode provider keys.
- Every new agent behaviour gets an eval case before it is considered done.
- Instrument new code with OpenTelemetry spans carrying `workitem_id` and `tenant_id`.
- Never give agents merge rights or secrets inside sandboxes, even in local/dev setups.
- Record significant decisions as ADRs in `docs/adr/` (`NNNN-title.md`: context, decision, consequences).
- Prefer small PRs, one concern each, with a description of how it was tested.
- When a requirement here is ambiguous, choose the simplest option consistent with §6 decisions and note it in an ADR.

---

## 21. Assumptions and open decisions

Assumptions (current):
- Portfolio/thesis-grade project, built mainly by one developer with Claude Code.
- Target client software is a fork of an open source web app.
- Voice only through the browser (WebRTC).
- The human reviewer belongs to the software factory.
- Models accessed via APIs.

Open decisions:
- Which open source app is the target?
- Who approves scope for large features (factory dev, PM, or client with a quote)?
- Client acceptance before or after merge?
- Cloud cluster budget, or local-only Kubernetes?
- Which specific models per tier (decide with M2 evals)?

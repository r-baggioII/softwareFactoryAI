# Software Factory AI

Read [PROJECT_SPEC.md](PROJECT_SPEC.md) before any task; §20 has the working rules. Decisions made
since are in `docs/adr/`, and they win where they differ from the spec. [docs/status.md](docs/status.md)
says what is built, what is in flight and what comes next.

**Current milestone: M5, in parts (ADR 24).** Do not build later milestones early.

## Commands

- `make check`: lint, types and tests. Needs `make up`. Run it before saying something is done.
- `make schemas`: after any change in `packages/schemas`.
- `make demo`: end-to-end check of M0. Needs `make api` running.
- `make agents`: the Developer and QA Agents as A2A servers (ADR 16). `make orchestrator`, the
  worker, calls them.
- `make voice`: the Voice Agent's worker (ADR 22). Uses Cartesia's paid credits: ask before
  calls, or before `sfai-voice-caller`.
- `make demo-m1`: runs the Developer Agent on `scripts/m1-specs`. Calls Gemini many times: ask first.
- `make demo-m3`: M3's demo (ADR 18): Developer and QA on `medium`, a draft PR on whiteabord. Ask
  first. `scripts/demo-m3.sh --check` starts and checks everything without model calls.
- `make demo-m4`: M4's demo (ADR 23): the simulated caller's recorded call → a confirmed Spec →
  a PR. Cartesia credits and models: ask first. `scripts/demo-m4.sh --check` makes no calls.
- `make cluster`: the local k3d cluster (ADR 24, 25), on top of `make up`; `make cluster-gateways`
  deploys LiteLLM, the Git proxy and MCP in it (ADR 26). `make cluster-check`
  tests Pod Security and the NetworkPolicies; `kubectl`/`helm` are in `.tools/bin`, with
  `KUBECONFIG=.work/kubeconfig`.
- `make dataset-check`: replays the eval tasks. Needs `make sandbox-image`.
- `make evals`: Expander and Classifier evals on local models. Needs `make up classifier-up`.
- `make eval-developer`: baseline vs. pipeline with real coding models. Costs money: ask first.
- Python tools run through `.tools/bin/uv run`; `uv` is not installed globally.

## Rules that are easy to break

- **Free quotas are tiny.** Never call `small`, `medium` or `frontier` from tests or loops. Use
  `classifier` (local, free) to try things, and ask before a run that makes many calls.
- Ask LiteLLM for a tier, never for a provider's model name (tiers: ADR 10). `classifier`
  falls back to Groq (free plan, 8k tokens a minute) when the local model is off.
  `embedding` is local only. NVIDIA NIM and Groq are free tiers with small, unknown quotas.
- The target app is `r-baggioII/whiteabord` (ADR 7). It belongs to the project owner: open a
  pull request there, never push to its `main`.
- Never show an agent the `setup`, the hidden tests or `expected.json` of an eval task.
- Take `tenant_id` from the token only, and filter every query by it.
- `.env` holds secrets: never print it, commit it or mount it in a sandbox.
- The laptop has 15 GB of RAM and no GPU. Limit containers' CPU and memory.

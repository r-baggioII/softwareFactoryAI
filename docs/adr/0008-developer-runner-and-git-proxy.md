# 8. How a Developer Agent run is isolated, and how its work reaches GitHub

Date: 2026-12-17 · Status: accepted

## Context

M1 (spec §19) needs a container per Work Item running OpenCode, model calls only through
LiteLLM with a per-run key, and a Git proxy that accepts pushes only to `ai/<id>` and opens
draft PRs. Kubernetes and agentgateway come in M5, so M1 uses plain Docker.

## Decision

**Sandbox.** One container per run from the target's sandbox image, started by the runner
(`agents/developer`) with: user 1001, read-only root file system, tmpfs for the workspace,
home and `/tmp`, all capabilities dropped, `no-new-privileges`, CPU, memory and process
limits. It joins `sfai_sandbox`, an internal Docker network whose only other members are
LiteLLM and the Git proxy: no internet, no package registry. Test dependencies are baked into
the image. The container is removed when the run ends, whatever the outcome.

**Credentials.** The sandbox gets three things, all created for the run and revoked at its
end: a LiteLLM virtual key limited to one tier, the Work Item's remaining budget and a
deadline; a Git proxy token valid for one repo and one branch; and a password for its own
OpenCode server. Values go through the docker CLI's environment, not its arguments. The
runner holds the gateway admin credentials; the GitHub credential exists only in the Git
proxy.

**Executor.** `opencode serve` inside the sandbox, driven over HTTP from the host (Linux
can reach container addresses on the internal network). OpenCode's provider is LiteLLM,
configured per run by a file mounted read-only. Its permissions allow file edits and shell
commands, and deny web fetch, web search, questions and directories outside the repo.
The Spec is fenced in the prompt as client text, because it is untrusted.

**Verification and push.** After OpenCode stops, the runner (not the agent) runs the repo's
tests, commits, and pushes `ai/<id>` to the Git proxy. The draft PR is opened even when tests
fail, with the failures in its body, so a human sees every attempt.

**Git proxy.** A small FastAPI service wrapping `git http-backend` over a bare mirror per
repo. Its pre-receive hook refuses any ref but the run's `refs/heads/ai/<id>`, deletions,
and changes to blocked paths (`platform/git-proxy/rules.yaml`: CI, infrastructure,
secrets, dependency manifests, migrations, plus per-repo entries). After an accepted push
it pushes the branch to GitHub and can open or update a draft PR. It has no call to mark a
PR ready or to merge.

**Tracing.** The runner's spans join the Work Item's trace (ADR 5). OpenCode sends a
`traceparent` header to LiteLLM, which continues the same trace, so every model call shows
up under the Work Item in Langfuse.

## Consequences

- The GitHub credential is a fine-grained token of the owner's, limited to the target
  repo with contents and pull-request write. GitHub sees the owner as the actor, so branch
  protection cannot tell the factory apart from the owner; the guarantee that agents cannot
  merge is that only the proxy holds the token and the proxy cannot merge. A GitHub App
  (spec §11) would give the factory its own identity; it needs an account-level setup.
- `main` of the target is protected: pull request and the `web` check required, no force
  push, no deletion. No approvals are required, so the owner can merge their own PRs.
- The proxy's admin API listens on the same port as git, reachable from sandboxes but
  protected by the admin token. M5's NetworkPolicies separate them.
- Runs live in the proxy's memory: restarting it revokes every run in flight.
- The sandbox can reach the OpenCode servers of other sandboxes on the same network; each is
  protected by its own password. Runs are one at a time in M1.
- OpenCode's system prompt alone is about 6.5k tokens, more than the local classifier's
  4k context, so the local model cannot stand in for tests of the executor.

## Results of the M1 runs (2026-12-17)

Five hand-written Specs (`scripts/m1-specs`), tier `small` (Gemini free tier), from the
branch of whiteabord's test-suite PR:

| Spec | Outcome | PR |
| --- | --- | --- |
| 01 count items per board | pushed, 34/34 tests | [#2](https://github.com/r-baggioII/whiteabord/pull/2) |
| 02 duplicate a board | error: Gemini returned 503 (high demand) | none |
| 03 confirm sign-out | timed out at 30 minutes | none |
| 04 80-character board names | pushed, 35/35 tests (it added one) | [#3](https://github.com/r-baggioII/whiteabord/pull/3) |
| 05 search boards | stopped by the owner | none |

The milestone's "≥2 pass the repo tests" holds; "5 Specs produce draft PRs" does not. The
owner stopped the runs: their purpose was to show the path works end to end, and the coding
model will change. What the runs taught:

- PR #2 passes every test and does not meet its Spec: it computes the count and never shows
  it. Green tests are not acceptance; this is the QA Agent's job (M3).
- The timeout was ours: of 30 minutes, 80 seconds were model calls. LiteLLM's per-tier `rpm`
  and `tpm` rejected 108 of 151 calls, and OpenCode backs off longer after each 429. A
  coding agent sends 15–20k tokens a call, so a tier's limits must fit that, or the tier
  must not be used for the executor.
- A provider's transient 503 ends the run. A fallback deployment per tier, or a retry of the
  run, belongs with the cascade (M2).

# 14. Previews of agent branches on the Compose host

Date: 2026-12-20 · Status: accepted (M3 slice 3 of ADR 12)

## Context

Spec §5 step 11 and §7.9: before QA, the agent's branch is deployed as a preview; the QA
Agent tests it with Playwright and reviewers open its URL. In M3 the preview is "a Docker
Compose stack per PR on the dev machine"; M5 moves it to Argo CD. A preview runs code an
agent wrote, so it must be as contained as the sandbox.

## Decision

- **Per-repository config**, like the tests (ADR 11): `repositories.preview_command` (none:
  no preview) and `preview_ready_path`. The command runs from the branch's root in the
  repository's image and listens on `$PORT` (8080) on every interface.
- **The code comes from the Git proxy**: a new admin endpoint, `GET /archive`, returns an
  agent branch's tree as a tar (`ai/<uuid>` branches only). The worker unpacks it under
  `.work/previews/<id>` (no links or paths out of the tree) and mounts it read-only.
- **One container per Work Item**, `sfai-preview-<id hex>`, with the sandbox's hardening:
  user 1001, read-only root, no capabilities, no new privileges, CPU, memory and process
  caps, no secrets (only `PORT`). It joins **`sfai_preview`, an internal network**: no
  internet, nothing of the platform but the gateway.
- **The preview gateway** (`preview-proxy`, unprivileged nginx, read-only) is on the default
  and preview networks and is the one way in: `http://<id hex>.preview.localhost:18090`.
  Browsers resolve `*.localhost` to the machine; only names of 32 hex characters reach a
  container. That URL is the Work Item's `preview_url`.
- **For static apps the platform brings a server** (`platform/preview/static-server.mjs`,
  Node, no dependencies), mounted at `/opt/sfai/preview`. Whiteabord's own servers listen on
  127.0.0.1 only, so its command is `node /opt/sfai/preview/static-server.mjs web`.
- **In the workflow**: after a Developer run with green tests, `deploy_preview` serves the
  new commit (replacing the last one) before `qa`; a preview that does not answer within a
  minute escalates the Work Item. `remove_preview` runs when the workflow ends, however it
  ends. The activity returns the preview's internal URL, which slice 4 gives the QA Agent.

## Consequences

- The QA Agent's sandbox will join `sfai_preview` too, to reach the preview by name.
- A repository that needs a database or other services for its preview needs more than one
  container; that is a Compose project per preview, left for when such a target exists.
- The preview image is the one platform image for now (`SFAI_PREVIEW_IMAGE`), the same
  limitation as the tests (ADR 11).
- Previews live while their Work Item waits for QA, review and acceptance; on one laptop
  that is a few small containers (0.5 CPU, 512 MB cap each, whiteabord uses ~30 MB).

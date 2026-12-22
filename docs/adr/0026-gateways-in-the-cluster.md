# 26. The gateways in the cluster, and the Git proxy's admin port

Date: 2026-12-22 · Status: accepted (M5 part 2 of ADR 24)

## Context

Spec §14 makes `gateways` the only namespace with secrets and internet egress. It holds
LiteLLM, agentgateway and the Git proxy, and the MCP servers sit with them (ADR 17).

ADR 8 left a gap for M5. In the Git proxy, the sandboxes' git endpoints and the platform's
admin endpoints share one port:

- **The admin endpoints** register runs, open PRs and mark them ready.
- **The git endpoints** are what sandboxes use.

A NetworkPolicy works on ports, not paths, so it cannot let sandboxes reach git without
also reaching admin. Today only the admin token keeps a sandbox out.

## Decision

### Chart `deploy/charts/gateways`

LiteLLM, the Git proxy and MCP each get a Deployment and a Service in `gateways`.

**Security of every pod:** Pod Security `restricted`:

- non-root, with its image's numeric user
- a read-only root file system, with `emptyDir` for `/tmp`
- no capabilities and `RuntimeDefault` seccomp
- no service account token
- requests and limits

LiteLLM runs this way too: it needs only `HOME=/tmp`.

**Configuration:**

- `platform/litellm/config.yaml` becomes a ConfigMap. A checksum annotation rolls the pod
  when the file changes.
- The Git proxy keeps its mirrors on a PersistentVolumeClaim (k3s `local-path`). It has one
  replica with `Recreate`, because its runs live in memory (ADR 8).
- Services of type ExternalName in `gateways` carry the names Compose uses (`postgres`,
  `redis`, `langfuse-web`, `classifier`, `embedder`). They point at `external`, so LiteLLM's
  configuration and every URL are the same as in Compose.

**Secrets:**

- `scripts/cluster.sh gateways` writes the Secrets `litellm`, `git-proxy` and `mcp` in
  `gateways` from `.env`.
- Each gets only the variables its service needs, through a file of mode 600 that is deleted
  at once. Nothing is printed.
- No other namespace has a Secret.

**Images:**

- `sfai/git-proxy` and `sfai/mcp` are built by Compose.
- The script tags each image with its image id and imports it into the node once. A new
  build gets a new tag and rolls the pods. The pods never pull (`imagePullPolicy: Never`).
- LiteLLM uses its own image tag and is imported the same way, so nothing is downloaded
  twice.

### The Git proxy serves git and admin on separate ports

- **The new setting:** `SFAI_GIT_PROXY_ADMIN_PORT`. When it is set:
  - git (`/git/…`) is served only on `SFAI_GIT_PROXY_PORT` (8080)
  - everything else is served only on the admin port (8081)
  - a call on the wrong port gets 404, even with the admin token
  - `/healthz` answers on both ports
- **How it works:** one process with two uvicorn servers, sharing the app's state. A
  middleware checks the request's port.
- **In the cluster:** 8081 is set.
- **In Compose:** the setting is unset, and one port serves both, as before. Tests cover
  both cases.

### Who reaches what

Both sides of a connection must allow it:

- the gateways chart opens each gateway's ingress
- `cluster-base` opens each zone's egress (`gatewayAccess`)

| From | LiteLLM :4000 | Git proxy git :8080 | Git proxy admin :8081 | MCP :8080 |
| --- | --- | --- | --- | --- |
| a tenant's sandboxes | yes | yes | **no** | yes |
| `platform` | yes | no | yes | no |
| MCP | yes | no | yes | (itself) |
| `voice`, `previews`, other pods in `gateways` | no | no | no | no |

**Internet egress:**

- Only pods labelled `sfai.dev/internet=true` reach the internet: LiteLLM and the Git proxy.
  MCP does not.
- Private addresses stay blocked, except the GPU server in `REMOTE_LLM_URL`. The script
  reads it from `.env` and opens that one address and port for those pods.

### The checks

**`make cluster-check`** has 11 more checks: every cell of the table, plus a pod in
`gateways` without the label (no internet, no LiteLLM).

**By hand, through port-forwards, with local models only:**

- **LiteLLM in the cluster** answered on `classifier`, and on `embedding` with 1024
  dimensions.
- **The Git proxy** registered a run on its admin port, mirroring whiteabord from GitHub. It
  served `git ls-remote` on its git port with that run's token, and revoked the run.
- **The same admin call on the git port** got 404.
- **From MCP's pod:** it reached LiteLLM, the admin port and Postgres. The git port,
  Keycloak and the internet were refused.

## Consequences

- **Two copies of each gateway:** Compose's copies stay for the Docker path (tests, evals,
  `make agents`).
  - **Memory:** the copies cost about 1.2 GB. The node uses 1.9 GB with the gateways.
  - **The databases are shared:** both LiteLLMs use Compose's `litellm` database, so
    virtual keys and spend are shared. Both MCPs read the same `sfai` database.
  - **Runs are not shared:** each Git proxy has its own mirrors and runs in memory, so a run
    registered on one is unknown to the other.
- **Not verified:** that LiteLLM in the cluster reaches the owner's GPU server
  (`medium`) over ZeroTier. The server was off. The policy opens its address. Whether the
  k3d node's traffic is routed through the host's ZeroTier interface is to be checked with
  one `medium` call when the server is on.
- **CI does not render the charts yet:** `helm lint` and `helm template` in CI come with a
  later part.

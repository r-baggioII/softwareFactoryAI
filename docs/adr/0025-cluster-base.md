# 25. The cluster's base: k3d on Compose's network, default deny

Date: 2026-12-22 · Status: accepted (M5 part 1 of ADR 24)

## Context

ADR 24 puts the agents, sandboxes and gateways in a local k3d cluster, while Postgres,
Langfuse, Keycloak, Temporal and the local models stay in Compose. Part 1 builds the
cluster and its rules before anything runs in it.

Compose publishes its ports on 127.0.0.1 only, so the host's ports are out of reach from a
container.

## Decision

### Tools

`make k8s-tools` (`scripts/fetch-k8s-tools.sh`) installs into `.tools/bin`, checked against
the hashes the projects publish:

- k3d 5.9.0
- kubectl 1.37.4
- Helm 4.3.3

### The cluster (`platform/k3d/cluster.yaml`, `make cluster`)

- One k3s 1.37.4 server, pinned by digest, with no agents and no load balancer.
- Its API is on 127.0.0.1:16443. The kubeconfig is `.work/kubeconfig`, never the user's
  default one.
- The node is limited to 9 GB and 6 CPUs (`SFAI_CLUSTER_CPUS`).
- Traefik and ServiceLB are off: nothing is exposed until a part needs it.
- k3s's built-in network policy controller (kube-router) enforces NetworkPolicies.

### Reaching Compose

**The network:**

- The node joins Compose's network, `sfai_default`.
- That network is now `external` in `docker-compose.yml`, and `make up` creates it.
- Before, `docker compose down` removed it. That would have broken the cluster, whose node
  is attached to it.

**The services:**

- Chart `deploy/charts/cluster-base` gives each Compose service the cluster needs a Service
  in namespace `external`: postgres, redis, langfuse-web, keycloak, temporal, classifier and
  embedder.
- Each Service has an EndpointSlice with the container's IP. `scripts/cluster.sh` reads the
  IP from Docker on each `up` or `sync`.
- The chart refuses to render without the IPs.
- When Compose recreates a container, its IP may change: run `make cluster-sync`.

### The rules (chart `cluster-base`)

**Namespaces:**

- `platform`, `gateways`, `voice`, `previews`, `observability` and `external`.
- `sandboxes-<tenant id>` for each tenant in the values. The tenant id is the full UUID:
  tenants have no slug.

**Pod Security:** every namespace enforces, audits and warns at `restricted`.

**NetworkPolicies:**

- **Default deny:** every namespace refuses all ingress and egress, except DNS to CoreDNS.
- **Compose:** a namespace reaches only the Compose services listed for it in
  `externalAccess`, by IP and port:
  - `platform`: Postgres, Redis, Langfuse, Keycloak, Temporal.
  - `gateways`: Postgres, Redis, Langfuse and the local models.
  - Sandbox namespaces: nothing.
- **The internet:** only `gateways` reaches it, meaning any address outside the private
  ranges. Private addresses a gateway needs, such as the owner's GPU server, are added in
  `gatewaysPrivateEgress` (part 2).

### The check (`make cluster-check`)

Throwaway busybox pods, which meet `restricted`, check the following:

- Every namespace enforces `restricted`, and a privileged pod is refused.
- DNS works.
- Each namespace reaches exactly the Compose services it may.
- Only `gateways` reaches the internet, and not the host's private network.
- A sandbox namespace reaches nothing.
- No pod reaches a pod in another namespace.

**A positive control:** a policy that lets a client in, under which the listener answers. So
a refusal comes from the policies, not from a broken listener.

## Consequences

- **What the check showed:** on the first run, all 21 checks passed in about 20 s. The idle
  node uses about 600 MB.
- **Services by IP:** the cluster reaches Compose through container IPs, not names. A stale
  IP shows up as a connection timeout: `make cluster-sync` fixes it.
- **The Docker network:** the node is on `sfai_default` with every Compose service. Only the
  NetworkPolicies keep pods off the services they are not listed for. They apply to pods,
  not to the node itself.
- **CoreDNS:** k3d adds the Compose containers' names to CoreDNS. Pods can resolve them, but
  the policies still decide what they reach.
- **What is not covered:** sandbox namespaces have no ResourceQuota or LimitRange yet. Those
  come with the sandboxes in part 3.

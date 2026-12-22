# deploy

Helm charts for the local k3d cluster (ADR 24, 25).

| Chart | What it is |
| --- | --- |
| `charts/cluster-base` | Namespaces with Pod Security `restricted`, default-deny NetworkPolicies, the Compose services the cluster reaches (namespace `external`), and which zone may call which gateway |
| `charts/gateways` | LiteLLM, the Git proxy (git :8080, admin :8081) and MCP in `gateways`, with their ingress policies (ADR 26) |

Run locally:

```bash
make up            # Compose; creates the sfai_default network the cluster joins
make cluster       # downloads the tools (once), creates or starts k3d's `sfai`, applies cluster-base
make cluster-gateways # builds and imports the images, writes the Secrets from .env, deploys the gateways
make cluster-check # Pod Security and NetworkPolicies, with throwaway pods
```

`kubectl` and `helm` are in `.tools/bin`; use `KUBECONFIG=.work/kubeconfig`. After Compose
recreates a container, `make cluster-sync` updates its IP. `make cluster-down` deletes the
cluster and leaves Compose alone.

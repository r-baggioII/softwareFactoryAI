#!/usr/bin/env bash
# The local cluster (ADR 24).
#   scripts/cluster.sh up     create (or start) k3d's cluster `sfai` and apply cluster-base
#   scripts/cluster.sh sync   re-apply cluster-base, with the Compose containers' current IPs
#   scripts/cluster.sh gateways  build, import and deploy LiteLLM, the Git proxy and MCP (ADR 26)
#   scripts/cluster.sh down   delete the cluster (Compose and its data are untouched)
# Needs `make up` (the cluster joins Compose's network) and scripts/fetch-k8s-tools.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
bin=$PWD/.tools/bin
export PATH=$bin:$PATH
export KUBECONFIG=$PWD/.work/kubeconfig
name=sfai
cpus=${SFAI_CLUSTER_CPUS:-6}

say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*"; }
exists() { k3d cluster list -o json | jq -e --arg n "$name" '.[] | select(.name == $n)' > /dev/null; }

external_values() {  # each Compose service's IP on sfai_default, as Helm values
  local out=.work/cluster-external.yaml svc ip
  echo "external:" > "$out"
  for svc in $(yq_keys); do
    ip=$(docker inspect -f '{{with index .NetworkSettings.Networks "sfai_default"}}{{.IPAddress}}{{end}}' \
      "sfai-$svc-1" 2>/dev/null || true)
    [ -n "$ip" ] || { echo "sfai-$svc-1 is not running on sfai_default: make up" >&2; exit 1; }
    printf '  %s: {ip: %s}\n' "$svc" "$ip" >> "$out"
  done
  echo "$out"
}
yq_keys() {  # the keys of `external:` in the chart's values, without a YAML tool
  sed -n '/^external:/,/^[^ ]/p' deploy/charts/cluster-base/values.yaml \
    | sed -nE 's/^  ([a-z-]+):.*/\1/p'
}

env_value() {  # NAME [default]: a value from .env, never printed
  ( set -a; . ./.env; set +a; v=${!1:-${2:-}}; printf '%s' "$v" )
}

private_egress_values() {  # LiteLLM's GPU server (REMOTE_LLM_URL), when it is a private address
  local out=.work/cluster-private-egress.yaml url hostport host port
  url=$(env_value REMOTE_LLM_URL http://10.147.20.188:8081/v1)
  hostport=${url#*://}; hostport=${hostport%%/*}
  host=${hostport%:*}; port=${hostport##*:}
  [ "$port" = "$hostport" ] && port=80
  if [[ $host =~ ^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.) ]]; then
    printf 'gatewaysPrivateEgress:\n  - {cidr: %s/32, port: %s}\n' "$host" "$port" > "$out"
  else
    echo "gatewaysPrivateEgress: []" > "$out"
  fi
  echo "$out"
}

sync() {
  local values private
  values=$(external_values)
  private=$(private_egress_values)
  helm upgrade --install cluster-base deploy/charts/cluster-base --namespace default \
    -f "$values" -f "$private" --wait > /dev/null
  say "cluster-base applied (Compose IPs: $values)"
}

import_image() {  # image: tag it by its id, import it into the node once; prints the tag
  local image=$1 id tagged
  id=$(docker image inspect -f '{{.Id}}' "$image" | cut -d: -f2 | cut -c1-12)
  tagged="${image%:*}:id-$id"
  docker tag "$image" "$tagged"
  if ! docker exec "k3d-$name-server-0" crictl inspecti "docker.io/$tagged" > /dev/null 2>&1; then
    k3d image import -c "$name" "$tagged" > /dev/null
  fi
  echo "$tagged"
}

secret() {  # name, then KEY=VALUE lines on stdin: a Secret in gateways, values never printed
  local file
  file=$(mktemp); chmod 600 "$file"
  cat > "$file"
  kubectl -n gateways create secret generic "$1" --from-env-file="$file" --dry-run=client -o yaml \
    | kubectl apply -f - > /dev/null
  rm -f "$file"
}

gateways() {
  say "building the Git proxy's and MCP's images"
  docker compose build -q git-proxy mcp
  local litellm git_proxy mcp
  litellm=$(import_image litellm/litellm:v1.114.0)
  git_proxy=$(import_image sfai/git-proxy:dev)
  mcp=$(import_image sfai/mcp:dev)
  say "images in the cluster: $litellm, $git_proxy, $mcp"
  (
    set -a; . ./.env; set +a
    secret litellm <<ENV
GEMINI_API_KEY=${GEMINI_API_KEY:?}
GROQ_API_KEY=${GROQ_API_KEY:-}
REMOTE_LLM_URL=${REMOTE_LLM_URL:-http://10.147.20.188:8081/v1}
REMOTE_LLM_API_KEY=${REMOTE_LLM_API_KEY:-none}
NVIDIA_NIM_API_KEY=${NVIDIA_NIM_API_KEY:-}
LITELLM_MASTER_KEY=${LITELLM_MASTER_KEY:?}
LITELLM_SALT_KEY=${LITELLM_SALT_KEY:?}
DATABASE_URL=postgresql://postgres:${POSTGRES_PASSWORD:?}@postgres:5432/litellm
LANGFUSE_PUBLIC_KEY=${LANGFUSE_PUBLIC_KEY:?}
LANGFUSE_SECRET_KEY=${LANGFUSE_SECRET_KEY:?}
ENV
    secret git-proxy <<ENV
SFAI_GIT_PROXY_ADMIN_TOKEN=${SFAI_GIT_PROXY_ADMIN_TOKEN:?}
SFAI_GIT_PROXY_GITHUB_TOKEN=${SFAI_GITHUB_TOKEN:-}
ENV
    secret mcp <<ENV
SFAI_DATABASE_URL=postgresql+psycopg://sfai:sfai@postgres:5432/sfai
SFAI_MCP_TOKEN_SECRET=${SFAI_MCP_TOKEN_SECRET:?}
SFAI_LITELLM_MASTER_KEY=${LITELLM_MASTER_KEY:?}
SFAI_GIT_PROXY_ADMIN_TOKEN=${SFAI_GIT_PROXY_ADMIN_TOKEN:?}
SFAI_LANGFUSE_PUBLIC_KEY=${LANGFUSE_PUBLIC_KEY:-}
SFAI_LANGFUSE_SECRET_KEY=${LANGFUSE_SECRET_KEY:-}
ENV
  )
  say "secrets litellm, git-proxy, mcp written in gateways"
  helm upgrade --install gateways deploy/charts/gateways --namespace default \
    --set-file litellmConfig=platform/litellm/config.yaml \
    --set "images.litellm=$litellm,images.gitProxy=$git_proxy,images.mcp=$mcp" \
    --wait --timeout 6m > /dev/null
  say "gateways ready: litellm, git-proxy, mcp in namespace gateways"
}

case ${1:-} in
  up)
    command -v k3d > /dev/null || { echo "run scripts/fetch-k8s-tools.sh" >&2; exit 1; }
    docker network inspect sfai_default > /dev/null 2>&1 || { echo "make up first" >&2; exit 1; }
    mkdir -p .work
    if exists; then
      k3d cluster start "$name" > /dev/null
      say "started cluster $name"
    else
      k3d cluster create --config platform/k3d/cluster.yaml
      say "created cluster $name"
    fi
    docker update --cpus "$cpus" "k3d-$name-server-0" > /dev/null
    ( umask 077; k3d kubeconfig get "$name" > "$KUBECONFIG" )
    kubectl wait --for=condition=Ready node --all --timeout=120s > /dev/null
    sync
    say "ready: KUBECONFIG=$KUBECONFIG (${cpus} CPUs, 9 GB)"
    ;;
  sync) sync ;;
  gateways) sync; gateways ;;
  down)
    exists && k3d cluster delete "$name"
    rm -f "$KUBECONFIG"
    ;;
  *) sed -n '2,7p' "$0"; exit 2 ;;
esac

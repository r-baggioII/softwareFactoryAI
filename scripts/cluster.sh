#!/usr/bin/env bash
# The local cluster (ADR 24).
#   scripts/cluster.sh up     create (or start) k3d's cluster `sfai` and apply cluster-base
#   scripts/cluster.sh sync   re-apply cluster-base, with the Compose containers' current IPs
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

sync() {
  local values
  values=$(external_values)
  helm upgrade --install cluster-base deploy/charts/cluster-base --namespace default \
    -f "$values" --wait > /dev/null
  say "cluster-base applied (Compose IPs: $values)"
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
  down)
    exists && k3d cluster delete "$name"
    rm -f "$KUBECONFIG"
    ;;
  *) sed -n '2,7p' "$0"; exit 2 ;;
esac

#!/usr/bin/env bash
# Checks the cluster's base (ADR 24) with throwaway pods; no models, nothing kept.
#   - every namespace enforces Pod Security `restricted`: a privileged pod is refused;
#   - default deny: a pod reaches DNS, and only the Compose services its namespace may;
#   - only `gateways` reaches the internet; a sandbox namespace reaches nothing;
#   - pods in one namespace cannot reach pods in another;
#   - with the gateways deployed (ADR 26): sandboxes reach LiteLLM, MCP and the Git proxy's
#     git port only; the platform reaches LiteLLM and the Git proxy's admin port only.
set -uo pipefail
cd "$(dirname "$0")/.."
export PATH=$PWD/.tools/bin:$PATH
export KUBECONFIG=$PWD/.work/kubeconfig
image=busybox:1.37@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028
tenant_ns=sandboxes-00000000-0000-4000-8000-000000000001
failures=0
pass() { printf '  ok    %s\n' "$*"; }
fail() { printf '  FAIL  %s\n' "$*"; failures=$((failures + 1)); }

pod() {  # namespace, name, command...: a pod that meets `restricted`
  local ns=$1 name=$2; shift 2
  kubectl -n "$ns" apply -f - > /dev/null <<YAML
apiVersion: v1
kind: Pod
metadata: {name: $name, labels: {sfai.dev/check: "true", app: $name}}
spec:
  automountServiceAccountToken: false
  restartPolicy: Never
  securityContext: {runAsNonRoot: true, runAsUser: 65534, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: c
      image: $image
      command: $(printf '%s\n' "$@" | jq -R . | jq -sc .)
      resources: {limits: {cpu: 100m, memory: 32Mi}}
      securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
YAML
}
reach() {  # namespace, pod, host, port: does a TCP connection open within 3 s?
  kubectl -n "$1" exec "$2" -- nc -z -w 3 "$3" "$4" > /dev/null 2>&1
}
expect() {  # want (yes|no), description, namespace, pod, host, port
  local want=$1 what=$2; shift 2
  if reach "$@"; then got=yes; else got=no; fi
  [ "$got" = "$want" ] && pass "$what" || fail "$what (reached: $got)"
}
cleanup() {
  for ns in platform gateways voice "$tenant_ns"; do
    kubectl -n "$ns" delete pod,networkpolicy -l sfai.dev/check=true --wait=false > /dev/null 2>&1
  done
}
trap cleanup EXIT

echo "== Pod Security"
for ns in $(kubectl get ns -l sfai.dev/zone -o name | cut -d/ -f2); do
  [ "$(kubectl get ns "$ns" -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}')" = restricted ] \
    && pass "$ns enforces restricted" || fail "$ns does not enforce restricted"
done
if kubectl -n platform run privileged --image="$image" --dry-run=server \
  --overrides='{"spec":{"containers":[{"name":"privileged","image":"'"$image"'","securityContext":{"privileged":true}}]}}' \
  > /dev/null 2>&1; then fail "a privileged pod was admitted"; else pass "a privileged pod is refused"; fi

echo "== NetworkPolicies"
pod platform client sleep 300
pod gateways client sleep 300 && kubectl -n gateways label pod client sfai.dev/internet=true > /dev/null
pod gateways listener nc -lk -p 8080 -e echo hi
pod "$tenant_ns" client sleep 300
kubectl -n platform wait --for=condition=Ready pod/client --timeout=90s > /dev/null
kubectl -n gateways wait --for=condition=Ready pod/client pod/listener --timeout=90s > /dev/null
kubectl -n "$tenant_ns" wait --for=condition=Ready pod/client --timeout=90s > /dev/null
listener=$(kubectl -n gateways get pod listener -o jsonpath='{.status.podIP}')
# A positive control: with a policy that lets gateways' client in, the listener answers, so a
# "no" below is the policies' doing and not a broken listener.
kubectl -n gateways apply -f - > /dev/null <<YAML
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: check-listener, labels: {sfai.dev/check: "true"}}
spec:
  podSelector: {matchLabels: {app: listener}}
  policyTypes: [Ingress]
  ingress: [{from: [{podSelector: {matchLabels: {app: client}}}], ports: [{port: 8080}]}]
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: check-client, labels: {sfai.dev/check: "true"}}
spec:
  podSelector: {matchLabels: {app: client}}
  policyTypes: [Egress]
  egress: [{to: [{podSelector: {matchLabels: {app: listener}}}], ports: [{port: 8080}]}]
YAML
sleep 2

kubectl -n platform exec client -- nslookup postgres.external.svc.cluster.local > /dev/null 2>&1 \
  && pass "platform resolves names (DNS allowed)" || fail "platform cannot resolve names"
expect yes "platform → Compose postgres" platform client postgres.external.svc.cluster.local 5432
expect yes "platform → Compose temporal" platform client temporal.external.svc.cluster.local 7233
expect no "platform → Compose classifier (gateways only)" platform client classifier.external.svc.cluster.local 8080
expect no "platform → the internet" platform client 1.1.1.1 443
expect yes "gateways client → gateways listener, when a policy allows it" gateways client "$listener" 8080
expect no "platform → a pod in gateways" platform client "$listener" 8080
expect yes "gateways → Compose classifier" gateways client classifier.external.svc.cluster.local 8080
expect no "gateways → Compose keycloak (platform only)" gateways client keycloak.external.svc.cluster.local 8080
expect yes "gateways → the internet" gateways client 1.1.1.1 443
expect no "gateways → the host's private network" gateways client 192.168.48.1 15432
expect no "sandbox → Compose postgres" "$tenant_ns" client postgres.external.svc.cluster.local 5432
expect no "sandbox → the internet" "$tenant_ns" client 1.1.1.1 443
expect no "sandbox → a pod in gateways" "$tenant_ns" client "$listener" 8080

if kubectl -n gateways get deploy litellm git-proxy mcp > /dev/null 2>&1; then
  echo "== Gateways"
  pod gateways plain sleep 300
  pod voice client sleep 300
  kubectl -n gateways wait --for=condition=Ready pod/plain --timeout=90s > /dev/null
  kubectl -n voice wait --for=condition=Ready pod/client --timeout=90s > /dev/null
  gw=gateways.svc.cluster.local
  expect yes "sandbox → litellm" "$tenant_ns" client "litellm.$gw" 4000
  expect yes "sandbox → mcp" "$tenant_ns" client "mcp.$gw" 8080
  expect yes "sandbox → git-proxy's git port" "$tenant_ns" client "git-proxy.$gw" 8080
  expect no "sandbox → git-proxy's admin port" "$tenant_ns" client "git-proxy.$gw" 8081
  expect yes "platform → litellm" platform client "litellm.$gw" 4000
  expect yes "platform → git-proxy's admin port" platform client "git-proxy.$gw" 8081
  expect no "platform → git-proxy's git port" platform client "git-proxy.$gw" 8080
  expect no "platform → mcp" platform client "mcp.$gw" 8080
  expect no "voice → litellm" voice client "litellm.$gw" 4000
  expect no "a gateways pod without sfai.dev/internet → the internet" gateways plain 1.1.1.1 443
  expect no "a gateways pod → litellm (only MCP may)" gateways plain "litellm.$gw" 4000
else
  echo "== Gateways: not deployed (make cluster-gateways); skipped"
fi

echo
if [ "$failures" -eq 0 ]; then echo "cluster check passed"; else echo "$failures check(s) failed"; exit 1; fi

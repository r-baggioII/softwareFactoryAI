#!/usr/bin/env bash
# M3 "done when" (ADR 18): Dev → QA fails → Dev → QA passes → PR ready, as one trace.
#
# Real model calls (the Developer and QA Agents, on $TIER) and a draft PR on the target repo:
# ask the owner first. With FAULT=true (the default) the platform undoes the Developer's
# first green change, keeping its tests, so QA has a bug to catch; FAULT=false runs the plain
# flow, where QA may pass at once.
#
# Usage: scripts/demo-m3.sh            run the demo
#        scripts/demo-m3.sh --check    start what the demo needs, check it, stop (no models)
# Settings: TIER=medium FAULT=true SPEC=scripts/m3-demo/spec.json DEADLINE_MIN=240
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export SFAI_WORKFLOW_TIER=${TIER:-medium}
export SFAI_DEMO_FAULT=${FAULT:-true}
spec=${SPEC:-scripts/m3-demo/spec.json}
deadline=$(( $(date +%s) + ${DEADLINE_MIN:-240} * 60 ))
api=http://127.0.0.1:18000
uv=.tools/bin/uv
logs=.work/demo-m3/$(date +%Y%m%d-%H%M%S)
mkdir -p "$logs"
auth="$logs/auth.curlrc"  # the token, for curl -K; .work/ is not committed
pids=()
stop() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; wait 2>/dev/null || true; }
trap stop EXIT
say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*"; }
listening() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
start() {  # name, then the command
  local name=$1; shift
  "$@" > "$logs/$name.log" 2>&1 &
  pids+=($!)
  say "started $name (log: $logs/$name.log)"
}
wait_for() {  # url
  for _ in $(seq 120); do curl -fsS -o /dev/null "$1" 2>/dev/null && return 0; sleep 1; done
  echo "$1 did not answer; see $logs" >&2; exit 1
}

# The API must be this script's: it starts workflows with the demo's tier and fault.
if listening 18000; then
  echo "Something listens on 18000: stop \`make api\` first; the demo runs its own API." >&2
  exit 1
fi
[ -f "$spec" ] || { echo "missing $spec" >&2; exit 1; }
grep -q '^SFAI_MCP_TOKEN_SECRET=.' .env && grep -q '^SFAI_A2A_TOKEN=.' .env \
  || { echo "run scripts/bootstrap-env.sh first" >&2; exit 1; }
docker compose ps --status running --format '{{.Service}}' | sort > "$logs/services.txt"
for s in postgres litellm git-proxy temporal preview-proxy mcp; do
  grep -qx "$s" "$logs/services.txt" || { echo "$s is not running: make up" >&2; exit 1; }
done

make -s seed > "$logs/seed.log"
start api "$uv" run uvicorn sfai_api.main:app --host 127.0.0.1 --port 18000
listening 18110 || start developer-agent "$uv" run sfai-developer-agent
listening 18111 || start qa-agent "$uv" run sfai-qa-agent
own_worker=false
if ! pgrep -f "bin/sfai-orchestrator worker$" > /dev/null; then
  start worker env PYTHONUNBUFFERED=1 "$uv" run sfai-orchestrator worker
  own_worker=true
fi
wait_for "$api/healthz"
wait_for http://127.0.0.1:18110/.well-known/agent-card.json
wait_for http://127.0.0.1:18111/.well-known/agent-card.json
wait_for http://127.0.0.1:18083/healthz
if $own_worker; then  # it prints this once it is connected to Temporal
  for _ in $(seq 60); do grep -q '^worker on ' "$logs/worker.log" && break; sleep 1; done
  grep -q '^worker on ' "$logs/worker.log" || { echo "the worker did not start; see $logs" >&2; exit 1; }
fi
say "ready: API, both agents, the worker, the MCP servers (tier $SFAI_WORKFLOW_TIER, fault $SFAI_DEMO_FAULT)"
if [ "${1:-}" = "--check" ]; then
  say "check only: nothing was created; stopping what this script started"
  exit 0
fi

( umask 077; printf 'header = "Authorization: Bearer %s"\n' "$(make -s token)" > "$auth" )
item=$(curl -fsS -K "$auth" -H 'Content-Type: application/json' -d @"$spec" "$api/workitems")
id=$(jq -r .id <<< "$item")
trace=$(jq -r .trace_id <<< "$item")
say "Work Item $id: $(jq -r .spec.title <<< "$item")"
say "trace: ${SFAI_LANGFUSE_HOST:-http://127.0.0.1:13000}/project/sfai/traces/$trace"
curl -fsS -K "$auth" -X POST "$api/workitems/$id/confirm" > /dev/null
say "confirmed: the Orchestrator takes over"

last=""
while :; do
  now=$(curl -fsS -K "$auth" "$api/workitems/$id")
  state=$(jq -r .state <<< "$now")
  if [ "$state" != "$last" ]; then
    say "$state  (iteration $(jq -r .iterations <<< "$now"), spent \$$(jq -r .spent_usd <<< "$now"))"
    last=$state
  fi
  case $state in pr_ready|escalated|failed|done|cancelled) break ;; esac
  [ "$(date +%s)" -lt "$deadline" ] || { say "deadline reached at $state"; break; }
  sleep 20
done

curl -fsS -K "$auth" "$api/workitems/$id" > "$logs/workitem.json"
curl -fsS -K "$auth" "$api/workitems/$id/audit" > "$logs/audit.json"
curl -fsS -K "$auth" "$api/workitems/$id/notes" > "$logs/notes.json"
echo
echo "== Work Item $id: $state"
jq -r '"iterations: \(.iterations)  spent: $\(.spent_usd) of $\(.budget_usd)\nPR: \(.pr_url)\npreview: \(.preview_url)"' "$logs/workitem.json"
echo "== what happened (audit log, MCP calls apart)"
jq -r '.[] | select(.action != "mcp.call")
  | "\(.created_at[11:19])  \(.actor_type):\(.actor_id)  \(.action)  \(.payload.to // .payload.verdict // .payload.outcome // ((.payload.undone // []) | join(", ")))"' \
  "$logs/audit.json"
echo "MCP calls: $(jq '[.[] | select(.action == "mcp.call")] | length' "$logs/audit.json")"
echo "== notes from the agents"
jq -r '.[] | "- \(.author): \(.text)"' "$logs/notes.json"
echo "Saved in $logs. The workflow now waits for a review of the PR: nothing is merged."
[ "$state" = pr_ready ]

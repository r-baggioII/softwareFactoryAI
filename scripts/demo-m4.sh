#!/usr/bin/env bash
# M4 "done when" (ADR 23): a recorded call becomes a confirmed Spec and then a PR.
#
# The simulated caller (`sfai-voice-caller`) signs in through Keycloak as the client
# `cliente`, calls the Voice Agent and says the lines of $LINES, one per turn; the call is
# saved as a stereo WAV (left the caller, right the assistant). The caller's "sí" confirms
# the Spec, and the Orchestrator takes the Work Item to a ready PR, as in M3 (no fault).
#
# Real costs: Cartesia credits (the caller's voice, the assistant's speech and the
# transcription), the intake's and both agents' model calls on $TIER, and a draft PR on the
# target repo: ask the owner first.
#
# Usage: scripts/demo-m4.sh            run the demo
#        scripts/demo-m4.sh --check    start what the demo needs, check it, stop (no models)
# Settings: TIER=medium LINES=scripts/m4-demo/lines.txt DEADLINE_MIN=240
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export SFAI_WORKFLOW_TIER=${TIER:-medium}
export SFAI_DEMO_FAULT=false
export LIVEKIT_URL=ws://127.0.0.1:17880
lines=${LINES:-scripts/m4-demo/lines.txt}
deadline=$(( $(date +%s) + ${DEADLINE_MIN:-240} * 60 ))
api=http://127.0.0.1:18000
uv=.tools/bin/uv
logs=.work/demo-m4/$(date +%Y%m%d-%H%M%S)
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
wait_log() {  # name, pattern: what a process prints once it is ready
  for _ in $(seq 90); do grep -qiE "$2" "$logs/$1.log" && return 0; sleep 1; done
  echo "$1 did not start; see $logs/$1.log" >&2; exit 1
}

# The API must be this script's: it starts workflows with the demo's tier and no fault.
if listening 18000; then
  echo "Something listens on 18000: stop \`make api\` first; the demo runs its own API." >&2
  exit 1
fi
[ -f "$lines" ] || { echo "missing $lines" >&2; exit 1; }
for key in SFAI_MCP_TOKEN_SECRET SFAI_A2A_TOKEN SFAI_VOICE_TOKEN_SECRET LIVEKIT_API_KEY \
  SFAI_KEYCLOAK_DEMO_PASSWORD; do
  grep -q "^$key=." .env || { echo "$key is missing: run scripts/bootstrap-env.sh" >&2; exit 1; }
done
grep -q '^CARTESIA_API_KEY=.' .env || { echo "CARTESIA_API_KEY is missing in .env" >&2; exit 1; }
docker compose ps --status running --format '{{.Service}}' | sort > "$logs/services.txt"
for s in postgres litellm git-proxy temporal preview-proxy mcp keycloak livekit; do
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
own_voice=false
if ! pgrep -f "bin/sfai-voice (dev|start)" > /dev/null; then
  start voice "$uv" run sfai-voice start
  own_voice=true
fi
wait_for "$api/healthz"
wait_for http://127.0.0.1:18110/.well-known/agent-card.json
wait_for http://127.0.0.1:18111/.well-known/agent-card.json
wait_for http://127.0.0.1:18083/healthz
$own_worker && wait_log worker '^worker on '
$own_voice && wait_log voice 'registered worker'
( umask 077; printf 'header = "Authorization: Bearer %s"\n' "$(make -s token ARGS=--keycloak)" > "$auth" )
curl -fsS -K "$auth" -o /dev/null "$api/workitems" \
  || { echo "the API refused the Keycloak token; see $logs/api.log" >&2; exit 1; }
say "ready: API, both agents, the worker, the voice worker, the MCP servers, a Keycloak token (tier $SFAI_WORKFLOW_TIER)"
if [ "${1:-}" = "--check" ]; then
  say "check only: no call, nothing created; stopping what this script started"
  exit 0
fi

say "the call: $(grep -c . "$lines") lines from $lines"
SFAI_TOKEN=$(sed -E 's/.*Bearer ([^"]+)".*/\1/' "$auth") PYTHONUNBUFFERED=1 \
  "$uv" run sfai-voice-caller --lines "$lines" --record "$logs/call.wav" \
  --result "$logs/call.json" | tee "$logs/call.txt"
sid=$(jq -r .session_id "$logs/call.json")
curl -fsS -K "$auth" "$api/intake/sessions/$sid" > "$logs/session.json"
jq -r '.messages[] | "\(.role): \(.text)\n"' "$logs/session.json" > "$logs/transcript.txt"
id=$(jq -r '.workitem_id // empty' "$logs/call.json")
if [ -z "$id" ]; then
  say "the call ended without a confirmed Spec ($(jq -r .state "$logs/call.json")); see $logs"
  exit 1
fi

item=$(curl -fsS -K "$auth" "$api/workitems/$id")
say "Work Item $id: $(jq -r .spec.title <<< "$item")"
say "trace: ${SFAI_LANGFUSE_HOST:-http://127.0.0.1:13000}/project/sfai/traces/$(jq -r .trace_id <<< "$item")"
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
echo
echo "== Work Item $id: $state"
jq -r '"iterations: \(.iterations)  spent: $\(.spent_usd) of $\(.budget_usd)\nPR: \(.pr_url)\npreview: \(.preview_url)"' "$logs/workitem.json"
echo "== the confirmed Spec"
jq -r '.spec | "\(.type): \(.title)\n\(.description)\n" + ([.acceptance_criteria[] | "- \(.id): \(if .given then "given \(.given), " else "" end)when \(.when), then \(.then)"] | join("\n"))' "$logs/workitem.json"
echo "== what happened (audit log, MCP calls apart)"
jq -r '.[] | select(.action != "mcp.call")
  | "\(.created_at[11:19])  \(.actor_type):\(.actor_id)  \(.action)  \(.payload.to // .payload.verdict // .payload.outcome // "")"' \
  "$logs/audit.json"
echo "Saved in $logs: call.wav (the recording), transcript.txt, workitem.json, audit.json."
echo "The workflow now waits for a review of the PR: nothing is merged."
[ "$state" = pr_ready ]

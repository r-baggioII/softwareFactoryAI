#!/usr/bin/env bash
# M0 "done when": a Work Item created with curl appears as a trace in Langfuse.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
api=http://127.0.0.1:18000
auth_file=$(mktemp); trap 'rm -f "$auth_file"' EXIT

# Credentials go through files, so they do not show up in the process list.
printf 'header = "Authorization: Bearer %s"\n' "$(make -s token)" > "$auth_file"
item=$(curl -fsS -K "$auth_file" -H 'Content-Type: application/json' \
  -d @scripts/demo-work-item.json "$api/workitems")
trace_id=$(jq -r .trace_id <<< "$item")
jq '{id, state, repo, title: .spec.title, budget_usd, trace_id}' <<< "$item"

printf 'user = "%s:%s"\n' "$LANGFUSE_PUBLIC_KEY" "$LANGFUSE_SECRET_KEY" > "$auth_file"
echo "Waiting for the trace in Langfuse..."
for _ in $(seq 60); do
  # v4 of Langfuse serves traces through the observations endpoint.
  if trace=$(curl -fsS -K "$auth_file" \
      "$SFAI_LANGFUSE_HOST/api/public/v2/observations?traceId=$trace_id&fields=core,basic" 2>/dev/null) \
    && [ "$(jq '.data | length' <<< "$trace")" -ge 2 ]; then
    jq -e --arg id "$trace_id" 'all(.data[]; .traceId == $id)' <<< "$trace" > /dev/null
    jq '{spans: [.data[] | {name, root: .isRootObservation, traceId}]}' <<< "$trace"
    echo "OK: http://localhost:13000/project/sfai/traces/$trace_id"
    exit 0
  fi
  sleep 2
done
echo "FAILED: no trace $trace_id in Langfuse after 2 minutes" >&2
exit 1

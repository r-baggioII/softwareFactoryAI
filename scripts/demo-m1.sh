#!/usr/bin/env bash
# M1 "done when": hand-written Specs produce draft PRs, and at least 2 pass the repo tests.
# Each run calls the Gemini free tier many times, so this runs the Specs one by one with a
# pause between them. Usage: scripts/demo-m1.sh [spec files...]
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
api=http://127.0.0.1:18000
base=${BASE_BRANCH:-main}
tier=${TIER:-small}
pause=${PAUSE:-90}
auth_file=$(mktemp); trap 'rm -f "$auth_file"' EXIT
printf 'header = "Authorization: Bearer %s"\n' "$(make -s token)" > "$auth_file"

specs=("$@")
[ ${#specs[@]} -gt 0 ] || specs=(scripts/m1-specs/*.json)
mkdir -p .work/m1
for spec in "${specs[@]}"; do
  name=$(basename "$spec" .json)
  item=$(curl -fsS -K "$auth_file" -H 'Content-Type: application/json' -d @"$spec" "$api/workitems")
  id=$(jq -r .id <<< "$item")
  echo "== $name: Work Item $id"
  .tools/bin/uv run sfai-dev-run "$id" --tier "$tier" --base-branch "$base" \
    | tee ".work/m1/$name.json" | tail -n 25 || true
  [ "$spec" = "${specs[-1]}" ] || sleep "$pause"
done

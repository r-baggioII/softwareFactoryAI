#!/usr/bin/env bash
# Runs inside the sandbox image. Writes before.json and after.json to $1.
set -euo pipefail
out=$1
source "$out/task.env"
export DB_HOST=sfai-target-pg DB_USERNAME=postgres DB_PASSWORD=postgres
repo=/work/medusa
jest="$repo/node_modules/.bin/jest"
vitest="$repo/node_modules/.bin/vitest"
mapfile -t tests < "$out/tests.txt"
mapfile -t hidden < "$out/hidden.txt"
integration=false
[[ "${tests[0]}" == */integration-tests/* ]] && integration=true

checkout() {
  cd "$repo"
  git reset -q --hard
  git clean -fdq
  git checkout -q --detach "$1"
  local lock
  lock=$(sha256sum yarn.lock | cut -c1-64)
  if [ "$(cat /work/installed-lock 2>/dev/null)" != "$lock" ]; then
    yarn install --immutable
    echo "$lock" > /work/installed-lock
  fi
}

build() {
  cd "$repo"
  local name
  name=$(node -p "require('./$PACKAGE/package.json').name")
  # Integration tests load the built package; the others import from src.
  local filters=(--filter="$name^...")
  if $integration; then filters=(--filter="$name" --filter=@medusajs/link-modules); fi
  npx turbo run build "${filters[@]}" --concurrency=4 --no-daemon --output-logs=errors-only
  if $integration; then bash /scripts/link-modules.sh; fi
}

run_tests() {
  cd "$repo/$PACKAGE"
  local files=("${tests[@]/#$PACKAGE\//}")
  # A failing test is a result here, not an error.
  if [ "$RUNNER" = vitest ]; then
    timeout 300 "$vitest" --run --reporter=json --outputFile="$1" "${files[@]}" || true
  else
    timeout 420 "$jest" --forceExit --json --outputFile="$1" --runTestsByPath "${files[@]}" || true
  fi
}

checkout "$BASE"
build
git checkout -q "$FIX" -- "${hidden[@]}"
run_tests "$out/before.json"

checkout "$FIX"
build
run_tests "$out/after.json"

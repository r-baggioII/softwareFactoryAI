#!/usr/bin/env bash
# The portal end to end (ADR 21): Playwright signs in through Keycloak as the demo users and
# walks the pages. It runs in the sandbox image, which has Playwright and its browser, on the
# host's network. Needs Keycloak (make up), the API (make api) and the portal (make web).
# The password comes from .env and goes to the browser only; it is never printed.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
shots=${SHOTS:-.work/web-e2e}
mkdir -p "$shots"
chmod 777 "$shots"  # the image's user writes the screenshots
docker run --rm --network host \
  -e SFAI_KEYCLOAK_DEMO_PASSWORD -e SHOTS=/shots -e DEMO_ITEM -e PORTAL_URL \
  -v "$PWD/apps/web/e2e:/e2e-src:ro" -v "$PWD/$shots:/shots" \
  --entrypoint sh sfai/whiteboard-sandbox:dev -c '
    cp -r /e2e-src /tmp/e2e
    ln -s /opt/sfai/deps/node_modules /tmp/e2e/node_modules
    cd /tmp/e2e
    exec node /opt/sfai/deps/node_modules/@playwright/test/cli.js test --config playwright.config.mjs'
echo "Screenshots in $shots"

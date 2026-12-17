#!/usr/bin/env bash
# Module integration tests load modules through `@medusajs/medusa/<module>`, which
# are one-line re-exports. Building the whole app shell would also build Medusa's
# Enterprise-licensed packages, so transpile only the re-exports and skip those.
set -euo pipefail
cd /work/medusa/packages/medusa
files=()
for file in src/modules/*.ts; do
  case "$(basename "$file")" in
    audit.ts | auth-oidc.ts | rbac.ts) ;;
    *) files+=("$file") ;;
  esac
done
rm -rf dist
../../node_modules/.bin/esbuild "${files[@]}" --outdir=dist/modules --format=cjs --platform=node --log-level=warning

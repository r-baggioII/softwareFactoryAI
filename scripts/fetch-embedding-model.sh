#!/usr/bin/env bash
# Downloads the embedding model for the Expander (639 MB, Apache-2.0) and checks its hash.
set -euo pipefail
cd "$(dirname "$0")/.."
file=Qwen3-Embedding-0.6B-Q8_0.gguf
revision=370f27d7550e0def9b39c1f16d3fbaa13aa67728
sha256=06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439
mkdir -p models
if [ ! -f "models/$file" ]; then
  curl -fL --retry 3 -C - -o "models/$file.part" \
    "https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/$revision/$file"
  mv "models/$file.part" "models/$file"
fi
echo "$sha256  models/$file" | sha256sum -c -

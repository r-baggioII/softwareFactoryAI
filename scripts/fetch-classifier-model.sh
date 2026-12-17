#!/usr/bin/env bash
# Downloads the classifier weights (1.28 GB, Apache-2.0) and checks their hash.
set -euo pipefail
cd "$(dirname "$0")/.."
file=Qwen3.5-2B-Q4_K_M.gguf
revision=f6d5376be1edb4d416d56da11e5397a961aca8ae
sha256=aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223
mkdir -p models
if [ ! -f "models/$file" ]; then
  curl -fL --retry 3 -C - -o "models/$file.part" \
    "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/$revision/$file"
  mv "models/$file.part" "models/$file"
fi
echo "$sha256  models/$file" | sha256sum -c -

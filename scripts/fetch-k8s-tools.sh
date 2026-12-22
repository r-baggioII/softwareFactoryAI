#!/usr/bin/env bash
# Downloads k3d, kubectl and Helm into .tools/bin (ADR 24), pinned and checked by hash.
# k3d 5.9.0 (23 MB, github.com/k3d-io/k3d), kubectl 1.37.4 (59 MB, dl.k8s.io; matches the
# cluster's k3s), Helm 4.3.3 (19 MB, get.helm.sh). Hashes are the ones the projects publish.
set -euo pipefail
cd "$(dirname "$0")/.."
bin=.tools/bin
mkdir -p "$bin"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

fetch() {  # name, url, sha256
  [ -f "$bin/$1.src" ] && echo "$3  $bin/$1.src" | sha256sum -c --quiet - 2>/dev/null && return 0
  curl -fsSL --retry 3 -o "$tmp/$1" "$2"
  echo "$3  $tmp/$1" | sha256sum -c --quiet -
  cp "$tmp/$1" "$bin/$1.src"  # what was checked, so a second run skips the download
}

fetch k3d https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64 \
  06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0
install -m 0755 "$bin/k3d.src" "$bin/k3d"
fetch kubectl https://dl.k8s.io/release/v1.37.4/bin/linux/amd64/kubectl \
  dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8
install -m 0755 "$bin/kubectl.src" "$bin/kubectl"
fetch helm https://get.helm.sh/helm-v4.3.3-linux-amd64.tar.gz \
  6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
tar -xzf "$bin/helm.src" -C "$tmp" linux-amd64/helm
install -m 0755 "$tmp/linux-amd64/helm" "$bin/helm"

"$bin/k3d" version | head -1
"$bin/kubectl" version --client | head -1
"$bin/helm" version --short

#!/bin/bash
# Pack a staged backend for the updater, on Linux or macOS. CI signs the manifest, which fixes the archive's hash.
set -euo pipefail
umask 022
stage="${1:?Usage: package.sh STAGING OUTPUT}"
output="${2:?Usage: package.sh STAGING OUTPUT}"
mkdir "$output"
sha256() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi; }
options=(--no-xattrs --no-acls)
if [[ "$(uname -s)" == Darwin ]]; then options+=(--no-fflags); fi
COPYFILE_DISABLE=1 tar "${options[@]}" -czf "$output/backend.tar.gz" -C "$stage/app" .
jq -c --arg bundle "$(sha256 <"$output/backend.tar.gz" | cut -d' ' -f1)" \
  --argjson size "$(wc -c <"$output/backend.tar.gz")" \
  '{schema: 1, commit, number, backend, bundle: $bundle, size: $size}' "$stage/app/release.json" >"$output/manifest.json"

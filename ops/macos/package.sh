#!/bin/bash
# Pack a staged backend for the updater. The manifest is what CI signs, and it fixes the archive's hash.
set -euo pipefail
umask 022
stage="${1:?Usage: package.sh STAGING OUTPUT}"
output="${2:?Usage: package.sh STAGING OUTPUT}"
mkdir "$output"
COPYFILE_DISABLE=1 tar --no-xattrs --no-acls --no-fflags -czf "$output/backend.tar.gz" -C "$stage/app" .
jq -c --arg bundle "$(shasum -a 256 "$output/backend.tar.gz" | cut -d' ' -f1)" \
  --argjson size "$(stat -f %z "$output/backend.tar.gz")" \
  '{schema: 1, commit, number, backend, bundle: $bundle, size: $size}' "$stage/app/release.json" >"$output/manifest.json"

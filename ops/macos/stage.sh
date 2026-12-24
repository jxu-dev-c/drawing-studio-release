#!/bin/bash
# Build the backend from a clean checkout. CI packages the result, and the first installation uses it directly.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
stage="${1:?Usage: stage.sh /absolute/path/to/new/staging}"
[[ "$stage" == /* && ! -e "$stage" ]] || { echo "Choose a new absolute path." >&2; exit 1; }
[[ -z "$(git status --porcelain)" ]] || { echo "Commit or stash your changes first." >&2; exit 1; }

# Everything that ends up in app/. Its fingerprint tells the updater whether a restart is needed.
sources=(backend colab workflows requirements.lock LICENSE ops/macos/backup.py ops/macos/stage.sh web/public/privacy.html)
fingerprint="$(git ls-tree -r HEAD -- "${sources[@]}" | grep -v $'\tbackend/test_' | shasum -a 256 | cut -d' ' -f1)"

mkdir -p "$stage/app/ops/macos" "$stage/app/web/public" "$stage/config" "$stage/ops"
cp web/public/privacy.html "$stage/app/web/public/"
cp -R backend colab workflows requirements.lock LICENSE "$stage/app/"
cp ops/macos/backup.py "$stage/app/ops/macos/"
cp ops/macos/{install,enable-updates,update}.sh "$stage/ops/"
rm -f "$stage"/app/backend/test_*.py
find "$stage/app" -name __pycache__ -type d -prune -exec rm -rf '{}' +
# CI sets the number for builds of main. Code staged by hand has none.
printf '{"commit": "%s", "number": %d, "backend": "%s"}\n' \
  "$(git rev-parse HEAD)" "${DRAWING_BUILD_NUMBER:-0}" "$fingerprint" >"$stage/app/release.json"
# The Mac installs builds only from this repository.
git remote get-url origin | sed -E 's#^.*github\.com[:/]##; s#\.git$##' >"$stage/repository"

uv venv --python /opt/homebrew/bin/python3.12 --relocatable "$stage/app/.venv"
uv pip install --python "$stage/app/.venv/bin/python" --require-hashes --only-binary :all: -r requirements.lock
"$stage/app/.venv/bin/python" ops/macos/launchd.py "$stage/plists"
plutil -lint "$stage"/plists/*.plist
echo 'Staged the backend. Supply the private files in config/ before installing.'

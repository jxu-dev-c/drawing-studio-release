#!/bin/bash
# Build the backend from a clean checkout. CI packages the result. A first installation runs this on the Mac.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
stage="${1:?Usage: stage.sh /absolute/path/to/new/staging}"
[[ "$stage" == /* && ! -e "$stage" ]] || { echo "Choose a new absolute path." >&2; exit 1; }
[[ -z "$(git status --porcelain)" ]] || { echo "Commit or stash your changes first." >&2; exit 1; }

sha256() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi; }
# Everything that ends up in app/. Its fingerprint tells the updater whether a restart is needed.
sources=(backend colab workflows requirements.lock LICENSE ops/macos/backup.py ops/macos/stage.sh web/public/privacy.html)
fingerprint="$(git ls-tree -r HEAD -- "${sources[@]}" | grep -v $'\tbackend/test_' | sha256 | cut -d' ' -f1)"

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

python=/opt/homebrew/opt/python@3.12/bin/python3.12
if [[ "$(uname -s)" == Darwin ]]; then
  uv venv --python "$python" --relocatable "$stage/app/.venv"
  uv pip install --python "$stage/app/.venv/bin/python" --require-hashes --only-binary :all: -r requirements.lock
  "$stage/app/.venv/bin/python" ops/macos/launchd.py "$stage/plists"
  plutil -lint "$stage"/plists/*.plist
  echo 'Staged the backend. Supply the private files in config/ before installing.'
  exit 0
fi

# GitHub rarely has a free Mac, so CI builds on Linux: same locked wheels for Apple Silicon, then
# point the environment at the Mac's Python. Such a stage is only for package.sh, not for install.sh.
venv="$stage/app/.venv"
uv venv --python 3.12 --relocatable "$venv"
uv pip install --python "$venv/bin/python" --python-platform aarch64-apple-darwin \
  --require-hashes --only-binary :all: -r requirements.lock
rm -rf "${venv:?}/lib64"
ln -sfn "$python" "$venv/bin/python"
sed -i "s#^home = .*#home = ${python%/*}#" "$venv/pyvenv.cfg"
libraries="$(find "$venv" -name '*.so' -exec file -b {} +)"
if [[ -z "$libraries" ]] || grep -v 'Mach-O.*arm64' <<<"$libraries"; then
  echo 'The build contains libraries for another platform.' >&2
  exit 1
fi
echo 'Built the backend for Apple Silicon.'

#!/bin/bash
# Run as the deployment operator from an inspected checkout on the target Mac.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
stage="${1:?Usage: stage.sh /absolute/path/to/new/staging}"
[[ "$stage" == /* && ! -e "$stage" ]] || { echo "Choose a new absolute path." >&2; exit 1; }
mkdir -p "$stage/app/ops" "$stage/app/web/public" "$stage/config"
cp web/public/privacy.html "$stage/app/web/public/"
cp -R backend colab workflows requirements.txt LICENSE "$stage/app/"
cp -R ops/macos "$stage/app/ops/"
find "$stage/app" -name __pycache__ -type d -prune -exec rm -rf '{}' +
uv venv --python /opt/homebrew/bin/python3.12 --relocatable "$stage/app/.venv"
uv pip install --python "$stage/app/.venv/bin/python" -r requirements.txt
"$stage/app/.venv/bin/python" ops/macos/launchd.py "$stage/plists"
plutil -lint "$stage"/plists/*.plist
echo 'Staged the backend. Supply the private files in config/ before installing.'

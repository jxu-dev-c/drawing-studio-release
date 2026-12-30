#!/usr/bin/env bash
set -euo pipefail

ANDROID_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$ANDROID_DIR/.." && pwd)"
PY_DIR="$ANDROID_DIR/app/src/main/python"
ASSETS_DIR="$ANDROID_DIR/app/src/main/assets/studio"

if [ ! -f "$ROOT_DIR/web/dist/index.html" ]; then
  echo "[Error] Missing $ROOT_DIR/web/dist/index.html. Build web frontend first."
  exit 1
fi

rm -rf "$ASSETS_DIR"
mkdir -p "$PY_DIR/backend" "$PY_DIR/colab" "$ASSETS_DIR/web/dist" "$ASSETS_DIR/workflows"
rm -f "$PY_DIR/backend"/*.py "$PY_DIR/colab"/*.py

# Copy backend modules (exclude unit tests and pycache)
for f in "$ROOT_DIR"/backend/*.py; do
  base="$(basename "$f")"
  case "$base" in
    test_*.py) continue ;;
  esac
  cp "$f" "$PY_DIR/backend/$base"
done

cp "$ROOT_DIR/backend/workflow_catalog.json" "$PY_DIR/backend/"

# Copy Colab bootstrap scripts needed by backend/runtime.py and backend/llm_runtime.py
for cf in "$ROOT_DIR"/colab/*.py; do
  [ -f "$cf" ] && cp "$cf" "$PY_DIR/colab/$(basename "$cf")"
done
[ -f "$ROOT_DIR/colab/__init__.py" ] || : > "$PY_DIR/colab/__init__.py"

# Copy built frontend dist + public workflows into APK assets
cp -r "$ROOT_DIR/web/dist/." "$ASSETS_DIR/web/dist/"
for wf in "$ROOT_DIR"/workflows/*.json; do
  cp "$wf" "$ASSETS_DIR/workflows/"
done

echo "[OK] Staged embedded Android assets:"
echo "  Python backend files : $(ls -1 "$PY_DIR/backend" | wc -l)"
echo "  Workflows JSON files : $(ls -1 "$ASSETS_DIR/workflows" | wc -l)"
echo "  Frontend dist index  : $(ls -lh "$ASSETS_DIR/web/dist/index.html")"

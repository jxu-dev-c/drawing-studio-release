#!/bin/bash
# Install, update and roll back the real services. Only for a disposable CI Mac: it creates a
# system account and LaunchDaemons. Downloads and signature checks are replaced, nothing else is.
set -euo pipefail
[[ "${CI:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo 'Runs only on a GitHub-hosted Mac.' >&2; exit 1; }
cd "$(dirname "$0")/../.."
base=/Library/DrawingStudio
temp="$(mktemp -d /private/tmp/drawing-service.XXXXXX)"
finish() {
  local code=$?
  if ((code)); then sudo tail -n 60 "$base"/deploy/update.log "$base"/data/backend.log || true; fi
  exit "$code"
}
trap finish EXIT

commit() { git -c user.name=ci -c user.email=ci@example.org commit -qam "$1"; }
build() { # NUMBER
  rm -rf "$temp/stage" "$temp/remote"
  DRAWING_BUILD_NUMBER="$1" bash ops/macos/stage.sh "$temp/stage" >/dev/null 2>&1
  bash ops/macos/package.sh "$temp/stage" "$temp/remote"
  echo '{}' >"$temp/remote/manifest.sigstore.json"
  chmod -R a+rX "$temp"
}
update() {
  # shellcheck disable=SC2016
  sudo REMOTE="$temp/remote" DRAWING_START_TIMEOUT="${1:-60}" /bin/bash -c '
    source /Library/DrawingStudio/deploy/update.sh
    fetch() { cp "$REMOTE/${1##*/}" "$2"; }
    verify() { :; }
    main' || true
}
state() { sudo jq -r "$1" "$base/deploy/status.json"; }
backend_pid() { sudo launchctl print system/org.drawingstudio.backend | awk '/^\tpid = /{print $3}'; }
expect() { [[ "$2" == "$3" ]] || { echo "FAILED: $1: expected $3, got $2" >&2; exit 1; }; echo "ok: $1"; }

# Programs that need private accounts are placeholders here.
for bin in cloudflared age rclone ffmpeg ffprobe; do
  [[ -x "/opt/homebrew/bin/$bin" ]] || printf '#!/bin/sh\nexec sleep 100000\n' | sudo tee "/opt/homebrew/bin/$bin" >/dev/null
  sudo chmod 755 "/opt/homebrew/bin/$bin"
done
bash ops/macos/stage.sh "$temp/first" >/dev/null 2>&1
cat >"$temp/first/config/service.json" <<'JSON'
{"host": "studio.example.org", "team_domain": "example.cloudflareaccess.com", "audience": "test",
 "allowed_emails": ["owner@example.org"], "admin_emails": ["owner@example.org"]}
JSON
echo '{}' >"$temp/first/config/google-oauth-client.json"
echo placeholder >"$temp/first/config/tunnel.token"
sudo bash "$temp/first/ops/install.sh" "$temp/first"
# Stop the timer, so that only this test starts the updater.
sudo launchctl bootout system/org.drawingstudio.updater
for _ in {1..60}; do curl -fsS -o /dev/null http://127.0.0.1:8790/privacy 2>/dev/null && break; sleep 1; done
expect 'installed service answers' "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/privacy)" 200
expect 'API needs a login' "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: studio.example.org' http://127.0.0.1:8790/api/tasks)" 401
sudo sqlite3 "$base/data/studio.sqlite3" "INSERT INTO records (kind, id, payload) VALUES ('settings', 'probe', '{}')" 2>/dev/null ||
  sudo sqlite3 "$base/data/studio.sqlite3" "CREATE TABLE probe (id); INSERT INTO probe VALUES (1)"
sudo chown _drawingstudio:_drawingstudio "$base"/data/studio.sqlite3*
rows() { sudo sqlite3 "$base/data/studio.sqlite3" 'SELECT count(*) FROM records'; }
before="$(rows)"

# The runner's own verification tool must work as nobody, inside the sandbox.
sudo -n -u nobody /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny file-read* file-write* (subpath "/Users"))' \
  /opt/homebrew/bin/gh --version >/dev/null
echo 'ok: gh runs as nobody in the sandbox'

build 1001
update
expect 'first automatic build' "$(state .state)/$(state .deployed.number)" current/1001
expect 'files belong to root' "$(stat -L -f %Su "$base/app/backend/main.py" 2>/dev/null || sudo stat -L -f %Su "$base/app/backend/main.py")" root
expect 'runs as the service account' "$(ps -o user= -p "$(backend_pid)" | tr -d ' ')" _drawingstudio
pid="$(backend_pid)"

echo >>README.md; commit 'Docs only'
build 1002
update
expect 'other changes do not restart' "$(state .state)/$(state .deployed.number)/$(backend_pid)" "current/1002/$pid"

echo 'raise SystemExit("broken on purpose")' >>backend/main.py; commit 'Broken build'
build 1003
update 25
expect 'broken build rolls back' "$(state .state)/$(state .deployed.number)" failed/1002
expect 'previous build is active' "$(sudo readlink "$base/app")" releases/1001
expect 'service answers after rollback' "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/privacy)" 200
expect 'data is unchanged' "$(rows)" "$before"

git revert --no-edit HEAD >/dev/null 2>&1 || { git config user.name ci; git config user.email ci@example.org; git revert --no-edit HEAD >/dev/null; }
echo '# fixed' >>backend/release.py; commit 'Fixed build'
build 1004
update
expect 'a newer build recovers' "$(state .state)/$(state .deployed.number)" current/1004
sudo test ! -e "$base/deploy/failed"
echo 'All service checks passed'

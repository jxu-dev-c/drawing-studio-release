#!/bin/bash
# Pull, verify and activate the newest build of main. Runs as root every two minutes.
#
#   deploy/repository   the only trusted GitHub repository, OWNER/NAME
#   deploy/current      manifest of the active build
#   deploy/pending      a switch in progress: "NEW OLD" release directory names
#   deploy/failed       number of the newest build that failed to start
#   app -> releases/N   the active build, never modified in place
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

base="${DRAWING_BASE:-/Library/DrawingStudio}"
origin="${DRAWING_ORIGIN:-http://127.0.0.1:8790}"
github="${DRAWING_GITHUB:-https://github.com}"
user=_drawingstudio
service=org.drawingstudio.backend
plist="/Library/LaunchDaemons/$service.plist"
deploy="$base/deploy"
releases="$base/releases"
work=''

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >&2; }

# state: current, waiting, updating, failed, offline or rejected. The backend shows this file to admins.
status() {
  local state="$1" reasons="${2:-[]}" latest='null'
  [[ -n "$work" && -s "$work/verified" ]] && latest="$(jq -c '{commit, number}' "$work/verified")"
  jq -n --arg state "$state" --argjson reasons "$reasons" --argjson latest "$latest" \
    --slurpfile deployed "$deploy/current" \
    '{state: $state, checked_at: now | floor, reasons: $reasons, latest: $latest,
      deployed: ($deployed[0] | {commit, number})}' >"$deploy/status.tmp"
  chgrp "$user" "$deploy/status.tmp"
  chmod 640 "$deploy/status.tmp"
  mv -f "$deploy/status.tmp" "$deploy/status.json"
}

fetch() { # URL FILE MAX_BYTES
  curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 2 --connect-timeout 15 \
    --max-time 900 --max-filesize "$3" -o "$2" "$1"
}

# Homebrew's gh is writable by the Mac's owner, so it never runs as root. It needs no GitHub login.
verify() { # FILE BUNDLE COMMIT
  local home status=0
  home="$(mktemp -d /private/tmp/drawing-verify.XXXXXX)"
  cp "$1" "$home/manifest.json"
  cp "$2" "$home/bundle.json"
  chown -R nobody "$home"
  (cd "$home" && sudo -n -u nobody /usr/bin/env -i PATH=/usr/bin:/bin HOME="$home" GH_CONFIG_DIR="$home" \
    GH_NO_UPDATE_NOTIFIER=1 GH_PROMPT_DISABLED=1 \
    /usr/bin/sandbox-exec -p '(version 1)(allow default)(deny file-read* file-write* (subpath "/Users"))' \
    /opt/homebrew/bin/gh attestation verify manifest.json --bundle bundle.json --repo "$repository" \
      --signer-workflow "$repository/.github/workflows/deploy.yml" --source-ref refs/heads/main \
      --source-digest "$3" --deny-self-hosted-runners) >/dev/null || status=$?
  rm -rf "$home"
  return "$status"
}

ready() { # NUMBER. Prints the reasons not to restart now.
  local control="$base/data/control.json" token body
  if [[ "$1" == 0 ]]; then
    # The build that predates this updater has no readiness endpoint.
    curl -fsS --max-time 5 -o /dev/null "$origin/privacy" && echo '[]'
    return
  fi
  token="$(jq -er .token "$control" 2>/dev/null)" || return 1
  # The service account writes this file. Never let it inject options into a root curl.
  [[ "$token" =~ ^[A-Za-z0-9_-]{20,100}$ ]] || return 1
  # Pass the token on stdin, so that it does not appear in the process list.
  body="$(curl -fsS --max-time 5 -K - "$origin/api/system/ready" <<<"header = \"X-Drawing-Control: $token\"" 2>/dev/null)" || return 1
  jq -ec --argjson number "$1" 'select(.ok and .number == $number) | .blockers' <<<"$body"
}

healthy() { # NUMBER. Two good answers in a row, so a crash loop does not pass.
  local deadline=$((SECONDS + ${DRAWING_START_TIMEOUT:-90})) good=0
  while ((SECONDS < deadline)); do
    if ready "$1" >/dev/null; then good=$((good + 1)); else good=0; fi
    ((good < 2)) || return 0
    sleep 4
  done
  return 1
}

stop() {
  launchctl bootout "system/$service" 2>/dev/null || true
  for _ in {1..40}; do
    launchctl print "system/$service" >/dev/null 2>&1 || return 0
    sleep 1
  done
  log 'The backend did not stop'
  return 1
}

start() {
  for _ in {1..10}; do
    if launchctl bootstrap system "$plist" 2>/dev/null || launchctl print "system/$service" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  log 'The backend could not be loaded'
  return 1
}

activate() { # DIRECTORY NAME
  ln -sfn "releases/$1" "$base/app.next"
  # macOS checks the mode of a link itself, and umask 077 would hide it from the service account.
  chmod -h 755 "$base/app.next"
  mv -fh "$base/app.next" "$base/app"
}

number_of() { jq -r '.number // 0' "$releases/$1/release.json" 2>/dev/null || echo 0; }

# Database and state files only. APFS clones share blocks, so this is instant. The service account
# controls this directory, so root must not follow anything in it: work as that account.
state() { # save, restore or drop
  sudo -n -u "$user" /bin/bash -c '
    set -euo pipefail
    umask 077
    cd "$1"
    files() { find "$1" -maxdepth 1 -type f \( -name "studio.sqlite3*" -o -name "*.json" \) ! -name control.json -print0; }
    case "$2" in
      save) rm -rf .before-update; mkdir .before-update; files . | xargs -0 -J % cp -pc % .before-update/ ;;
      restore) test -s .before-update/studio.sqlite3; files . | xargs -0 rm -f; files .before-update | xargs -0 -J % cp -pc % . ;;
      drop) rm -rf .before-update ;;
    esac' state "$base/data" "$1"
}

finish() { # Decide a switch, also after a power failure in the middle of one.
  local new old
  read -r new old <"$deploy/pending"
  start || true
  if [[ "$(readlink "$base/app")" != "releases/$new" ]]; then
    log "Build $new was interrupted before the switch, $old keeps running"
    rm -f "$deploy/pending"
    return 0
  fi
  if healthy "$(number_of "$new")"; then
    cp "$releases/$new/manifest.json" "$deploy/current"
    rm -f "$deploy/pending" "$deploy/failed"
    state drop || true
    log "Activated build $new"
    local dir
    for dir in "$releases"/*; do
      [[ "${dir##*/}" == "$new" || "${dir##*/}" == "$old" ]] || rm -rf "$dir"
    done
    return 0
  fi
  log "Build $new is not healthy, returning to $old"
  stop
  activate "$old"
  start || true
  if ! healthy "$(number_of "$old")"; then
    # The failed build may have changed the database format. No request succeeded since the snapshot.
    log "Build $old is not healthy either, restoring the state saved before the switch"
    stop
    state restore || log 'No usable snapshot'
    start || true
    healthy "$(number_of "$old")" || log "Build $old still needs attention"
  fi
  number_of "$new" >"$deploy/failed"
  rm -f "$deploy/pending"
  return 1
}

main() {
  local current latest commit blockers old
  repository="$(cat "$deploy/repository")"
  [[ "$repository" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] || { log 'Invalid deploy/repository'; exit 1; }
  shlock -f "$deploy/lock" -p $$ || exit 0
  work="$(mktemp -d "$deploy/work.XXXXXX")"
  trap 'rm -rf "$work" "$deploy/lock"' EXIT

  if [[ -e "$deploy/pending" ]]; then
    finish || { status failed; exit 1; }
  fi
  current="$(jq -er .number "$deploy/current")"

  # A plain download, so it does not use the hourly quota of the GitHub API.
  if ! fetch "$github/$repository/releases/latest/download/manifest.json" "$work/manifest.json" 10000 2>"$work/error"; then
    log "Cannot check for updates: $(tail -1 "$work/error")"
    status offline
    exit 0
  fi
  if ! jq -e '.schema == 1 and (.number | type == "number" and . > 0 and floor == .) and (.size | type == "number")
      and (.commit | test("^[0-9a-f]{40}$")) and (.backend | test("^[0-9a-f]{64}$"))
      and (.bundle | test("^[0-9a-f]{64}$"))' "$work/manifest.json" >/dev/null 2>&1; then
    log 'Rejected a malformed manifest'
    status rejected
    exit 1
  fi
  latest="$(jq -r .number "$work/manifest.json")"
  commit="$(jq -r .commit "$work/manifest.json")"
  # Numbers only grow on main. An old build is never installed again, even if its signature is valid.
  if ((latest <= current)); then status current; exit 0; fi

  local assets="$github/$repository/releases/download/deploy-$latest"
  if ! fetch "$assets/manifest.sigstore.json" "$work/bundle.json" 1000000 2>"$work/error"; then
    log "Cannot download the signature: $(tail -1 "$work/error")"
    status offline
    exit 0
  fi
  if ! verify "$work/manifest.json" "$work/bundle.json" "$commit" 2>"$work/error"; then
    log "Rejected build $latest: $(tail -1 "$work/error")"
    status rejected
    exit 1
  fi
  cp "$work/manifest.json" "$work/verified"

  if [[ "$(jq -r .backend "$work/verified")" == "$(jq -r .backend "$deploy/current")" ]]; then
    cp "$work/verified" "$deploy/current"
    log "Build $latest does not change the backend"
    status current
    exit 0
  fi
  if [[ -s "$deploy/failed" ]] && ((latest <= $(cat "$deploy/failed"))); then status failed; exit 0; fi

  # Prepare everything while the old build keeps running.
  if [[ ! -s "$releases/$latest/manifest.json" ]]; then
    if ! fetch "$assets/backend.tar.gz" "$work/backend.tar.gz" 300000000 2>"$work/error"; then
      log "Cannot download build $latest: $(tail -1 "$work/error")"
      status offline
      exit 0
    fi
    if [[ "$(shasum -a 256 "$work/backend.tar.gz" | cut -d' ' -f1)" != "$(jq -r .bundle "$work/verified")" ]]; then
      log "Rejected build $latest: the archive does not match the manifest"
      status rejected
      exit 1
    fi
    mkdir "$work/app"
    tar -xzf "$work/backend.tar.gz" -C "$work/app" --no-same-owner --no-same-permissions
    cp "$work/verified" "$work/app/manifest.json"
    # The number in the archive is what the running backend reports.
    [[ "$(jq -r .number "$work/app/release.json")" == "$latest" ]] || { log 'Archive number mismatch'; status rejected; exit 1; }
    if [[ -d "$base/bin" ]]; then ln -s ../../bin "$work/app/bin"; fi
    chown -Rh "root:$user" "$work/app"
    chmod -RP u+rwX,g+rX,g-w,o-rwx "$work/app"
    find "$work/app" -type l -exec chmod -h 755 {} +
    rm -rf "${releases:?}/$latest"
    mv "$work/app" "$releases/$latest"
  fi

  old="$(readlink "$base/app")"
  old="${old##*/}"
  # A backend that does not answer cannot be interrupted, so an update may repair it.
  blockers="$(ready "$(number_of "$old")" 2>/dev/null)" || blockers='[]'
  if [[ "$blockers" != '[]' ]]; then
    log "Build $latest waits for: $blockers"
    status waiting "$blockers"
    exit 0
  fi

  log "Switching from $old to build $latest"
  status updating
  echo "$latest $old" >"$deploy/pending"
  if ! { stop && state save && activate "$latest"; }; then
    # For example a full disk. Do not retry every two minutes, each attempt interrupts the service.
    log "Could not switch to build $latest, $old keeps running"
    activate "$old"
    start || true
    echo "$latest" >"$deploy/failed"
    rm -f "$deploy/pending"
    status failed
    exit 1
  fi
  if finish; then status current; else status failed; exit 1; fi
}

# Sourced by the tests.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main; fi

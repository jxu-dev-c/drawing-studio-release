#!/bin/bash
# Move an installed copy to versioned releases and start the updater. Safe to run again.
# Run it again to update the updater itself or the service definitions. The backend restarts.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
base=/Library/DrawingStudio
user=_drawingstudio
stage="${1:?Usage: sudo enable-updates.sh /absolute/path/to/staging}"
[[ $(id -u) == 0 && "$stage" == /* && -d "$base/config" ]] ||
  { echo 'Requires root, an absolute staging path and an existing installation.' >&2; exit 1; }
test -x /opt/homebrew/bin/gh
for tool in jq curl shlock sandbox-exec; do test -x "/usr/bin/$tool"; done
grep -Eq '^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$' "$stage/repository"
for job in backend updater; do plutil -lint "$stage/plists/org.drawingstudio.$job.plist"; done

unload() {
  launchctl bootout "system/$1" 2>/dev/null || true
  for _ in {1..40}; do launchctl print "system/$1" >/dev/null 2>&1 || return 0; sleep 1; done
  echo "$1 did not stop." >&2
  return 1
}
unload org.drawingstudio.updater
unload org.drawingstudio.backend

install -d -o root -g "$user" -m 750 "$base/deploy" "$base/releases"
install -o root -g wheel -m 755 "$stage/ops/update.sh" "$base/deploy/update.sh"
install -o root -g wheel -m 644 "$stage/repository" "$base/deploy/repository"
if [[ ! -L "$base/app" ]]; then
  # Private ffmpeg builds belong to this Mac, not to a release.
  if [[ -d "$base/app/bin" && ! -L "$base/app/bin" ]]; then mv "$base/app/bin" "$base/bin"; fi
  mv "$base/app" "$base/releases/installed"
  if [[ -d "$base/bin" ]]; then ln -s ../../bin "$base/releases/installed/bin"; fi
  ln -s releases/installed "$base/app"
fi
# macOS checks the mode of a link itself, and umask 077 would hide these from the service account.
chmod -h 755 "$base/app"
find "$base/releases" -type l -exec chmod -h 755 {} +
if [[ ! -s "$base/deploy/current" ]]; then
  # Code staged by hand counts as older than any build, so the first check installs the newest.
  echo '{"commit": "", "number": 0, "backend": ""}' >"$base/deploy/current"
fi
for job in backend updater; do
  plist="org.drawingstudio.$job.plist"
  install -o root -g wheel -m 644 "$stage/plists/$plist" "/Library/LaunchDaemons/$plist"
  launchctl bootstrap system "/Library/LaunchDaemons/$plist"
done
echo "Updates enabled. Follow them in $base/deploy/update.log"

#!/bin/bash
# First installation only. Stage an audited release and its virtualenv before using sudo.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
base=/Library/DrawingStudio
user=_drawingstudio
stage="${1:?Usage: sudo install.sh /absolute/path/to/staging}"
[[ $(id -u) == 0 && $(uname -s) == Darwin && "$stage" == /* && ! -e "$base" ]] ||
  { echo 'Requires root, macOS, an absolute staging path and a fresh install.' >&2; exit 1; }
for file in backend/main.py ops/macos/backup.py .venv/bin/python; do test -f "$stage/app/$file"; done
for file in service.json google-oauth-client.json tunnel.token; do test -s "$stage/config/$file"; done
for job in backend tunnel backup updater; do
  test ! -e "/Library/LaunchDaemons/org.drawingstudio.$job.plist"
  plutil -lint "$stage/plists/org.drawingstudio.$job.plist"
done
test -s "$stage/repository" && test -s "$stage/ops/update.sh"
for bin in cloudflared age rclone gh; do test -x "/opt/homebrew/bin/$bin"; done
test -x /usr/bin/sandbox-exec
test -f "$stage/app/web/public/privacy.html"
test -x "$stage/app/bin/ffmpeg" || test -x /opt/homebrew/opt/ffmpeg-full/bin/ffmpeg || test -x /opt/homebrew/bin/ffmpeg
test -x "$stage/app/bin/ffprobe" || test -x /opt/homebrew/opt/ffmpeg-full/bin/ffprobe || test -x /opt/homebrew/bin/ffprobe
# Never adopt an unrelated account, UID, group, or launchd job.
if id "$user" >/dev/null 2>&1 || dscl . -read "/Groups/$user" >/dev/null 2>&1; then
  echo 'Service account or group already exists.' >&2; exit 1
fi
used=$(dscl . -list /Users UniqueID; dscl . -list /Groups PrimaryGroupID)
for number in {499..400}; do
  if ! grep -Eq "[[:space:]]$number$" <<<"$used"; then service_id=$number; break; fi
done
: "${service_id:?No unused system ID}"
dscl . -create "/Groups/$user"
dscl . -create "/Groups/$user" PrimaryGroupID "$service_id"
dscl . -create "/Groups/$user" Password '*'
dscl . -create "/Users/$user"
dscl . -create "/Users/$user" UniqueID "$service_id"
dscl . -create "/Users/$user" PrimaryGroupID "$service_id"
dscl . -create "/Users/$user" UserShell /usr/bin/false
dscl . -create "/Users/$user" NFSHomeDirectory "$base/data"
dscl . -create "/Users/$user" IsHidden 1
dscl . -create "/Users/$user" Password '*'
install -d -o root -g "$user" -m 750 "$base" "$base/config"
install -d -o "$user" -g "$user" -m 700 "$base/data" "$base/data/tmp" "$base/config/private"
ditto --noextattr --noacl "$stage/app" "$base/app"
chown -Rh "root:$user" "$base/app"
chmod -R u+rwX,g+rX,g-w,o-rwx "$base/app"
for file in service.json google-oauth-client.json tunnel.token recipient bucket rclone.conf; do
  if [[ -s "$stage/config/$file" ]]; then
    install -o root -g "$user" -m 640 "$stage/config/$file" "$base/config/$file"
  fi
done
bash "$stage/ops/enable-updates.sh" "$stage"
for job in tunnel backup; do
  if [[ "$job" == backup && ! ( -s "$base/config/recipient" && -s "$base/config/bucket" && -s "$base/config/rclone.conf" ) ]]; then
    echo 'Skipping backup job until R2 and the public recipient are configured.' >&2
    continue
  fi
  plist="org.drawingstudio.$job.plist"
  install -o root -g wheel -m 644 "$stage/plists/$plist" "/Library/LaunchDaemons/$plist"
  launchctl bootstrap system "/Library/LaunchDaemons/$plist"
done

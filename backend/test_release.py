"""Version reporting, restart blockers, and the real updater script with its system edges stubbed."""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from . import main, media, test_access
from .release import ActiveRequests, Release

SCRIPT = Path(__file__).resolve().parent.parent / 'ops/macos/update.sh'


class ReleaseRouteTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(test_access.AccessTests.setUpClass.__func__)
    token = test_access.AccessTests.token
    headers = test_access.AccessTests.headers

    async def asyncSetUp(self):
        await test_access.AccessTests.asyncSetUp(self)
        (self.root / 'release.json').write_text(json.dumps({'commit': 'a' * 40, 'number': 7, 'backend': 'b'}))
        status = self.root / 'status.json'
        status.write_text(json.dumps({'state': 'waiting', 'checked_at': 1, 'reasons': ['video'], 'private': 'x'}))
        with patch.dict(os.environ, DRAWING_DEPLOY_STATUS=str(status)):
            self.release = Release(self.root, self.root)
        self.release.announce()
        patcher = patch.multiple(main, release=self.release, model_downloader=None, sync_tasks={}, sync_locks={})
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_readiness_needs_the_private_token_and_version_needs_an_admin(self):
        control = json.loads(self.release.control.read_text())
        self.assertEqual(self.release.control.stat().st_mode & 0o777, 0o600)
        good = {'X-Drawing-Control': control['token'], 'Host': '127.0.0.1:8790'}
        response = await self.client.get('/api/system/ready', headers=good)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()['number'], response.json()['blockers']), (7, []))
        for headers in ({}, {'X-Drawing-Control': 'wrong'}, {'X-Drawing-Control': ''}):
            self.assertIn((await self.client.get('/api/system/ready', headers=headers)).status_code, (401, 403))
        # The token opens nothing else.
        self.assertEqual((await self.client.get('/api/settings', headers=good)).status_code, 403)
        self.assertEqual((await self.client.get('/api/system/version', headers=self.alice)).status_code, 403)
        version = (await self.client.get('/api/system/version', headers=self.admin)).json()
        self.assertEqual((version['commit'], version['update']['state']), ('a' * 40, 'waiting'))
        self.assertNotIn('private', version['update'])
        self.assertNotIn(control['token'], json.dumps(version))
        self.assertGreaterEqual((await self.client.get('/api/auth/status', headers=self.alice)).json()['api_level'], 1)

    async def test_blockers_cover_only_work_that_cannot_resume(self):
        self.assertEqual(main.restart_blockers(), [])
        self.db.save('tasks', {'id': 'q', 'status': 'queued'})
        self.db.save('tasks', {'id': 'r', 'status': 'running', 'prompt_id': 'remote'})
        self.assertEqual(main.restart_blockers(), [])
        self.db.save('tasks', {'id': 's', 'status': 'running'})
        self.assertEqual(main.restart_blockers(), ['task_submit'])
        self.db.delete('tasks', 's')
        # A state left behind by a crash must not block updates for ever. A held lock is real work.
        runtime = SimpleNamespace(handle={'state': 'bootstrapping'}, lifecycle_lock=asyncio.Lock())
        with patch.object(main, 'runtime', runtime):
            self.assertEqual(main.restart_blockers(), [])
            async with runtime.lifecycle_lock:
                self.assertEqual(main.restart_blockers(), ['gpu'])
        with media._video_slot, patch.object(main, 'model_downloader', SimpleNamespace(busy=lambda: True)):
            self.assertEqual(main.restart_blockers(), ['model_download', 'video'])

    async def test_streams_count_until_the_last_byte_but_event_streams_do_not(self):
        release, started = asyncio.Event(), asyncio.Event()

        async def app(scope, receive, send):
            started.set()
            await release.wait()

        wrapped = ActiveRequests(app)
        events = asyncio.create_task(wrapped({'type': 'http', 'path': '/api/events'}, None, None))
        await started.wait()
        self.assertEqual(ActiveRequests.count, 0)
        started.clear()
        upload = asyncio.create_task(wrapped({'type': 'http', 'path': '/api/uploads'}, None, None))
        await started.wait()
        self.assertEqual(main.restart_blockers(), ['requests'])
        release.set()
        await asyncio.gather(events, upload)
        self.assertEqual(ActiveRequests.count, 0)


# Only network, signature, account and launchd calls are replaced. A "broken" release never answers.
STUBS = r'''
source "$SCRIPT"
fetch() { [[ -f "$REMOTE/${1##*/}" ]] || { echo unavailable >&2; return 1; }; cp "$REMOTE/${1##*/}" "$2"; }
verify() { [[ ! -e "$REMOTE/bad-signature" && "$3" =~ ^[0-9a-f]{40}$ ]]; }
chown() { :; }
chgrp() { :; }
sleep() { command sleep 0.02; }
sudo() { shift 3; "$@"; }
launchctl() {
  echo "$1" >>"$REMOTE/launchctl"
  case "$1" in
    print) [[ -e "$REMOTE/running" ]] ;;
    bootout) rm -f "$REMOTE/running" ;;
    bootstrap)
      touch "$REMOTE/running"
      if [[ -e "$base/app/migrates" ]]; then echo new-format >"$base/data/studio.sqlite3"; fi ;;
  esac
}
curl() {
  [[ -e "$REMOTE/running" && ! -e "$base/app/broken" ]] || return 7
  # The old code cannot read a database that the new code has changed.
  if ! grep -q SQLite "$base/data/studio.sqlite3"; then return 7; fi
  if [[ "$*" == *privacy* ]]; then return 0; fi
  tee -a "$REMOTE/curl-options" | grep "X-Drawing-Control: $(jq -r .token "$base/data/control.json")" >/dev/null || return 22
  jq -c --argjson blockers "$(cat "$REMOTE/blockers" 2>/dev/null || echo '[]')" '{ok: true, number, blockers: $blockers}' "$base/app/release.json"
}
if [[ "$(uname)" != Darwin ]]; then
  # The Linux spelling of the options that only the macOS tools have.
  shlock() { ! { [[ -e "$2" ]] && kill -0 "$(cat "$2")" 2>/dev/null; } && echo "$4" >"$2"; }
  mv() { if [[ "$1" == -fh ]]; then shift; command mv -fT "$@"; else command mv "$@"; fi; }
  # Links have no mode of their own on Linux.
  chmod() { case "$1" in -h) ;; -RP) shift; command chmod -R "$@" ;; *) command chmod "$@" ;; esac; }
  find() { [[ "$*" == *'-exec chmod -h'* ]] || command find "$@"; }
  xargs() { # -0 -J % cp -pc % TARGET
    if [[ "$2" != -J ]]; then command xargs "$@"; return; fi
    local files
    mapfile -d '' files
    cp -p "${files[@]}" "${@: -1}"
  }
  # update.sh runs this one in a second shell.
  export -f xargs
fi
main
'''


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base, self.remote = Path(temp.name) / 'base', Path(temp.name) / 'remote'
        for name in ('data', 'deploy', 'bin', 'releases/installed'):
            (self.base / name).mkdir(parents=True)
        self.remote.mkdir()
        (self.base / 'app').symlink_to('releases/installed')
        (self.base / 'deploy/repository').write_text('owner/studio\n')
        self.write('deploy/current', {'commit': '', 'number': 0, 'backend': ''})
        self.write('data/control.json', {'token': 't' * 43})
        self.write('data/runtime.json', {'state': 'off'})
        with sqlite3.connect(self.base / 'data/studio.sqlite3') as db:
            db.execute('CREATE TABLE records (id)')
        (self.remote / 'running').touch()

    def write(self, name, value):
        (self.base / name).write_text(json.dumps(value))

    def publish(self, number, *markers, backend=None, inner=None):
        manifest = {'schema': 1, 'commit': f'{number:040x}', 'number': number,
                    'backend': hashlib.sha256((backend or str(number)).encode()).hexdigest()}
        with tarfile.open(self.remote / 'backend.tar.gz', 'w:gz') as archive:
            files = {'release.json': json.dumps({**manifest, 'number': inner or number}), **dict.fromkeys(markers, '')}
            for name, text in files.items():
                item = tarfile.TarInfo(name)
                item.size = len(text)
                archive.addfile(item, io.BytesIO(text.encode()))
        content = (self.remote / 'backend.tar.gz').read_bytes()
        manifest.update(bundle=hashlib.sha256(content).hexdigest(), size=len(content))
        (self.remote / 'manifest.json').write_text(json.dumps(manifest))
        (self.remote / 'manifest.sigstore.json').write_text('{}')

    def run_updater(self, state):
        (self.remote / 'launchctl').unlink(missing_ok=True)
        result = subprocess.run(['/bin/bash', '-c', STUBS], capture_output=True, text=True, timeout=50, env={
            'PATH': '/usr/bin:/bin', 'SCRIPT': str(SCRIPT), 'REMOTE': str(self.remote),
            'DRAWING_BASE': str(self.base),
            # Healthy builds answer at once. Only a build that must fail waits for the limit.
            'DRAWING_START_TIMEOUT': '3' if state == 'failed' else '20'})
        written = self.base / 'deploy/status.json'
        self.assertTrue(written.exists(), result.stderr)
        status = json.loads(written.read_text())
        self.assertEqual(status['state'], state, result.stderr)
        self.assertFalse(list((self.base / 'deploy').glob('work.*')))
        self.assertFalse((self.base / 'deploy/lock').exists())
        self.assertTrue((self.remote / 'running').exists(), 'the backend must always be left running')
        self.restarted = 'bootout' in ((self.remote / 'launchctl').read_text() if (self.remote / 'launchctl').exists() else '')
        return status

    def active(self):
        return os.readlink(self.base / 'app').split('/')[-1]

    def test_installs_newest_and_skips_restart_for_web_only_changes(self):
        self.publish(5)
        self.assertEqual(self.run_updater('current')['deployed']['number'], 5)
        self.assertEqual((self.active(), self.restarted), ('5', True))
        self.assertEqual((self.base / 'app/bin').resolve(), (self.base / 'bin').resolve())
        # The service account must be able to read the links themselves on macOS.
        for link in ('app', 'releases/5/bin') if sys.platform == 'darwin' else ():
            self.assertEqual((self.base / link).lstat().st_mode & 0o777, 0o755, link)
        self.assertFalse((self.base / 'data/.before-update').exists())
        self.publish(6, backend='5')
        self.assertEqual(self.run_updater('current')['deployed']['number'], 6)
        self.assertEqual((self.active(), self.restarted), ('5', False))
        for number in (7, 8):
            self.publish(number)
            self.run_updater('current')
        self.assertEqual({p.name for p in (self.base / 'releases').iterdir()}, {'7', '8'})

    def test_never_goes_back_to_an_older_signed_build(self):
        self.publish(5)
        self.run_updater('current')
        self.publish(4)
        self.assertEqual(self.run_updater('current')['deployed']['number'], 5)
        self.assertEqual(self.active(), '5')

    def test_rejects_bad_signature_archive_and_manifest_without_a_restart(self):
        self.publish(5)
        (self.remote / 'bad-signature').touch()
        self.run_updater('rejected')
        (self.remote / 'bad-signature').unlink()
        (self.remote / 'backend.tar.gz').write_bytes(b'changed')
        self.run_updater('rejected')
        self.publish(5, inner=9)
        self.run_updater('rejected')
        (self.remote / 'manifest.json').write_text('{"schema": 1, "number": "5; reboot"}')
        self.run_updater('rejected')
        self.assertEqual((self.active(), self.restarted), ('installed', False))

    def test_waits_for_work_in_progress_and_for_the_network(self):
        self.publish(5)
        self.run_updater('current')
        self.publish(6)
        (self.remote / 'blockers').write_text('["model_download"]')
        status = self.run_updater('waiting')
        self.assertEqual((status['reasons'], status['latest']['number'], self.restarted), (['model_download'], 6, False))
        (self.remote / 'blockers').unlink()
        (self.remote / 'manifest.json').rename(self.remote / 'away')
        self.run_updater('offline')
        (self.remote / 'away').rename(self.remote / 'manifest.json')
        self.run_updater('current')
        self.assertEqual(self.active(), '6')

    def test_returns_to_the_previous_build_and_does_not_retry_until_a_newer_one(self):
        self.publish(5)
        self.run_updater('current')
        with sqlite3.connect(self.base / 'data/studio.sqlite3') as db:
            db.execute("INSERT INTO records VALUES ('kept')")
        before = (self.base / 'data/studio.sqlite3').read_bytes()
        self.publish(6, 'broken')
        self.assertEqual(self.run_updater('failed')['deployed']['number'], 5)
        self.assertEqual(self.active(), '5')
        self.run_updater('failed')
        self.assertFalse(self.restarted)
        self.assertEqual((self.base / 'data/studio.sqlite3').read_bytes(), before)
        self.publish(7)
        self.run_updater('current')
        self.assertEqual(self.active(), '7')

    def test_restores_the_database_only_when_the_previous_build_cannot_read_it(self):
        self.publish(5)
        self.run_updater('current')
        before = (self.base / 'data/studio.sqlite3').read_bytes()
        self.publish(6, 'broken', 'migrates')
        self.run_updater('failed')
        self.assertEqual(self.active(), '5')
        self.assertEqual((self.base / 'data/studio.sqlite3').read_bytes(), before)

    def test_recovers_from_a_power_failure_at_any_point_of_a_switch(self):
        self.publish(5)
        self.run_updater('current')
        self.publish(6)
        for active, expected in (('5', '6'), ('6', '6')):
            with self.subTest(active=active):
                if active == '6':
                    self.publish(5)
                    self.write('deploy/current', json.loads((self.remote / 'manifest.json').read_text()))
                    shutil.copytree(self.base / 'releases/6', self.base / 'releases/5', dirs_exist_ok=True)
                    self.publish(6)
                (self.base / 'app').unlink()
                (self.base / 'app').symlink_to('releases/' + active)
                (self.base / 'deploy/pending').write_text('6 5\n')
                (self.remote / 'running').unlink(missing_ok=True)
                self.assertEqual(self.run_updater('current')['deployed']['number'], 6)
                self.assertEqual(self.active(), expected)
                self.assertFalse((self.base / 'deploy/pending').exists())

    def test_rejects_a_control_file_that_injects_curl_options(self):
        self.publish(5)
        self.run_updater('current')
        self.write('data/control.json', {'token': 'x"\noutput = "/tmp/owned'})
        self.publish(6)
        # Treated as a backend that does not answer. No option reaches curl.
        self.run_updater('failed')
        sent = (self.remote / 'curl-options').read_text()
        self.assertIn('X-Drawing-Control', sent)
        self.assertNotIn('owned', sent)


if __name__ == '__main__':
    unittest.main()

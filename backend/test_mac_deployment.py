"""Offline regressions for the home Mac, Cloudflare origin, and encrypted backups."""
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, patch

from . import comfy
from .database import Database
from .gallery import Gallery
from .media import run_video, save_media
from .oauth_flow import OAuthFlowManager
from .runtime import Runtime, TunnelRequestError
from .tasks import Tasks
from ops.macos import backup, launchd


class HomeMacTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = Database(self.root / 'data/studio.sqlite3')

    def test_launchd_loopback_account_and_no_secrets_in_plists(self):
        launchd.generate(self.root)
        jobs = {p.stem.split('.')[-1]: plistlib.loads(p.read_bytes()) for p in self.root.glob('*.plist')}
        self.assertEqual(set(jobs), {'backend', 'tunnel', 'backup', 'updater'})
        # Root runs only the installed script, never anything from the replaceable app directory.
        updater = jobs.pop('updater')
        self.assertNotIn('UserName', updater)
        self.assertEqual(updater['ProgramArguments'], ['/bin/bash', '/Library/DrawingStudio/deploy/update.sh'])
        self.assertNotIn('homebrew', json.dumps(updater))
        for job in jobs.values():
            self.assertEqual(job['UserName'], '_drawingstudio')
            self.assertEqual(job['Umask'], 0o077)
            self.assertEqual(job['ProgramArguments'][:2], ['/usr/bin/sandbox-exec', '-p'])
            self.assertIn('(subpath "/Users")', job['ProgramArguments'][2])
        for key in ('backend', 'tunnel'):
            self.assertTrue(jobs[key]['KeepAlive'] and jobs[key]['RunAtLoad'])
        argv = jobs['backend']['ProgramArguments']
        self.assertEqual(argv[argv.index('--host') + 1], '127.0.0.1')
        self.assertEqual(argv[argv.index('--workers') + 1], '1')
        self.assertEqual(jobs['backend']['EnvironmentVariables']['DRAWING_AUTH_MODE'], 'access')
        self.assertIn('--token-file', jobs['tunnel']['ProgramArguments'])
        self.assertIn('StartCalendarInterval', jobs['backup'])

    def test_cache_skips_live_task_inputs_and_unarchived_media(self):
        gallery = Gallery(self.db, None, self.root)
        uploads = self.root / 'uploads'
        uploads.mkdir()
        for name in ['selected.png', 'old.png']:
            path = uploads / name
            path.write_bytes(b'input')
            os.utime(path, (1, 1))
        self.db.save('tasks', {'id': 'active', 'status': 'queued', 'prompt': {'1': {'inputs': {'image': 'selected.png'}}}})
        self.db.save('tasks', {'id': 'old', 'status': 'completed', 'prompt': {'1': {'inputs': {'image': 'old.png'}}}})
        original = self.root / 'images/pending.mp4'
        original.write_bytes(b'not archived')
        gallery.trim_private_cache(upload_limit=0)
        self.assertTrue(original.is_file())
        self.assertTrue((uploads / 'selected.png').is_file())
        self.assertFalse((uploads / 'old.png').exists())

    async def test_transient_loss_waits_on_existing_endpoint_without_allocating(self):
        with patch.dict(os.environ, {'DRAWING_DATA': str(self.root / 'data')}):
            runtime = Runtime(lambda: {})
        runtime.handle = {'state': 'ready', 'endpoint': 'known'}
        runtime._assignments = AsyncMock(side_effect=TunnelRequestError('offline', kind='network'))
        disconnected = await runtime.status()
        self.assertTrue(disconnected['reconnecting'])
        runtime.status = AsyncMock(side_effect=[disconnected, {'state': 'ready', 'endpoint': 'known'}])
        tasks = Tasks(self.db, runtime, None, None, None, lambda *_: None)
        self.db.save('tasks', {'id': 'queued', 'status': 'queued'})
        with patch('backend.tasks.asyncio.sleep', new=AsyncMock()):
            self.assertEqual((await tasks._ready('queued'))['state'], 'ready')
        runtime.status = AsyncMock(return_value={'state': 'disconnected', 'endpoint': 'released'})
        with self.assertRaises(RuntimeError):
            await tasks._ready('queued')

    async def test_kernel_video_chunks_round_trip_and_stay_inside_output(self):
        class Kernel:
            async def execute(self, code, **kwargs):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    exec(code, {})
                return {'stdout': stdout.getvalue()}

        origin = self.root / 'input'
        origin.mkdir()
        target = self.root / 'output'
        target.mkdir()
        source = self.root / 'video.mp4'
        source.write_bytes(os.urandom(8123))
        client = comfy.Comfy(Kernel())
        with patch.object(comfy, 'COMFY', str(self.root)), patch.object(comfy, 'MEDIA_CHUNK', 1024):
            await client.upload_input(source, 'drawing-clip.mp4')
            (origin / 'drawing-clip.mp4').rename(target / 'clip.mp4')
            result = io.BytesIO()
            await client.download_output({'filename': 'clip.mp4'}, result)
            self.assertEqual(result.read(), source.read_bytes())
            with self.assertRaises(ValueError):
                await client.download_output({'filename': '../video.mp4'}, io.BytesIO())

    async def test_ffmpeg_serialized_even_across_callers(self):
        calls = []
        running = threading.Lock()

        def fake_run(cmd):
            self.assertTrue(running.acquire(blocking=False))
            try:
                calls.append(cmd)
                time.sleep(.03)
            finally:
                running.release()

        with patch('backend.media.subprocess.run', side_effect=fake_run), patch('backend.media.shutil.which', return_value='present'):
            await asyncio.gather(*(asyncio.to_thread(run_video, ['ffmpeg', '-i', 'a', '-i', 'b', 'out']) for _ in range(3)))
        self.assertEqual(len(calls), 3)
        for cmd in calls:
            self.assertEqual(cmd[-3:], ['-threads', '4', 'out'])
            self.assertEqual(cmd.count('-threads'), 3)
            if os.name == 'posix':
                self.assertEqual(cmd[:3], ['nice', '-n', '10'])

    def test_spooled_copy_is_bounded(self):
        class Bounded(io.BytesIO):
            def read(self, size=-1):
                assert 0 < size <= 1024 * 1024
                return super().read(size)

        data = os.urandom(1024 * 1024 + 5)
        path = self.root / 'large.bin'
        save_media(Bounded(data), path)
        self.assertEqual(path.read_bytes(), data)

    def test_oauth_private_client_file(self):
        path = self.root / 'client.json'
        path.write_text(json.dumps({'web': {'client_id': 'test', 'client_secret': 'private'}}))
        with patch.dict(os.environ, {'DRAWING_GOOGLE_CLIENT_FILE': str(path)}, clear=True):
            manager = OAuthFlowManager(None, None)
            for purpose in ('drive', 'colab'):
                self.assertEqual(manager._env_client(purpose), ('test', 'private'))

    @unittest.skipUnless(shutil.which('age') and shutil.which('age-keygen'), 'age CLI unavailable')
    def test_encrypted_backup_is_allowlisted_and_restore_is_non_destructive(self):
        key = self.root / 'private.agekey'
        subprocess.run(['age-keygen', '-o', str(key)], check=True, capture_output=True)
        recipient = subprocess.check_output(['age-keygen', '-y', str(key)], text=True).strip()
        self.db.save('tasks', {'id': 'queued', 'status': 'queued'})
        private = self.root / 'config/private'
        private.mkdir(parents=True)
        (private / 'drive.json').write_text('{"refresh_token":"test"}')
        (private / 'keys.json').write_text('excluded')
        (private / 'media-keys.txt').write_text('AGE-SECRET-KEY-1EXCLUDED')
        (self.root / 'data/movie.mp4').write_bytes(b'not a backup')
        catalog = self.root / 'data/workflow_catalog.json'
        catalog.write_text('{"hidden":["example"]}')
        encrypted = self.root / 'test.age'
        backup.encrypt(self.root, recipient, encrypted)
        restored = self.root / 'restored'
        backup.restore(encrypted, key, restored)
        self.assertEqual(Database(restored / 'data/studio.sqlite3').get('tasks', 'queued')['status'], 'queued')
        self.assertEqual((restored / 'data/workflow_catalog.json').read_text(), catalog.read_text())
        self.assertTrue((restored / 'config/private/drive.json').is_file())
        self.assertFalse((restored / 'config/private/keys.json').exists())
        self.assertFalse((restored / 'config/private/media-keys.txt').exists())
        self.assertFalse((restored / 'data/movie.mp4').exists())
        with self.assertRaises(FileExistsError):
            backup.restore(encrypted, key, restored)

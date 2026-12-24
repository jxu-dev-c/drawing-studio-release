"""Drive must hold only ciphertext, and that ciphertext plus the key must restore the gallery."""
import asyncio
import io
import json
import logging
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

from . import main, test_access
from .database import Database
from .drive import Drive
from .gallery import Gallery
from .test_gallery_projects import FakeDrive, png_bytes
from .vault import FOLDER, OBJECT, MissingKey, Vault, VaultError

SECRETS = ('月下机密', '绝密项目', 'mp4', 'png', 'image/', 'video/', 'api_workflow')


class VaultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'private/media-keys.txt'
        self.vault = Vault(lambda: self.path)

    def test_generated_key_is_enabled_only_by_importing_its_backup(self):
        key_id, backup = self.vault.generate()
        self.assertFalse(self.path.exists())
        with self.assertRaises(MissingKey):
            self.vault.active()
        self.assertEqual(self.vault.add(backup), key_id)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        second, other = self.vault.generate()
        self.vault.add(other)
        self.assertEqual(self.vault.key_ids(), [key_id, second])
        self.vault.add(backup)
        self.assertEqual(self.vault.active(), key_id)

    def test_invalid_import_never_echoes_input_or_changes_keys(self):
        self.vault.add(self.vault.generate()[1])
        before = self.path.read_bytes()
        two = self.vault.generate()[1] + self.vault.generate()[1]
        for bad in ('AGE-SECRET-KEY-1PRIVATE', '# comment only', two):
            with self.assertRaises(ValueError) as caught:
                self.vault.add(bad)
            self.assertNotIn('PRIVATE', str(caught.exception))
            self.assertEqual(self.path.read_bytes(), before)
        self.path.write_text('damaged')
        with self.assertRaises(VaultError):
            self.vault.add(self.vault.generate()[1])
        self.assertEqual(self.path.read_text(), 'damaged')

    def test_wrong_key_truncation_and_tampering_publish_nothing(self):
        key = self.vault.add(self.vault.generate()[1])
        source = self.root / 'source'
        source.write_bytes(bytes(range(256)) * 1024)
        sealed, target = self.root / 'sealed.age', self.root / 'target'
        self.vault.encrypt(source, sealed, key)
        self.vault.decrypt(sealed, target, key)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        data = sealed.read_bytes()
        for damaged in (data[:-20], data[:-70000], data[:5000] + b'x' + data[5001:], b''):
            sealed.write_bytes(damaged)
            with self.assertRaises(VaultError):
                self.vault.decrypt(sealed, target, key)
            self.assertEqual(target.read_bytes(), source.read_bytes())
        sealed.write_bytes(data)
        other = Vault(lambda: self.root / 'other')
        wrong = other.add(other.generate()[1])
        with self.assertRaises(MissingKey):
            other.decrypt(sealed, self.root / 'none', key)
        with self.assertRaises(VaultError):
            other.decrypt(sealed, self.root / 'none', wrong)
        self.assertEqual({p.name for p in self.root.iterdir()}, {'private', 'source', 'sealed.age', 'target', 'other'})

    @unittest.skipUnless(shutil.which('age'), 'age CLI unavailable')
    def test_backup_opens_files_with_the_standard_age_cli(self):
        key_id, backup = self.vault.generate()
        self.vault.add(backup)
        saved, sealed = self.root / 'backup.agekey', self.root / 'x.age'
        saved.write_text(backup)
        self.vault.encrypt('提示词'.encode(), sealed, key_id)
        plain = subprocess.check_output(['age', '-d', '-i', str(saved), str(sealed)])
        self.assertEqual(plain.decode(), '提示词')


class DriveEncryptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.drive = FakeDrive()
        self.vault = Vault(lambda: self.root / 'private/media-keys.txt')
        self.backup = self.vault.generate()[1]
        self.db, self.gallery = self.service('one')

    def service(self, name, vault=None):
        root = self.root / name
        db = Database(root / 'studio.sqlite3')
        gallery = Gallery(db, self.drive, root, vault=vault or self.vault)
        self.addAsyncCleanup(self.close, gallery)
        return db, gallery

    @staticmethod
    async def close(gallery):
        # Let cache trimming finish. Cancelling its task would leave the worker thread using the database.
        await asyncio.gather(*(t for t in (gallery._trim_task, gallery._preview_trim_task) if t))

    async def settle(self, db=None):
        async with asyncio.timeout(5):
            while (db or self.db).unarchived_ids():
                await asyncio.sleep(.005)

    async def archive(self, prompt='月下机密', project='绝密项目', **kwargs):
        row = await self.gallery.archive('t1', png_bytes(), 'secret.png',
                                         {'prompt': prompt, 'api_workflow': {'1': {}}}, project=project, **kwargs)
        await self.settle()
        return self.db.get('gallery', row['id'])

    def seed_plaintext(self, ident, folder, name='旧提示词'):
        """What the previous version left in Drive and in the database."""
        for suffix, body in (('.png', png_bytes()), ('.json', json.dumps({'id': ident, 'params': {'prompt': name}}).encode())):
            self.drive.files[ident + suffix] = {'id': ident + suffix, 'name': ident + suffix, 'parents': [folder],
                                                'mimeType': 'image/png', 'modifiedTime': '2026-01-01T00:00:00Z', 'bytes': body}

    def assert_opaque(self):
        visible = json.dumps([[f['name'], f['mimeType']] if f['name'].endswith('.png') else f['name']
                              for f in self.drive.files.values()] + list(self.drive.folder_names.values()), ensure_ascii=False)
        content = b''.join(f['bytes'] for f in self.drive.files.values())
        for secret in SECRETS:
            self.assertNotIn(secret, visible)
            # Three random bytes can spell "png", so check only longer strings and the image signature.
            self.assertFalse(len(secret.encode()) > 5 and secret.encode() in content, secret)
        self.assertFalse(b'\x89PNG\r\n' in content)
        for file in self.drive.files.values():
            self.assertTrue(OBJECT.fullmatch(file['name']))
            self.assertTrue(file['bytes'].startswith(b'age-encryption.org/v1'))
        self.assertTrue(all(FOLDER.fullmatch(name) for name in self.drive.folder_names.values()))

    async def test_no_key_keeps_work_local_until_import(self):
        row = await self.gallery.archive('t1', png_bytes(), 'a.png', {'prompt': '月下机密'}, project='绝密项目')
        await asyncio.sleep(.05)
        waiting = self.db.get('gallery', row['id'])
        self.assertEqual(waiting['archive_status'], 'retry')
        self.assertIn('密钥', waiting['archive_error'])
        self.assertTrue(Path(waiting['local_path']).is_file())
        self.assertFalse(self.drive.files or self.drive.folder_names)
        await self.gallery.resume_archives()
        self.assertFalse(self.drive.files)
        self.vault.add(self.backup)
        await self.gallery.resume_archives()
        self.assertEqual(self.db.get('gallery', row['id'])['archive_status'], 'saved')
        self.assert_opaque()

    async def test_ciphertext_and_key_rebuild_an_empty_backend(self):
        self.vault.add(self.backup)
        row = await self.archive(owner_id='access:alice')
        loose = await self.archive(project='')
        await self.gallery.rename_project('绝密项目', '绝密项目二')
        self.assert_opaque()
        descriptors = [f for f in self.drive.files.values() if '.project.' in f['name']]
        self.assertEqual(len(descriptors), 1)
        self.assertFalse(list(self.gallery.sealed.iterdir()))

        # Without the key nothing is imported, changed or deleted.
        before = dict(self.drive.files)
        empty = Vault(lambda: self.root / 'recovered/media-keys.txt')
        db, gallery = self.service('two', empty)
        result = await gallery.sync_from_drive()
        self.assertEqual((result['added'], result['unreadable'], result['missing_keys']), (0, 2, [row['key_id']]))
        empty.add(empty.generate()[1])
        self.assertEqual((await gallery.sync_from_drive())['added'], 0)
        self.assertEqual(db.list('gallery'), [])
        self.assertEqual(self.drive.files, before)

        empty.add(self.backup)
        result = await gallery.sync_from_drive()
        self.assertEqual((result['added'], result['unreadable']), (2, 0))
        restored = db.get('gallery', row['id'])
        for field in ('owner_id', 'width', 'created_at', 'filename', 'media_type', 'key_id'):
            self.assertEqual(restored[field], row[field], field)
        self.assertEqual((restored['project'], restored['params']['prompt']), ('绝密项目二', '月下机密'))
        self.assertIsNone(db.get('gallery', loose['id'])['owner_id'])
        path = await gallery.ensure_local_file(restored)
        self.assertEqual(path.read_bytes(), png_bytes())
        self.assertEqual((await gallery.sync_from_drive())['added'], 0)
        # New work joins the recovered project folder instead of creating another one.
        self.assertEqual(await gallery._sealed_folder('绝密项目二'), restored['drive_parent_id'])

    async def test_lost_upload_response_does_not_duplicate(self):
        self.vault.add(self.backup)
        upload = self.drive.upload
        async def lose_data_response(path, parent=None, name=None):
            result = await upload(path, parent, name)
            if '.data.' in name:
                raise RuntimeError('response lost')
            return result
        self.drive.upload = lose_data_response
        row = await self.gallery.archive('t1', png_bytes(), 'a.png', {}, project='')
        async with asyncio.timeout(5):
            while self.db.get('gallery', row['id'])['archive_status'] == 'pending':
                await asyncio.sleep(.005)
        self.assertTrue(Path(row['local_path']).is_file())
        # The staged ciphertext survives a process restart.
        self.drive.upload = upload
        gallery = Gallery(self.db, self.drive, self.gallery.root, vault=self.vault)
        await asyncio.gather(gallery.resume_archives(), gallery.retry_archive(row))
        self.assertEqual(self.db.get('gallery', row['id'])['archive_status'], 'saved')
        self.assertEqual(len(self.drive.files), 2)

    async def test_key_rotation_reads_old_work_and_survives_partial_recovery(self):
        first = self.vault.add(self.backup)
        old = await self.archive()
        second, other = self.vault.generate()
        self.vault.add(other)
        new = await self.archive()
        self.assertEqual((old['key_id'], new['key_id']), (first, second))
        for row in (old, new):
            self.assertEqual((await self.gallery.ensure_local_file(row)).read_bytes(), png_bytes())
        status = self.gallery.encryption_status()
        self.assertEqual(status['key_id'], second)
        self.assertEqual({k['id']: k['works'] for k in status['keys']}, {first: 1, second: 1})

        # The folder name was sealed with the first key. Work sealed with the second is still restored.
        partial = Vault(lambda: self.root / 'partial')
        partial.add(other)
        db, gallery = self.service('two', partial)
        result = await gallery.sync_from_drive()
        self.assertEqual((result['added'], result['unreadable'], result['missing_keys']), (1, 1, [first]))
        self.assertEqual(db.get('gallery', new['id'])['project'], '绝密项目')
        with self.assertRaises(MissingKey):
            await gallery._fetch(old, self.root / 'x.png')

    async def test_corrupt_drive_copy_leaves_no_local_file(self):
        self.vault.add(self.backup)
        row = await self.archive()
        self.assertFalse(Path(row['local_path']).exists())
        body = self.drive.files[row['drive_file_id']]['bytes']
        self.drive.files[row['drive_file_id']]['bytes'] = body[:-1] + bytes([body[-1] ^ 1])
        with self.assertRaises(VaultError):
            await self.gallery.ensure_local_file(row)
        self.assertFalse(list((self.gallery.root / 'images').iterdir()) or list(self.gallery.sealed.iterdir()))

    async def test_optional_migration_resumes_and_trashes_plaintext_last(self):
        folder = self.drive.add_folder('绝密项目')
        self.seed_plaintext('a' * 32, folder)
        self.seed_plaintext('b' * 32, self.drive.originals_id)
        await self.gallery.sync_from_drive()
        old = self.db.get('gallery', 'a' * 32)
        self.assertEqual((await self.gallery.ensure_local_file(old)).read_bytes(), png_bytes())
        self.assertEqual(self.gallery.encryption_status()['plaintext'], 2)
        self.vault.add(self.backup)
        # New work never shares the folder whose name and metadata are still readable.
        new = await self.archive()
        self.assertNotEqual(new['drive_parent_id'], folder)

        trash = self.drive.trash
        self.drive.trash = AsyncMock(side_effect=RuntimeError('offline'))
        await self.gallery.encrypt_existing()
        self.assertEqual(self.gallery.migration['failed'], 2)
        self.assertEqual(self.gallery.encryption_status()['plaintext'], 2)
        self.assertIn('a' * 32 + '.png', self.drive.files)
        self.assertEqual((await self.gallery.ensure_local_file(self.db.get('gallery', 'a' * 32))).read_bytes(), png_bytes())

        # Even a database rebuilt halfway through recognizes the plaintext as the older copy.
        db, gallery = self.service('two')
        await gallery.sync_from_drive()
        self.assertEqual(len(db.list('gallery')), 3)
        self.assertEqual(gallery.encryption_status()['plaintext'], 2)

        self.drive.trash = trash
        uploads = len(self.drive.upload_calls)
        await self.gallery.encrypt_existing()
        self.assertEqual(self.gallery.migration, {'running': False, 'total': 2, 'done': 2, 'failed': 0, 'error': None})
        self.assertEqual(len(self.drive.upload_calls), uploads)
        self.assertNotIn(folder, self.drive.folder_names)
        self.assertEqual(self.gallery.encryption_status()['plaintext'], 0)
        self.assertEqual(self.db.get('gallery', 'a' * 32)['project'], '绝密项目')
        self.assert_opaque()

    async def test_renaming_an_old_plaintext_project_hides_the_new_name(self):
        folder = self.drive.add_folder('旧项目')
        self.seed_plaintext('a' * 32, folder)
        await self.gallery.sync_from_drive()
        with self.assertRaises(MissingKey):
            await self.gallery.rename_project('旧项目', '绝密项目')
        self.assertEqual(self.drive.folder_names[folder], '旧项目')
        self.vault.add(self.backup)
        await self.gallery.rename_project('旧项目', '绝密项目')
        self.assertTrue(FOLDER.fullmatch(self.drive.folder_names[folder]))
        self.assertEqual((await self.gallery.sync_from_drive())['moved'], 0)
        self.assertEqual(self.db.get('gallery', 'a' * 32)['project'], '绝密项目')
        await self.gallery.delete_project('绝密项目', unassign=True)
        self.assertFalse(self.drive.folder_names)

    async def test_deleting_during_upload_cannot_resurrect_the_work(self):
        self.vault.add(self.backup)
        started, release = asyncio.Event(), asyncio.Event()
        upload = self.drive.upload
        async def slow(*args):
            started.set()
            await release.wait()
            return await upload(*args)
        self.drive.upload = slow
        row = await self.gallery.archive('t1', png_bytes(), 'a.png', {}, project='')
        await started.wait()
        with patch.multiple(main, db=self.db, gallery=self.gallery, drive=self.drive, DATA=self.gallery.root):
            deleting = asyncio.create_task(main.delete_image(row['id']))
            await asyncio.sleep(0)
            release.set()
            await deleting
        self.assertEqual(self.db.list('gallery'), [])
        self.assertFalse(self.drive.files)

    async def test_real_drive_client_adopts_the_staged_ciphertext(self):
        """Drive.upload recognizes the retry by name, size and MD5, before opening a new session."""
        import hashlib
        self.vault.add(self.backup)
        sealed = self.root / 'ds1.x.age'
        self.vault.encrypt(b'metadata', sealed, self.vault.active())
        body = sealed.read_bytes()
        found = {'id': 'kept', 'size': str(len(body)), 'md5Checksum': hashlib.md5(body).hexdigest()}
        drive = Drive(lambda: {})
        drive._request = AsyncMock(return_value=httpx.Response(200, json={'files': [found]}))
        self.assertEqual((await drive.upload(sealed, 'folder', sealed.name))['id'], 'kept')
        self.assertEqual([c.args[0] for c in drive._request.await_args_list], ['GET'])


class EncryptionApiTests(test_access.AccessTests):
    # Reuse the signed Access fixture without repeating its own tests.
    for name in dir(test_access.AccessTests):
        if name.startswith('test_'):
            locals()[name] = None
    del name

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.gallery.vault = Vault(lambda: self.root / 'private/media-keys.txt')
        self.gallery.drive = self.drive = FakeDrive()
        self.drive.oauth = SimpleNamespace(path=self.root / 'private/drive.json')
        drive = patch.object(main, 'drive', self.drive)
        drive.start()
        self.addCleanup(drive.stop)

    async def test_only_admins_manage_keys_and_nobody_reads_them_back(self):
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        routes = [('GET', '/api/encryption'), ('POST', '/api/encryption/generate'),
                  ('POST', '/api/encryption/key'), ('POST', '/api/encryption/migrate')]
        for method, path in routes:
            self.assertEqual((await self.client.request(method, path)).status_code, 401)
            self.assertEqual((await self.client.request(method, path, headers=self.alice, json={})).status_code, 403)
        key = {'Authorization': 'Bearer ' + self.auth.key('local')['key']}
        with patch.object(main, 'access', None):
            for method, path in routes:
                self.assertEqual((await self.client.request(method, path, headers=key, json={})).status_code, 403)
        self.assertEqual((await self.client.post('/api/encryption/migrate', headers=self.admin)).status_code, 503)

        made = await self.client.post('/api/encryption/generate', headers=self.admin)
        self.assertIn('no-store', made.headers['cache-control'])
        backup = made.json()['backup']
        secret = backup.split()[-1]
        self.assertFalse((await self.client.get('/api/encryption', headers=self.admin)).json()['configured'])
        for bad in ({}, [], {'backup': 5}, {'backup': 'x' * 5000}, {'backup': secret[:-3]}):
            res = await self.client.post('/api/encryption/key', headers=self.admin, json=bad)
            self.assertEqual(res.status_code, 400)
            self.assertNotIn(secret[:-3], res.text)
        image = io.BytesIO()
        Image.new('RGB', (8, 8)).save(image, 'PNG')
        row = await self.gallery.archive('t', image.getvalue(), 'a.png', {})
        saved = await self.client.post('/api/encryption/key', headers=self.admin, json={'backup': backup})
        self.assertEqual(saved.status_code, 200)
        async with asyncio.timeout(5):
            while self.db.unarchived_ids():
                await asyncio.sleep(.005)
        self.assertEqual(self.db.get('gallery', row['id'])['key_id'], made.json()['key_id'])
        bodies = [saved.text]
        for path in ('/api/encryption', '/api/settings', '/api/gallery', '/api/gallery/' + row['id'], '/api/oauth/status'):
            with patch.object(main, 'runtime', None):
                bodies.append((await self.client.get(path, headers=self.admin)).text)
        self.assertIn('"encryption_configured":true', bodies[2])
        stored = b''.join(p.read_bytes() for p in self.root.rglob('*') if p.is_file() and p.name != 'media-keys.txt')
        for text in (*bodies, output.getvalue(), stored.decode('latin-1')):
            self.assertNotIn(secret, text)

        alice = (await self.client.get('/api/auth/status', headers=self.alice)).json()['user_id']
        self.db.save('gallery', {'id': row['id'], 'owner_id': alice})
        own = (await self.client.get('/api/gallery/' + row['id'], headers=self.alice)).json()
        self.assertFalse({'key_id', 'plaintext_files'} & set(own))
        media = await self.client.get('/api/gallery/' + row['id'] + '/download', headers=self.alice)
        self.assertEqual(media.content, image.getvalue())
        self.assertIn('no-store', media.headers['cache-control'])
        self.assertEqual((await self.client.get('/api/gallery/' + row['id'] + '/download', headers=self.bob)).status_code, 404)


if __name__ == '__main__':
    unittest.main()

"""Exercise the real FastAPI routes with signed, local-only Access application tokens."""
import asyncio
import io
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
import jwt
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from . import main
from .access import CloudflareAccess, Principal, authorize
from .auth import Auth, password_hash
from .database import Database
from .gallery import Gallery
from .tasks import Tasks
from .workflows import WorkflowStore


CONFIG = {
    'host': 'studio.example.org', 'team_domain': 'studio-test.cloudflareaccess.com',
    'audience': 'test-app', 'admin_emails': ['admin@example.org'],
    'allowed_emails': ['admin@example.org', 'alice@example.org', 'bob@example.org'],
}
BASE = 'https://' + CONFIG['host']


class AccessTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def token(self, name='alice', **changes):
        now = int(time.time())
        claims = {'email': f'{name}@example.org', 'sub': name, 'type': 'app',
                  'iss': self.access.issuer, 'aud': ['test-app'], 'exp': now+600,
                  'iat': now-10, 'nbf': now-10, **changes}
        return jwt.encode(claims, self.key, algorithm='RS256', headers={'kid': 'one'})

    def headers(self, name='alice', **claims):
        return {'Cf-Access-Jwt-Assertion': self.token(name, **claims)}

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Database(self.root / 'studio.sqlite3')
        self.db.save('settings', {'id': 'main', 'password_hash': password_hash('local-only')})
        self.auth = Auth(self.db)
        self.access = CloudflareAccess(CONFIG)
        self.access._keys = {'one': self.key.public_key()}
        self.access._fetched = self.access._last_attempt = time.monotonic()
        self.gallery = Gallery(self.db, None, self.root)
        self.workflows = WorkflowStore(self.root)
        self.tasks = Tasks(self.db, None, None, None, self.workflows, main.emit, gallery=self.gallery)
        self.db.save('models', {'id': 'model1', 'kind': 'checkpoints', 'name': 'test.safetensors',
                                'drive_file_id': 'private-file-id', 'notes': 'private-notes'})
        self.patch = patch.multiple(main, DATA=self.root, db=self.db, auth=self.auth, access=self.access,
                                    gallery=self.gallery, tasks=self.tasks, workflows=self.workflows,
                                    runtime=None, drive=None, llm_runtime=None, listeners=set())
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addAsyncCleanup(self.gallery.close)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url=BASE)
        self.addAsyncCleanup(self.client.aclose)
        self.alice = self.headers()
        self.bob = self.headers('bob')
        self.admin = self.headers('admin')

    async def test_requires_application_jwt_and_explicit_allowlists(self):
        self.client.cookies.set('drawing_session', self.auth.issue_session())
        key = self.auth.key('local')['key']
        bad = [
            {}, {'Cf-Access-Authenticated-User-Email': 'admin@example.org'}, {'Authorization': 'Bearer ' + key},
            {'cf-access-jwt-assertion': 'not.a.token'}, self.headers(exp=1),
            self.headers(iss='https://elsewhere.example.org'), self.headers(aud=['other']),
            self.headers(type='org'), self.headers(email=None), self.headers(sub=''),
            self.headers(nbf=int(time.time())+60),
        ]
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        bad.append({'cf-access-jwt-assertion': jwt.encode({'sub': 'x'}, other, algorithm='RS256', headers={'kid': 'one'})})
        for headers in bad:
            with self.subTest(claims=len(headers)):
                self.assertEqual((await self.client.get('/api/tasks', headers=headers)).status_code, 401)
        duplicate = [*self.alice.items(), *self.admin.items()]
        self.assertEqual((await self.client.get('/api/tasks', headers=duplicate)).status_code, 401)
        self.assertEqual((await self.client.get('/api/auth/status', headers=self.headers('unknown'))).status_code, 403)
        for headers, role in [(self.alice, 'user'), (self.admin, 'admin'), (self.headers('bob', role='admin'), 'user')]:
            r = await self.client.get('/api/auth/status', headers={**headers, 'Cf-Access-Authenticated-User-Email': 'admin@example.org'})
            self.assertEqual(r.json()['role'], role)
            self.assertEqual(r.json()['mode'], 'access')
        self.assertEqual((await self.client.post('/api/auth/login', headers=self.admin, json={'password': 'local-only'})).status_code, 403)
        self.assertEqual((await self.client.get('/api/settings', headers=self.admin)).status_code, 200)
        self.assertEqual((await self.client.get('/api/tasks', headers={**self.admin, 'Host': 'wrong.example.org'})).status_code, 403)
        self.assertEqual((await self.client.post('/api/tasks', headers={**self.admin, 'Origin': 'https://wrong.example.org'}, json={})).status_code, 403)
        with patch.object(main, 'access', CloudflareAccess({**CONFIG, 'admin_emails': []})) as no_admin:
            no_admin._keys = self.access._keys
            no_admin._fetched = time.monotonic()
            self.assertEqual((await self.client.get('/api/settings', headers=self.admin)).status_code, 403)
        with self.assertRaises(ValueError):
            CloudflareAccess({**CONFIG, 'admin_emails': ['outside@example.org']})

    async def test_signing_key_discovery_cache_and_rotation(self):
        self.access._fetched = self.access._last_attempt = float('-inf')
        key = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        response = httpx.Response(200, json={'keys': [{**key, 'kid': 'one', 'use': 'sig', 'alg': 'RS256'}]},
                                  request=httpx.Request('GET', self.access.issuer))
        with patch.object(httpx.AsyncClient, 'get', new=AsyncMock(return_value=response)) as fetch:
            found = await self.access._signing_key('one')
            self.assertEqual(found.public_numbers(), self.key.public_key().public_numbers())
            self.assertEqual(await self.access._signing_key('one'), found)
            self.assertIsNone(await self.access._signing_key('unknown'))
            fetch.assert_awaited_once_with(self.access.issuer + '/cdn-cgi/access/certs')
            self.access._last_attempt -= 30
            fetch.return_value = httpx.Response(200, json={'keys': [{**key, 'kid': 'next'}]}, request=response.request)
            self.assertIsNotNone(await self.access._signing_key('next'))
            self.assertEqual(fetch.await_count, 2)

    async def test_default_deny_and_public_privacy(self):
        for path in ('/', '/api/health', '/docs', '/api/oauth/drive/callback', '/privacy/elsewhere'):
            self.assertEqual((await self.client.get(path)).status_code, 401)
        page = await self.client.get('/privacy')
        self.assertEqual(page.status_code, 200)
        self.assertIn('隐私说明', page.text)
        self.assertNotIn('<script', page.text)
        self.assertEqual((await self.client.post('/privacy')).status_code, 401)
        for method, path in [
            ('GET', '/api/settings'), ('PATCH', '/api/settings'), ('GET', '/api/keys'), ('POST', '/api/keys'),
            ('GET', '/api/runtime'), ('POST', '/api/runtime/start'), ('POST', '/api/models/scan'),
            ('POST', '/api/models/sync-batch'), ('GET', '/api/oauth/status'), ('GET', '/api/oauth/drive/callback'),
            ('POST', '/api/workflows'), ('POST', '/api/workflows/sync-defaults'), ('GET', '/api/llm/runtime'),
            ('POST', '/api/gallery/sync'), ('POST', '/api/gallery/import'), ('GET', '/comfy/'), ('GET', '/docs'),
        ]:
            with self.subTest(path=path):
                res = await self.client.request(method, path, headers=self.alice)
                self.assertEqual(res.status_code, 403)
        with self.assertRaises(HTTPException):
            authorize(Principal('alice', 'user', 'access'), 'GET', '/api/future', {}, self.db)
        models = await self.client.get('/api/models', headers=self.alice)
        self.assertIn('test.safetensors', models.text)
        self.assertNotIn('private-', models.text)
        self.assertEqual((await self.client.get('/api/workflows', headers=self.alice)).status_code, 200)

    async def test_ownership_before_paging_and_input_reuse(self):
        image = io.BytesIO()
        Image.new('RGB', (32, 32)).save(image, 'PNG')
        payload = {'prompt': 'alice only', 'model': 'model1', 'owner_id': 'forged', 'role': 'admin'}
        r = await self.client.post('/api/tasks', headers=self.alice, json=payload)
        self.assertEqual(r.status_code, 202, r.text)
        tid = r.json()['id']
        owner = self.db.get('tasks', tid)['owner_id']
        self.assertNotEqual(owner, 'forged')
        item = await self.gallery.archive(tid, image.getvalue(), 'test.png', {'prompt': 'alice only'}, project='private')
        self.assertEqual(item['owner_id'], owner)
        self.db.save('tasks', {'id': tid, 'results': [{'id': item['id']}], 'instance_id': 'sensitive-endpoint'})
        self.db.save('tasks', {'id': 'legacy', 'status': 'queued', 'params': {'prompt': 'older work'}})
        self.db.save('gallery', {'id': 'legacy', 'parent_id': item['id'], 'params': {'prompt': 'older work'}})
        self.assertEqual((await self.client.post('/api/tasks', headers=self.bob, json={**payload, 'prompt': 'bob only'})).status_code, 202)
        url = '/api/tasks?page=1&limit=1&include_active=true'
        for headers, expected in [(self.admin, 3), (self.alice, 1), (self.bob, 1)]:
            body = (await self.client.get(url, headers=headers)).json()
            self.assertEqual((body['total'], len(body['active_items']), body['stats']['active']), (expected, expected, expected))
        self.assertNotIn('alice only', (await self.client.get(url, headers=self.bob)).text)
        self.assertNotIn('sensitive-endpoint', (await self.client.get(url, headers=self.alice)).text)
        self.assertEqual((await self.client.get('/api/gallery/projects', headers=self.bob)).json()['total'], 0)
        self.assertEqual((await self.client.get('/api/gallery?paginated=true&include_workflow=true', headers=self.bob)).json()['total'], 0)
        uri = '/api/gallery/' + item['id']
        own = await self.client.get(uri, headers=self.alice)
        self.assertEqual(own.json()['related'], [])
        self.assertNotIn('local_path', own.json())
        self.assertEqual((await self.client.get(uri + '/thumbnail', headers=self.alice)).status_code, 200)
        self.assertIn('no-store', (await self.client.get(uri + '/media', headers=self.alice)).headers['cache-control'])
        for path in ['/api/tasks/' + tid, '/api/gallery/legacy', *[uri + suffix for suffix in ('', '/thumbnail', '/preview', '/media', '/download')]]:
            self.assertEqual((await self.client.get(path, headers=self.bob)).status_code, 404, path)
        self.assertEqual((await self.client.post('/api/tasks/' + tid + '/cancel', headers=self.bob)).status_code, 404)
        self.assertEqual((await self.client.delete(uri, headers=self.bob)).status_code, 404)
        self.assertEqual((await self.client.patch(uri, headers=self.bob, json={'favorite': True})).status_code, 404)
        for action in ('favorite', 'delete', 'download'):
            batch = await self.client.post('/api/gallery/batch', headers=self.alice,
                                           json={'action': action, 'ids': [item['id'], 'legacy'], 'value': True})
            self.assertEqual(batch.status_code, 404)
        self.assertFalse(self.db.get('gallery', item['id'])['favorite'])
        self.assertEqual((await self.client.post('/api/gallery/concat', headers=self.alice,
                                                 json={'ids': [item['id'], 'legacy']})).status_code, 404)
        upload = await self.client.post('/api/uploads', headers=self.alice, files={'file': ('photo.png', image.getvalue())})
        self.assertEqual(upload.status_code, 200, upload.text)
        upload = upload.json()
        self.assertEqual((await self.client.get(upload['url'], headers=self.bob)).status_code, 404)
        for params in [{'parent_id': item['id']}, {'source_video_id': item['id']}, {'input_image': upload['path']},
                       {'comfy': {'image': upload['path']}}, {'image': 'unknown.png'}]:
            r = await self.client.post('/api/tasks', headers=self.bob, json={**payload, 'mode': 'img2img', **params})
            self.assertEqual(r.status_code, 404, r.text)
        own_task = await self.client.post('/api/tasks', headers=self.alice, json={**payload, 'mode': 'img2img', 'image': upload['path']})
        self.assertEqual(own_task.status_code, 202, own_task.text)

    async def test_sse_isolation_and_logout(self):
        uid = (await self.client.get('/api/auth/status', headers=self.alice)).json()['user_id']
        raw = self.alice['Cf-Access-Jwt-Assertion']
        principal = Principal(uid, 'user', 'access', time.time()+100, main.digest(raw))
        request = SimpleNamespace(state=SimpleNamespace(principal=principal), is_disconnected=AsyncMock(return_value=False))
        stream = (await main.events(request)).body_iterator
        self.assertEqual(await anext(stream), ': connected\n\n')
        main.emit('runtime', {'endpoint': 'hidden'})
        main.emit('error', {'message': 'secret'})
        main.emit('task', {'id': 'foreign', 'owner_id': 'bob'})
        main.emit('task', {'id': 'legacy'})
        main.emit('task', {'id': 'mine', 'owner_id': uid, 'instance_id': 'hidden', 'sampling_step': 3,
                           'actual_gpu': 'hidden', 'cu_balance_end': 75, 'error_details': {'trace': 'hidden'}})
        event = await anext(stream)
        self.assertIn('mine', event)
        self.assertNotIn('hidden', event)
        self.assertNotIn('cu_balance_end', event)
        self.assertIn('sampling_step', event)
        self.assertEqual((await self.client.post('/api/auth/logout', headers=self.alice)).json()['logout_url'], '/cdn-cgi/access/logout')
        self.assertEqual((await self.client.get('/api/tasks', headers=self.alice)).status_code, 401)
        main.emit('task', {'id': 'next', 'owner_id': uid})
        self.assertIn('event: expired', await anext(stream))
        await stream.aclose()
        self.assertFalse(main.listeners)

    async def test_websocket_requires_admin_and_exact_origin(self):
        async def proxy(ws):
            await ws.accept()
            await ws.send_text('connected')
            await ws.close()
        with patch.object(main, 'comfy', SimpleNamespace(websocket_proxy=proxy)):
            client = TestClient(main.app, base_url=BASE)
            for headers in [self.bob, {}, self.headers('admin', exp=1), {**self.admin, 'origin': 'https://elsewhere.example.org'}, {**self.admin, 'Origin': 'https://elsewhere.example.org', 'X-Forwarded-Host': 'elsewhere.example.org'}]:
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect('wss://studio.example.org/comfy/ws', headers={'origin': BASE, **headers}):
                        self.fail('Should reject this socket')
            with client.websocket_connect('wss://studio.example.org/comfy/ws', headers={'origin': BASE, **self.admin}) as ws:
                self.assertEqual(ws.receive_text(), 'connected')

    async def test_restart_recovers_owned_queue_without_resubmitting_known_prompt(self):
        submitted = []
        completed = []
        image = io.BytesIO()
        Image.new('RGB', (48, 32)).save(image, 'PNG')
        for name, headers in [('queued', self.alice), ('running', self.bob), ('unknown', self.alice)]:
            res = await self.client.post('/api/tasks', headers=headers, json={'model': 'model1', 'prompt': name})
            self.assertEqual(res.status_code, 202)
            ident = res.json()['id']
            if name == 'queued':
                queued = ident
            elif name == 'running':
                running = ident
                self.db.save('tasks', {'id': ident, 'status': 'running', 'instance_id': 'original', 'prompt_id': 'known'})
            else:
                interrupted = ident
                self.db.save('tasks', {'id': ident, 'status': 'running', 'stage': 'submitting'})

        # Only replace the remote GPU. Reopen the on-disk queue and let the real
        # task worker validate, poll, write thumbnails and publish completion.
        db = Database(self.root / 'studio.sqlite3')
        async def info(classes, port):
            return {**{k: {} for k in classes}, 'CheckpointLoaderSimple': {
                'input': {'required': {'ckpt_name': [['test.safetensors'], {}]}}}}

        async def request(method, path, **kw):
            if path == '/prompt':
                submitted.append(kw['json']['client_id'])
                return {'prompt_id': 'new'}
            if path.startswith('/view?'):
                return image.getvalue()
            raise AssertionError(path)

        async def poll(ident, prompt_id, port):
            save = db.get('tasks', ident)['output_nodes'][0]
            completed.append((ident, prompt_id))
            return {'history': {prompt_id: {'status': {'completed': True}, 'outputs': {
                save: {'images': [{'filename': 'output.png'}]}}}}}

        remote = SimpleNamespace(object_info_for=info, request=request, poll_task_state=poll)
        runtime = SimpleNamespace(status=AsyncMock(return_value={'state': 'ready', 'instance_id': 'original'}))
        workers = Tasks(db, runtime, remote, None, self.workflows, main.emit, gallery=self.gallery)
        await workers.start()
        try:
            async with asyncio.timeout(6):
                while db.active_task_count():
                    await asyncio.sleep(.02)
        finally:
            await workers.stop()
        self.assertEqual(submitted, [queued])
        self.assertCountEqual(completed, [(queued, 'new'), (running, 'known')])
        self.assertEqual(db.get('tasks', interrupted)['stage'], 'interrupted')
        for headers, ident in ((self.alice, queued), (self.bob, running)):
            task = (await self.client.get('/api/tasks/' + ident, headers=headers)).json()
            self.assertEqual(task['status'], 'completed')
            self.assertNotIn('comfy_output_key', task['results'][0])
            results = (await self.client.get('/api/gallery', headers=headers)).json()
            self.assertEqual([item['task_id'] for item in results], [ident])
            self.assertEqual((await self.client.get(results[0]['thumbnail_url'], headers=headers)).status_code, 200)

    async def test_upload_ownership_checked_again_at_execution(self):
        image = io.BytesIO()
        Image.new('RGB', (24, 24)).save(image, 'PNG')
        post = await self.client.post('/api/uploads', headers=self.alice, files={'file': ('test.png', image.getvalue())})
        filename = post.json()['id']
        res = await self.client.post('/api/tasks', headers=self.alice, json={
            'mode': 'img2img', 'model': 'model1', 'image': filename, 'prompt': 'own upload'})
        self.assertEqual(res.status_code, 202)
        self.db.delete('uploads', filename)
        with self.assertRaisesRegex(ValueError, '输入素材已失效'):
            await self.tasks._upload_inputs(self.db.get('tasks', res.json()['id']))

    async def test_access_protects_comfy_and_does_not_forward_browser_credentials(self):
        from .comfy import Comfy
        proxy = Comfy(None)
        proxy.raw_request = AsyncMock(return_value={
            'status': 200, 'headers': {'content-type': 'text/html'}, 'body': b'<html><head></head></html>'})
        with patch.object(main, 'comfy', proxy):
            r = await self.client.get('/comfy/', headers={**self.admin, 'Authorization': 'Bearer private', 'Cookie': 'private=1'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('window.WebSocket', r.text)
        self.assertIn("send('/api/auth/status'", r.text)
        self.assertIn("addEventListener('close', checkSession)", r.text)
        headers = proxy.raw_request.await_args.kwargs['headers']
        self.assertFalse({'cookie', 'authorization', 'cf-access-jwt-assertion'} & set(headers))

    async def test_local_password_and_independent_keys(self):
        with patch.object(main, 'access', None):
            r = await self.client.post('/api/auth/login', json={'password': 'local-only'})
            self.assertEqual(r.status_code, 200)
            self.assertEqual((await self.client.get('/api/auth/status')).json()['role'], 'admin')
            keys = [{'Authorization': 'Bearer ' + self.auth.key(name)['key']} for name in ('first', 'second')]
            ready = SimpleNamespace(handle={'state': 'ready'}, status=AsyncMock(return_value={'state': 'ready'}))
            with patch.object(main, 'runtime', ready):
                task = await self.client.post('/api/tasks', headers=keys[0], json={'model': 'model1', 'prompt': 'key task'})
            self.assertEqual(task.status_code, 202)
            self.assertEqual((await self.client.get('/api/tasks', headers=keys[1])).json(), [])
            self.assertEqual((await self.client.get('/api/keys', headers=keys[0])).status_code, 403)
            self.assertEqual((await self.client.get('/api/settings')).status_code, 200)
            await self.client.post('/api/auth/logout')
            self.assertEqual((await self.client.get('/api/tasks')).status_code, 401)

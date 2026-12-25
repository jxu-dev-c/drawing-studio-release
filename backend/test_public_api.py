"""The API hostname: keys only, own work only, safe retries, limits and signed links."""
import asyncio
import io
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

from . import main, public_api, test_access
from .access import CloudflareAccess

API = 'https://api.example.org'


def png(color):
    out = io.BytesIO()
    Image.new('RGB', (8, 8), color).save(out, 'PNG')
    return out.getvalue()


class PublicApiTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(test_access.AccessTests.setUpClass.__func__)
    token = test_access.AccessTests.token
    headers = test_access.AccessTests.headers

    async def asyncSetUp(self):
        await test_access.AccessTests.asyncSetUp(self)
        with_api = CloudflareAccess({**test_access.CONFIG, 'api_host': 'api.example.org'})
        with_api._keys, with_api._fetched, with_api._last_attempt = self.access._keys, self.access._fetched, self.access._last_attempt
        self.gpu = {'state': 'ready'}
        runtime = SimpleNamespace(handle=self.gpu, status=AsyncMock(side_effect=lambda: self.gpu), lifecycle_lock=asyncio.Lock())
        self.tasks.runtime = runtime
        patcher = patch.multiple(main, access=with_api, runtime=runtime,
                                 limiter=public_api.Limiter(), submissions=public_api.Submissions())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, client=('127.0.0.1', 1)), base_url=API)
        self.addAsyncCleanup(self.api.aclose)
        self.rows = [self.auth.key(name) for name in ('first', 'second')]
        self.one, self.two = ({'Authorization': 'Bearer ' + row['key']} for row in self.rows)
        self.body = {'model': 'model1', 'prompt': 'lantern'}

    def finish(self, task_id, content=b'image', status='completed'):
        task = self.db.get('tasks', task_id)
        (self.root / 'gallery').mkdir(exist_ok=True)
        path = self.root / 'gallery' / f'{task_id}.png'
        path.write_bytes(content)
        image = 'image-' + task_id
        self.db.save('gallery', {'id': image, 'task_id': task_id, 'owner_id': task['owner_id'], 'local_path': str(path),
                                 'filename': path.name, 'mime_type': 'image/png', 'params': {}, 'url': f'/api/gallery/{image}/download'})
        self.db.save('tasks', {**task, 'status': status, 'results': [{'id': image, 'url': f'/api/gallery/{image}/download'}]})
        return image

    async def finish_soon(self, count=1):
        while len(rows := [t for t in self.db.list('tasks') if t['status'] == 'queued']) < count:
            await asyncio.sleep(0.01)
        for row in rows:
            self.finish(row['id'])

    async def test_submit_poll_and_fetch_with_nothing_but_a_key(self):
        created = await self.api.post('/api/tasks', headers=self.one, json=self.body)
        self.assertEqual((created.status_code, created.json()['done']), (202, False))
        path = '/api/tasks/' + created.json()['id']
        self.finish(created.json()['id'], b'picture')
        done = (await self.api.get(path, headers=self.one)).json()
        self.assertTrue(done['done'])
        link = done['results'][0]['download_url']
        self.assertTrue(link.startswith(API + '/v1/images/'))
        self.assertEqual((await self.api.get(link)).content, b'picture')
        self.assertEqual((await self.api.get(link, headers={'Range': 'bytes=0-2'})).content, b'pic')
        # Another key, and the workbench hostname, see nothing.
        self.assertEqual((await self.api.get(path, headers=self.two)).status_code, 404)
        self.assertEqual((await self.api.get('/api/tasks', headers=self.two)).json(), [])
        self.assertEqual((await self.api.get(done['results'][0]['url'], headers=self.two)).status_code, 404)
        self.assertEqual((await self.client.get(path, headers=self.one)).status_code, 401)
        for altered in (link.replace('image-', 'other-'), link[:-1] + ('0' if link[-1] != '0' else '1'),
                        link.replace(self.rows[0]['id'], self.rows[1]['id']), link.split('?')[0]):
            self.assertEqual((await self.api.get(altered)).status_code, 403, altered)
        with patch('time.time', return_value=time.time() + public_api.LINK_SECONDS + 5):
            self.assertEqual((await self.api.get(link)).json()['error']['code'], 'invalid_link')

    async def test_revoking_a_key_ends_it_and_its_links_at_once(self):
        task = (await self.api.post('/api/tasks', headers=self.one, json=self.body)).json()
        self.finish(task['id'])
        link = (await self.api.get('/api/tasks/' + task['id'], headers=self.one)).json()['results'][0]['download_url']
        self.assertEqual((await self.client.delete('/api/keys/' + self.rows[0]['id'], headers=self.admin)).status_code, 200)
        self.assertEqual((await self.api.get('/api/tasks', headers=self.one)).json()['error']['code'], 'invalid_api_key')
        self.assertEqual((await self.api.get(link)).status_code, 403)

    async def test_api_hostname_has_no_management_and_accepts_no_browser_identity(self):
        checked = 0
        for route in main.app.routes:
            for method in getattr(route, 'methods', None) or ():
                if method in ('HEAD', 'OPTIONS') or route.path in public_api.API_ROUTES.get(method, ()):
                    continue
                path = route.path.replace(':path', '').replace('{', '').replace('}', '')
                for headers in (self.one, {**self.one, **self.admin}):
                    response = await self.api.request(method, path, headers=headers)
                    # The limiter would hide a mistake here.
                    main.limiter.calls.clear()
                    self.assertIn(response.status_code, (403, 404), (method, path))
                checked += 1
        self.assertGreater(checked, 60)
        self.client.cookies.set('drawing_session', self.auth.issue_session())
        for headers in (self.admin, {}, {'Cookie': 'drawing_session=' + self.auth.issue_session()}):
            self.assertEqual((await self.api.get('/api/tasks', headers=headers)).status_code, 401)
        for path in ('/', '/index.html', '/privacy', '/comfy/', '/assets/app.js'):
            self.assertEqual((await self.api.get(path, headers=self.one)).status_code, 404)
        with self.assertRaises(ValueError):
            CloudflareAccess({**test_access.CONFIG, 'api_host': test_access.CONFIG['host']})

    async def test_tasks_wait_for_the_gpu_and_start_when_it_is_on(self):
        self.gpu['state'] = 'off'
        started = []

        async def execute(row, port=8188):
            await self.tasks._ready(row['id'])
            started.append(row['id'])
            self.finish(row['id'])

        self.tasks.gpu_recheck_seconds = 0.01
        with patch.object(self.tasks, '_execute', execute):
            await self.tasks.start()
            self.addAsyncCleanup(self.tasks.stop)
            row = (await self.api.post('/api/tasks', headers=self.one, json=self.body)).json()
            self.assertEqual((row['status'], row['done'], row['waiting_for_gpu']), ('queued', False, True))
            await asyncio.sleep(0.1)
            self.assertEqual(started, [])
            # A backend restart, for example an update, keeps the task waiting.
            await self.tasks.stop()
            await self.tasks.start()
            # The saved state can be out of date for a moment. The task then goes back to the queue.
            stale = AsyncMock(return_value={'state': 'off'})
            with patch.object(main.runtime, 'status', stale):
                self.gpu['state'] = 'ready'
                async with asyncio.timeout(5):
                    while not stale.await_count:
                        await asyncio.sleep(0.01)
                self.assertEqual(self.db.get('tasks', row['id'])['status'], 'queued')
            async with asyncio.timeout(5):
                while not started:
                    await asyncio.sleep(0.01)
            done = (await self.api.get('/api/tasks/' + row['id'], headers=self.one)).json()
            self.assertEqual((done['status'], done['waiting_for_gpu'], started), ('completed', False, [row['id']]))

    async def test_a_workbench_task_still_fails_at_once_without_a_gpu(self):
        self.gpu['state'] = 'off'
        await self.tasks.start()
        self.addAsyncCleanup(self.tasks.stop)
        row = (await self.client.post('/api/tasks', headers=self.alice, json=self.body)).json()
        async with asyncio.timeout(5):
            while self.db.get('tasks', row['id'])['status'] == 'queued':
                await asyncio.sleep(0.01)
        self.assertEqual(self.db.get('tasks', row['id'])['status'], 'failed')

    async def test_image_requests_queue_once_while_the_gpu_is_off(self):
        self.gpu['state'] = 'off'
        with patch.object(main, 'IMAGE_WAIT_SECONDS', 0):
            first, again = [(await self.api.post('/v1/images/generations', headers=self.one, json=self.body)) for _ in range(2)]
            other = await self.api.post('/v1/images/generations', headers=self.one, json={**self.body, 'prompt': 'sea'})
        self.assertEqual((first.status_code, first.json()['error']['code'], first.headers['x-should-retry']), (408, 'waiting_for_gpu', 'true'))
        self.assertEqual(first.json()['error']['task_id'], again.json()['error']['task_id'])
        self.assertNotEqual(first.json()['error']['task_id'], other.json()['error']['task_id'])
        # A long wait outlives the retry window. The same request must still find its task.
        late = time.time() + public_api.RETRY_WINDOW * 3
        with patch.object(main, 'IMAGE_WAIT_SECONDS', 0), patch('backend.public_api.time.time', return_value=late):
            later = await self.api.post('/v1/images/generations', headers=self.one, json=self.body)
        self.assertEqual(later.json()['error']['task_id'], first.json()['error']['task_id'])

    async def test_revoking_a_key_cancels_its_waiting_work_only(self):
        self.gpu['state'] = 'off'
        mine = (await self.api.post('/api/tasks', headers=self.one, json=self.body)).json()['id']
        other = (await self.api.post('/api/tasks', headers=self.two, json=self.body)).json()['id']
        await self.client.delete('/api/keys/' + self.rows[0]['id'], headers=self.admin)
        self.assertEqual([self.db.get('tasks', t)['status'] for t in (mine, other)], ['cancelled', 'queued'])
        self.assertEqual((await self.client.delete('/api/keys/missing', headers=self.admin)).status_code, 404)

    async def test_a_slow_image_answers_in_time_and_a_retry_joins_the_same_task(self):
        with patch.object(main, 'IMAGE_WAIT_SECONDS', 0):
            slow = await self.api.post('/v1/images/generations', headers=self.one, json=self.body)
        error = slow.json()['error']
        self.assertEqual((slow.status_code, error['code'], slow.headers['x-should-retry']), (408, 'still_running', 'true'))
        self.finish(error['task_id'])
        # What an OpenAI SDK sends by itself after 408.
        again = await self.api.post('/v1/images/generations', headers={**self.one, 'x-stainless-retry-count': '1'},
                                    json={**self.body, 'response_format': 'url'})
        self.assertEqual(len(self.db.list('tasks')), 1)
        self.assertEqual(again.status_code, 200)
        self.assertEqual((await self.api.get(again.json()['data'][0]['url'])).content, b'image')
        # The same prompt without a retry marker is a wish for another picture.
        waiting = asyncio.create_task(self.api.post('/v1/images/generations', headers=self.one, json=self.body))
        await self.finish_soon()
        self.assertEqual((await waiting).json()['data'][0]['b64_json'], 'aW1hZ2U=')
        self.assertEqual(len(self.db.list('tasks')), 2)

    async def test_idempotency_key_is_private_and_bound_to_its_request(self):
        named = {**self.one, 'Idempotency-Key': 'job-1'}
        first, second = await asyncio.gather(*(self.api.post('/api/tasks', headers=named, json=self.body) for _ in range(2)))
        self.assertEqual(first.json()['id'], second.json()['id'])
        # A finished task is still returned when the GPU is already off.
        self.finish(first.json()['id'])
        self.gpu['state'] = 'off'
        self.assertEqual((await self.api.post('/api/tasks', headers=named, json=self.body)).json()['id'], first.json()['id'])
        self.gpu['state'] = 'ready'
        reused = await self.api.post('/api/tasks', headers=named, json={**self.body, 'prompt': 'other'})
        self.assertEqual((reused.status_code, reused.json()['error']['code']), (422, 'idempotency_key_reused'))
        other = await self.api.post('/api/tasks', headers={**self.two, 'Idempotency-Key': 'job-1'}, json=self.body)
        self.assertNotEqual(other.json()['id'], first.json()['id'])

    async def test_a_repeated_edit_stores_its_files_once(self):
        async def edit(color, **headers):
            return await self.api.post('/v1/images/edits', headers={**self.one, **headers}, data=self.body,
                                       files={'image': ('a.png', png(color), 'image/png')})
        with patch.object(main, 'IMAGE_WAIT_SECONDS', 0):
            first = await edit('red', **{'Idempotency-Key': 'edit'})
            again = await edit('red', **{'Idempotency-Key': 'edit'})
            changed = await edit('blue', **{'Idempotency-Key': 'edit'})
        self.assertEqual(first.json()['error']['code'], 'still_running', first.text)
        self.assertEqual(first.json()['error']['task_id'], again.json()['error']['task_id'])
        self.assertEqual(changed.status_code, 422)
        self.assertEqual(len(self.db.list('uploads')), 1)

    async def test_limits_are_per_key_and_always_released(self):
        for _ in range(public_api.ACTIVE_TASKS):
            self.assertEqual((await self.api.post('/api/tasks', headers=self.one, json=self.body)).status_code, 202)
        full = await self.api.post('/api/tasks', headers=self.one, json=self.body)
        self.assertEqual((full.status_code, full.json()['error']['code']), (429, 'too_many_active_tasks'))
        self.assertEqual((await self.api.post('/api/tasks', headers=self.two, json=self.body)).status_code, 202)
        self.assertEqual(main.limiter.open, {})

        waiting = [asyncio.create_task(self.api.post('/v1/images/generations', headers={**self.one, 'Idempotency-Key': 'w'}, json=self.body))]
        with patch.object(public_api, 'ACTIVE_TASKS', 99):
            waiting += [asyncio.create_task(self.api.post('/v1/images/generations', headers=self.one, json=self.body))
                        for _ in range(public_api.CONCURRENT_REQUESTS - 1)]
            while main.limiter.open.get(self.rows[0]['id'], 0) < public_api.CONCURRENT_REQUESTS:
                await asyncio.sleep(0.01)
            busy = await self.api.get('/api/tasks', headers=self.one)
            self.assertEqual(busy.json()['error']['code'], 'too_many_concurrent_requests')
            self.assertEqual((await self.api.get('/api/tasks', headers=self.two)).status_code, 200)
            for task in waiting:
                task.cancel()
            await asyncio.gather(*waiting, return_exceptions=True)
        self.assertEqual(main.limiter.open, {})

        with patch.object(public_api, 'REQUESTS_PER_MINUTE', 3):
            main.limiter.calls.clear()
            codes = [(await self.api.get('/api/tasks', headers=self.one)).status_code for _ in range(4)]
            self.assertEqual(codes, [200, 200, 200, 429])
        guesses = [await self.api.get('/api/tasks', headers={'Authorization': 'Bearer ds-guess', 'CF-Connecting-IP': '203.0.113.9'})
                   for _ in range(public_api.BAD_KEYS_PER_MINUTE + 1)]
        self.assertEqual([guesses[0].status_code, guesses[-1].status_code], [401, 429])
        self.assertEqual((await self.api.get('/api/models', headers={**self.two, 'CF-Connecting-IP': '203.0.113.10'})).status_code, 200)

    async def test_request_log_is_bounded(self):
        for number in range(5):
            self.db.save('requests', {'id': str(number), 'path': '/v1/models'})
        self.db.save('settings', {'id': 'other'})
        self.db.trim('requests', 3)
        self.assertEqual([row['id'] for row in self.db.list('requests')], ['4', '3', '2'])
        self.db.trim('requests', 3)
        self.assertEqual(len(self.db.list('requests')), 3)
        self.assertTrue(self.db.get('settings', 'other'))

    async def test_errors_have_codes_and_large_json_is_refused(self):
        for method, path, kwargs, status, code in [
            ('POST', '/api/tasks', {'json': {**self.body, 'model': 'missing', 'source_video_id': 'nope'}}, 404, 'not_found'),
            ('GET', '/api/tasks/missing', {}, 404, 'not_found'),
            ('GET', '/api/settings', {}, 403, 'forbidden'),
            ('POST', '/api/tasks', {'content': b'{', 'headers': {'Content-Type': 'application/json'}}, 400, 'invalid_request'),
            ('POST', '/api/tasks', {'content': b'{}', 'headers': {'Content-Type': 'application/json',
                                                                  'Content-Length': str(public_api.MAX_JSON_BYTES + 1)}}, 413, 'request_too_large'),
        ]:
            headers = {**self.one, **kwargs.pop('headers', {})}
            response = await self.api.request(method, path, headers=headers, **kwargs)
            self.assertEqual((response.status_code, response.json()['error']['code']), (status, code), response.text)
            self.assertIn('detail', response.json())


if __name__ == '__main__':
    unittest.main()

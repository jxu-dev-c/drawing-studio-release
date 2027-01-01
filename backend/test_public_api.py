"""The API hostname: keys only, own work only, safe retries, limits and signed links."""
import asyncio
import io
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

from . import main, public_api, test_access
from .access import CloudflareAccess
from .prompt_skills import GUIDES, SKILLS_PATH, PromptSkills, SkillUnavailable, describe
from .workflow_catalog import DEFAULT_CONFIG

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

    async def test_workflow_catalog_pages_cover_every_id_and_keep_original_routes(self):
        self.workflows.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        defaults = json.loads(DEFAULT_CONFIG.read_text())
        (self.root / 'workflow_catalog.json').write_text('{"hidden":[]}')
        full = await self.api.get('/api/workflows', headers=self.one)
        self.assertEqual(full.json(), (await self.client.get('/api/workflows', headers=self.alice)).json())
        ids = {w['id'] for w in full.json()}
        first = await self.api.get('/api/workflow-catalog', headers=self.one)
        self.assertEqual(first.status_code, 200)
        self.assertLess(len(first.content), len(full.content) // 10)
        page = first.json()
        self.assertEqual(page['total'], len(ids))
        self.assertEqual(sum(page['groups'].values()), len(ids))
        expected = [ident for ident in defaults['featured'] if ident in ids]
        self.assertEqual([item['id'] for item in page['items']], expected[:defaults['page_size']])
        seen = []
        while True:
            self.assertLessEqual(len(page['items']), defaults['page_size'])
            if 'groups' not in page:
                self.assertTrue(page['items'])
            for item in page['items']:
                self.assertNotIn('workflow', item)
                self.assertNotIn('mapping', item)
                seen.append(item['id'])
            self.assertLessEqual(len(seen), len(ids))
            if not page['next']:
                break
            page = (await self.api.get(page['next'], headers=self.one)).json()
        self.assertCountEqual(seen, ids)
        # Checking a less common preset still returns the original filtered graph.
        detail = await self.api.get(first.json()['detail'].format(id='moss-civitai-3415950'), headers=self.one)
        self.assertIn('workflow', detail.json())
        self.assertEqual(detail.json(), next(w for w in full.json() if w['id'] == detail.json()['id']))

    async def test_workflow_catalog_search_and_submit_by_id(self):
        self.workflows.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')

        async def search(**params):
            result = await self.api.get('/api/workflow-catalog', headers=self.one, params=params)
            self.assertEqual(result.status_code, 200)
            return result.json()

        self.assertEqual((await search(q='换装'))['items'][0]['id'], 'qwen-image-21-edit')
        self.assertEqual((await search(q='mask'))['items'][0]['id'], 'sdxl-inpaint')
        self.assertEqual((await search(q='视频超分'))['items'][0]['id'], 'video-seedvr2')
        self.assertEqual((await search(q='换装', group='video'))['items'], [])
        self.assertTrue((await search(q='SUPIR'))['items'][0]['requires_import'])
        (self.root / 'workflow_catalog.json').write_text('{"page_size":1}')
        video = await search(group='video', q='续写 INT8')
        self.assertGreater(video['total'], 1)
        self.assertEqual(len(video['items']), 1)
        second = (await self.api.get(video['next'], headers=self.one)).json()
        self.assertEqual(second['total'], video['total'])
        self.assertNotEqual(second['items'], video['items'])
        for item in video['items'] + second['items']:
            self.assertEqual(item['group'], 'video')
            self.assertIn('INT8', item['name'])
            self.assertIn('续写', item['usage'])
        item = (await search(q='MOSS-SFT'))['items'][0]
        self.assertEqual(item['id'], 'moss-sft')
        task = await self.api.post('/api/tasks', headers=self.one,
                                   json={'workflow_id': item['id'], 'prompt': 'test'})
        self.assertEqual(task.status_code, 202)
        self.assertEqual(self.db.get('tasks', task.json()['id'])['params']['workflow_id'], item['id'])

    async def test_l4_catalog_and_keyframe_submission(self):
        self.workflows.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        result = await self.api.get('/api/workflow-catalog?group=video&q=L4', headers=self.one)
        items = {w['id']: w for w in result.raise_for_status().json()['items']}
        self.assertEqual(set(items), {'h3-l4'})
        item = items['h3-l4']
        self.assertIn('duration_seconds', item['usage'])
        paths = []
        for color in ('green', 'blue', 'red'):
            upload = await self.api.post('/api/uploads', headers=self.one, files={'file': ('a.png', png(color), 'image/png')})
            paths.append(upload.raise_for_status().json()['path'])
        payload = {'workflow_id': item['id'], 'keyframes': paths, 'prompt': 'Color study', 'duration_seconds': 5}
        task = await self.api.post('/api/tasks', headers=self.one, json=payload)
        self.assertEqual(task.status_code, 202, task.text)
        saved = self.db.get('tasks', task.json()['id'])
        self.assertEqual(saved['params']['keyframe_frames'], [0, 60, 119])
        self.assertEqual(saved['prompt']['20']['inputs']['length'], 124)
        self.assertEqual(saved['prompt']['h3_export']['inputs']['frames'], 120)
        self.assertEqual((await self.api.post('/api/tasks', headers=self.two, json=payload)).status_code, 404)

    async def test_workflow_catalog_live_visibility_and_new_models(self):
        self.workflows.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        self.workflows.save({'id': 'next-model', 'name': 'New Ink', 'mode': 'api',
                             'workflow': {'1': {'class_type': 'SaveImage', 'inputs': {}}}})
        url = '/api/workflow-catalog'
        path = self.root / 'workflow_catalog.json'
        full = (await self.client.get('/api/workflows', headers=self.alice)).json()
        path.write_text(json.dumps({
            'featured': ['not-installed', 'moss-sft', 'next-model', 'sdxl-inpaint'],
            'hidden': ['moss-sft', 'h3-*'],
            'workflows': {
                'next-model': {'group': 'illustration', 'usage': 'Draw in ink', 'keywords': '水墨'},
                'sdxl-inpaint': {'usage': 'New instructions'},
            },
        }))
        first = (await self.api.get(url, headers=self.one)).json()
        self.assertEqual([i['id'] for i in first['items']], ['next-model', 'sdxl-inpaint'])
        self.assertEqual(first['items'][1]['group'], 'edit')
        self.assertEqual(first['items'][1]['usage'], 'New instructions')
        expected = {w['id'] for w in full if w['id'] != 'moss-sft' and not w['id'].startswith('h3-')}
        self.assertEqual(first['total'], len(expected))
        self.assertEqual(sum(first['groups'].values()), len(expected))
        results = await self.api.get(url, headers=self.one, params={'q': '水墨', 'group': 'illustration'})
        self.assertEqual(results.json()['items'], [first['items'][0]])
        self.assertEqual((await self.api.get(url + '?q=h3-', headers=self.one)).json()['total'], 0)
        folded = (await self.api.get(url + '?q=moss-sft', headers=self.one)).json()['items']
        self.assertIn('moss-sft-4step', {i['id'] for i in folded})
        self.assertNotIn('moss-sft', {i['id'] for i in folded})
        self.assertEqual((await self.client.get('/api/workflows', headers=self.alice)).json(), full)
        detail = await self.api.get('/api/workflows/moss-sft', headers=self.one)
        self.assertEqual(detail.json()['id'], 'moss-sft')
        submitted = await self.api.post('/api/tasks', headers=self.one,
                                        json={'workflow_id': 'moss-sft', 'prompt': 'test'})
        self.assertEqual(submitted.status_code, 202)

        path.write_text('{"featured": [], "hidden": []}')
        empty = (await self.api.get(url, headers=self.one)).json()
        self.assertEqual(empty['items'], [])
        self.assertEqual(empty['next'], url + '?offset=0')
        page = (await self.api.get(empty['next'], headers=self.one)).json()
        self.assertTrue(page['items'])
        self.assertEqual(page['total'], len(full))
        path.write_text('{"featured": ["moss-sft", "next-model"]}')
        updated = (await self.api.get(url, headers=self.one)).json()
        self.assertEqual([i['id'] for i in updated['items']], ['moss-sft', 'next-model'])
        self.assertEqual(updated['items'][1]['group'], 'custom')

    async def test_invalid_workflow_catalog_fails_closed_and_recovers(self):
        path = self.root / 'workflow_catalog.json'
        for invalid in ('{', '{"hidden":"private"}', '{"hiden":[]}', '{"page_size":0}',
                        '{"workflows":{"private":{"group":" "}}}'):
            path.write_text(invalid)
            result = await self.api.get('/api/workflow-catalog', headers=self.one)
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json()['error']['code'], 'invalid_workflow_catalog')
            self.assertNotIn('private', result.text)
        self.assertEqual((await self.api.get('/api/workflows', headers=self.one)).status_code, 200)
        path.unlink()
        self.assertEqual((await self.api.get('/api/workflow-catalog', headers=self.one)).status_code, 200)

    async def test_workflow_catalog_only_indexes_public_labels_and_live_records(self):
        url = '/api/workflow-catalog'
        self.assertEqual((await self.api.get(url)).status_code, 401)
        for params in [{'offset': -1}, {'q': 'x' * 129}]:
            self.assertEqual((await self.api.get(url, params=params, headers=self.one)).status_code, 422)
        self.workflows.save({'id': 'catalog', 'name': 'Custom Ink', 'mode': 'api', 'import_notes': 'private-note',
                             'workflow': {'1': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'secret-prompt'}}}})
        root = (await self.api.get(url, headers=self.one)).json()
        self.assertEqual(root['groups']['custom'], 1)
        self.assertNotIn('moss-sft', {i['id'] for i in root['items']})
        custom = await self.api.get(root['browse'].format(group='custom'), headers=self.one)
        self.assertEqual(custom.json()['items'], [{'id': 'catalog', 'name': 'Custom Ink', 'group': 'custom'}])
        for term in ('secret-prompt', 'private-note', 'CLIPTextEncode'):
            result = await self.api.get(url, params={'q': term}, headers=self.one)
            self.assertEqual(result.json(), {'items': [], 'total': 0, 'next': None})
        self.assertEqual((await self.api.get('/api/workflows/catalog', headers=self.one)).json()['id'], 'catalog')
        self.workflows.delete('catalog')
        self.assertEqual((await self.api.get(url, params={'q': 'Ink'}, headers=self.one)).json()['items'], [])

    async def test_prompt_guides_are_independent_of_workflows_and_models(self):
        self.gpu['state'] = 'off'
        # No installed presets, no working catalog, no workflow or model lookup.
        (self.root / 'workflow_catalog.json').write_text('{')
        with (patch.object(main, 'workflows', None),
              patch.object(main.prompt_skills, 'get', new_callable=AsyncMock) as read):
            self.assertEqual((await self.api.get(SKILLS_PATH)).status_code, 401)
            self.assertEqual((await self.api.get(SKILLS_PATH + '/h3-ref')).status_code, 401)
            index = (await self.api.get(SKILLS_PATH, headers=self.one)).raise_for_status().json()
            self.assertCountEqual([i['id'] for i in index['items']], GUIDES)
            read.assert_not_awaited()
            read.side_effect = describe
            for item in index['items']:
                self.assertNotIn('files', item)
                self.assertNotIn('workflow_id', item)
                self.assertEqual(item['path'], SKILLS_PATH + '/' + item['id'])
                result = await self.api.get(item['path'], headers=self.one)
                self.assertEqual(result.json(), item)
                read.assert_awaited_with(item['id'])
            self.assertEqual(self.db.list('tasks'), [])
            self.assertEqual(read.await_count, len(GUIDES))

    async def test_guide_failures_do_not_change_discovery_or_task_submission(self):
        self.workflows.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        with patch.object(main.prompt_skills, 'get', side_effect=SkillUnavailable) as read:
            missing = await self.api.get(SKILLS_PATH + '/unknown', headers=self.one)
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(missing.json()['error']['code'], 'prompt_skill_not_found')
            catalog = await self.api.get('/api/workflow-catalog', headers=self.one)
            self.assertNotIn('prompt_skill', catalog.text)
            read.assert_not_awaited()
            failed = await self.api.get(SKILLS_PATH + '/moss-caption', headers=self.one)
            self.assertEqual(failed.status_code, 503)
            self.assertEqual(failed.json()['error']['code'], 'prompt_skill_unavailable')
            task = await self.api.post('/api/tasks', headers=self.one,
                                       json={'workflow_id': 'moss-sft', 'prompt': '原样保留'})
            self.assertEqual(task.status_code, 202)
            self.assertEqual(self.db.get('tasks', task.json()['id'])['params']['prompt'], '原样保留')
            read.assert_awaited_once_with('moss-caption')

    async def test_discover_read_and_compile_layout_without_a_workflow_or_gpu(self):
        self.gpu['state'] = 'off'
        with (patch.object(main, 'workflows', None), patch.object(main, 'prompt_skills', PromptSkills(self.root)),
              patch('backend.prompt_skills._read') as upstream):
            index = (await self.api.get(SKILLS_PATH, headers=self.one)).raise_for_status().json()
            entries = {item['id']: item for item in index['items']}
            layout = entries['moss-layout']
            self.assertEqual(layout['includes'], ['moss-caption'])
            self.assertNotIn('includes', entries['h3-base'])
            self.assertNotIn('compile', entries['h3-ref'])
            upstream.assert_not_awaited()
            upstream.side_effect = [json.dumps({'object': {'sha': 'a' * 40}}),
                                    '---\nname: moss-image-prompt-enhancer\n---\nShared guidance', 'Layout spec']
            doc = (await self.api.get(layout['path'], headers=self.one)).raise_for_status().json()
            self.assertEqual([f['path'] for f in doc['files']], ['SKILL.md', 'references/layout.md'])
            action = doc['compile']
            self.assertEqual(action, layout['compile'])
            draft = {'width': 800, 'height': 1024, 'bbox_coord_space': 'abs', 'bbox_format': 'xyxy',
                     'summary': {'caption': 'Poster', 'canvas': 'single', 'meta': ['print'], 'palette': ['red']},
                     'items': [{'label': 'text', 'caption': 'Title', 'text': '春\n日', 'tags': ['brush'],
                                'bbox': [40.8, 100.25, 760.2, 300.1]},
                               {'label': 'object', 'caption': 'Paper', 'bbox': [0, 0, 800, 1024]}]}
            response = await self.api.request(action['method'], action['path'], headers=self.one, json=draft)
            result = response.raise_for_status().json()
            self.assertEqual((result['width'], result['height']), (800, 1024))
            self.assertNotIn('\n', result['prompt'])
            self.assertEqual(json.loads(result['prompt']), {
                'summary': draft['summary'], 'bbox_coord_space': 'abs_centralized', 'bbox_format': 'yxyx',
                'items': [{**draft['items'][0], 'bbox': [-412, -360, -211, 361]},
                          {**draft['items'][1], 'bbox': [-512, -400, 512, 400]}]})
            caption = '  Rain.\n初春  '
            plain = await self.api.post(entries['moss-caption']['compile']['path'], headers=self.one,
                                        json={'caption': caption})
            self.assertEqual(plain.raise_for_status().json(), {'prompt': caption})
            self.assertEqual(upstream.await_count, 3)
            self.assertEqual(self.db.list('tasks'), [])

    async def test_batch_is_ordered_deduplicated_and_validated_before_fetch(self):
        with (patch.object(main, 'prompt_skills', PromptSkills(self.root)),
              patch('backend.prompt_skills._read') as upstream):
            index = (await self.api.get(SKILLS_PATH, headers=self.one)).json()
            url = index['batch'].format(id1='h3-ref', id2='h3-base')
            self.assertEqual((await self.api.get(url)).status_code, 401)
            response = await self.api.get(url + ',unknown', headers=self.one)
            self.assertEqual(response.status_code, 404)
            upstream.assert_not_awaited()
            upstream.side_effect = [json.dumps({'object': {'sha': 'a' * 40}}),
                                    '---\nname: h3-prompt-writing\n---\nShared guidance', 'Ref spec', 'Base spec']
            response = await self.api.get(url + ',h3-ref', headers=self.one)
            first, second = response.raise_for_status().json()['items']
            self.assertEqual([first['id'], second['id']], ['h3-ref', 'h3-base'])
            self.assertEqual(response.text.count('Shared guidance'), 1)
            self.assertEqual(second['files'][0]['shared_from'], 'h3-ref')
            self.assertEqual([d['files'][1]['content'] for d in (first, second)], ['Ref spec', 'Base spec'])
            full = await self.api.get(second['path'], headers=self.two)
            self.assertEqual(full.raise_for_status().json()['files'][0], first['files'][0])
            self.assertEqual(upstream.await_count, 4)

    async def test_compiler_rejects_invalid_drafts_without_upstream_or_task_side_effects(self):
        path = SKILLS_PATH + '/moss-layout/compile'
        draft = {'width': 800, 'height': 1024, 'bbox_coord_space': 'abs', 'bbox_format': 'xyxy',
                 'summary': {'caption': 'private'}, 'items': [{'label': 'object', 'caption': 'Paper', 'bbox': [0, 0, 1, 1]}]}
        with patch('backend.prompt_skills._read') as upstream:
            self.assertEqual((await self.api.post(path, json=draft)).status_code, 401)
            for ident in ('h3-ref', 'unknown'):
                response = await self.api.post(f'{SKILLS_PATH}/{ident}/compile', headers=self.one, json=draft)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()['error']['code'], 'prompt_compiler_not_found')
            oversized = await self.api.post(path, headers=self.one, content=b' ' * (public_api.MAX_TASK_BYTES + 1))
            self.assertEqual(oversized.status_code, 413)
            item = draft['items'][0]
            changes = [{'width': 17}, {'height': True}, {'bbox_format': 'yxyx'}, {'bbox_coord_space': 'abs_centralized'},
                       {'summary': {'caption': ' '}}, {'summary': {'caption': 'private', 'canvas': 'sheet'}},
                       {'summary': {'caption': 'private', 'meta': [1]}}, {'items': []}, {'extra': 1}]
            changes.extend({'items': [{**item, **change}]} for change in (
                {'bbox': [0, 0, 801, 200]}, {'bbox': [False, 0, 4, 4]}, {'bbox': [1, 0, 1, 1]},
                {'bbox': [0, 0, 1e-12, 1]}, {'bbox': [0, 0, float('inf'), 2]}, {'children': []},
                {'label': 'text'}, {'label': 'text', 'text': ' '}, {'label': 'other'}, {'tags': 'invalid'}))
            for raw in [b'{', b'\xff', *[json.dumps({**draft, **change}) for change in changes]]:
                with self.subTest(raw=raw):
                    response = await self.api.post(path, headers=self.one, content=raw)
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json()['error']['code'], 'invalid_prompt_draft')
                    self.assertNotIn('private', response.text)
            for raw in [b'{"caption":"a","caption":"b"}', b'{"caption":" "}', b'{"caption":"a","items":[]}',
                        br'{"caption":"\ud800"}']:
                response = await self.api.post(SKILLS_PATH + '/moss-caption/compile', headers=self.one, content=raw)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['error']['code'], 'invalid_prompt_draft')
            upstream.assert_not_awaited()
            self.assertEqual(self.db.list('tasks'), [])

    async def test_agent_reads_two_guides_and_submits_one_prompt(self):
        """Replay an agent's choices using the public paths. Only GitHub responses are stubbed."""
        self.workflows.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        self.gpu['state'] = 'off'
        moss_text = '---\nname: moss-image-prompt-enhancer\ndescription: Test\n---\nMOSS example'

        def upstream(client, url, content_type):
            if content_type == 'application/json':
                return json.dumps({'object': {'sha': 'a' * 40}})
            if url.endswith('/SKILL.md'):
                return moss_text
            self.assertTrue(url.endswith('/krea-2.md'))
            return 'Krea example'

        with (patch.object(main, 'prompt_skills', PromptSkills(self.root)),
              patch('backend.prompt_skills._read', side_effect=upstream) as fetch):
            hits = await self.api.get('/api/workflow-catalog', params={'q': '双采'}, headers=self.one)
            workflow = hits.raise_for_status().json()['items'][0]
            index = await self.api.get(SKILLS_PATH, headers=self.one)
            entries = index.raise_for_status().json()['items']
            fetch.assert_not_awaited()
            for model, usage, example in [('Krea 2', '画面构图与风格参考', 'Krea example'),
                                          ('MOSS Image', '画面描述', moss_text)]:
                entry, = [i for i in entries if i['model'] == model and i['usage'] == usage]
                guide = await self.api.get(entry['path'], headers=self.one)
                self.assertEqual(guide.raise_for_status().json()['files'][0]['content'], example)
            prompt = 'A celadon teapot on a windowsill, rain on the glass, soft side light.'
            task = await self.api.post('/api/tasks', headers={**self.one, 'Idempotency-Key': 'teapot-demo-001'},
                                       json={'workflow_id': workflow['id'], 'prompt': prompt, 'width': 896, 'height': 1280})
            self.assertEqual(task.status_code, 202)
            self.assertTrue(task.json()['waiting_for_gpu'])
            graph = self.db.get('tasks', task.json()['id'])['prompt']
            self.assertEqual([graph[n]['inputs']['text'] for n in ('8', '27')], [prompt, prompt])
            self.assertEqual(fetch.await_count, 4)  # Two commits and two text files.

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
                                                                  'Content-Length': str(public_api.MAX_TASK_BYTES + 1)}}, 413, 'request_too_large'),
        ]:
            headers = {**self.one, **kwargs.pop('headers', {})}
            response = await self.api.request(method, path, headers=headers, **kwargs)
            self.assertEqual((response.status_code, response.json()['error']['code']), (status, code), response.text)
            self.assertIn('detail', response.json())

    async def test_a_body_is_measured_and_not_taken_at_its_word(self):
        async def chunks(size):
            for _ in range(size // 65536 + 1):
                yield b' ' * 65536

        for path, limit in [('/api/tasks', public_api.MAX_TASK_BYTES), ('/v1/images/generations', public_api.MAX_TASK_BYTES),
                            ('/v1/chat/completions', 1_000_000), ('/api/uploads', 1_000_000), ('/v1/images/edits', 1_000_000)]:
            # No length and a wrong type: only the received bytes are left to judge by.
            for kind in ('application/json', 'text/plain', 'multipart/form-data; boundary=x'):
                with self.subTest(path=path, kind=kind), patch.object(public_api, 'MAX_JSON_BYTES', 1_000_000), \
                     patch.object(public_api, 'MAX_UPLOAD_BYTES', 1_000_000), \
                     patch.object(main, '_get_llm_runtime', lambda: SimpleNamespace(handle={'state': 'ready'}, get_config=lambda: {})):
                    sent = await self.api.post(path, headers={**self.one, 'Content-Type': kind}, content=chunks(limit))
                    if sent.status_code in (400, 422):  # Refused for its type, without reading the body into memory.
                        self.assertIn(path, ('/api/uploads', '/v1/images/edits'))
                    else:
                        self.assertEqual((sent.status_code, sent.json()['error']['code']), (413, 'request_too_large'), sent.text)
        self.assertEqual((self.db.list('tasks'), self.db.list('uploads'), main.limiter.open), ([], [], {}))

    async def test_daily_limits_survive_cancelling_and_a_restart(self):
        with patch.object(public_api, 'TASKS_PER_DAY', 3):
            for number in range(3):
                row = await self.api.post('/api/tasks', headers=self.one, json=self.body)
                self.assertEqual(row.status_code, 202, row.text)
                await self.api.post(f'/api/tasks/{row.json()["id"]}/cancel', headers=self.one)
            with patch.object(main, 'submissions', public_api.Submissions()), patch.object(main, 'limiter', public_api.Limiter()):
                full = await self.api.post('/api/tasks', headers=self.one, json=self.body)
            self.assertEqual((full.status_code, full.json()['error']['code'], full.headers['x-should-retry']),
                             (429, 'daily_limit_reached', 'false'))
            self.assertLessEqual(int(full.headers['retry-after']), 86400)
            self.assertEqual((await self.api.post('/api/tasks', headers=self.two, json=self.body)).status_code, 202)

        image = png('red')

        async def upload():
            return await self.api.post('/api/uploads', headers=self.one, files={'file': ('a.png', image, 'image/png')})
        with patch.object(main, 'UPLOAD_BYTES_PER_DAY', len(image) * 2 + 1):
            self.assertEqual([(await upload()).status_code for _ in range(3)], [200, 200, 429])
        self.assertEqual(len(self.db.list('uploads')), 2)
        with patch.object(public_api, 'MIN_FREE_BYTES', 1 << 62), self.assertLogs(public_api.log, 'ERROR'):
            full = await upload()
        self.assertEqual((full.status_code, full.json()['error']['code']), (503, 'storage_full'))

    async def test_one_request_cannot_ask_for_an_endless_batch(self):
        most = {**self.body, 'n': public_api.MAX_IMAGES}
        self.assertEqual((await self.api.post('/api/tasks', headers=self.one, json=most)).status_code, 202)
        for extra in ({'n': public_api.MAX_IMAGES + 1}, {'comfy': {'n': 5000}}, {'comfy': {'batch_size': 5000}}):
            row = await self.api.post('/api/tasks', headers=self.one, json={**self.body, **extra})
            sizes = [node['inputs']['batch_size'] for node in self.db.list('tasks')[0]['prompt'].values() if 'batch_size' in node['inputs']]
            self.assertTrue(row.status_code == 400 or max(sizes) <= public_api.MAX_IMAGES, (extra, row.text, sizes))

    async def test_programs_alone_cannot_keep_the_gpu_on(self):
        now = main.time.time()
        self.gpu.update(ready_at=now - 9 * 3600, last_activity=now)
        stop = AsyncMock()
        main.runtime.stop = stop
        self.tasks.api_paused = lambda: main.api_overtime(self.gpu, main.settings()) > 0
        self.addCleanup(setattr, self.tasks, 'api_paused', lambda: False)
        row = (await self.api.post('/api/tasks', headers=self.one, json=self.body)).json()
        ident = row['id']

        with patch.object(main, 'last_person_activity', now - 3 * 3600):
            self.assertFalse(await main.idle_watchdog_tick())
            self.assertFalse(self.tasks.waits_for_gpu(self.db.get('tasks', ident)))
        with patch.object(main, 'last_person_activity', now - 4.5 * 3600):
            # Running work may finish, but nothing new starts.
            self.db.save('tasks', {'id': ident, 'status': 'running'})
            self.assertFalse(await main.idle_watchdog_tick())
            self.assertEqual(self.db.get('tasks', ident)['status'], 'running')
            self.db.save('tasks', {'id': ident, 'status': 'queued'})
            self.assertTrue((await self.api.get('/api/tasks/' + ident, headers=self.one)).json()['waiting_for_gpu'])
            llm = SimpleNamespace(handle=self.gpu, get_config=lambda: {}, stop=AsyncMock(), status=AsyncMock(return_value=self.gpu))
            with patch.object(main, '_get_llm_runtime', lambda: llm), patch.object(main, 'llm_runtime', llm):
                refused = await self.api.post('/v1/chat/completions', headers=self.one, json={'messages': []})
                self.assertEqual((refused.status_code, refused.json()['error']['code']), (503, 'llm_not_ready'))
                self.assertTrue(await main.llm_idle_watchdog_tick())
                llm.stop.assert_awaited_once()
            # Work of a person keeps the GPU, waiting work of a program does not.
            self.db.save('tasks', {'id': 'person', 'status': 'queued', 'owner_id': None})
            self.assertFalse(await main.idle_watchdog_tick())
            self.db.save('tasks', {'id': 'person', 'status': 'completed'})
            stop.assert_not_awaited()
            self.assertTrue(await main.idle_watchdog_tick())
            stop.assert_awaited_once()
            self.assertEqual(self.db.get('tasks', ident)['status'], 'queued')
            with patch.object(main, 'settings', lambda: {'mode': 'persistent'}):
                self.assertEqual(main.api_overtime(self.gpu, main.settings()), 0)
        with patch.object(main, 'last_person_activity', now - 6 * 3600):
            # An endless task is ended one hour later.
            self.db.save('tasks', {'id': ident, 'status': 'running', 'stage': 'running'})
            await main.idle_watchdog_tick()
            self.assertTrue(self.db.get('tasks', ident)['cancel_requested'])

    async def test_only_work_in_the_workbench_extends_the_allowance(self):
        with patch.object(main, 'last_person_activity', 5.0):
            await self.api.post('/api/tasks', headers=self.one, json=self.body)
            await self.client.get('/api/tasks', headers=self.headers())
            self.assertEqual(main.last_person_activity, 5.0)
            wrong = await self.client.patch('/api/settings', headers=self.admin, json={'api_gpu_hours': 0})
            self.assertEqual(wrong.status_code, 400, wrong.text)
            self.assertGreater(main.last_person_activity, 5.0)

    async def test_guesses_are_counted_per_network_and_the_list_stays_small(self):
        async def guess(address):
            return (await self.api.get('/api/tasks', headers={'Authorization': 'Bearer ds-guess', 'CF-Connecting-IP': address})).status_code
        with self.assertLogs(public_api.log, 'WARNING') as logs:
            codes = [await guess(f'2001:db8:1:2::{number:x}') for number in range(public_api.BAD_KEYS_PER_MINUTE + 1)]
        self.assertEqual((codes[0], codes[-1], len(logs.output)), (401, 429, 1))
        self.assertNotIn('ds-guess', logs.output[0])
        self.assertEqual(await guess('2001:db8:1:3::1'), 401)
        limiter = public_api.Limiter()
        with patch.object(public_api.time, 'monotonic', return_value=100):
            for number in range(50):
                limiter.bad_key(str(number))
        with patch.object(public_api.time, 'monotonic', return_value=200):
            limiter.reject_flood('new')
        self.assertLessEqual(len(limiter.calls), 1)


if __name__ == '__main__':
    unittest.main()

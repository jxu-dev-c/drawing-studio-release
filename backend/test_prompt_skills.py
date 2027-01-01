"""Offline tests for the GitHub reader, its on-disk snapshots and the standalone CLI."""
import asyncio
import contextlib
from functools import partial
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import httpx

from ops import prompt_skill
from . import prompt_skills as skills


class PromptSkillTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = skills.PromptSkills(self.root)
        self.revision = 'a' * 40
        self.requests = []
        self.failure = None
        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(self.github))
        self.enterContext(patch.object(httpx, 'AsyncClient', client))

    def github(self, request):
        self.requests.append(request)
        self.assertEqual(request.method, 'GET')
        self.assertEqual(request.url.scheme, 'https')
        self.assertFalse(request.url.query)
        self.assertNotIn('authorization', request.headers)
        self.assertNotIn('cookie', request.headers)
        if request.url.host == 'api.github.com':
            self.assertTrue(request.url.path.endswith('/git/ref/heads/main'))
            return httpx.Response(200, json={'object': {'sha': self.revision}})
        self.assertEqual(request.url.host, 'raw.githubusercontent.com')
        self.assertIn('/' + self.revision + '/', request.url.path)
        if request.url.path.endswith('/SKILL.md'):
            name = request.url.path.split('/')[-2]
            return httpx.Response(200, text=f'---\nname: {name}\ndescription: test\n---\nGuide {self.revision}')
        if self.failure:
            return self.failure(request)
        return httpx.Response(200, text='参考文档 ' + request.url.path)

    def expire(self):
        path, = self.store.directory.glob('*.json')
        data = json.loads(path.read_text())
        data['checked_at'] -= skills.CHECK_INTERVAL + 1
        path.write_text(json.dumps(data))
        self.store = skills.PromptSkills(self.root)
        self.requests.clear()
        return path

    async def test_only_selected_text_at_one_revision_and_one_concurrent_fetch(self):
        docs = await asyncio.gather(*(self.store.get('h3-ref') for _ in range(8)))
        self.assertTrue(all(doc == docs[0] for doc in docs))
        self.assertEqual(len(self.requests), 3)
        doc = docs[0]
        self.assertFalse(doc['stale'])
        self.assertEqual(doc['kind'], 'skill')
        self.assertEqual(doc['revision'], self.revision)
        self.assertEqual([f['path'] for f in doc['files']], ['SKILL.md', 'references/ref-en.txt'])
        for file in doc['files']:
            self.assertIn(f'/blob/{self.revision}/skills/h3-prompt-writing/', file['url'])
            self.assertEqual(file['sha256'], hashlib.sha256(file['content'].encode()).hexdigest())
        self.assertEqual(await skills.PromptSkills(self.root).get('h3-ref'), doc)
        self.assertEqual(len(self.requests), 3)

    async def test_profile_files_remain_separate(self):
        for key, expected in [
            ('moss-caption', ['SKILL.md']), ('moss-layout', ['SKILL.md', 'references/layout.md']),
            ('h3-base', ['SKILL.md', 'references/base-en.txt']), ('h3-ref', ['SKILL.md', 'references/ref-en.txt']),
            ('qwen-edit', ['system_prompt_edit.txt']), ('qwen-t2i', ['system_prompt_t2i.txt']),
            ('krea2', ['krea-2.md']),
        ]:
            self.requests.clear()
            doc = await skills.PromptSkills(self.root / key).get(key)
            self.assertEqual([f['path'] for f in doc['files']], expected)
            kind = {'qwen-edit': 'system_prompt', 'qwen-t2i': 'system_prompt', 'krea2': 'reference'}
            self.assertEqual(doc['kind'], kind.get(key, 'skill'))
            self.assertEqual(len(self.requests), len(expected) + 1)
            self.assertTrue(all(r.url.path.endswith(('.md', '.txt')) for r in self.requests[1:]))

    async def test_shared_files_are_fetched_once_and_cache_entries_remain_complete(self):
        for first, second, expected in [('moss-layout', 'moss-caption', 3), ('moss-caption', 'moss-layout', 3),
                                        ('h3-base', 'h3-ref', 4)]:
            with self.subTest(first=first):
                self.requests.clear()
                root = self.root / first
                store = skills.PromptSkills(root)
                docs = await asyncio.gather(store.get(first), store.get(second))
                self.assertEqual(len(self.requests), expected)
                self.assertEqual(sum(r.url.path.endswith('/SKILL.md') for r in self.requests), 1)
                self.assertEqual(docs[0]['checked_at'], docs[1]['checked_at'])
                result = skills.bundle(docs)['items']
                self.assertEqual(result[0], docs[0])
                shared = result[1]['files'][0]
                self.assertEqual(shared['shared_from'], first)
                self.assertEqual(shared['sha256'], docs[0]['files'][0]['sha256'])
                self.assertNotIn('content', shared)
                self.assertIn('content', docs[1]['files'][0])
                self.assertEqual(result[1]['files'][1:], docs[1]['files'][1:])
                self.assertEqual(await skills.PromptSkills(root).get(second), docs[1])
                self.assertEqual(len(self.requests), expected)

    async def test_expired_guide_cannot_supply_text_for_a_new_revision(self):
        old = await self.store.get('moss-caption')
        self.expire()
        self.failure = lambda _: httpx.Response(503)
        self.revision = 'b' * 40
        with self.assertRaises(skills.SkillUnavailable):
            await self.store.get('moss-layout')
        self.failure = None
        self.store.retry_after.clear()
        fresh = await self.store.get('moss-layout')
        self.assertNotEqual(old['revision'], fresh['revision'])
        self.assertTrue(all(self.revision in file['content'] for file in fresh['files']))
        result = skills.bundle([old, fresh])['items']
        self.assertIn('content', result[1]['files'][0])

    async def test_restart_reuses_verified_layout_for_caption_without_extending_its_lifetime(self):
        doc = await self.store.get('moss-layout')
        path, = self.store.directory.glob('*.json')
        data = json.loads(path.read_text())
        data['checked_at'] -= 3600
        path.write_text(json.dumps(data))
        self.requests.clear()
        caption = await skills.PromptSkills(self.root).get('moss-caption')
        self.assertEqual(caption['checked_at'], data['checked_at'])
        self.assertEqual(caption['files'], doc['files'][:1])
        self.assertEqual(self.requests, [])

    async def test_refresh_checks_commit_then_atomically_replaces_complete_bundle(self):
        original = await self.store.get('h3-base')
        self.expire()
        unchanged = await self.store.get('h3-base')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(unchanged['files'], original['files'])
        path = self.expire()
        saved = path.read_bytes()
        self.revision = 'b' * 40
        self.failure = lambda _: httpx.Response(404, text='missing reference')
        stale = await self.store.get('h3-base')
        self.assertTrue(stale['stale'])
        self.assertEqual(stale['files'], original['files'])
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(await self.store.get('h3-base'), stale)
        self.assertEqual(len(self.requests), 3)
        self.failure = None
        self.store.retry_after.clear()
        updated = await self.store.get('h3-base')
        self.assertFalse(updated['stale'])
        self.assertEqual(updated['revision'], self.revision)
        self.assertTrue(all(self.revision in f['content'] for f in updated['files']))
        self.assertEqual(updated, await skills.PromptSkills(self.root).get('h3-base'))

    async def test_invalid_or_unavailable_upstream_never_replaces_content(self):
        for failure in [
            lambda _: httpx.Response(302, headers={'Location': 'https://example.org/elsewhere'}),
            lambda _: httpx.Response(200, html='<html>Error</html>'),
            lambda _: httpx.Response(200, text='<!DOCTYPE html>\n<html>Error</html>'),
            lambda _: httpx.Response(200, text='x' * (skills.MAX_FILE_BYTES + 1)),
            lambda _: httpx.Response(200, text='\x00binary'),
            lambda _: httpx.Response(200, text='  \n'),
            lambda _: httpx.Response(200, content=b'\xff', headers={'Content-Type': 'text/plain'}),
            lambda _: httpx.Response(429, text='private upstream error'),
            unittest.mock.Mock(side_effect=httpx.ReadTimeout('not reachable')),
        ]:
            self.failure = failure
            self.requests.clear()
            store = skills.PromptSkills(self.root)
            for _ in range(2):
                with self.assertRaises(skills.SkillUnavailable):
                    await store.get('qwen-edit')
            self.assertEqual(len(self.requests), 2)
            self.assertFalse(store.directory.exists())
        self.revision = '../../other'
        self.requests.clear()
        with self.assertRaises(skills.SkillUnavailable):
            await self.store.get('moss-caption')
        self.assertEqual(len(self.requests), 1)

    async def test_read_only_cache_directory_still_shares_the_snapshot(self):
        with patch.object(skills, 'private_json', side_effect=PermissionError):
            first = await self.store.get('moss-caption')
            self.assertEqual(first, await self.store.get('moss-caption'))
        self.assertEqual(len(self.requests), 2)

    async def test_corrupt_snapshot_cannot_be_reused_even_when_revision_matches(self):
        original = await self.store.get('moss-layout')
        path, = self.store.directory.glob('*.json')
        data = json.loads(path.read_text())
        data['files'][1]['content'] = 'corrupt'
        path.write_text(json.dumps(data))
        fresh = await skills.PromptSkills(self.root).get('moss-layout')
        self.assertEqual(fresh['files'], original['files'])
        self.assertEqual(len(self.requests), 6)


class PromptSkillCliTests(unittest.TestCase):
    def run_cli(self, args, *results):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.dict(os.environ, DRAWING_API_KEY='ds-local-test', DRAWING_API='https://api.example.org/'),
              patch.object(prompt_skill, 'urlopen', side_effect=results) as fetch,
              contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
            code = prompt_skill.main(args)
        request = fetch.call_args.args[0]
        self.request = request
        self.assertEqual(fetch.call_count, len(results))
        self.assertEqual(request.get_header('Authorization'), 'Bearer ds-local-test')
        self.assertIn('DrawingStudio-CLI', request.get_header('User-agent'))
        self.assertNotIn('Authorization', request.headers)
        self.assertNotIn('ds-local-test', stdout.getvalue() + stderr.getvalue() + request.full_url)
        return code, request.full_url, stdout.getvalue(), stderr.getvalue()

    def test_stdout_content_and_json(self):
        doc = {'repo': 'OpenMOSS/MOSS-Image', 'id': 'moss-layout', 'stale': True, 'revision': 'a' * 40,
               'files': [{'path': 'SKILL.md', 'content': '正文'}, {'path': 'references/layout.md', 'content': '排版'}]}
        code, url, out, err = self.run_cli(['moss-layout'],
                                          io.BytesIO(json.dumps(doc).encode()))
        self.assertEqual(code, 0)
        self.assertEqual(url, 'https://api.example.org/api/prompt-skills/moss-layout')
        self.assertEqual(out, '正文\n\n## references/layout.md\n\n排版\n')
        self.assertIn('缓存', err)
        code, url, out, err = self.run_cli(['moss-layout', '--json'], io.BytesIO(json.dumps(doc).encode()))
        self.assertEqual(json.loads(out), doc)
        self.assertTrue(url.endswith('/moss-layout'))
        self.assertEqual((code, err), (0, ''))

    def test_list_and_read_several_independent_guides(self):
        docs = [skills.describe(ident) for ident in ('krea2', 'moss-caption')]
        index = {'items': docs}
        code, url, out, _ = self.run_cli(['--list'], io.BytesIO(json.dumps(index).encode()))
        self.assertEqual((code, url), (0, 'https://api.example.org/api/prompt-skills'))
        self.assertIn('moss-caption', out)
        self.assertIn('--compile draft.json', out)
        code, _, out, _ = self.run_cli(['krea2', 'moss-caption', 'krea2', '--json'],
                                       io.BytesIO(json.dumps(index).encode()),  # server without batch support
                                       *(io.BytesIO(json.dumps(doc).encode()) for doc in docs))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), index)

    def test_batch_text_once_and_complete_cli_json(self):
        docs = [{**skills.describe(ident), 'revision': 'a' * 40, 'stale': False,
                 'files': [{'path': path, 'sha256': hashlib.sha256(path.encode()).hexdigest(), 'content': path}
                           for path in skills.GUIDES[ident].files]} for ident in ('moss-caption', 'moss-layout')]
        payload = json.dumps(skills.bundle(docs)).encode()
        ids = ['moss-caption', 'moss-layout', 'moss-caption']
        code, url, out, err = self.run_cli(ids, io.BytesIO(payload))
        self.assertEqual(code, 0)
        self.assertTrue(url.endswith('?ids=moss-caption,moss-layout'))
        self.assertEqual(out.count('SKILL.md'), 1)
        self.assertIn('references/layout.md', out)
        self.assertIn('moss-layout --compile draft.json', err)
        code, _, out, err = self.run_cli([*ids, '--json'], io.BytesIO(payload))
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), {'items': docs})

    def test_compile_sends_the_original_json_and_prints_only_the_prompt(self):
        raw = '{"caption":"茶杯"}'.encode()
        result = json.dumps({'prompt': '茶杯'}).encode()
        with patch('sys.stdin', io.TextIOWrapper(io.BytesIO(raw))):
            code, url, out, err = self.run_cli(['moss-caption', '--compile', '-'], io.BytesIO(result))
        self.assertEqual((code, out, err), (0, '茶杯\n', ''))
        self.assertTrue(url.endswith('/moss-caption/compile'))
        self.assertEqual(self.request.get_method(), 'POST')
        self.assertEqual(self.request.get_header('Content-type'), 'application/json')
        self.assertEqual(self.request.data, raw)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'draft.json'
            path.write_bytes(raw)
            code, _, out, _ = self.run_cli(['moss-caption', '--compile', str(path), '--json'], io.BytesIO(result))
            self.assertEqual(json.loads(out), {'prompt': '茶杯'})
            self.assertEqual(path.read_bytes(), raw)

    def test_http_error_exits_nonzero(self):
        error = HTTPError('https://api.example.org', 404, 'Not Found', {}, io.BytesIO(b'{"error":{"message":"missing"}}'))
        code, _, out, err = self.run_cli(['unknown'], error)
        self.assertEqual((code, out), (1, ''))
        self.assertIn('404 missing', err)

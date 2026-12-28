"""Two MOSS previews in flight on one T4, without sharing the GPU or mixing up tasks."""
import asyncio
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend.database import Database
from backend.tasks import TERMINAL, Tasks, _comfy_seconds
from backend.workflows import WorkflowStore
from ops.benchmark_moss import queue_stats

FAST = 'moss-sft-4step'
STEP = 0.06


class FakeComfy:
    """One GPU that runs prompts strictly in order, like ComfyUI."""

    def __init__(self):
        self.queue, self.running, self.history = [], None, {}
        self.events, self.calls, self.order = {}, [], []
        self.interrupted = set()
        self.max_pending = 0
        self.send_events = True
        self.wake = asyncio.Event()
        self.gpu = asyncio.create_task(self._gpu())

    async def object_info_for(self, classes, port=8188):
        return {name: {'input': {}} for name in classes}

    async def request(self, method, path, json=None, port=8188, **_):
        self.calls.append((method, path, json))
        if path == '/prompt':
            pid = f'p{len(self.order) + 1}'
            self.order.append(json['client_id'])
            self.queue.append((pid, json['client_id']))
            self.max_pending = max(self.max_pending, len(self.queue) + bool(self.running))
            self.wake.set()
            return {'prompt_id': pid}
        if path == '/queue' and method == 'GET':
            return {'queue_running': [[0, self.running[0]]] if self.running else [],
                    'queue_pending': [[0, pid] for pid, _ in self.queue]}
        if path == '/queue':
            self.queue = [item for item in self.queue if item[0] not in json['delete']]
            return {}
        if path == '/interrupt':
            self.interrupted.add(json['prompt_id'])
            return {}
        if path.startswith('/view'):
            return b'png'
        return {}

    async def _gpu(self):
        while True:
            while not self.queue:
                self.wake.clear()
                await self.wake.wait()
            self.running = pid, client = self.queue.pop(0)
            start = time.time()
            if self.send_events:
                self.events.setdefault(client, []).append({'type': 'execution_start', 'data': {'prompt_id': pid}})
            while time.time() - start < STEP and pid not in self.interrupted:
                await asyncio.sleep(0.002)
            done = pid not in self.interrupted
            self.history[pid] = {
                'status': {'status_str': 'success' if done else 'error', 'completed': done, 'messages': [
                    ['execution_start', {'timestamp': start * 1000}],
                    ['execution_success' if done else 'execution_interrupted', {'timestamp': time.time() * 1000}]]},
                'outputs': {'11': {'images': [{'filename': f'{pid}.png', 'type': 'output'}]}},
            }
            self.running = None

    async def poll_task_state(self, client, pid, port=8188):
        return {'events': self.events.pop(client, []), 'queue': await self.request('GET', '/queue'),
                'history': {pid: self.history[pid]} if pid in self.history else {}}


class Gallery:
    delay = 0.03

    def __init__(self):
        self.saved = []

    async def archive(self, task_id, content, filename, params, **_):
        await asyncio.sleep(self.delay)
        self.saved.append((task_id, filename, params['prompt']))
        return {'id': task_id, 'filename': filename, 'archive_status': 'saved'}


class MossParallelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkflowStore(tmp.name)
        self.store.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        self.db = Database(Path(tmp.name) / 'tasks.sqlite3')
        self.gpu = 'Tesla T4'

    @asynccontextmanager
    async def runner(self):
        async def status():
            return {'state': 'ready', 'instance_id': 'one', 'actual_gpu': self.gpu}

        comfy = FakeComfy()
        runtime = SimpleNamespace(status=status, handle={'state': 'ready', 'actual_gpu': self.gpu})
        tasks = Tasks(self.db, runtime, comfy, None, self.store, lambda *_: None, gallery=Gallery(), poll_interval=0.005)
        tasks._missing_models = lambda row, info: []
        await tasks.start()
        try:
            yield tasks, comfy
        finally:
            await tasks.stop()
            comfy.gpu.cancel()

    async def submit(self, tasks, count=1, **params):
        rows = [await tasks.submit({'workflow_id': FAST, 'prompt': f'scene {i}', 'seed': i, **params}) for i in range(count)]
        return [r['id'] for r in rows]

    def row(self, ident):
        return self.db.get('tasks', ident)

    async def until(self, check):
        async with asyncio.timeout(5):
            while not check():
                await asyncio.sleep(0.001)

    async def finish(self, idents):
        await self.until(lambda: all(self.row(i)['status'] in TERMINAL for i in idents))
        return [self.row(i) for i in idents]

    async def test_next_preview_waits_in_comfyui_and_times_count_only_its_own_gpu_use(self):
        async with self.runner() as (tasks, comfy):
            idents = await self.submit(tasks, 5)
            rows = await self.finish(idents)
        self.assertEqual({r['status'] for r in rows}, {'completed'})
        self.assertEqual(comfy.order, idents)
        self.assertEqual(comfy.max_pending, 2)
        self.assertEqual(sorted(tasks.gallery.saved), sorted((i, f'p{n + 1}.png', f'scene {n}') for n, i in enumerate(idents)))
        self.assertIsNone(rows[0].get('queued_on_gpu'))
        for row in rows[1:]:
            self.assertIs(row['queued_on_gpu'], False)
            self.assertLess(row['gen_seconds'], 2 * STEP)
            self.assertGreaterEqual(row['gen_seconds'], round(STEP, 2))
            self.assertEqual(row['started_at'], row['generating_started_at'])

    async def test_one_at_a_time_on_other_gpus_or_when_switched_off(self):
        for gpu, setting, expected in [('Tesla L4', 2, 1), (None, 2, 1), ('Tesla T4', 1, 1), ('Tesla T4', 3, 3)]:
            with self.subTest(gpu=gpu, setting=setting):
                self.gpu = gpu
                self.db.save('settings', {'id': 'main', 'moss_t4_concurrency': setting})
                async with self.runner() as (tasks, comfy):
                    rows = await self.finish(await self.submit(tasks, 4))
                self.assertEqual({r['status'] for r in rows}, {'completed'})
                self.assertEqual(comfy.max_pending, expected)

    async def test_other_work_never_shares_the_worker(self):
        async with self.runner() as (tasks, comfy):
            first = await self.submit(tasks, 2)
            full = await self.submit(tasks, 1, workflow_id='moss-sft')
            heavy = await self.submit(tasks, 1, prompt='heavy', free_gpu_before_run=True)
            last = await self.submit(tasks, 2, prompt='after heavy')
            seen = []

            def done():
                active = [i for i in tasks.active_tasks.values() if i]
                if len(active) > 1:
                    seen.append(set(active))
                return all(self.row(i)['status'] in TERMINAL for i in first + full + heavy + last)
            await self.until(done)
        self.assertEqual({self.row(i)['status'] for i in first + full + heavy + last}, {'completed'})
        self.assertEqual(comfy.order, first + full + heavy + last)
        self.assertTrue(seen)
        for active in seen:
            self.assertFalse(active & set(full + heavy))

    async def test_preview_does_not_overtake_more_waiting_tasks_than_before(self):
        async with self.runner() as (tasks, comfy):
            first = await self.submit(tasks, 1)
            full = await self.submit(tasks, 6, workflow_id='moss-sft')
            last = await self.submit(tasks, 1, prompt='behind six')
            await self.finish(first + full + last)
        self.assertEqual(comfy.max_pending, 1)
        self.assertEqual(comfy.order[:2], first + full[:1])

    async def test_second_task_waits_for_the_first_to_sync_and_submit(self):
        async with self.runner() as (tasks, comfy):
            gate, syncing = asyncio.Event(), []

            async def ready(ident):
                syncing.append(ident)
                await gate.wait()
                return {'state': 'ready', 'instance_id': 'one', 'actual_gpu': self.gpu}
            tasks._ready = ready
            idents = await self.submit(tasks, 3)
            await asyncio.sleep(0.05)
            self.assertEqual(syncing, idents[:1])
            gate.set()
            await self.finish(idents)

    async def test_cancel_running_task_names_its_prompt_and_leaves_the_next_one(self):
        async with self.runner() as (tasks, comfy):
            first, second = await self.submit(tasks, 2)
            await self.until(lambda: comfy.running and len(comfy.queue) == 1)
            await tasks.cancel(first)
            rows = await self.finish([first, second])
        self.assertEqual([r['status'] for r in rows], ['cancelled', 'completed'])
        self.assertEqual({c[2]['prompt_id'] for c in comfy.calls if c[1] == '/interrupt'}, {'p1'})

    async def test_cancel_waiting_task_leaves_the_running_one(self):
        async with self.runner() as (tasks, comfy):
            first, second, third = await self.submit(tasks, 3)
            await self.until(lambda: self.row(second).get('queued_on_gpu'))
            await tasks.cancel(second)
            rows = await self.finish([first, second, third])
        self.assertEqual([r['status'] for r in rows], ['completed', 'cancelled', 'completed'])
        self.assertFalse(comfy.interrupted)
        self.assertNotIn('p2', comfy.history)

    async def test_cancel_notices_a_waiting_prompt_that_just_started(self):
        async with self.runner() as (tasks, comfy):
            replies = [{'queue_running': [], 'queue_pending': [[0, 'p9']]}, {},
                       {'queue_running': [[0, 'p9']], 'queue_pending': []}, {}]
            calls = []

            async def request(method, path, **kwargs):
                calls.append((method, path, kwargs.get('json')))
                return replies.pop(0)
            with patch.object(comfy, 'request', request):
                await tasks._cancel_remote('p9')
        self.assertEqual(calls[-1], ('POST', '/interrupt', {'prompt_id': 'p9'}))

    async def test_lost_start_event_falls_back_to_recorded_time(self):
        async with self.runner() as (tasks, comfy):
            comfy.send_events = False
            idents = await self.submit(tasks, 2)
            await self.until(lambda: self.row(idents[1]).get('queued_on_gpu'))
            rows = await self.finish(idents)
        self.assertIs(rows[1]['queued_on_gpu'], False)
        self.assertEqual(rows[1]['gen_seconds'], _comfy_seconds(comfy.history['p2']))
        self.assertIsNone(_comfy_seconds({'status': {'messages': [['execution_start', {'timestamp': 5}]]}}))
        self.assertIsNone(_comfy_seconds({}))

    async def test_restart_resumes_both_prompts_without_resubmitting(self):
        async with self.runner() as (tasks, comfy):
            idents = await self.submit(tasks, 2)
            await self.until(lambda: self.row(idents[1]).get('prompt_id'))
            await tasks.stop()
            await tasks.start()
            rows = await self.finish(idents)
        self.assertEqual({r['status'] for r in rows}, {'completed'})
        self.assertEqual(comfy.order, idents)

    async def test_setting_is_validated_and_defaults_to_two(self):
        from backend import main
        with patch.object(main, 'db', self.db), patch.object(main.auth, 'check', return_value='session'), \
                patch.object(main, 'tasks', None):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
                self.assertEqual((await client.get('/api/settings')).json()['moss_t4_concurrency'], 2)
                for bad in (0, 4, True, '2', 1.5, None):
                    response = await client.patch('/api/settings', json={'moss_t4_concurrency': bad})
                    self.assertEqual(response.status_code, 400, bad)
                saved = await client.patch('/api/settings', json={'moss_t4_concurrency': 1})
                self.assertEqual(saved.json()['moss_t4_concurrency'], 1)

    def test_queue_benchmark_reports_idle_time_and_rejects_overlap(self):
        rows = [{'start_ms': 0, 'end_ms': 10_000, 'comfy_s': 10}, {'start_ms': 12_000, 'end_ms': 22_000, 'comfy_s': 10}]
        stats = queue_stats(rows[::-1], 24)
        self.assertEqual((stats['gap_median_s'], stats['per_image_s'], stats['images_per_minute']), (2, 12, 5))
        self.assertEqual(stats['gpu_busy_percent'], 90.9)
        rows[1]['start_ms'] = 9_000
        with self.assertRaisesRegex(RuntimeError, 'overlapped'):
            queue_stats(rows, 24)


if __name__ == '__main__':
    unittest.main()

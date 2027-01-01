"""Contracts for exact-frame H3 output. These tests need neither torch nor Colab."""
import ast
import asyncio
import base64
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from websockets.protocol import State

from .comfy import Comfy
from .database import Database
from .model_catalog import get_pack, resolve_workflow_downloads
from .runtime import AdapterError, JupyterConnectionError, Runtime
from .tasks import Tasks
from .workflows import H3_T4_WORKFLOW, H3_UPSCALERS, WorkflowError, WorkflowStore
from colab.h3_video import output_size, trim_components
from ops.benchmark_h3 import BASE, CASES, VIDEO_VAE, execution_stats, native_size, read_state, reference_cases, verify_streams


class H3T4Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkflowStore(tmp.name)
        self.store.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')

    def build(self, **params):
        return self.store.build({'workflow_id': H3_T4_WORKFLOW, 'seed': 7, **params})

    def test_default_preserves_24fps_but_delivers_exactly_30_frames(self):
        job = self.build(keyframes=['first.png'], prompt='ink')
        graph, params = job['prompt'], job['params']
        self.assertEqual((params['length'], params['h3_output_frames'], params['actual_duration_seconds']), (39, 30, 1.25))
        self.assertEqual(graph['20']['inputs']['length'], 39)
        self.assertEqual(graph['20']['inputs']['prompt'], 'ink')
        self.assertEqual(graph['23']['inputs']['noise_seed'], 7)
        self.assertEqual(graph['28']['inputs'], {'images': ['26', 0], 'audio': ['27', 0], 'fps': 24})
        self.assertEqual(graph['h3_export']['inputs'], {
            'video': ['28', 0], 'resolution': 1080, 'frames': 30, 'upscale_model': ['h3_upscale', 0],
        })
        self.assertEqual(graph['29']['inputs']['video'], ['h3_export', 0])
        self.assertEqual(graph['h3_upscale']['inputs']['model_name'], H3_UPSCALERS['anime'])
        self.assertNotIn('last_frame', graph['20']['inputs'])
        self.assertEqual(job['output_nodes'], ['29'])
        self.assertEqual(self.store.build(params)['prompt'], graph)

    def test_60_frames_anchors_fall_inside_the_delivered_clip(self):
        self.assertEqual(self.build(length=60)['params']['h3_output_frames'], 60)
        self.assertEqual(native_size(CASES['watch'], self.store.get(BASE)), (960, 544))
        job = self.build(h3_output_frames='60', h3_output_resolution=2160, h3_style='live_action',
                         keyframes=['a.png', 'b.png', 'c.png'], keyframe_frames=[None, 25, -1])
        graph, params = job['prompt'], job['params']
        self.assertEqual(params['actual_duration_seconds'], 2.5)
        self.assertEqual(params['keyframe_frames'], [0, 25, 59])
        self.assertEqual(graph['20']['inputs']['length'], 73)
        self.assertNotIn('last_frame', graph['20']['inputs'])
        self.assertEqual(graph['h3_export']['inputs']['frames'], 60)
        self.assertEqual(graph['h3_export']['inputs']['resolution'], 2160)
        self.assertEqual(graph['h3_upscale']['inputs']['model_name'], H3_UPSCALERS['live_action'])
        self.assertEqual(graph['h3_guide_20_1']['inputs']['frame_idx'], 25)
        self.assertEqual(graph['h3_guide_20_2']['inputs']['frame_idx'], 59)
        self.assertEqual(graph['24']['inputs']['conditioning'], ['h3_guide_20_2', 0])
        self.assertNotIn(H3_UPSCALERS['anime'], str(job['required_models']))
        self.assertFalse(any('RIFE' in n['class_type'] for n in graph.values()))
        self.assertEqual(self.store.build(params)['prompt'], graph)
        with self.assertRaises(WorkflowError):
            self.build(keyframes=['a.png', 'b.png'], keyframe_frames=[0, 30])

    def test_native_size_skips_super_resolution_and_accepts_first_last_aliases(self):
        self.assertEqual(self.build(keyframes=['a', 'b', 'c'])['params']['keyframe_frames'], [0, 15, 29])
        job = self.build(h3_output_resolution=0, image='a.png', last_image='b.png')
        self.assertEqual(job['params']['keyframe_frames'], [0, 29])
        self.assertNotIn('h3_upscale', job['prompt'])
        self.assertEqual(job['prompt']['h3_export']['inputs'], {'video': ['28', 0], 'resolution': 0, 'frames': 30})
        self.assertNotIn('upscale_models', str(job['required_models']))
        self.assertEqual(self.build(last_image='b.png')['params']['keyframe_frames'], [29])

    def test_duration_presets_and_legacy_interpolation_stay_unchanged(self):
        for interp, fps in [('off', 24), (48, 48), (60, 72)]:
            job = self.build(workflow_id=BASE, keyframes=['a.png', 'b.png'], duration_seconds=5, frame_interp=interp)
            self.assertEqual(job['params']['length'], 124)
            self.assertEqual(job['params']['keyframe_frames'], [0, 123])
            self.assertEqual(job['prompt']['28']['inputs']['fps'], fps)
            self.assertNotIn('h3_export', job['prompt'])
        job = self.build(workflow_id=BASE, h3_output_frames=30, h3_output_resolution=1080)
        self.assertEqual(job['prompt']['22']['inputs']['steps'], 8)
        self.assertEqual(job['prompt']['20']['inputs']['length'], 39)
        self.assertEqual(job['prompt']['h3_export']['inputs']['frames'], 30)
        self.assertEqual(self.build(workflow_id=BASE, h3_output_frames=None)['params']['length'], 124)

    def test_invalid_combinations_cannot_silently_change_the_export(self):
        for values in [{'h3_output_frames': 31}, {'h3_output_frames': True}, {'h3_style': 'typo'},
                       {'h3_output_resolution': 720}, {'fps': 30}, {'output_fps': 60}, {'frame_interp': 60},
                       {'duration_seconds': 5}, {'width': 1366}, {'width': 64, 'height': 640},
                       {'workflow_id': BASE, 'h3_output_resolution': 1080}]:
            with self.subTest(values=values), self.assertRaises(WorkflowError):
                self.build(**values)

    def test_only_installs_versioned_models_for_the_selected_tier(self):
        refs = resolve_workflow_downloads(self.store.get(H3_T4_WORKFLOW))
        self.assertFalse(refs['manual'])
        weights = refs['downloadable']
        self.assertEqual({m['id'] for m in weights}, set(get_pack('h3-t4')['model_ids']))
        self.assertEqual({m['filename'] for m in weights if m['kind'] == 'upscale_models'}, set(H3_UPSCALERS.values()))
        for weight in weights:
            self.assertRegex(weight['sha256'], '^[0-9a-f]{64}$')
            if weight.get('repo_id'):
                self.assertRegex(weight['revision'], '^[0-9a-f]{40}$')
        installed = [dict(m, drive_file_id='indexed') for m in weights]
        self.assertFalse(resolve_workflow_downloads(self.store.get(H3_T4_WORKFLOW), installed)['downloadable'])

    async def test_export_is_included_in_the_normal_colab_bootstrap(self):
        with patch.dict(os.environ, DRAWING_DATA=str(self.store.data_dir)):
            runtime = Runtime(lambda: {})
            runtime.gpus = AsyncMock(return_value={'gpus': [{'id': 'T4'}]})
            runtime._list_assignments = AsyncMock(return_value=[])
            runtime._tun_call = AsyncMock(return_value={
                'endpoint': 'fake', 'runtimeProxyInfo': {'url': 'https://example.invalid', 'token': 'fake'},
            })
            runtime.execute = AsyncMock(side_effect=[{}, {'stdout': 'DRAWING_READY:{"comfy":true,"gpu":"T4"}'}])
            await runtime.start('T4', high_ram=True)
            code = runtime.execute.await_args_list[0].args[0]
            config = ast.literal_eval(ast.parse(code).body[-1].value.args[0])
            self.assertEqual(config['gpu'], 'T4')
            self.assertEqual(config['studio_h3_video'], (Path(__file__).resolve().parents[1] /
                                                        'colab' / 'h3_video.py').read_text())
            self.assertIn('drawing_studio_h3.py', code)
            runtime.execute = AsyncMock(return_value={})
            runtime.status = AsyncMock(return_value={'state': 'ready'})
            await runtime.restart_comfy()
            restart = ast.parse(runtime.execute.await_args.args[0]).body[-1].value
            self.assertEqual(restart.func.id, 'restart_comfy')
            bundled = next(ast.literal_eval(k.value) for k in restart.keywords if k.arg == 'bundled')
            self.assertEqual(bundled['studio_h3_video'], config['studio_h3_video'])

    async def test_read_only_benchmark_recovery_does_not_resubmit(self):
        client = SimpleNamespace(request=AsyncMock(side_effect=[TimeoutError(), {'job': {}}]))
        with patch('ops.benchmark_h3.asyncio.sleep', AsyncMock()):
            self.assertEqual(await read_state(client, '/queue'), {'job': {}})
        self.assertEqual([c.args for c in client.request.await_args_list], [('GET', '/queue')] * 2)

    async def test_bound_sampler_rejects_overrides_and_ignores_general_defaults(self):
        db = Database(self.store.data_dir / 'bench.sqlite3')
        db.save('settings', {'id': 'main', 'generation_defaults': {'steps': 28, 'cfg': 4.5, 'shift': 3,
                 'scheduler': 'normal', 'negative_prompt': 'default', 'loras': ['other.safetensors'],
                 'duration_seconds': 5, 'width': 1536, 'height': 1024, 'frame_interp': 48}})
        runner = Tasks(db, None, None, None, self.store, lambda *_: None)
        params = {'workflow_id': H3_T4_WORKFLOW, 'prompt': 'watchmaker'}
        job = await runner.submit(params)
        graph = job['prompt']
        self.assertEqual(job['params']['width'], self.store.get(H3_T4_WORKFLOW)['workflow']['20']['inputs']['width'])
        self.assertEqual(job['params']['h3_output_frames'], 30)
        self.assertEqual(job['params']['steps'], 2)
        self.assertEqual(job['params']['cfg'], 1.0)
        self.assertEqual(graph['21']['inputs']['sampler_name'], 'euler')
        self.assertEqual(graph['22']['inputs']['sigmas'], '1.0, 0.85714286, 0.0')
        self.assertEqual(graph['15']['inputs']['shift_video'], 12)
        self.assertEqual(graph['15']['inputs']['shift_audio'], 3)
        self.assertEqual(graph['16']['inputs'], {'model': ['15', 0], 'attention': 'comfy kitchen attention'})
        self.assertEqual(graph['24']['inputs']['model'], ['16', 0])
        for key, val in [('negative_prompt', 'birds'), ('cfg', 3), ('steps', 28), ('shift', 5.0),
                         ('sampler_name', 'er_sde'), ('denoise', True), ('sampler', 'er_sde'),
                         ('scheduler', 'simple'), ('loras', ['other.safetensors'])]:
            with self.subTest(key=key), self.assertRaises(WorkflowError):
                await runner.submit({**params, key: val})


class H3ExportTests(unittest.TestCase):
    def test_output_geometry(self):
        for w, h, resolution, expected in [(544, 960, 1080, (1080, 1920)), (736, 416, 2160, (3840, 2160)),
                                          (512, 512, 1080, (1080, 1080)), (576, 768, 1080, (1080, 1440)),
                                          (416, 736, 0, (416, 736))]:
            self.assertEqual(output_size(w, h, resolution), expected)

    def test_audio_and_video_trim_the_same_interval(self):
        class Waveform:
            def __getitem__(self, index):
                return index
        for count, length in [(30, 39), (60, 73)]:
            waveform = Waveform()
            video = SimpleNamespace(frame_rate=24, images=range(length), audio={'waveform': waveform, 'sample_rate': 32000})
            images, audio = trim_components(video, count)
            self.assertEqual(images, range(count))
            self.assertEqual(audio['waveform'], (Ellipsis, slice(None, count * 32000 // 24)))
            self.assertIs(video.audio['waveform'], waveform)
            video.audio = None
            self.assertEqual(trim_components(video, count), (images, None))
            video.images = range(count - 1)
            with self.assertRaises(ValueError):
                trim_components(video, count)
        with self.assertRaises(ValueError):
            trim_components(SimpleNamespace(frame_rate=30, images=range(39), audio=None), 30)

    def test_probe_must_count_decoded_frames_and_verify_synchronized_audio(self):
        params = dict(output_fps=24, width=544, height=960, h3_output_resolution=1080, h3_output_frames=30)
        video = dict(codec_type='video', codec_name='h264', width=1080, height=1920, duration='1.25', start_time='0.0',
                     avg_frame_rate='24/1', r_frame_rate='24/1', nb_read_frames='30')
        audio = dict(codec_type='audio', codec_name='aac', start_time='0.0', duration='1.25', sample_rate='32000')
        self.assertEqual(verify_streams([video, audio], params)['frames'], 30)
        for field, bad in [('nb_read_frames', '39'), ('width', 544), ('r_frame_rate', '30/1'),
                           ('duration', '1.625'), ('codec_name', 'vp9')]:
            with self.assertRaises(RuntimeError):
                verify_streams([{**video, field: bad}, audio], params)
        for field, bad in [('duration', '1.625'), ('start_time', '0.08'), ('sample_rate', '24000'), ('codec_name', 'opus')]:
            with self.assertRaises(RuntimeError):
                verify_streams([video, {**audio, field: bad}], params)

    def test_measurement_rejects_cached_work_and_mismatched_pairs(self):
        graph = {'25': {'class_type': 'SamplerCustomAdvanced'}, '28': {'class_type': 'DrawingStudioH3Video'}}
        cached = []
        events = [('execution_start', {'timestamp': 1}), ('execution_success', {'timestamp': 1501}),
                  ('execution_cached', {'nodes': cached})]
        history = {'status': {'messages': events}}
        self.assertEqual(execution_stats(history, graph)['comfy_s'], 1.5)
        for node in (25, '28'):
            cached[:] = [node]
            with self.assertRaises(RuntimeError):
                execution_stats(history, graph)
        events.pop()
        with self.assertRaises(RuntimeError):
            execution_stats(history, graph)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            args = SimpleNamespace(workflow=H3_T4_WORKFLOW, canvas=None, inputs=path, reference=path,
                                   cases=['cel'], resolution=1080, frames=30)
            (path / 'cel.png').write_bytes(b'image')
            case = CASES['cel']
            ref = dict(case='cel', workflow=BASE, steps=8, seed=case['seed'], style='anime', fps=24,
                       width=1080, height=1920, native_width=544, native_height=960, frames=30, native_frames=39,
                       video_vae=VIDEO_VAE, crf=15,
                       prompt_sha256=hashlib.sha256(case['prompt'].encode()).hexdigest(),
                       input_sha256=hashlib.sha256(b'image').hexdigest(), gen_s=10, comfy_s=9, end_to_end_s=12)
            target = path / 'timings.jsonl'
            target.write_text(json.dumps(ref))
            self.assertEqual(reference_cases(args)['cel'], ref)
            for changed in [dict(frames=60), dict(seed=3), dict(input_sha256='other'), dict(comfy_s=0), dict(gen_s=None)]:
                target.write_text(json.dumps({**ref, **changed}))
                with self.assertRaises(ValueError):
                    reference_cases(args)
            native = {**ref, 'width': 544, 'height': 960}
            target.write_text(json.dumps(native))
            with self.assertRaises(ValueError):
                reference_cases(args)
            args.resolution = 0
            self.assertEqual(reference_cases(args)['cel'], native)


class H3TransportTests(unittest.IsolatedAsyncioTestCase):
    """Exercise the job-local Jupyter connection without a live kernel."""

    class Socket:
        def __init__(self):
            self.headers = []
            self.state = State.OPEN
            self.fail = False

        async def send(self, frame):
            self.headers.append(Runtime.unpack(frame)['header'])
            if self.fail:
                raise OSError('lost after dispatch')

        async def __aiter__(self):
            for key, value in [('stream', {'text': 'ignore'}), ('stream', {'text': 'ok'}),
                               ('execute_reply', {'status': 'ok'}), ('status', {'execution_state': 'idle'})]:
                parent = 'unrelated' if value.get('text') == 'ignore' else self.headers[-1]['msg_id']
                yield Runtime.pack({'header': {'msg_type': key}, 'parent_header': {'msg_id': parent}, 'content': value})

        async def close(self):
            self.state = State.CLOSED

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, DRAWING_DATA=tmp.name):
            rt = self.runtime = Runtime(lambda: {})
        rt.handle.update(kernel_id='kernel')
        rt._kernel_verified_id = 'kernel'
        rt._kernel_verified_at = time.monotonic()
        rt._connection = AsyncMock(return_value=('https://example.invalid', 'test'))

    async def test_reuse_only_within_one_job_and_current_proxy(self):
        rt = self.runtime
        first, second, third = self.Socket(), self.Socket(), self.Socket()
        with patch('backend.runtime.connect', AsyncMock(side_effect=[first, second, third])) as connector:
            async with rt.task_channel():
                for _ in range(2):
                    result = await rt.execute('pass')
                    self.assertEqual(result['stdout'], 'ok')
                self.assertEqual(connector.await_count, 1)
                self.assertNotEqual(first.headers[0]['msg_id'], first.headers[1]['msg_id'])
                self.assertEqual(first.headers[0]['session'], first.headers[1]['session'])
                rt._connection.return_value = ('https://example.invalid', 'refreshed')
                await rt.execute('pass')
                self.assertEqual(first.state, State.CLOSED)
                self.assertEqual(second.state, State.OPEN)
            self.assertEqual(second.state, State.CLOSED)
            async with rt.task_channel():
                await rt.execute('pass')
            self.assertNotEqual(first.headers[0]['session'], third.headers[0]['session'])
        self.assertEqual(third.state, State.CLOSED)
        self.assertFalse(rt._task_channels)

    async def test_no_replay_after_send_and_no_leaks_after_cancellation(self):
        rt = self.runtime
        ws = self.Socket()
        ws.fail = True
        with patch('backend.runtime.connect', AsyncMock(return_value=ws)) as connector:
            with self.assertRaises(AdapterError):
                async with rt.task_channel():
                    await rt.execute('pass')
            self.assertEqual(connector.await_count, 1)
        self.assertEqual(len(ws.headers), 1)
        self.assertEqual(ws.state, State.CLOSED)
        self.assertFalse(rt._task_channels)
        with self.assertRaises(asyncio.CancelledError):
            async with rt.task_channel():
                raise asyncio.CancelledError
        self.assertFalse(rt._task_channels)

    async def test_concurrent_workers_have_independent_connections(self):
        rt = self.runtime
        sockets = [self.Socket(), self.Socket()]

        async def worker(code):
            async with rt.task_channel():
                await rt.execute(code)
                await asyncio.sleep(0)
                await rt.execute(code)

        with patch('backend.runtime.connect', AsyncMock(side_effect=sockets)) as connector:
            await asyncio.gather(worker('first'), worker('second'))
            self.assertEqual(connector.await_count, 2)
        self.assertFalse(rt._task_channels)
        self.assertNotEqual(sockets[0].headers[0]['session'], sockets[1].headers[0]['session'])
        for socket in sockets:
            self.assertEqual(socket.state, State.CLOSED)
            self.assertEqual(len(socket.headers), 2)
            self.assertEqual(socket.headers[0]['session'], socket.headers[1]['session'])

    async def test_clean_disconnect_before_idle_is_not_success(self):
        class EarlyClose(self.Socket):
            async def __aiter__(self):
                yield Runtime.pack({'header': {'msg_type': 'execute_reply'}, 'content': {'status': 'ok'},
                                    'parent_header': {'msg_id': self.headers[-1]['msg_id']}})
                self.state = State.CLOSED

        ws = EarlyClose()
        with patch('backend.runtime.connect', AsyncMock(return_value=ws)) as connector:
            with self.assertRaises(JupyterConnectionError):
                async with self.runtime.task_channel():
                    await self.runtime.execute('first')
            self.assertEqual(connector.await_count, 1)
        self.assertEqual(len(ws.headers), 1)
        self.assertFalse(self.runtime._task_channels)

    async def test_download_retries_only_the_interrupted_read_at_the_same_offset(self):
        client, stream = Comfy(self.runtime), io.BytesIO()

        def chunk(data):
            return {'size': 5, 'data': base64.b64encode(data).decode()}

        client._run = AsyncMock(side_effect=[chunk(b'abc'), JupyterConnectionError(), chunk(b'de')])
        with patch('backend.comfy.MEDIA_CHUNK', 3), patch('backend.comfy.asyncio.sleep', AsyncMock()):
            await client.download_output({'filename': 'clip.mp4'}, stream)
        self.assertEqual(stream.read(), b'abcde')
        self.assertEqual([call.args[1]['offset'] for call in client._run.await_args_list], [0, 3, 3])
        self.assertTrue(all(call.kwargs['interrupt_on_timeout'] is False for call in client._run.await_args_list))
        for error, attempts in [(JupyterConnectionError(), 3), (AdapterError('file missing'), 1)]:
            client._run = AsyncMock(side_effect=error)
            with self.assertRaises(type(error)), patch('backend.comfy.asyncio.sleep', AsyncMock()):
                await client.download_output({'filename': 'clip.mp4'}, io.BytesIO())
            self.assertEqual(client._run.await_count, attempts)

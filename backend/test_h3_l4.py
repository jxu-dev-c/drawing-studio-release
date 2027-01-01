"""L4 preset, exact delivery and the matching historical control. No GPU required."""
import ast
import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from colab import bootstrap
from colab.h3_video import DrawingStudioH3Video, trim_components
from ops.benchmark_h3 import (
    BASE, CASES, T4_EXTENDED, VIDEO_VAE, digest, execution_stats, prepare_control, reference_cases, verify_export,
)
from . import main
from .auth import Auth, digest as digest_token
from .database import Database
from .model_catalog import get_pack, resolve_workflow_downloads
from .runtime import H3_PIFLOW, Runtime, _session_nodes
from .tasks import Tasks
from .workflows import H3_L4_WORKFLOW, H3_T4_WORKFLOW, MODEL_LOADERS, WorkflowError, WorkflowStore

ROOT = Path(__file__).resolve().parents[1]


class L4VideoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = WorkflowStore(self.root)
        self.store.sync_bundled(ROOT / 'workflows')

    def build(self, **params):
        return self.store.build({'workflow_id': H3_L4_WORKFLOW, 'seed': 123, **params})

    def test_5_seconds_by_default_with_native_audio_and_no_interpolation(self):
        job = self.build(prompt='One slow camera push', keyframes=['first.png'])
        p, graph = job['params'], job['prompt']
        self.assertEqual((p['h3_output_frames'], p['length'], p['actual_duration_seconds']), (120, 124, 5))
        self.assertEqual((p['width'], p['height']), (768, 1344))
        self.assertEqual((p['steps'], p['cfg'], p['sampler'], p['scheduler'], p['denoise']), (2, 1, 'euler', 'manual', 1))
        self.assertIn('2step_dwd_adapter', graph['11']['inputs']['adapter_name'])
        self.assertEqual(graph['15']['inputs'], {'model': ['11', 0], 'shift_video': 12., 'shift_audio': 3.})
        self.assertEqual(graph['17']['class_type'], 'BlockSparseAttention')
        self.assertEqual(graph['17']['inputs']['selection'], 'spark-attn')
        self.assertEqual(graph['17']['inputs']['selection.keep_percent'], 10.0)
        self.assertEqual(graph['17']['inputs']['sink_conditioning'], 'exact_kv_and_rows')
        self.assertEqual(graph['24']['inputs']['model'], ['17', 0])
        self.assertEqual(graph['22']['class_type'], 'ManualSigmas')
        sigmas = list(map(float, graph['22']['inputs']['sigmas'].split(',')))
        # pi-H3 1.5 raw grid, final step half the previous interval.
        expected = [12 * t / (1 + 11 * t) for t in (1., 1/3, 0.)]
        self.assertEqual(len(sigmas), p['steps'] + 1)
        for a, b in zip(sigmas, expected):
            self.assertAlmostEqual(a, b)
        self.assertEqual(graph['26']['class_type'], 'DWD Decode')
        self.assertEqual(graph['26']['inputs']['samples'], ['25', 0])
        self.assertEqual(graph['27']['inputs']['samples'], ['25', 0])
        self.assertEqual(graph['28']['inputs'], {'audio': ['27', 0], 'fps': 24, 'images': ['26', 0]})
        self.assertEqual(graph['h3_export']['inputs']['frames'], 120)
        self.assertEqual(p['h3_output_resolution'], 0)
        self.assertNotIn('h3_upscale', graph)
        self.assertEqual(len(job['required_models']), 5)
        self.assertEqual(graph['29']['inputs']['video'], ['h3_export', 0])
        self.assertNotIn('RIFE VFI', str(graph))
        self.assertEqual(self.store.build(p)['prompt'], graph)

    def test_output_time_base_survives_round_trip_and_matches_baseline(self):
        for seconds, native in [(5, 124), (8, 192), (10, 243), (12, 294), (15, 362)]:
            with self.subTest(seconds=seconds):
                frames = seconds * 24
                args = dict(keyframes=['a.png', 'b.png', 'c.png'], h3_output_resolution=0)
                job = self.build(**args, duration_seconds=seconds)
                p, graph = job['params'], job['prompt']
                self.assertEqual((p['length'], p['actual_duration_seconds']), (native, seconds))
                self.assertEqual(p['keyframe_frames'], [0, frames // 2, frames - 1])
                self.assertEqual(graph['20']['inputs']['length'], native)
                self.assertEqual(graph['h3_guide_20_1']['inputs']['frame_idx'], frames // 2)
                if frames == native:
                    self.assertIn('last_frame', graph['20']['inputs'])
                else:
                    self.assertEqual(graph['h3_guide_20_2']['inputs']['frame_idx'], frames - 1)
                self.assertNotIn('h3_upscale', graph)
                self.assertEqual(self.build(**args, h3_output_frames=str(frames))['prompt'], graph)
                self.assertEqual(self.store.build(p)['prompt'], graph)
                control = self.build(**args, workflow_id=BASE, h3_output_frames=frames)
                self.assertEqual(control['params']['length'], native)
                self.assertEqual(control['params']['keyframe_frames'], p['keyframe_frames'])
                self.assertEqual(control['prompt']['22']['inputs']['steps'], 8)
                self.assertEqual(control['prompt']['h3_export'], graph['h3_export'])
                self.assertIn(frames, DrawingStudioH3Video.INPUT_TYPES()['required']['frames'][0])
                class Wave:
                    def __getitem__(self, index):
                        return index[-1].stop
                v = SimpleNamespace(frame_rate=24, images=range(native), audio={'sample_rate':32000,'waveform':Wave()})
                images, audio = trim_components(v, frames)
                self.assertEqual((images, audio['waveform']), (range(frames), seconds * 32000))

    def test_pack_and_native_graph_never_load_upscalers(self):
        job = self.build(keyframes=['first.png', 'last.png'])
        self.assertEqual(job['params']['keyframe_frames'], [0, 119])
        self.assertNotIn('h3_style', job['params'])
        models = resolve_workflow_downloads(self.store.get(H3_L4_WORKFLOW))['downloadable']
        self.assertEqual(len(models), 5)
        self.assertEqual({m['filename'] for m in models}, {m['comfy_name'] for m in job['required_models']})
        self.assertNotRegex(json.dumps(job['prompt']), '(?i)real(esr)?-|upscale|seedvr2')

    def test_upscaled_export_is_an_explicit_choice_at_every_duration(self):
        for seconds in (5, 8, 10, 12, 15):
            job = self.build(duration_seconds=seconds, width=1120, height=640, h3_output_resolution=1080)
            self.assertEqual(job['params']['h3_output_frames'], seconds * 24)
            self.assertIn('h3_upscale', job['prompt'])
            self.assertEqual(job['prompt']['h3_export']['inputs']['resolution'], 1080)

    def test_distilled_sampling_and_invalid_times_are_rejected(self):
        invalid = [
            dict(steps=4), dict(steps=True), dict(scheduler='simple'), dict(shift=8), dict(cfg=2),
            dict(negative_prompt='blur'), dict(loras=['extra.safetensors']), dict(frame_interp=48),
            dict(fps=12), dict(output_fps=60), dict(duration_seconds=4), dict(duration_seconds=16),
            dict(h3_output_frames=60), dict(h3_output_frames=120, duration_seconds=5),
            dict(h3_output_frames=121), dict(h3_output_frames=True), dict(h3_output_frames=120.9),
            dict(workflow_id=H3_T4_WORKFLOW, h3_output_frames=120),
        ]
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(WorkflowError):
                self.build(**args)

    def test_input_and_style_specific_model_resolution(self):
        info = resolve_workflow_downloads(self.store.get(H3_L4_WORKFLOW))
        self.assertFalse(info['manual'])
        self.assertEqual({m['id'] for m in info['downloadable']}, set(get_pack('h3-l4')['model_ids']))
        for m in info['downloadable']:
            self.assertRegex(m['sha256'], r'^[0-9a-f]{64}$')
            if m.get('repo_id'):
                self.assertRegex(m['revision'], r'^[0-9a-f]{40}$')
        job = self.build(image='first.png', last_image='last.png', h3_output_resolution=2160, h3_style='live_action')
        self.assertEqual(job['params']['keyframe_frames'], [0, 119])
        required = [r['comfy_name'] for r in job['required_models']]
        self.assertIn('realesr-general-x4v3.pth', required)
        self.assertNotIn('realesr-animevideov3.pth', required)
        self.assertIn(job['prompt']['11']['inputs']['adapter_name'], required)
        self.assertEqual(len(required), 6)

    async def test_per_user_defaults_do_not_override_studio_timing(self):
        db = Database(self.root / 'bench.sqlite3')
        db.save('settings', {'id': 'main', 'generation_defaults': {'width': 512, 'height': 512, 'fps': 30,
                 'loras': ['other.safetensors'], 'steps': 20, 'cfg': 5, 'duration_seconds': 2, 'h3_output_frames': 30,
                 'video_vae': 'other.safetensors', 'frame_interp': 48, 'h3_output_resolution': 2160,
                 'h3_style': 'live_action', 'upscale': {'mode': 'ai', 'enabled': True}}})
        job = await Tasks(db, None, None, None, self.store, lambda *_: None).submit(
            {'workflow_id': H3_L4_WORKFLOW, 'prompt': 'A gentle push-in'})
        self.assertEqual(job['params']['h3_output_frames'], 120)
        self.assertEqual(job['params']['video_vae'], VIDEO_VAE)
        self.assertEqual(job['prompt']['20']['inputs']['length'], 124)
        self.assertNotIn('first_frame', job['prompt']['20']['inputs'])
        self.assertNotIn('h3_upscale', job['prompt'])

    async def test_gallery_refinement_requires_a_separate_submission_and_keeps_the_original(self):
        db = Database(self.root / 'gallery.sqlite3')
        tasks = Tasks(db, None, None, None, self.store, lambda *_: None)
        original = await tasks.submit({'workflow_id': H3_L4_WORKFLOW, 'keyframes': ['first.png']})
        self.assertNotIn('SeedVR2', str(original['prompt']))
        self.assertEqual(original['params']['h3_output_resolution'], 0)
        db.save('gallery', {'id': 'native', 'task_id': original['id'], 'filename': 'shot.mp4',
                            'media_type': 'video', 'params': original['params']})
        item = db.get('gallery', 'native')
        refiner = await tasks.submit({'workflow_id': 'video-seedvr2', 'source_video_id': item['id'],
                                      'resolution': 1080, 'max_resolution': 1920})
        self.assertNotEqual(original['id'], refiner['id'])
        self.assertEqual(refiner['params']['parent_id'], item['id'])
        nodes = {n['class_type']: n['inputs'] for n in refiner['prompt'].values()}
        self.assertEqual(nodes['LoadVideo']['file'], 'shot.mp4')
        self.assertEqual(nodes['SeedVR2VideoUpscaler']['resolution'], 1080)
        self.assertNotIn('SamplerCustomAdvanced', nodes)
        self.assertNotIn('Load LakonLab Adapter', nodes)
        self.assertEqual(db.get('gallery', 'native'), item)

    async def test_piflow_is_pinned_opt_in_and_preserves_existing_extensions(self):
        nodes = ['https://github.com/example/Other']
        self.assertEqual(_session_nodes(nodes, 'L4', False), nodes)
        self.assertEqual(_session_nodes(nodes, 'T4', True), nodes)
        for plugin in [H3_PIFLOW['url'] + '.git', dict(H3_PIFLOW, ref='other')]:
            self.assertEqual(_session_nodes([plugin], 'L4', True), [plugin])
        with patch.dict(os.environ, DRAWING_DATA=str(self.root)):
            rt = Runtime(lambda: {'custom_nodes': nodes})
            rt.gpus = AsyncMock(return_value={'gpus': [{'id': 'L4'}]})
            rt._list_assignments = AsyncMock(return_value=[])
            rt._tun_call = AsyncMock(return_value={
                'endpoint': 'fake', 'runtimeProxyInfo': {'url': 'https://example.invalid', 'token': 'test'},
            })
            rt.execute = AsyncMock(side_effect=[{}, {'stdout': 'DRAWING_READY:{"comfy":true,"gpu":"NVIDIA L4"}'}])
            await rt.start('L4', h3_piflow=True)
            code = rt.execute.await_args_list[0].args[0]
            config = ast.literal_eval(ast.parse(code).body[-1].value.args[0])
            self.assertEqual(config['custom_nodes'], [nodes[0], H3_PIFLOW])
            self.assertTrue(config['h3_l4'])
            self.assertEqual(len(nodes), 1)
            self.assertRegex(H3_PIFLOW['ref'], r'^[0-9a-f]{40}$')
            self.assertIn('LONG_FRAMES', config['studio_h3_video'])

    async def test_start_api_takes_only_the_workflow_id(self):
        rt = SimpleNamespace(reserve_start=MagicMock(return_value={'state': 'starting'}), start=AsyncMock())
        db = Database(self.root / 'start.sqlite3')
        auth = Auth(db)
        auth.sessions[digest_token('lab')] = time.time() + 60
        with (patch.object(main, 'db', db), patch.object(main, 'runtime', rt),
              patch.object(main, 'auth', auth), patch.object(main, '_reset_gpu_model_states')):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://draw.example.com',
                                         cookies={'drawing_session': 'lab'}) as api:
                for body, gpu, enabled in [({'workflow_id': 'h3-l4'}, 'L4', True),
                                           ({'workflow_id': 'h3-l4', 'gpu': 'L4'}, 'L4', True),
                                           ({'gpu': 'L4'}, 'L4', False), ({}, 'G4', False)]:
                    with self.subTest(body=body):
                        res = await api.post('/api/runtime/start', json=body)
                        self.assertEqual(res.status_code, 202, res.text)
                        await asyncio.sleep(0)
                        self.assertEqual(rt.start.await_args.args[0], gpu)
                        self.assertIs(rt.start.await_args.kwargs['h3_piflow'], enabled)
                rt.reserve_start.reset_mock()
                res = await api.post('/api/runtime/start', json={'workflow_id': 'h3-l4', 'gpu': 'T4'})
                self.assertEqual(res.status_code, 400)
                rt.reserve_start.assert_not_called()

    def test_l4_host_memory_headroom_survives_comfy_restart_and_is_opt_in(self):
        with (patch.object(bootstrap, 'COMFY', self.root / 'ComfyUI'),
              patch.object(bootstrap, 'STATE', self.root / 'process.json'),
              patch.object(bootstrap, '_stop'), patch.object(bootstrap, '_port_healthy', return_value=True),
              patch('colab.bootstrap.subprocess.Popen') as popen):
            popen.return_value.poll.return_value = None
            popen.return_value.pid = 123
            bootstrap._start()
            self.assertNotIn('--cache-ram', popen.call_args.args[0])
            bootstrap._start(h3_l4=True)
            bootstrap.ensure_extra_workers(count=1)
            bootstrap.restart_comfy()
            self.assertEqual(popen.call_args.args[0][-2:], ['--cache-ram', '14'])

    async def test_preflight_catches_a_missing_extension_or_old_exporter_before_upload(self):
        db = Database(self.root / 'probe.sqlite')
        runtime = SimpleNamespace(status=AsyncMock(return_value={'state': 'ready', 'gpu': 'L4'}))
        for missing, message in [('DWD Decode', 'ComfyUI-piFlow'), ('BlockSparseAttention', 'Spark-Attn'),
                                 ('DrawingStudioH3Video', '重启 ComfyUI'), (None, '不支持 120 帧')]:
            with self.subTest(missing=missing):
                schema = {}
                comfy = SimpleNamespace(object_info_for=AsyncMock(return_value=schema), request=AsyncMock())
                runner = Tasks(db, runtime, comfy, None, self.store, lambda *_: None)
                row = await runner.submit({'workflow_id': H3_L4_WORKFLOW, 'keyframes': ['example.png']})
                for node in row['prompt'].values():
                    cls = node['class_type']
                    fields = schema.setdefault(cls, {'input': {'required': {}}})['input']['required']
                    for field in MODEL_LOADERS.get(cls, {}):
                        fields.setdefault(field, [[], {}])[0].append(node['inputs'][field])
                schema['DrawingStudioH3Video']['input']['required']['frames'] = [[30, 60], {}]
                if missing:
                    del schema[missing]
                with self.assertRaisesRegex(WorkflowError, message):
                    await runner._execute_subscribed(row)
                comfy.request.assert_not_called()

    def test_benchmark_rejects_cached_nodes_even_when_other_nodes_recompute(self):
        events = [('execution_start', {'timestamp': 1}), ('execution_cached', {'nodes': [26]}),
                  ('execution_cached', {'nodes': []}), ('execution_success', {'timestamp': 1001})]
        for cls in ('DWD Decode', 'CreateVideo', 'MiniMaxH3AddGuide'):
            with self.subTest(node=cls), self.assertRaisesRegex(RuntimeError, 'Cached generation'):
                execution_stats({'status': {'messages': events}}, {'26': {'class_type': cls}})

    def test_benchmark_checks_actual_encoding_and_native_export(self):
        job = self.build(keyframes=['a.png'], video_crf=15)
        graph, params = job['prompt'], job['params']
        with self.assertRaisesRegex(RuntimeError, 'explicit H.264'):
            verify_export(graph, params)
        save = graph['29']['inputs']
        save.update({'format': 'mp4', 'format.codec': 'h264', 'format.codec.encoding': 're-encode',
                     'format.codec.encoding.crf': 15.0})
        verify_export(graph, params)
        with self.assertRaisesRegex(RuntimeError, 'requested CRF'):
            verify_export(graph, {**params, 'video_crf': 22})
        graph['h3_export']['inputs']['upscale_model'] = ['extra', 0]
        with self.assertRaisesRegex(RuntimeError, 'upscaling'):
            verify_export(graph, params)

    def test_duration_control_changes_only_the_simplified_graph_length(self):
        options = prepare_control(self.store, T4_EXTENDED)
        original = self.build(workflow_id=H3_T4_WORKFLOW, image='a.png', h3_output_resolution=0)
        control = self.build(workflow_id=T4_EXTENDED, image='a.png', h3_output_resolution=0,
                             h3_output_frames=120, **options)
        original['prompt']['20']['inputs']['length'] = 124
        original['prompt']['h3_export']['inputs']['frames'] = 120
        self.assertEqual(control['prompt'], original['prompt'])
        with self.assertRaises(WorkflowError):
            self.build(workflow_id=H3_T4_WORKFLOW, h3_output_frames=120)

    def test_benchmark_rejects_a_smaller_canvas_even_if_both_export_1080p(self):
        args = SimpleNamespace(workflow=H3_L4_WORKFLOW, frames=120, inputs=self.root, cases=['cel'],
                               resolution=1080, reference=self.root, canvas=(768, 1344))
        png = self.root / 'cel.png'
        png.write_bytes(b'test')
        ref = dict(case='cel', workflow=BASE, steps=8, seed=CASES['cel']['seed'], style='anime', fps=24,
                   width=1080, height=1920, native_width=768, native_height=1344, frames=120, native_frames=124,
                   prompt_sha256=hashlib.sha256(CASES['cel']['prompt'].encode()).hexdigest(),
                   input_sha256=digest(png), gen_s=10, comfy_s=9, end_to_end_s=12, video_vae=VIDEO_VAE, crf=15)
        (self.root / 'timings.jsonl').write_text(json.dumps(ref))
        self.assertEqual(reference_cases(args)['cel'], ref)
        args.canvas = (544, 960)
        with self.assertRaises(ValueError):
            reference_cases(args)
        args.canvas = (768, 1344)
        for changed in [dict(crf=30), dict(video_vae='other.safetensors')]:
            (self.root / 'timings.jsonl').write_text(json.dumps({**ref, **changed}))
            with self.assertRaises(ValueError):
                reference_cases(args)

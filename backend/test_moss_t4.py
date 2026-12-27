"""Keep standard sampling and opt-in MOSS acceleration distinguishable."""
import ast
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from backend.database import Database
from backend.model_catalog import get_pack, resolve_workflow_downloads
from backend.runtime import Runtime
from backend.tasks import MOSS_T4_NODE, Tasks, _can_use_moss_t4
from backend.workflows import WorkflowError, WorkflowStore
from colab.moss_t4 import _MossLinear
from ops.benchmark_moss import ANIME, CASES, execution_seconds, reference_cases


class MossT4Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkflowStore(tmp.name)
        self.store.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')

    def test_default_graph_preserves_standard_sampling_and_metadata(self):
        job = self.store.build({'workflow_id': 'moss-sft', 'seed': 11, 'denoise': 0.65,
                                'prompt': 'cafe', 'negative_prompt': 'blurry'})
        graph = job['prompt']
        self.assertEqual(graph['9']['inputs'], {
            'model': ['2', 0], 'positive': ['6', 0], 'negative': ['7', 0], 'latent_image': ['8', 0],
            'steps': 28, 'cfg': 3.5, 'denoise': 1.0, 'sampler_name': 'er_sde', 'scheduler': 'simple', 'seed': 11,
        })
        self.assertEqual(graph['7']['inputs']['text'], 'blurry')
        self.assertEqual(graph['2']['inputs']['shift'], 3.5)
        self.assertEqual(job['params']['denoise'], 1.0)
        self.assertTrue(_can_use_moss_t4(job, 'Tesla T4'))
        job['params']['moss_t4_kernel'] = False
        self.assertFalse(_can_use_moss_t4(job, 'Tesla T4'))
        self.assertEqual(len(job['required_models']), 3)
        self.assertEqual(graph['8']['inputs'], {'width': 832, 'height': 1248, 'batch_size': 1})

    async def test_only_t4_bootstrap_includes_the_bundled_kernel(self):
        node = Path(__file__).resolve().parents[1] / 'colab' / 'moss_t4.py'
        for gpu in ('T4', 'L4'):
            with self.subTest(gpu=gpu), patch.dict(os.environ, DRAWING_DATA=str(self.store.data_dir / gpu)):
                runtime = Runtime(lambda: {})
                runtime.gpus = AsyncMock(return_value={'gpus': [{'id': gpu}]})
                runtime._list_assignments = AsyncMock(return_value=[])
                runtime._tun_call = AsyncMock(return_value={
                    'endpoint': 'fake', 'runtimeProxyInfo': {'url': 'https://example.invalid', 'token': 'fake'},
                })
                probe = 'DRAWING_READY:' + json.dumps({'comfy': True, 'gpu': gpu})
                runtime.execute = AsyncMock(side_effect=[{}, {'stdout': probe}])
                await runtime.start(gpu)
                source = runtime.execute.await_args_list[0].args[0]
                config = ast.literal_eval(ast.parse(source).body[-1].value.args[0])
                self.assertEqual(config.get('studio_moss_t4'), node.read_text() if gpu == 'T4' else None)

    async def test_optional_node_only_on_actual_t4_and_does_not_mutate_the_submitted_snapshot(self):
        db = Database(self.store.data_dir / 't4.sqlite3')
        for gpu, installed, enabled in [('Tesla T4', True, True), ('Tesla T4', False, False),
                                        ('L4', True, False), (None, True, False)]:
            with self.subTest(gpu=gpu, installed=installed):
                status = {'state': 'ready', 'actual_gpu': gpu, 'gpu': 'T4'}
                runtime = SimpleNamespace(status=AsyncMock(return_value=status))
                comfy = SimpleNamespace(request=AsyncMock(return_value={'prompt_id': 'p'}))
                runner = Tasks(db, runtime, comfy, None, self.store, lambda *_: None)
                row = await runner.submit({'workflow_id': 'moss-sft', 'seed': 73, 'prompt': 'ink'})
                info = {n['class_type']: {'input': {}} for n in row['prompt'].values()}
                if installed:
                    info[MOSS_T4_NODE] = {'input': {'required': {'model': ['MODEL']}}}
                comfy.object_info_for = AsyncMock(return_value=info)
                runner._missing_models = Mock(return_value=[])
                runner._wait = AsyncMock(return_value={'outputs': {}})
                runner._archive = AsyncMock()
                await runner._execute_subscribed(row)
                sent = db.get('tasks', row['id'])['submitted_prompt']
                self.assertNotIn('3', row['prompt'])
                self.assertEqual('3' in sent, enabled)
                self.assertEqual(MOSS_T4_NODE in comfy.object_info_for.await_args.args[0], gpu == 'Tesla T4')
                if enabled:
                    self.assertEqual(sent.pop('3'), {'class_type': MOSS_T4_NODE, 'inputs': {'model': ['2', 0]}})
                    self.assertEqual(sent['9']['inputs']['model'], ['3', 0])
                    sent['9']['inputs']['model'] = ['2', 0]
                self.assertEqual(sent, row['prompt'])
                row['prompt']['9']['inputs']['model'] = ['custom', 0]
                self.assertFalse(_can_use_moss_t4(row, 'Tesla T4'))

    def test_situ_uses_native_output_on_first_call_and_disables_itself_on_mismatch(self):
        x = SimpleNamespace(shape=(1, 4096, 16384), dtype='float32', chunk=lambda *a, **kw: (1, 2))
        torch = SimpleNamespace(float32='float32', equal=lambda a, b: a == b)
        for fused in (3, 4, RuntimeError('no compiler')):
            with self.subTest(fused=fused):
                cuda = Mock(side_effect=lambda x, input_act, **kw: 3 if input_act == 'situ' else x)
                jit = Mock(side_effect=fused) if isinstance(fused, Exception) else Mock(return_value=fused)
                backend = _MossLinear(cuda, jit, torch)
                for _ in range(2):
                    self.assertEqual(backend.int8_linear(x, 'situ', convrot=True, convrot_groupsize=256), 3)
                self.assertEqual(jit.call_count, 2 if fused == 3 else 1)
                self.assertEqual(cuda.call_args.kwargs['input_act'], None if fused == 3 else 'situ')
                self.assertIs(backend.int8_linear(x), x)

    def test_distillation_schedule_and_downloads(self):
        record = self.store.get('moss-sft-4step')
        refs = resolve_workflow_downloads(record)
        self.assertFalse(refs['manual'])
        self.assertEqual({item['id'] for item in refs['downloadable']}, set(get_pack(record['id'])['model_ids']))
        adapter, = [m for m in refs['downloadable'] if m['kind'] == 'loras']
        for weight in refs['downloadable']:
            self.assertRegex(weight['revision'], '^[0-9a-f]{40}$')
            self.assertRegex(weight['sha256'], '^[0-9a-f]{64}$')
            self.assertIn('/resolve/' + weight['revision'] + '/', weight['url'])
        job = self.store.build({'workflow_id': record['id'], 'prompt': 'forest', 'seed': 55,
                                'width': 1120, 'height': 896, 'n': 2})
        self.assertEqual(len(job['required_models']), 4)
        graph = job['prompt']
        self.assertEqual(graph['1']['inputs'], self.store.get('moss-sft')['workflow']['1']['inputs'])
        self.assertEqual(graph['12']['inputs']['lora_name'], adapter['filename'])
        self.assertEqual(graph['12']['inputs']['strength_model'], 1.0)
        self.assertEqual(graph['13']['inputs']['sampler_name'], 'euler')
        self.assertEqual(graph['14']['inputs']['sigmas'], '1.0, 0.91, 0.717, 0.024, 0.0')
        self.assertEqual(graph['15']['class_type'], 'BasicGuider')
        self.assertEqual(graph['17'], {'class_type': 'ModelComputeDtype', 'inputs': {'model': ['12', 0], 'dtype': 'fp16'}})
        self.assertEqual(graph['15']['inputs'], {'model': ['17', 0], 'conditioning': ['6', 0]})
        self.assertEqual(graph['16']['inputs']['noise_seed'], 55)
        self.assertEqual(graph['6']['inputs']['text'], 'forest')
        self.assertEqual(graph['8']['inputs'], {'width': 1120, 'height': 896, 'batch_size': 2})
        self.assertEqual(graph['9']['inputs'], {'noise': ['16', 0], 'guider': ['15', 0], 'sampler': ['13', 0],
                                               'sigmas': ['14', 0], 'latent_image': ['8', 0]})
        self.assertEqual(job['output_nodes'], ['11'])
        self.assertEqual(job['params']['steps'], 4)
        self.assertEqual(job['params']['cfg'], 1)
        self.assertEqual(job['params']['scheduler'], 'manual')
        self.assertNotIn('7', graph)

    async def test_model_defaults_cannot_override_fixed_sampler(self):
        db = Database(self.store.data_dir / 'test.sqlite3')
        db.save('models', {'id': 'sft', 'defaults': {'steps': 28, 'cfg': 3.5, 'shift': 3.5,
                                                     'scheduler': 'simple', 'sampler': 'er_sde'}})
        runner = Tasks(db, None, None, None, self.store, lambda *_: None)
        params = {'model': 'sft', 'workflow_id': 'moss-sft-4step', 'prompt': 'sky'}
        job = await runner.submit(params)
        self.assertEqual(job['params']['steps'], 4)
        self.assertNotIn('shift', job['params'])
        db.save('settings', {'id': 'main', 'generation_defaults': {'workflow_id': 'moss-sft-4step',
                                                                  'negative_prompt': 'default', 'steps': 25}})
        default = await runner.submit({'model': 'sft', 'prompt': 'clouds'})
        self.assertEqual(default['params']['steps'], 4)
        self.assertEqual(default['params']['negative_prompt'], '')
        for key, val in [('negative_prompt', 'birds'), ('cfg', 3), ('steps', 28), ('shift', 5.0),
                         ('sampler_name', 'er_sde'), ('denoise', True),
                         ('sampler', 'er_sde'), ('scheduler', 'simple'), ('loras', ['other.safetensors'])]:
            with self.subTest(key=key), self.assertRaisesRegex(WorkflowError, 'moss-sft'):
                await runner.submit({**params, key: val})

    def test_benchmark_changes_seed_and_prompt_and_rejects_cached_generation(self):
        cases = json.loads(CASES.read_text())
        self.assertIn('cold', cases)
        self.assertTrue(ANIME.issubset(cases))
        self.assertGreaterEqual(len(ANIME), 5)
        self.assertNotIn('cold', ANIME)
        self.assertEqual(len(cases), len({p['seed'] for p in cases.values()}))
        self.assertEqual(len(cases), len({p['prompt'] for p in cases.values()}))
        for workflow in ['moss-sft', 'moss-sft-4step']:
            graph = self.store.get(workflow)['workflow']
            cached = ['4', '5']
            history = {'status': {'messages': [('execution_cached', {'nodes': cached}),
                                             ('execution_start', {'timestamp': 100}),
                                             ('execution_success', {'timestamp': 1500})]}}
            self.assertEqual(execution_seconds(history, graph), 1.4)
            for key in ('6', '9', '10', 9):
                cached[:] = [key]
                with self.assertRaisesRegex(RuntimeError, 'cached'):
                    execution_seconds(history, graph)
            history['status']['messages'].pop(0)
            with self.assertRaisesRegex(RuntimeError, 'cache information'):
                execution_seconds(history, graph)

    def test_benchmark_reference_matches_prompt_and_seed_before_running(self):
        case = json.loads(CASES.read_text())['duo']
        negative = self.store.get('moss-sft')['workflow']['7']['inputs']['text']
        ref = {'workflow': 'moss-sft', 'case': 'duo', 'seed': case['seed'],
               't4_kernel_node': False, 'gen_s': 166.77,
               'negative_prompt_sha256': hashlib.sha256(negative.encode()).hexdigest(),
               'prompt_sha256': hashlib.sha256(case['prompt'].encode()).hexdigest(), 'rgb_sha256': 'a' * 64}
        path = self.store.data_dir / 'timings.jsonl'
        path.write_text(json.dumps(ref) + '\n')
        self.assertEqual(reference_cases(path.parent, {'duo': case}, 0), {'duo': ref})
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            reference_cases(path.parent, {'duo': case}, 1)
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            reference_cases(path.parent, {'duo': {**case, 'prompt': 'other'}}, 0)
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            reference_cases(path.parent, {'duo': {**case, 'negative_prompt': 'other'}}, 0)
        for changed in ({'t4_kernel_node': True}, {'gen_s': 0}, {'gen_s': None}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, 'mismatched'):
                path.write_text(json.dumps({**ref, **changed}) + '\n')
                reference_cases(path.parent, {'duo': case}, 0)
        path.write_text((json.dumps(ref) + '\n') * 2)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            reference_cases(path.parent, {'duo': case}, 0)

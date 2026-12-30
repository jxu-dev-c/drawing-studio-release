"""Exercise the bundled Qwen image-edit graph through Studio's task boundary."""
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from backend.access import Principal
from backend.database import Database
from backend.model_catalog import get_pack, resolve_workflow_downloads
from backend.tasks import Tasks
from backend.workflows import QWEN_EDIT_WORKFLOW, WorkflowError, WorkflowStore


class QwenEditTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkflowStore(tmp.name)
        self.store.sync_bundled(Path(__file__).resolve().parents[1] / 'workflows')
        self.base = {'workflow_id': QWEN_EDIT_WORKFLOW, 'prompt': '将杯子改为蓝色', 'seed': 23}

    def test_single_input_and_turbo_schedule(self):
        job = self.store.build({**self.base, 'input_image': 'cup.png'})
        g = job['prompt']
        self.assertEqual(job['output_nodes'], ['11'])
        self.assertEqual(g['7']['inputs']['image'], 'cup.png')
        self.assertEqual(g['6']['inputs']['images.image_1'], ['7', 0])
        self.assertEqual(g['6']['inputs']['prompt'], self.base['prompt'])
        self.assertEqual(g['6']['inputs']['resolution'], 1024)
        self.assertEqual(g['9']['inputs']['latent_image'], ['6', 2])
        self.assertEqual(g['8']['inputs']['noise_seed'], 23)
        self.assertEqual(g['12']['inputs']['cfg'], 1)
        self.assertEqual(g['13']['inputs']['sampler_name'], 'euler')
        self.assertEqual(list(map(float, g['14']['inputs']['sigmas'].split(','))),
                         [1, .978453, .95418, .926626, .89508, .845148, .704534, .414568, 0])
        self.assertNotIn('width', job['params'])
        self.assertEqual(len(job['required_models']), 3)
        refs = resolve_workflow_downloads(self.store.get(QWEN_EDIT_WORKFLOW))
        self.assertFalse(refs['manual'])
        self.assertEqual({m['id'] for m in refs['downloadable']}, set(get_pack(QWEN_EDIT_WORKFLOW)['model_ids']))
        for model in refs['downloadable']:
            self.assertRegex(model['revision'], '^[0-9a-f]{40}$')
            self.assertRegex(model['sha256'], '^[0-9a-f]{64}$')

    def test_native_autogrow_schema_accepts_dotted_images_only_for_dynamic_groups(self):
        params = {**self.base, 'image': 'cup.png'}
        info = {n['class_type']: {'input': {}} for n in self.store.get(QWEN_EDIT_WORKFLOW)['workflow'].values()}
        schema = {'images': ['COMFY_AUTOGROW_V3', {'template': {'names': ['image_1', 'image_2']}}]}
        info['TextEncodeQwenImage21']['input']['required'] = schema
        self.store.build(params, object_info=info)
        schema['images'] = ['IMAGE', {}]
        with self.assertRaisesRegex(WorkflowError, 'images'):
            self.store.build(params, object_info=info)

    def test_ordered_inputs_survive_replay(self):
        paths = [f'{n}.png' for n in range(10)]
        job = self.store.build({**self.base, 'ref_images': paths, 'edit_resolution': 768})
        g = job['prompt']
        self.assertEqual(g['6']['inputs']['resolution'], 768)
        for index, path in enumerate(paths, 1):
            node, slot = g['6']['inputs'][f'images.image_{index}']
            self.assertEqual(slot, 0)
            self.assertEqual(g[node], {'class_type': 'LoadImage', 'inputs': {'image': path}})
        self.assertEqual(self.store.build(job['params'])['prompt'], g)

    def test_reject_invalid_inputs_and_ignored_controls(self):
        for override in ({}, {'ref_images': []}, {'ref_images': ['a'] * 11}, {'ref_images': [123]},
                         {'ref_images': ['a', '../outside']}, {'ref_images': 'a.png'}):
            with self.subTest(override=override), self.assertRaises(WorkflowError):
                self.store.build({**self.base, **override})
        for key, value in [('prompt', ' '), ('steps', 25), ('n', 2), ('cfg', 4), ('edit_resolution', 0),
                           ('negative_prompt', 'blur'), ('mask', 'x.png'), ('loras', ['x']), ('shift', 1)]:
            with self.subTest(key=key), self.assertRaises(WorkflowError):
                self.store.build({**self.base, 'image': 'a.png', key: value})

    async def test_submit_ignores_unrelated_defaults_and_checks_every_upload(self):
        db = Database(self.store.data_dir / 'test.sqlite3')
        db.save('settings', {'id': 'main', 'generation_defaults': {
            'steps': 28, 'cfg': 5, 'n': 3, 'negative_prompt': 'blur', 'ref_images': ['stale.png'],
        }})
        runner = Tasks(db, None, None, None, self.store, lambda *_: None)
        user = Principal('owner', 'user', 'key')
        db.save('uploads', {'id': 'a.png', 'owner_id': user.owner_id})
        row = await runner.submit({**self.base, 'image': 'a.png'}, principal=user)
        self.assertEqual(row['params']['ref_images'], ['a.png'])
        self.assertEqual(row['params']['steps'], 8)
        self.assertEqual(row['media_kind'], 'image')
        db.save('uploads', {'id': 'b.png', 'owner_id': 'other'})
        with self.assertRaises(HTTPException):
            await runner.submit({**self.base, 'ref_images': ['a.png', 'b.png']}, principal=user)

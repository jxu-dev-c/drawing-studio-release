"""v1.1.0 comprehensive regression tests: Drive LLM & catalog, zero-disk downloader, NInfer L4/G4, Essay Humanizer, live VPS patches, and CLI scripts."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

if 'DRAWING_DATA' not in os.environ:
    os.environ['DRAWING_DATA'] = tempfile.mkdtemp(prefix='drawing-test-v110-')

from . import main  # noqa: E402
from .drive import KINDS, MODEL_EXT  # noqa: E402
from .llm_runtime import LlmRuntime, normalize_llm_config  # noqa: E402
from .model_catalog import (  # noqa: E402
    MODEL_PACKS,
    get_catalog,
    lookup_catalog_model,
    parse_model_source_url,
    resolve_workflow_downloads,
)
from .model_downloader import COLAB_WORKER_SCRIPT, DriveModelDownloader, validate_remote_url  # noqa: E402
from .runtime import AdapterError  # noqa: E402
import colab.bootstrap as bootstrap_mod  # noqa: E402
import colab.llm_bootstrap as llm_bootstrap  # noqa: E402


class _TestModelHandler(BaseHTTPRequestHandler):
    payload: bytes = b''
    redirect_to_path: str = ''

    def log_message(self, format, *args):  # noqa: A002
        return

    def do_HEAD(self):  # noqa: N802
        if self.path == '/redirect-model.safetensors' and self.redirect_to_path:
            self.send_response(302)
            self.send_header('Location', self.redirect_to_path)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Length', str(len(self.payload)))
        self.send_header('Content-Disposition', 'attachment; filename="redirected_test.safetensors"')
        self.end_headers()

    def do_GET(self):  # noqa: N802
        if self.path == '/redirect-model.safetensors' and self.redirect_to_path:
            self.send_response(302)
            self.send_header('Location', self.redirect_to_path)
            self.end_headers()
            return
        rng = self.headers.get('Range') or ''
        data = self.payload
        if rng.startswith('bytes='):
            start = int(rng[6:].split('-', 1)[0] or 0)
            slice_data = data[start:]
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{len(data) - 1}/{len(data)}')
            self.send_header('Content-Length', str(len(slice_data)))
            self.end_headers()
            self.wfile.write(slice_data)
            return
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Content-Disposition', 'attachment; filename="redirected_test.safetensors"')
        self.end_headers()
        self.wfile.write(data)


class _MockDrive:
    def __init__(self):
        self.existing_by_folder: dict[str, list[dict]] = {}
        self.chunks_seen: list[tuple[int, int, str]] = []
        self.uploaded_buffers: dict[str, bytearray] = {}
        self.trashed: list[str] = []
        self._seq = 0

    def is_configured(self):
        return True

    async def access_token(self):
        return 'tok-drive-ephemeral'

    async def folders(self):
        return {k: f'folder-{k}' for k in KINDS}

    async def find_in_folder(self, parent_id: str, name: str):
        return [r for r in self.existing_by_folder.get(parent_id, []) if r.get('name') == name]

    async def create_resumable_session(self, parent_id: str, name: str, *, total_size: int | None = None, mime: str = 'application/octet-stream'):
        self._seq += 1
        sid = f'sess_{self._seq}_{name}'
        self.uploaded_buffers[sid] = bytearray()
        return f'https://www.googleapis.com/upload/drive/v3/files?upload_id={sid}'

    async def upload_chunk(self, upload_url: str, data: bytes, *, content_range: str, mime: str):
        sid = upload_url.split('upload_id=')[-1]
        self.uploaded_buffers[sid].extend(data)
        buf = self.uploaded_buffers[sid]
        self.chunks_seen.append((len(data), len(buf), content_range))

        # Determine if final
        tail = content_range.split('/')[-1]
        is_final = (tail != '*' and tail.isdigit() and int(tail) == len(buf))
        if is_final:
            fid = f'drv_{sid}'
            body = {
                'id': fid,
                'name': sid.split('_', 2)[-1],
                'size': str(len(buf)),
                'modifiedTime': '2026-12-08T00:00:00Z',
                'md5Checksum': hashlib.md5(buf).hexdigest(),
                'sha256Checksum': hashlib.sha256(buf).hexdigest(),
            }
            return SimpleNamespace(status_code=200, headers={}, json=lambda: body)
        return SimpleNamespace(
            status_code=308,
            headers={'range': f'bytes=0-{len(buf) - 1}'},
            json=lambda: {},
        )

    async def trash(self, ident: str):
        self.trashed.append(ident)
        return {'id': ident, 'trashed': True}


class DriveAndCatalogTests(unittest.TestCase):
    def test_drive_kinds_and_extensions(self):
        self.assertIn('llm', KINDS)
        self.assertIn('.ninfer', MODEL_EXT)
        self.assertIn('.gguf', MODEL_EXT)

    def test_catalog_packs_and_workflow_resolution(self):
        cat = get_catalog([])
        self.assertGreaterEqual(len(cat['packs']), len(MODEL_PACKS))
        pack_ids = {p['id'] for p in cat['packs']}
        for required in ('moss-sft', 'h3-int8', 'seedvr2-balanced', 'qwen4-l4-ninfer', 'qwen4-g4-ninfer', 'essay-humanizer-v2'):
            self.assertIn(required, pack_ids)

        self.assertIsNotNone(lookup_catalog_model('Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer'))
        self.assertIsNotNone(lookup_catalog_model('Qwen3.5-4B-Base.Q8_0.gguf'))
        self.assertIsNotNone(lookup_catalog_model('rife49.pth'))

        # Verify moss-sft workflow resolves all 3 required models cleanly
        wf_path = ROOT_DIR / 'workflows' / 'moss-sft.json'
        wf_rec = json.loads(wf_path.read_text(encoding='utf-8'))
        resolved = resolve_workflow_downloads(wf_rec, [])
        dl_files = {m['filename'] for m in resolved['downloadable']}
        self.assertEqual(
            dl_files,
            {'moss_image_sft_int8_convrot.safetensors', 'qwen3.5_9b_int8_convrot.safetensors', 'flux2-vae.safetensors'},
        )
        self.assertEqual(resolved['manual'], [])

        # Verify H3 workflow separates official models vs community VAE/LoRA hints cleanly
        h3_wf = json.loads((ROOT_DIR / 'workflows' / 'h3-studio-fast8-mystic-v5-int8.json').read_text(encoding='utf-8'))
        h3_res = resolve_workflow_downloads(h3_wf, [])
        h3_dl = {m['filename'] for m in h3_res['downloadable']}
        self.assertIn('minimax_h3_ref2va_pruned_int8_convrot.safetensors', h3_dl)
        self.assertIn('qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', h3_dl)
        h3_manual = {m['filename'] for m in h3_res['manual']}
        self.assertIn('MysticXXX_MMH3-V5-ref2va.safetensors', h3_manual)

    def test_url_parser_hf_mirror_and_civitai(self):
        hf = parse_model_source_url(
            'https://huggingface.co/HiggsQi/essay-humanizer/blob/main/v2.0/qwen3.5-4b-base-gguf/Qwen3.5-4B-Base.Q8_0.gguf',
            use_mirror=True,
        )
        self.assertEqual(hf['kind'], 'llm')
        self.assertEqual(hf['filename'], 'Qwen3.5-4B-Base.Q8_0.gguf')
        self.assertTrue(hf['url'].startswith('https://hf-mirror.com/HiggsQi/essay-humanizer/resolve/main/'))

        civ = parse_model_source_url('https://civitai.com/models/2543841?modelVersionId=3415950')
        self.assertEqual(civ['source_type'], 'civitai')
        self.assertEqual(civ['url'], 'https://civitai.com/api/download/models/3415950')


class ZeroDiskDownloaderTests(unittest.IsolatedAsyncioTestCase):
    def test_ssrf_blocks_private_and_insecure_urls(self):
        with self.assertRaises(AdapterError):
            validate_remote_url('http://example.com/a.safetensors', allow_private=False)
        with self.assertRaises(AdapterError):
            validate_remote_url('https://127.0.0.1/a.safetensors', allow_private=False)
        with self.assertRaises(AdapterError):
            validate_remote_url('https://169.254.169.254/latest/meta-data', allow_private=False)
        with self.assertRaises(AdapterError):
            validate_remote_url('https://10.0.0.5/a.gguf', allow_private=False)

    def test_colab_worker_uses_fixed_length_puts_and_redacts_drive_errors(self):
        # Exercise requests and urllib3 on a real socket. Route all traffic to
        # the fixture, including the worker's hard-coded Drive session URL.
        payload = b'model123' * 32768 + b'tail'
        parts = []

        class DriveHandler(_TestModelHandler):
            reject = False

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.send_header('Location', base + '/upload?upload_id=private')
                self.end_headers()

            def do_PUT(self):
                size = int(self.headers['Content-Length'])
                parts.append((self.headers.get('Transfer-Encoding'), self.headers['Content-Range'],
                              self.rfile.read(size)))
                if self.reject:
                    self.send_response(400)
                    self.end_headers()
                elif len(parts) == 1:
                    self.send_response(308)
                    self.send_header('Range', 'bytes=0-262143')
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"id":"uploaded"}')

        DriveHandler.payload = payload
        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1', 0), DriveHandler) as server:
            base = f'http://127.0.0.1:{server.server_port}'
            status = Path(tmp) / 'status.json'
            config = {'url': base + '/model.safetensors', 'filename': 'model.safetensors',
                      'kind': 'checkpoints', 'folder_id': 'folder', 'drive_token': 'test-token',
                      'status_path': str(status), 'skip_existing': False}
            worker = {'__name__': 'test_colab_download'}
            with patch('sys.stdin', io.StringIO(json.dumps(config))), patch('signal.signal'):
                exec(COLAB_WORKER_SCRIPT, worker)
            worker.update(chunk_size=262144, _validate_colab_url=lambda url: None)
            send = requests.Session.send

            def local_send(session, request, **options):
                if request.method == 'POST':
                    request.url = base + '/session'
                self.assertTrue(request.url.startswith(base + '/'))
                options['proxies'] = {}
                return send(session, request, **options)

            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.object(requests.Session, 'send', local_send):
                    worker['main']()
                    state = json.loads(status.read_text())
                    self.assertEqual(state['status'], 'completed', state.get('error'))
                    self.assertEqual(parts, [(None, 'bytes 0-262143/262148', payload[:-4]),
                                             (None, 'bytes 262144-262147/262148', b'tail')])
                    self.assertEqual(state['sha256'], hashlib.sha256(payload).hexdigest())
                    DriveHandler.reject = True
                    worker['main']()
                    state = json.loads(status.read_text())
                    self.assertEqual(state['status'], 'error')
                    self.assertIn('400', state['error'])
                    self.assertNotIn('private', state['error'])
            finally:
                server.shutdown()

    def test_colab_probe_failure_writes_terminal_status_without_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / 'status.json'
            config = {'url': 'https://example.org/model.safetensors?signature=private', 'filename': 'model.safetensors',
                      'kind': 'checkpoints', 'folder_id': 'folder', 'drive_token': 'test-token', 'status_path': str(status)}
            with (patch('sys.stdin', io.StringIO(json.dumps(config))), patch('signal.signal'),
                  patch('socket.getaddrinfo', return_value=[]),
                  patch.object(requests.Session, 'head', side_effect=requests.ConnectionError(config['url']))):
                exec(COLAB_WORKER_SCRIPT, {'__name__': '__main__'})
            state = json.loads(status.read_text())
            self.assertEqual(state['status'], 'error')
            self.assertIn('ConnectionError', state['error'])
            self.assertNotIn('private', state['error'])

    async def test_streaming_upload_dedup_and_sha_verification(self):
        payload = os.urandom(600 * 1024 + 12345)  # ~612 KiB -> 3 chunks at 256 KiB chunk_size
        expected_sha = hashlib.sha256(payload).hexdigest()

        class _H(_TestModelHandler):
            pass

        _H.payload = payload
        srv = ThreadingHTTPServer(('127.0.0.1', 0), _H)
        port = srv.server_address[1]
        _H.redirect_to_path = f'http://127.0.0.1:{port}/model.gguf'
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                db = main.Database(root / 'studio.sqlite3')
                drive = _MockDrive()
                events = []
                downloader = DriveModelDownloader(
                    db,
                    drive,
                    lambda: None,
                    lambda: None,
                    lambda ev, d: events.append((ev, dict(d) if isinstance(d, dict) else d)),
                    root,
                    allow_private_urls=True,
                    chunk_size=256 * 1024,
                )

                res = await downloader.enqueue({
                    'url': f'http://127.0.0.1:{port}/redirect-model.safetensors',
                    'kind': 'llm',
                    'filename': 'test_stream_model.gguf',
                    'mode': 'server',
                    'sha256': expected_sha,
                })
                job_id = res['jobs'][0]['id']

                for _ in range(100):
                    cur = downloader.get_job(job_id)
                    if cur['status'] in {'completed', 'error', 'cancelled'}:
                        break
                    await asyncio.sleep(0.05)
                cur = downloader.get_job(job_id)
                self.assertEqual(cur['status'], 'completed', cur)
                self.assertEqual(cur['sha256'], expected_sha)
                self.assertEqual(cur['downloaded_bytes'], len(payload))
                self.assertGreaterEqual(len(drive.chunks_seen), 3)
                # Intermediate chunks must stay exact 256 KiB multiple
                for length, _, _ in drive.chunks_seen[:-1]:
                    self.assertEqual(length % (256 * 1024), 0)
                sid = next(iter(drive.uploaded_buffers))
                self.assertEqual(bytes(drive.uploaded_buffers[sid]), payload)

                # Registered into sqlite models as kind='llm'
                saved_row = db.get('models', cur['drive_file_id'])
                self.assertIsNotNone(saved_row)
                self.assertEqual(saved_row['kind'], 'llm')
                self.assertEqual(saved_row['filename'], 'test_stream_model.gguf')

                # Dedup test when file+size already exists in Drive folder
                drive.existing_by_folder['folder-llm'] = [{
                    'id': cur['drive_file_id'],
                    'name': 'test_stream_model.gguf',
                    'size': str(len(payload)),
                    'modifiedTime': '2026-12-08T00:00:00Z',
                    'md5Checksum': hashlib.md5(payload).hexdigest(),
                }]
                res2 = await downloader.enqueue({
                    'url': f'http://127.0.0.1:{port}/model.gguf',
                    'kind': 'llm',
                    'filename': 'test_stream_model.gguf',
                    'mode': 'server',
                })
                j2 = res2['jobs'][0]['id']
                for _ in range(100):
                    c2 = downloader.get_job(j2)
                    if c2['status'] in {'completed', 'error', 'cancelled'}:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(c2['status'], 'completed')
                self.assertTrue(c2['skipped'])
        finally:
            srv.shutdown()
            srv.server_close()


class BootstrapAndVpsFixesTests(unittest.IsolatedAsyncioTestCase):
    def test_bootstrap_comfy_ref_none_defaults_master(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            fake_comfy = Path(tmp) / 'ComfyUI'
            (fake_comfy / '.git').mkdir(parents=True)
            with (
                patch.object(bootstrap_mod, 'COMFY', fake_comfy),
                patch.object(bootstrap_mod, 'STATE', Path(tmp) / 'process.json'),
                patch.object(bootstrap_mod, '_run', side_effect=lambda argv, cwd=None: calls.append(list(argv))),
                patch.object(bootstrap_mod, '_stop'),
                patch.object(bootstrap_mod, '_start'),
            ):
                bootstrap_mod.bootstrap({'comfy_ref': None})
        fetch_cmd = next(c for c in calls if 'fetch' in c)
        self.assertEqual(fetch_cmd[-1], 'master')

    def test_ninfer_l4_argv_g4_toml_and_kill_pid(self):
        argv = llm_bootstrap.build_ninfer_argv(
            '/content/DrawingStudioLLM/ninfer-sm89/ninfer-serve',
            '/content/DrawingStudioLLM/models/heretic.ninfer',
            {
                'ninfer_profile': 'l4_sm89',
                'model_alias': 'qwen4-35b-a3b-uncensored',
                'ctx_size': 262144,
                'parallel': 2,
                'kv_cache_type': 'int8',
                'enable_vision': True,
            },
            aux_path='/content/DrawingStudioLLM/models/engram.ninfer',
        )
        for token in ('--ngram-table', '--ngram-residency', 'ram', '--max-context', '262144', '--kv-dtype', 'int8', '--expert-residency', 'host', '--spec', 'dflash2', '--vision-residency', 'overlay'):
            self.assertIn(token, argv)

        with tempfile.TemporaryDirectory() as tmp:
            toml_path = Path(tmp) / 'ninfer-qwen4.toml'
            llm_bootstrap.write_ninfer_g4_toml(
                {'model_alias': 'qwen4-35b-a3b-uncensored', 'ctx_size': 524288, 'parallel': 12, 'kv_cache_type': 'nvfp4', 'draft_tokens': 7, 'enable_vision': True},
                toml_path,
            )
            txt = toml_path.read_text(encoding='utf-8')
            self.assertIn('max_context = 524288', txt)
            self.assertIn('max_concurrency = 12', txt)
            self.assertIn('kv_dtype = "nvfp4"', txt)
            self.assertIn('swa_kv_dtype = "fp8"', txt)
            self.assertIn('linear_state_dtype = "fp32"', txt)
            self.assertIn('ple_placement = "auto"', txt)
            self.assertIn('proposal_head = "optimized"', txt)

        # Verify _kill_pid accepts ninfer-serve and rejects unknown process
        with tempfile.TemporaryDirectory() as tmp:
            fake_proc = Path(tmp) / '99999'
            fake_proc.mkdir()
            (fake_proc / 'cmdline').write_bytes(b'/bin/bash\x00')
            with patch.object(llm_bootstrap, '_alive', return_value=True), patch.object(llm_bootstrap, 'Path', side_effect=lambda p: fake_proc / 'cmdline' if str(p) == '/proc/99999/cmdline' else Path(p)):
                with self.assertRaises(RuntimeError):
                    llm_bootstrap._kill_pid(99999)

            (fake_proc / 'cmdline').write_bytes(b'/content/ninfer-serve\x00--port\x0018080\x00')
            killed = []
            with (
                patch.object(llm_bootstrap, '_alive', side_effect=[True, False, False]),
                patch.object(llm_bootstrap, 'Path', side_effect=lambda p: fake_proc / 'cmdline' if str(p) == '/proc/99999/cmdline' else Path(p)),
                patch.object(llm_bootstrap.os, 'killpg', side_effect=lambda pid, sig: killed.append((pid, sig))),
            ):
                llm_bootstrap._kill_pid(99999)
                self.assertEqual(len(killed), 1)

    def test_llm_presets_and_normalization(self):
        for pid in ('qwen4-35b-a3b-l4-ninfer', 'qwen4-35b-a3b-g4-ninfer', 'essay-humanizer-v2-4b-grpo-q8', 'essay-humanizer-v2-9b-grpo-q4'):
            cfg = normalize_llm_config({'preset_id': pid})
            self.assertEqual(cfg['preset_id'], pid)
        g4 = normalize_llm_config({'preset_id': 'qwen4-35b-a3b-g4-ninfer'})
        self.assertEqual(g4['ctx_size'], 524288)
        self.assertEqual(g4['kv_cache_type'], 'nvfp4')
        self.assertEqual(g4['revision'], 'AllowA4')
        # Switching back to GGUF preset cleanly coerces KV out of nvfp4
        back = normalize_llm_config({'preset_id': 'huihui-qwen3.8-27b-ud-q4-k-xl'}, g4)
        self.assertEqual(back['engine'], 'llama_cpp')
        self.assertEqual(back['kv_cache_type'], 'q8_0')
        # Legacy SPK1337 IQ4_XS filename saved in llm_config.json auto-migrates to MTP1207-Q5_K
        migrated = normalize_llm_config({
            'preset_id': 'qwen4-35b-a3b-l4-ninfer',
            'filename': 'Qwen4-Heretic-V2-IQ4_XS-Vision-MTP-DFlash2-Q8_0.ninfer',
        })
        self.assertEqual(
            migrated['filename'],
            'Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer',
        )

    async def test_error_state_auto_recovers_and_open_stream_no_sem_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cred = root / 'colab.json'
            cred.write_text(json.dumps({
                'client_id': 'c', 'client_secret': 's', 'refresh_token': 'r',
                'access_token': 'tok', 'expires_at': 9999999999,
            }))
            rt = LlmRuntime(lambda: {'colab_credentials_file': str(cred)}, lambda *a: None, data_dir=root)
            rt.handle = {
                'state': 'error',
                'engine': 'ninfer',
                'endpoint': 'ep-err-1',
                'proxy_url': 'https://proxy',
                'proxy_token': 'ptok',
                'proxy_expires_at': 9999999999,
                'model_alias': 'qwen4-35b-a3b-uncensored',
            }
            rt._status_checked = 0.0
            rt._health_checked = 0.0
            rt._assignments = lambda account_id=None: asyncio.sleep(0, result=[{'endpoint': 'ep-err-1', 'runtimeProxyInfo': {'url': 'https://proxy', 'token': 'ptok'}}])
            rt.execute = lambda code, **kw: asyncio.sleep(0, result={'stdout': 'LLM_HEALTH:' + json.dumps({'ok': True, 'models': ['qwen4-35b-a3b-uncensored'], 'memory': '19278, 23034'}) + '\n', 'executionError': None})

            st = await rt.status()
            self.assertEqual(st['state'], 'ready')
            self.assertIsNone(st['error'])

            # Verify open_stream failure/cancel never leaks _proxy_sem and deletes unhealthy kernel
            rt._acquire_proxy_kernel = lambda u, t: asyncio.sleep(0, result='kid-bad-1')
            released = []
            async def fake_release(kid, *, healthy, url, token):
                released.append((kid, healthy))
            rt._release_proxy_kernel = fake_release

            class _BoomConnect:
                def __init__(self, *a, **k):
                    pass
                async def __aenter__(self):
                    raise RuntimeError('ws_boom')
                async def __aexit__(self, *a):
                    return False

            initial_sem = rt._proxy_sem._value
            with patch('backend.llm_runtime.connect', _BoomConnect):
                with self.assertRaises(RuntimeError):
                    await rt.open_stream('POST', '/v1/chat/completions', payload={'stream': True})
            self.assertEqual(rt._proxy_sem._value, initial_sem)
            self.assertEqual(released, [('kid-bad-1', False), ('kid-bad-1', False)])

    async def test_cli_scripts_and_deploy_script_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = main.Database(root / 'studio.sqlite3')
            db.save('settings', {'id': 'main', 'password_hash': main.password_hash('pw')})
            auth_obj = main.Auth(db)
            key = auth_obj.key('cli-test')['key']
            llm_rt = LlmRuntime(lambda: db.get('settings', 'main'), data_dir=root)
            db.save('models', {'id': 'm-llm-1', 'kind': 'llm', 'filename': 'Qwen3.5-4B-Base.Q8_0.gguf', 'drive_file_id': 'drv123'})

            with (
                patch.object(main, 'db', db),
                patch.object(main, 'auth', auth_obj),
                patch.object(main, 'llm_runtime', llm_rt),
                patch.object(main, 'runtime', None),
            ):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
                    hdr = {'Authorization': f'Bearer {key}'}
                    self.assertEqual((await client.get('/api/llm/deploy-script', headers=hdr)).status_code, 403)
                    client.cookies.set('drawing_session', auth_obj.issue_session())
                    r_script = await client.get('/api/llm/deploy-script?preset_id=qwen4-35b-a3b-l4-ninfer')
                    self.assertEqual(r_script.status_code, 200)
                    body = r_script.json()
                    self.assertIn('ops/deploy_llm.py', body['cli_command'])
                    self.assertIn('qwen4-35b-a3b-l4-ninfer', body['cli_command'])

                    r_sync = await client.post('/api/models/m-llm-1/sync')
                    self.assertEqual(r_sync.status_code, 400)

        for script in ('ops/deploy_llm.py', 'ops/download_models.py'):
            proc = subprocess.run([sys.executable, str(ROOT_DIR / script), '--help'], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == '__main__':
    unittest.main()

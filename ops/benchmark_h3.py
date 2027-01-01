"""Time bundled H3 graphs on a dedicated, already running Google Colab T4 or L4.

Use python -m ops.benchmark_h3 --help. The benchmark does not allocate a GPU,
download weights, read the service database, or write to the user's gallery.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import nullcontext
from fractions import Fraction
from pathlib import Path

from backend.comfy import Comfy
from backend.database import Database
from backend.runtime import AdapterError, Runtime
from backend.tasks import Tasks
from backend.workflows import H3_L4_WORKFLOW, H3_T4_WORKFLOW, WorkflowStore
from colab.h3_video import EXPORT_FRAMES, LONG_FRAMES, SHORT_FRAMES, output_size

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / 'ops/benchmarks/h3.json').read_text(encoding='utf-8'))
BASE = 'h3-fl2va-keyframes-8step-int8'
T4_EXTENDED = 'benchmark-only-h3-t4-extended'
VIDEO_VAE = 'minimax_h3_video_vae_int8_convrot.safetensors'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def native_size(item, workflow, canvas=None):
    inputs = workflow['workflow']['20']['inputs']
    short, long = sorted(canvas or (inputs['width'], inputs['height']))
    return (long, short) if item.get('landscape') else (short, long)


def prepare_control(store, workflow):
    """Repeat the short preset at a matched duration in the temporary lab only."""
    if workflow == T4_EXTENDED:
        original = store.get(H3_T4_WORKFLOW)
        store.save({**original, 'id': workflow, 'name': 'H3 T4 duration control'})
        return dict(steps=2, cfg=1.0, sampler='euler', scheduler='manual', denoise=1.0)
    return {}


def reference_cases(args):
    """Match inputs and delivery settings before paying for another generation."""
    rows = (args.reference / 'timings.jsonl').read_text(encoding='utf-8').splitlines()
    refs = {r['case']: r for r in map(json.loads, rows)}
    if len(rows) != len(refs):
        raise ValueError('Duplicate reference case')
    target = H3_T4_WORKFLOW if args.workflow == T4_EXTENDED else args.workflow
    preset = json.loads((ROOT / 'workflows' / (target + '.json')).read_text(encoding='utf-8'))
    for name in args.cases:
        ref = refs.get(name, {})
        item = CASES[name]
        w, h = native_size(item, preset, args.canvas)
        width, height = output_size(w, h, args.resolution)
        required = {
            'workflow': BASE, 'steps': 8, 'seed': item['seed'], 'style': item['style'],
            'native_width': w, 'native_height': h, 'native_frames': 5 + 17 * math.ceil((args.frames - 5) / 17),
            'frames': args.frames, 'fps': 24,
            'width': width, 'height': height, 'video_vae': VIDEO_VAE, 'crf': 15,
            'input_sha256': digest(args.inputs / (name + '.png')),
            'prompt_sha256': hashlib.sha256(item['prompt'].encode()).hexdigest(),
        }
        if any(ref.get(key) != value for key, value in required.items()):
            raise ValueError(f'Missing or mismatched reference for {name}')
        for metric in ('comfy_s', 'gen_s', 'end_to_end_s'):
            value = ref.get(metric)
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'Invalid {metric} for {name}')
    return refs


def verify_streams(streams, params):
    video, = [s for s in streams if s['codec_type'] == 'video']
    audio, = [s for s in streams if s['codec_type'] == 'audio']
    fps = params['output_fps']
    size = output_size(params['width'], params['height'], params['h3_output_resolution'])
    if (fps != 24 or (video['width'], video['height']) != size or Fraction(video['avg_frame_rate']) != fps
            or Fraction(video['r_frame_rate']) != fps or video['codec_name'] != 'h264'
            or int(video['nb_read_frames']) != params['h3_output_frames']
            or audio['codec_name'] != 'aac' or int(audio['sample_rate']) != 32000
            or abs(float(video['start_time'])) > 0.001 or abs(float(audio['start_time'])) > 0.001
            or not math.isclose(float(video['duration']), params['h3_output_frames'] / fps, abs_tol=0.001)
            or not math.isclose(float(audio['duration']), float(video['duration']), abs_tol=1 / fps)):
        raise RuntimeError(f'Unexpected video/audio streams: {streams}')
    return dict(width=size[0], height=size[1], fps=fps, frames=int(video['nb_read_frames']),
                video_s=float(video['duration']), audio_s=float(audio['duration']))


def execution_stats(history, graph):
    events = history['status']['messages']
    messages = dict(events)
    cache_events = [payload for event, payload in events if event == 'execution_cached']
    if not cache_events or any('nodes' not in event for event in cache_events):
        raise RuntimeError('Missing ComfyUI cache information')
    cached = {str(n) for event in cache_events for n in event['nodes']}
    forbidden = {'MiniMaxH3ImageToVideo', 'MiniMaxH3AddGuide', 'SamplerCustomAdvanced', 'VAEDecode',
                 'VAEDecodeAudio', 'DWD Decode', 'CreateVideo', 'DrawingStudioH3Video', 'SaveVideo'}
    if any(k in cached and node['class_type'] in forbidden for k, node in graph.items()):
        raise RuntimeError(f'Cached generation or export: {sorted(cached)}')
    start = int(messages['execution_start']['timestamp'])
    end = int(messages['execution_success']['timestamp'])
    if end <= start:
        raise RuntimeError('Invalid execution timing')
    return dict(start_ms=start, end_ms=end, comfy_s=(end - start) / 1000, cached=sorted(cached))


def verify_export(graph, params):
    """Check the actual submitted encoding. Older SaveVideo schemas may ignore requested CRF."""
    save, = [n['inputs'] for n in graph.values() if n['class_type'] == 'SaveVideo']
    required = {'format': 'mp4', 'format.codec': 'h264', 'format.codec.encoding': 're-encode',
                'format.codec.encoding.crf': params['video_crf']}
    if any(save.get(key) != value for key, value in required.items()):
        raise RuntimeError('Benchmark requires explicit H.264 encoding at the requested CRF')
    export = graph[save['video'][0]]
    inputs = export['inputs']
    if (export['class_type'] != 'DrawingStudioH3Video'
            or inputs['frames'] != params['h3_output_frames']
            or inputs['resolution'] != params['h3_output_resolution']
            or bool(inputs['resolution']) != ('upscale_model' in inputs)):
        raise RuntimeError('Unexpected H3 export or upscaling')


async def read_state(comfy, path):
    # Only retry read-only preflight requests, never the prompt itself.
    for attempt in range(3):
        try:
            return await comfy.request('GET', path, timeout=20)
        except (AdapterError, TimeoutError, OSError):
            if attempt == 2:
                raise
            await asyncio.sleep(attempt + 1)


class MeasuredTasks(Tasks):
    """Reuse the worker's completion receipt instead of opening another Colab connection."""

    async def _wait(self, row, port=8188):
        self.history = await super()._wait(row, port=port)
        return self.history


class Output:
    def __init__(self, path):
        self.path = path

    async def archive(self, task_id, content, filename, params, **kwargs):
        with self.path.open('xb') as target:
            shutil.copyfileobj(content, target)
        self.received = time.monotonic()
        return {'id': task_id, 'filename': filename, 'archive_status': 'saved'}


async def benchmark(args, work):
    refs = reference_cases(args) if args.reference else {}
    if not os.environ.get('DRAWING_DATA'):
        raise RuntimeError('Set DRAWING_DATA to the dedicated test session directory')
    rt = Runtime(lambda: {})
    if rt.handle.get('state') != 'ready' or not rt.handle.get('endpoint'):
        raise RuntimeError('A ready and dedicated test instance is required')
    rt.path = work / 'runtime.json'
    comfy = Comfy(rt)
    stats = await read_state(comfy, '/system_stats')
    gpu = stats['devices'][0]
    if args.gpu not in gpu['name'].split() or gpu['vram_total'] > {'T4': 16, 'L4': 24}[args.gpu] * 1024**3:
        raise RuntimeError(f'Expected a Colab {args.gpu}')
    session = hashlib.sha256(rt.handle['endpoint'].encode()).hexdigest()
    for name in args.cases:
        if refs and (refs[name]['gpu'] != gpu['name'] or refs[name]['comfy_version'] != stats['system'].get('comfyui_version')
                     or refs[name].get('session') != session):
            raise ValueError(f'{name} requires the same GPU, session and ComfyUI version')
    store = WorkflowStore(work)
    store.sync_bundled(ROOT / 'workflows')
    control = prepare_control(store, args.workflow)
    db = Database(work / 'bench.sqlite3')
    (work / 'uploads').mkdir(exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=False)
    last = None

    def progress(event, row):
        nonlocal last
        key = (row.get('stage'), row.get('node_type'), row.get('sampling_step'))
        if key != last:
            print(time.strftime('%T', time.gmtime()), *key, flush=True)
            last = key

    for case in args.cases:
        item = CASES[case]
        width, height = native_size(item, store.get(args.workflow), args.canvas)
        source = args.inputs / (case + '.png')
        shutil.copyfile(source, work / 'uploads' / source.name)
        params = dict(workflow_id=args.workflow, seed=item['seed'], prompt=item['prompt'], width=width, height=height,
                      keyframes=[source.name], h3_output_frames=args.frames, video_vae=VIDEO_VAE, video_crf=15,
                      h3_output_resolution=args.resolution, h3_style=item['style'], **control)
        output = Output(args.output / (case + '.mp4'))
        runner = MeasuredTasks(db, rt, comfy, None, store, progress, gallery=output)
        queue = await read_state(comfy, '/queue')
        if queue['queue_running'] or queue['queue_pending']:
            raise RuntimeError('Use a dedicated, idle GPU')
        job = await runner.submit(params)
        print(case, job['params']['width'], job['params']['height'], job['params']['steps'], flush=True)
        start = time.monotonic()
        # The T4 preset uses a job-local channel. Its isolated copy needs the same transport.
        async with rt.task_channel() if control else nullcontext():
            await runner._execute(job)
        job = db.get('tasks', job['id'])
        if job['status'] != 'completed' or len(job['results']) != 1 or job.get('sync_seconds'):
            raise RuntimeError('Require one completed clip with pre-staged weights')
        graph = job['submitted_prompt']
        verify_export(graph, job['params'])
        probe = subprocess.check_output([
            'ffprobe', '-v', 'error', '-count_frames', '-show_entries',
            'stream=codec_type,codec_name,width,height,duration,start_time,sample_rate,nb_read_frames,avg_frame_rate,r_frame_rate',
            '-of', 'json', str(output.path)], text=True, timeout=180)
        streams = verify_streams(json.loads(probe)['streams'], job['params'])
        record = {
            'case': case, 'workflow': args.workflow, 'gpu': gpu['name'], 'comfy_version': stats['system'].get('comfyui_version'),
            'session': session, 'video_vae': graph['13']['inputs']['vae_name'], 'crf': job['params']['video_crf'],
            'seed': job['params']['seed'], 'native_width': job['params']['width'], 'native_height': job['params']['height'],
            'native_frames': job['params']['length'], 'steps': job['params']['steps'], 'style': item['style'],
            'gen_s': job['gen_seconds'], 'end_to_end_s': round(output.received - start, 3),
            'input_sha256': digest(source), 'prompt_sha256': hashlib.sha256(graph['20']['inputs']['prompt'].encode()).hexdigest(),
            'graph_sha256': job['submitted_workflow_hash'], 'video_sha256': digest(output.path),
            **streams, **execution_stats(runner.history, graph),
        }
        if refs:
            ref = refs[case]
            for field in ('input_sha256', 'prompt_sha256', 'seed', 'style', 'width', 'height',
                          'native_width', 'native_height', 'native_frames',
                          'frames', 'fps', 'gpu', 'comfy_version', 'session', 'video_vae', 'crf'):
                if ref[field] != record[field]:
                    raise RuntimeError(f'{case} differs from reference in {field}')
            record['speedup'] = {k: round(ref[k] / record[k], 4) for k in ('comfy_s', 'gen_s', 'end_to_end_s')}
        (args.output / (case + '.graph.json')).write_text(json.dumps(graph, indent=2), encoding='utf-8')
        with (args.output / 'timings.jsonl').open('a', encoding='utf-8') as f:
            print(json.dumps(record), file=f)
        print(json.dumps(record), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflow', required=True, choices=[BASE, H3_T4_WORKFLOW, H3_L4_WORKFLOW, T4_EXTENDED],
                        help='Use benchmark-only-h3-t4-extended for a duration-matched quality control')
    parser.add_argument('--gpu', choices=['T4', 'L4'], default='T4')
    parser.add_argument('--canvas', type=int, nargs=2, metavar=('SHORT', 'LONG'),
                        help='Use identical native dimensions for both workflows, e.g. 768 1344')
    parser.add_argument('--inputs', required=True, type=Path, help='Folder of first frames named <case>.png')
    parser.add_argument('--output', required=True, type=Path, help='New directory for MP4s and timings')
    parser.add_argument('--reference', type=Path, help='8-step output directory for the paired comparison')
    parser.add_argument('--cases', nargs='+', choices=list(CASES), default=['cel', 'portrait', 'duo', 'action'])
    parser.add_argument('--resolution', type=int, choices=[0, 1080, 2160],
                        help='Short edge for optional upscale. Defaults to native on L4 and 1080p on T4')
    parser.add_argument('--frames', type=int, choices=EXPORT_FRAMES)
    args = parser.parse_args()
    if args.resolution is None:
        args.resolution = 0 if args.gpu == 'L4' else 1080
    if args.frames is None:
        args.frames = 120 if args.gpu == 'L4' and args.workflow != H3_T4_WORKFLOW else 30
    if args.reference and args.workflow == BASE:
        parser.error('Use --reference for optimized runs at the same output size as the baseline')
    if args.workflow in (H3_L4_WORKFLOW, T4_EXTENDED) and (args.frames not in LONG_FRAMES or args.gpu != 'L4'):
        parser.error('The L4 preset needs --gpu L4 and --frames 120, 192, 240, 288 or 360')
    if args.workflow == H3_T4_WORKFLOW and args.frames not in SHORT_FRAMES:
        parser.error('The T4 preset supports 30 or 60 frames')
    if len(set(args.cases)) != len(args.cases) or any(not (args.inputs / (c + '.png')).is_file() for c in args.cases):
        parser.error('Provide a different first frame for each case')
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(benchmark(args, Path(tmp)))


if __name__ == '__main__':
    main()

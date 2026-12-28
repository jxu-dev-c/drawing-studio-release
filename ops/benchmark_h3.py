"""Time bundled H3 graphs on a dedicated, already running Google Colab T4.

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
from fractions import Fraction
from pathlib import Path

from backend.comfy import Comfy
from backend.database import Database
from backend.runtime import AdapterError, Runtime
from backend.tasks import Tasks
from backend.workflows import H3_T4_WORKFLOW, WorkflowStore
from colab.h3_video import output_size

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / 'ops/benchmarks/h3.json').read_text(encoding='utf-8'))
BASE = 'h3-fl2va-keyframes-8step-int8'
VIDEO_VAE = 'minimax_h3_video_vae_int8_convrot.safetensors'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def native_size(item, workflow):
    inputs = workflow['workflow']['20']['inputs']
    short, long = sorted((inputs['width'], inputs['height']))
    return (long, short) if item.get('landscape') else (short, long)


def reference_cases(args):
    """Match inputs and delivery settings before paying for another generation."""
    rows = (args.reference / 'timings.jsonl').read_text(encoding='utf-8').splitlines()
    refs = {r['case']: r for r in map(json.loads, rows)}
    if len(rows) != len(refs):
        raise ValueError('Duplicate reference case')
    base = json.loads((ROOT / 'workflows' / (BASE + '.json')).read_text(encoding='utf-8'))
    for name in args.cases:
        ref = refs.get(name, {})
        item = CASES[name]
        w, h = native_size(item, base)
        width, height = output_size(w, h, args.resolution)
        required = {
            'workflow': BASE, 'steps': 8, 'seed': item['seed'], 'style': item['style'],
            'native_width': w, 'native_height': h, 'native_frames': 39 if args.frames == 30 else 73,
            'frames': args.frames, 'fps': 24,
            'width': width, 'height': height,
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
    messages = dict(history['status']['messages'])
    if 'nodes' not in messages.get('execution_cached', {}):
        raise RuntimeError('Missing ComfyUI cache information')
    cached = {str(n) for n in messages['execution_cached']['nodes']}
    forbidden = {'MiniMaxH3ImageToVideo', 'SamplerCustomAdvanced', 'VAEDecode', 'VAEDecodeAudio',
                 'DWD Decode', 'DrawingStudioH3Video', 'SaveVideo'}
    if any(k in cached and node['class_type'] in forbidden for k, node in graph.items()):
        raise RuntimeError(f'Cached generation or export: {sorted(cached)}')
    start = int(messages['execution_start']['timestamp'])
    end = int(messages['execution_success']['timestamp'])
    if end <= start:
        raise RuntimeError('Invalid execution timing')
    return dict(start_ms=start, end_ms=end, comfy_s=(end - start) / 1000, cached=sorted(cached))


async def read_state(comfy, path):
    # Only retry read-only preflight requests, never the prompt itself.
    for attempt in range(3):
        try:
            return await comfy.request('GET', path)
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
        raise RuntimeError('Set DRAWING_DATA to the dedicated T4 test session directory')
    rt = Runtime(lambda: {})
    if rt.handle.get('state') != 'ready' or not rt.handle.get('endpoint'):
        raise RuntimeError('A ready and dedicated test instance is required')
    rt.path = work / 'runtime.json'
    comfy = Comfy(rt)
    stats = await read_state(comfy, '/system_stats')
    gpu = stats['devices'][0]
    if 'T4' not in gpu['name'].split() or gpu['vram_total'] > 16 * 1024**3:
        raise RuntimeError('Expected a Tesla T4')
    store = WorkflowStore(work)
    store.sync_bundled(ROOT / 'workflows')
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
        width, height = native_size(item, store.get(args.workflow))
        source = args.inputs / (case + '.png')
        shutil.copyfile(source, work / 'uploads' / source.name)
        params = dict(workflow_id=args.workflow, seed=item['seed'], prompt=item['prompt'], width=width, height=height,
                      keyframes=[source.name], h3_output_frames=args.frames, video_vae=VIDEO_VAE, video_crf=15,
                      h3_output_resolution=args.resolution, h3_style=item['style'])
        output = Output(args.output / (case + '.mp4'))
        runner = MeasuredTasks(db, rt, comfy, None, store, progress, gallery=output)
        queue = await read_state(comfy, '/queue')
        if queue['queue_running'] or queue['queue_pending']:
            raise RuntimeError('Use a dedicated, idle T4')
        job = await runner.submit(params)
        print(case, job['params']['width'], job['params']['height'], job['params']['steps'], flush=True)
        start = time.monotonic()
        await runner._execute(job)
        job = db.get('tasks', job['id'])
        if job['status'] != 'completed' or len(job['results']) != 1 or job.get('sync_seconds'):
            raise RuntimeError('Require one completed clip with pre-staged weights')
        graph = job['submitted_prompt']
        probe = subprocess.check_output([
            'ffprobe', '-v', 'error', '-count_frames', '-show_entries',
            'stream=codec_type,codec_name,width,height,duration,start_time,sample_rate,nb_read_frames,avg_frame_rate,r_frame_rate',
            '-of', 'json', str(output.path)], text=True, timeout=180)
        streams = verify_streams(json.loads(probe)['streams'], job['params'])
        record = {
            'case': case, 'workflow': args.workflow, 'gpu': gpu['name'], 'comfy_version': stats['system'].get('comfyui_version'),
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
                          'frames', 'fps', 'gpu', 'comfy_version'):
                if ref[field] != record[field]:
                    raise RuntimeError(f'{case} differs from reference in {field}')
            record['speedup'] = {k: round(ref[k] / record[k], 4) for k in ('comfy_s', 'gen_s', 'end_to_end_s')}
        (args.output / (case + '.graph.json')).write_text(json.dumps(graph, indent=2), encoding='utf-8')
        with (args.output / 'timings.jsonl').open('a', encoding='utf-8') as f:
            print(json.dumps(record), file=f)
        print(json.dumps(record), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflow', required=True, choices=[BASE, H3_T4_WORKFLOW])
    parser.add_argument('--inputs', required=True, type=Path, help='Folder of first frames named <case>.png')
    parser.add_argument('--output', required=True, type=Path, help='New directory for MP4s and timings')
    parser.add_argument('--reference', type=Path, help='8-step output directory for the paired comparison')
    parser.add_argument('--cases', nargs='+', choices=list(CASES), default=['cel', 'portrait', 'duo', 'action'])
    parser.add_argument('--resolution', type=int, choices=[0, 1080, 2160], default=1080)
    parser.add_argument('--frames', type=int, choices=[30, 60], default=30)
    args = parser.parse_args()
    if args.reference and args.workflow == BASE:
        parser.error('Use --reference for T4 runs at the same output size as the baseline')
    if len(set(args.cases)) != len(args.cases) or any(not (args.inputs / (c + '.png')).is_file() for c in args.cases):
        parser.error('Provide a different first frame for each case')
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(benchmark(args, Path(tmp)))


if __name__ == '__main__':
    main()

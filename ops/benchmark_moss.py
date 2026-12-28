"""Time one bundled MOSS graph on an already running, dedicated Colab T4.

Run from the repository root with python -m ops.benchmark_moss --help.
Uses the same submit, polling and PNG download path as the server. No GPU
allocation, model downloads, production task database or Drive uploads.
--concurrency submits every case at once and measures the throughput of the queue.
"""
import argparse
import asyncio
import hashlib
import io
import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path

from PIL import Image

from backend.comfy import Comfy
from backend.database import Database
from backend.runtime import Runtime
from backend.tasks import MOSS_T4_MAX_CONCURRENCY, MOSS_T4_NODE, Tasks
from backend.workflows import WorkflowStore


ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name('benchmarks') / 'moss.json'
ANIME = {'comic', 'action', 'cel', 'duo', 'mecha'}
HISTORICAL_MEDIAN = 167.55


def text_digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


class LocalResults:
    """Keep the original PNG, compare decoded pixels independently of metadata."""

    def __init__(self, directory):
        self.directory = directory
        self.cases = {}
        self.digests = {}

    async def archive(self, task_id, content, filename, params, **kwargs):
        with Image.open(io.BytesIO(content)) as image:
            if image.format != 'PNG' or image.size != (832, 1248):
                raise ValueError(f'Unexpected output format or size: {image.format} {image.size}')
            self.digests[task_id] = hashlib.sha256(image.convert('RGB').tobytes()).hexdigest()
        (self.directory / f'{self.cases[task_id]}.png').write_bytes(content)
        return {'id': task_id, 'filename': filename, 'archive_status': 'saved'}


def execution_seconds(history, graph):
    messages = dict(history['status']['messages'])
    # Fail closed if this Comfy build does not report cache hits.
    if 'nodes' not in messages.get('execution_cached', {}):
        raise RuntimeError('ComfyUI history lacks cache information')
    cached = {str(k) for k in messages['execution_cached']['nodes']}
    if '6' in cached or any(str(k) in cached and node['class_type'] in {'KSampler', 'SamplerCustomAdvanced', 'VAEDecode'}
                            for k, node in graph.items()):
        raise RuntimeError('Prompt encoding, sampling or decoding was cached. Restart the dedicated ComfyUI worker.')
    elapsed = messages['execution_success']['timestamp'] - messages['execution_start']['timestamp']
    if elapsed <= 0:
        raise RuntimeError('Missing or invalid execution timing')
    return elapsed / 1000


def queue_stats(records, wall_seconds):
    """Throughput of consecutive prompts. Idle time is measured on the worker's own clock."""
    rows = sorted(records, key=lambda r: r['start_ms'])
    if any(b['start_ms'] < a['end_ms'] for a, b in zip(rows, rows[1:])):
        raise RuntimeError('Prompts overlapped inside ComfyUI')
    gaps = [(b['start_ms'] - a['end_ms']) / 1000 for a, b in zip(rows, rows[1:])]
    span = (rows[-1]['end_ms'] - rows[0]['start_ms']) / 1000
    return {
        'images': len(rows), 'wall_s': round(wall_seconds, 2), 'per_image_s': round(wall_seconds / len(rows), 3),
        'images_per_minute': round(60 * len(rows) / wall_seconds, 3),
        'comfy_median_s': statistics.median(r['comfy_s'] for r in rows),
        'gap_median_s': round(statistics.median(gaps), 3), 'gap_max_s': round(max(gaps), 3),
        'gpu_busy_percent': round(100 * (1 - sum(gaps) / span), 1),
    }


def reference_cases(directory, cases, offset, workflow='moss-sft'):
    """Reject mismatched comparisons before spending GPU time."""
    rows = (directory / 'timings.jsonl').read_text(encoding='utf-8').splitlines()
    refs = {r['case']: r for r in map(json.loads, rows)}
    if len(refs) != len(rows):
        raise ValueError('Duplicate case in the reference')
    standard = json.loads((ROOT / 'workflows/moss-sft.json').read_text(encoding='utf-8'))
    negative = standard['workflow']['7']['inputs']['text']
    for name, case in cases.items():
        ref = refs.get(name, {})
        # The four-step graph has no negative branch.
        negative_digest = text_digest(case.get('negative_prompt', negative)) if workflow == 'moss-sft' else None
        if (ref.get('workflow') != workflow or ref.get('seed') != case['seed'] + offset
                or ref.get('prompt_sha256') != text_digest(case['prompt'])
                or ref.get('negative_prompt_sha256') != negative_digest
                or ref.get('t4_kernel_node') is not False or not ref.get('rgb_sha256')
                or not isinstance(ref.get('gen_s'), (int, float)) or not math.isfinite(ref['gen_s']) or ref['gen_s'] <= 0):
            raise ValueError(f'Reference is missing or mismatched for {name}')
    return refs


async def measure(comfy, job, name, workflow, stats, digest):
    pid = job['prompt_id']
    history = (await comfy.request('GET', '/history/' + pid))[pid]
    graph = job['submitted_prompt']
    seconds = execution_seconds(history, graph)
    messages = dict(history['status']['messages'])
    return {
        'case': name, 'workflow': workflow, 'seed': job['params']['seed'], 'gpu': stats['devices'][0]['name'],
        'prompt_sha256': text_digest(graph['6']['inputs']['text']),
        'negative_prompt_sha256': text_digest(graph['7']['inputs']['text']) if '7' in graph else None,
        'gen_s': job['gen_seconds'], 'total_s': job.get('total_seconds'), 'comfy_s': seconds, 'rgb_sha256': digest,
        'workflow_sha256': job['submitted_workflow_hash'],
        'start_ms': messages['execution_start']['timestamp'],
        'end_ms': messages['execution_success']['timestamp'],
        'cached': messages['execution_cached']['nodes'],
        'comfy_version': stats['system'].get('comfyui_version'),
        'negative_branch': '7' in graph,
        't4_kernel_node': any(n['class_type'] == MOSS_T4_NODE for n in graph.values()),
    }


async def run_queue(args, cases, make_params, runner, results, comfy, stats, refs):
    """Submit every warm case at once and let the server's own scheduler run them."""
    db = runner.db
    db.save('settings', {'id': 'main', 'moss_t4_concurrency': args.concurrency})
    # Drop outputs cached by an earlier run in this process, then load the weights again.
    await comfy.request('POST', '/free', json={'unload_models': True, 'free_memory': True})
    warm = await runner.submit(make_params(cases['cold']))
    results.cases[warm['id']] = 'cold'
    await runner._execute(warm)
    if db.get('tasks', warm['id'])['status'] != 'completed':
        raise RuntimeError('Warmup failed')
    idents = {}
    for name, case in cases.items():
        if name != 'cold':
            row = await runner.submit(make_params(case))
            idents[row['id']] = results.cases[row['id']] = name
    began = time.monotonic()
    await runner.start()
    try:
        while (jobs := [db.get('tasks', i) for i in idents]) and not all(j.get('finished_at') for j in jobs):
            if any(j['status'] in ('failed', 'cancelled') for j in jobs):
                break
            await asyncio.sleep(0.05)
        wall = time.monotonic() - began
    finally:
        await runner.stop()
    failed = {idents[j['id']]: j.get('error') for j in jobs if j['status'] != 'completed'}
    if failed:
        raise RuntimeError(f'Unfinished cases: {failed}')
    records = [await measure(comfy, j, idents[j['id']], args.workflow, stats, results.digests[j['id']]) for j in jobs]
    summary = {'concurrency': args.concurrency, **queue_stats(records, wall)}
    if refs:
        for record in records:
            record['same_rgb'] = record['rgb_sha256'] == refs[record['case']]['rgb_sha256']
        summary['same_rgb'] = sum(record['same_rgb'] for record in records)
    with (args.output / 'timings.jsonl').open('w', encoding='utf-8') as f:
        for record in records:
            print(json.dumps(record, ensure_ascii=False), file=f)
    (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary), flush=True)
    if refs and summary['same_rgb'] != len(records):
        raise RuntimeError('Queued images differ from the reference pixels')


async def benchmark(args, work):
    if not os.environ.get('DRAWING_DATA'):
        raise RuntimeError('Explicitly set DRAWING_DATA to the dedicated benchmark instance directory.')
    runtime = Runtime(lambda: {})
    if runtime.handle.get('state') != 'ready' or not runtime.handle.get('endpoint'):
        raise RuntimeError('Set DRAWING_DATA to the directory of a ready, dedicated Colab session.')
    runtime.path = work / 'runtime.json'  # isolate probe timestamps and kernel state
    comfy = Comfy(runtime)
    stats = await comfy.request('GET', '/system_stats')
    device = stats['devices'][0]
    if 'T4' not in device['name'].split() or device['vram_total'] > 16 * 1024**3:
        raise RuntimeError(f"Expected a 16 GB T4, got {device['name']}")
    store = WorkflowStore(work)
    store.sync_bundled(ROOT / 'workflows')
    graph = store.get(args.workflow)
    db = Database(work / 'bench.sqlite3')
    results = LocalResults(args.output)
    runner = Tasks(db, runtime, comfy, None, store, lambda *_: None, gallery=results)
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    if args.anime_only:
        cases = {k: v for k, v in cases.items() if k in ANIME or k == 'cold'}
    refs = reference_cases(args.reference, cases, args.seed_offset,
                           args.workflow if args.concurrency else 'moss-sft') if args.reference else {}
    args.output.mkdir(parents=True, exist_ok=False)

    def make_params(case):
        params = dict(case, workflow_id=args.workflow, seed=case['seed'] + args.seed_offset,
                      width=832, height=1248, batch_size=1)
        if args.native:
            params['moss_t4_kernel'] = False
        if 'negative_prompt' not in graph['mapping']:
            params.pop('negative_prompt', None)
        return params

    if args.concurrency:
        await run_queue(args, cases, make_params, runner, results, comfy, stats, refs)
        return
    times = {}
    changed = []
    for name, case in cases.items():
        queue = await comfy.request('GET', '/queue')
        if queue.get('queue_running') or queue.get('queue_pending'):
            raise RuntimeError('Worker is busy. Run on a dedicated T4 with an empty queue.')
        row = await runner.submit(make_params(case))
        results.cases[row['id']] = name
        print(f"{name} seed={row['params']['seed']}", flush=True)
        await runner._execute(row)
        job = db.get('tasks', row['id'])
        if job['status'] != 'completed' or len(job['results']) != 1 or row['id'] not in results.digests:
            raise RuntimeError(f"Expected one completed image for {name}")
        record = await measure(comfy, job, name, args.workflow, stats, results.digests[row['id']])
        if refs:
            record['same_rgb'] = record['rgb_sha256'] == refs[name]['rgb_sha256']
            if not record['same_rgb']:
                changed.append(name)
        with (args.output / 'timings.jsonl').open('a', encoding='utf-8') as f:
            print(json.dumps(record, ensure_ascii=False), file=f)
        print(f"  gen_s={job['gen_seconds']} comfy_s={record['comfy_s']}", flush=True)
        if name == 'cold' and args.workflow == 'moss-sft' and not args.native and not record['t4_kernel_node']:
            raise RuntimeError('The T4 optimization node is missing. Bootstrap the test worker with this revision.')
        if name != 'cold':
            times[name] = job['gen_seconds']
    median = statistics.median(times.values())
    p90 = statistics.quantiles(times.values(), n=10, method='inclusive')[8]
    passed = sum(t <= HISTORICAL_MEDIAN / 10 for t in times.values())
    print(f'After warmup: n={len(times)} median={median:.3f}s p90={p90:.3f}s '
          f'vs historical {HISTORICAL_MEDIAN}s = {HISTORICAL_MEDIAN / median:.2f}x, '
          f'{passed}/{len(times)} meet the 10x target')
    anime = [t for name, t in times.items() if name in ANIME]
    print(f'Anime: n={len(anime)} median={statistics.median(anime):.3f}s')
    if refs:
        base = statistics.median(refs[name]['gen_s'] for name in times)
        print(f'Vs reference: {base / median:.2f}x. Changed RGB including warmup: {changed or "none"}')
        if args.workflow == 'moss-sft' and changed:
            raise RuntimeError('The 28-step graph did not reproduce the reference pixels')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflow', choices=['moss-sft', 'moss-sft-4step'], required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory for PNGs and timings.jsonl')
    parser.add_argument('--seed-offset', type=int, default=0, help='Use the same offset for both workflows')
    parser.add_argument('--anime-only', action='store_true', help='Warmup and five anime / manga prompts only')
    parser.add_argument('--native', action='store_true', help='Use the original 28-step kernel and polling interval')
    parser.add_argument('--reference', type=Path, help='Compare with a moss-sft run, requiring equal RGB for 28 steps. '
                        'With --concurrency, compare with a moss-sft-4step run and require equal RGB')
    parser.add_argument('--concurrency', type=int, choices=range(1, MOSS_T4_MAX_CONCURRENCY + 1),
                        help='Queue every case at once with this many tasks in flight (moss-sft-4step only)')
    with tempfile.TemporaryDirectory() as path:
        args = parser.parse_args()
        if args.native and args.workflow != 'moss-sft':
            parser.error('--native requires --workflow moss-sft')
        if args.concurrency and args.workflow != 'moss-sft-4step':
            parser.error('--concurrency requires --workflow moss-sft-4step')
        if args.seed_offset < 0:
            parser.error('--seed-offset must be nonnegative')
        asyncio.run(benchmark(args, Path(path)))

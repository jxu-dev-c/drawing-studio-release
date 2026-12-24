"""Loopback-only exercise with a throwaway data directory. No Google account required."""
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import httpx
from PIL import Image


def read_rss(pid):
    """Sum the server and its live descendants. macOS ps reports RSS in KiB."""
    rows = subprocess.check_output(['ps', '-axo', 'pid=,ppid=,rss='], text=True)
    children = {}
    sizes = {}
    for line in rows.splitlines():
        child, parent, size = map(int, line.split())
        children.setdefault(parent, []).append(child)
        sizes[child] = size

    def total(key):
        return sizes.get(key, 0) + sum(total(c) for c in children.get(key, []))

    return total(pid) / 1024


def run(root):
    password = secrets.token_urlsafe()
    env = {key: value for key, value in os.environ.items() if not key.startswith('DRAWING_')}
    env.update(DRAWING_DATA=str(root), DRAWING_PASSWORD=password,
               DRAWING_COLAB_CREDENTIALS=str(root / 'colab.json'),
               DRAWING_DRIVE_CREDENTIALS=str(root / 'drive.json'))
    # Bind before spawning so a port collision cannot send test credentials to another service.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        cmd = [sys.executable, '-m', 'uvicorn', 'backend.main:app', '--fd', str(sock.fileno()),
               '--no-access-log', '--log-level', 'warning']

        def start():
            server = subprocess.Popen(cmd, env=env, pass_fds=(sock.fileno(),))
            for _ in range(100):
                try:
                    if client.get('/api/health', timeout=1).is_success:
                        return server
                except httpx.HTTPError:
                    pass
                if server.poll() is not None:
                    break
                time.sleep(0.1)
            server.terminate()
            server.wait()
            raise RuntimeError('Test backend did not start')

        with httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=620, trust_env=False) as client:
            server = start()
            try:
                client.post('/api/auth/login', json={'password': password}).raise_for_status()
                with client.stream('GET', '/api/events') as response:
                    assert next(response.iter_lines()) == ': connected'
                idle = read_rss(server.pid)
                print(f'Loopback HTTP, login and SSE passed. Idle {idle:.1f} MiB', flush=True)
                source = root / 'source.mp4'
                subprocess.run(['nice', '-n', '10', 'ffmpeg', '-nostdin', '-v', 'error',
                                '-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=24:duration=10',
                                '-an', '-c:v', 'libx264', '-threads', '4', '-preset', 'veryfast', str(source)],
                               check=True, timeout=180)
                ids = []
                for _ in range(3):
                    with source.open('rb') as file:
                        row = client.post('/api/gallery/import', files={'file': ('clip.mp4', file, 'video/mp4')}).raise_for_status().json()
                    ids.append(row['id'])
                with Image.open(root / 'thumbnails' / (ids[0] + '.webp')) as thumb:
                    assert thumb.format == 'WEBP' and thumb.width == 512
                size = source.stat().st_size
                with source.open('rb') as file:
                    file.seek(size // 2)
                    sample = file.read(1024)
                part = client.get(f'/api/gallery/{ids[0]}/media', headers={'Range': f'bytes={size//2}-{size//2+1023}'})
                assert part.status_code == 206 and part.content == sample
                print(f'WebP and HTTP 206 seek passed. Three {size:,}-byte clips', flush=True)
                samples = []
                done = threading.Event()

                def sample_rss():
                    while not done.wait(0.25):
                        samples.append(read_rss(server.pid))

                monitor = threading.Thread(target=sample_rss)
                monitor.start()
                start_at = time.monotonic()
                try:
                    output = client.post('/api/gallery/concat', json={'ids': ids}).raise_for_status().json()
                finally:
                    done.set()
                    monitor.join()
                assert abs(output['duration'] - 30) < 0.1
                peak = max(samples)
                print(f"1080p 3 × 10s → {output['duration']:.1f}s in {time.monotonic()-start_at:.1f}s. Peak {peak:.1f} MiB", flush=True)
                server.terminate()
                server.wait(timeout=20)
                server = start()
                assert client.get('/api/gallery/' + output['id']).raise_for_status().json()['duration'] == output['duration']
                print('Process restart preserved the session and gallery', flush=True)
                assert idle * 2**20 < 200_000_000 and peak * 2**20 < 1_000_000_000
                with sqlite3.connect(root / 'studio.sqlite3') as db:
                    assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
                print(json.dumps({'idle_mib': round(idle, 1), 'peak_mib': round(peak, 1), 'samples': len(samples)}))
            finally:
                server.terminate()
                server.wait(timeout=20)


if __name__ == '__main__':
    os.chdir(Path(__file__).resolve().parents[2])
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory))

#!/usr/bin/env python3
"""Online SQLite snapshot and allowlisted configuration, encrypted before upload."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tarfile
import tempfile

# Never include media, uploads, private encryption keys, R2 or Tunnel credentials.
FILES = re.compile(
    r'data/(?:studio\.sqlite3|runtime\.json|llm_runtime\.json|cu_ledger\.json|workflow_catalog\.json|workflows/[^/]+\.json)'
    r'|config/(?:service\.json|google-oauth-client\.json|private/(?:drive|colab(?:-[\w-]+)?)\.json)'
)
MAX_SNAPSHOT = 500_000_000
BUCKET_BUDGET = 8_000_000_000


def check_database(path):
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as conn:
        if conn.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('SQLite integrity check failed')
        conn.execute('SELECT kind, id, payload FROM records LIMIT 1')


def encrypt(root, recipient, output):
    db = root / 'data/studio.sqlite3'
    if not recipient.startswith('age1') or db.is_symlink():
        raise ValueError('Expected an age public recipient and a regular database')
    with tempfile.TemporaryDirectory(dir=root / 'data') as tmp:
        snapshot = Path(tmp) / 'studio.sqlite3'
        with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as live, sqlite3.connect(snapshot) as target:
            live.backup(target, pages=256)
        check_database(snapshot)
        sources = {'data/studio.sqlite3': snapshot}
        for pattern in ('data/*.json', 'data/workflows/*.json', 'config/*.json', 'config/private/*.json'):
            for path in root.glob(pattern):
                name = path.relative_to(root).as_posix()
                if FILES.fullmatch(name) and path.is_file() and path.resolve() == path:
                    sources[name] = path
        with output.open('xb') as dest, subprocess.Popen(
            ['age', '-r', recipient], stdin=subprocess.PIPE, stdout=dest,
        ) as age:
            with age.stdin, tarfile.open(fileobj=age.stdin, mode='w|gz', dereference=True) as archive:
                for name, path in sorted(sources.items()):
                    archive.add(path, arcname=name, recursive=False)
            if age.wait():
                raise RuntimeError('age encryption failed')


def upload(root, encrypted):
    config = root / 'config/rclone.conf'
    bucket = (root / 'config/bucket').read_text().strip()
    if not re.fullmatch('[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', bucket):
        raise ValueError('Invalid R2 bucket')
    remote = 'r2:' + bucket
    rclone = ['rclone', '--config', str(config), '--s3-no-check-bucket']
    usage = json.loads(subprocess.check_output([*rclone, 'size', remote, '--json']))
    size = encrypted.stat().st_size
    if not 0 < size <= MAX_SNAPSHOT or usage['bytes'] + size > BUCKET_BUDGET:
        raise RuntimeError('Backup would exceed the configured storage budget')
    day = datetime.now(timezone.utc).date().isoformat()
    # The same day's retry replaces only that day's object. R2 lifecycle expires older dates.
    subprocess.run([*rclone, 'copyto', str(encrypted), f'{remote}/daily/{day}.tar.gz.age',
                    '--s3-upload-concurrency', '1', '--s3-chunk-size', '8M'], check=True)


def restore(source, identity, destination):
    if destination.exists():
        raise FileExistsError('Restore requires a new directory')
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / 'restore'
        stage.mkdir()
        with subprocess.Popen(['age', '-d', '-i', str(identity), str(source)], stdout=subprocess.PIPE) as age:
            with age.stdout, tarfile.open(fileobj=age.stdout, mode='r|gz') as archive:
                for item in archive:
                    if not item.isfile() or not FILES.fullmatch(item.name):
                        raise ValueError('Unexpected backup entry')
                    path = stage / item.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open('xb') as out, archive.extractfile(item) as src:
                        while data := src.read(1024 * 1024):
                            out.write(data)
                # Wait for age to authenticate the final block before publishing anything.
                while age.stdout.read(65536):
                    pass
            if age.wait():
                raise RuntimeError('age decryption failed')
        check_database(stage / 'data/studio.sqlite3')
        stage.rename(destination)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    create = actions.add_parser('create')
    create.add_argument('root', type=Path)
    create.add_argument('--output', type=Path, help='Write a new local encrypted file instead of uploading')
    recover = actions.add_parser('restore')
    recover.add_argument('source', type=Path)
    recover.add_argument('destination', type=Path)
    recover.add_argument('-i', '--identity', type=Path, required=True)
    args = parser.parse_args()
    if args.action == 'restore':
        restore(args.source, args.identity, args.destination.absolute())
    else:
        root = args.root.resolve()
        recipient = (root / 'config/recipient').read_text().strip()
        if args.output:
            encrypt(root, recipient, args.output)
        else:
            with tempfile.TemporaryDirectory(dir=root / 'data') as tmp:
                output = Path(tmp) / 'backup.age'
                encrypt(root, recipient, output)
                upload(root, output)
    print(f'{args.action} completed, SQLite integrity verified')


if __name__ == '__main__':
    main()

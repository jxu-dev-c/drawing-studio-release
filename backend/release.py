"""Which build is running, and whether a restart would interrupt work that cannot resume."""
import json
import os
from pathlib import Path
import secrets

# Bump when the web app starts to depend on a new or changed endpoint, together with
# REQUIRED_API_LEVEL in web/src/release.js. The web app is usually deployed first.
API_LEVEL = 1
CONTROL_HEADER = 'x-drawing-control'
# These end only when the browser closes the tab, and reconnect by themselves.
LONG_LIVED = {'/api/events', '/api/system/ready'}


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


class Release:
    def __init__(self, root, data):
        manifest = _read(root / 'release.json')
        self.commit = manifest.get('commit') or ''
        self.number = manifest.get('number') or 0
        self.control = data / 'control.json'
        self.token = secrets.token_urlsafe(32)
        self.status_file = os.environ.get('DRAWING_DEPLOY_STATUS', '')

    def announce(self):
        """Let the local updater, which can read the private data directory, query this process."""
        temporary = self.control.with_suffix('.tmp')
        temporary.unlink(missing_ok=True)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as out:
            json.dump({'token': self.token, 'pid': os.getpid(), 'number': self.number}, out)
        temporary.replace(self.control)

    def is_updater(self, connection):
        values = connection.headers.getlist(CONTROL_HEADER)
        return len(values) == 1 and secrets.compare_digest(values[0].encode(), self.token.encode())

    def public(self):
        status = _read(self.status_file) if self.status_file else {}
        return {
            'commit': self.commit, 'number': self.number, 'automatic': bool(self.status_file),
            'update': {key: status[key] for key in ('state', 'checked_at', 'latest', 'deployed', 'reasons') if key in status},
        }


class ActiveRequests:
    """Count HTTP requests until their last byte, including uploads and streamed answers."""

    count = 0

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        counted = scope['path'] not in LONG_LIVED
        ActiveRequests.count += counted
        try:
            await self.app(scope, receive, send)
        finally:
            ActiveRequests.count -= counted
            # Runs even if the client left before the response started.
            finished = scope.get('state', {}).get('finished')
            if finished:
                finished()

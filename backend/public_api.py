"""Limits, retry protection and result links for programs that use an API key."""
import asyncio
from collections import deque
import hashlib
import hmac
import json
import time

from fastapi import HTTPException

# Generous for one agent that polls, small enough that a leaked key cannot flood a single Mac and GPU.
REQUESTS_PER_MINUTE = 120
CONCURRENT_REQUESTS = 8
ACTIVE_TASKS = 4
BAD_KEYS_PER_MINUTE = 20
MAX_JSON_BYTES = 32 * 1024 * 1024
# Cloudflare gives up after about 125 seconds without a response.
IMAGE_WAIT_SECONDS = 100
LINK_SECONDS = 3600
RETRY_WINDOW = 86400

# Everything a program may call. All other routes refuse every key.
API_ROUTES = {
    'GET': frozenset({
        '/v1/models', '/v1/models/{model_id:path}', '/v1/images/{image_id}/content',
        '/api/llm/v1/models', '/api/llm/v1/models/{model_id:path}',
        '/api/availability', '/api/models', '/api/workflows', '/api/workflows/{workflow_id}',
        '/api/tasks', '/api/tasks/{task_id}', '/api/gallery/{image_id}/download', '/api/gallery/{image_id}/thumbnail',
    }),
    'POST': frozenset({'/api/tasks', '/api/tasks/{task_id}/cancel', '/api/uploads',
                       '/v1/images/generations', '/v1/images/edits'} | {
        prefix + route for prefix in ('/v1', '/api/llm/v1')
        for route in ('/chat/completions', '/completions', '/embeddings', '/responses', '/responses/input_tokens')
    }),
}


class ApiError(HTTPException):
    """An error that a program can recognize by its code, in the shape OpenAI clients expect."""

    def __init__(self, status, code, message, *, retry=False, headers=None, **details):
        # OpenAI SDKs follow this header instead of guessing from the status.
        super().__init__(status, message, headers={'X-Should-Retry': 'true' if retry else 'false', **(headers or {})})
        self.code = code
        self.details = details


def error_body(message, code, status, **details):
    kind = 'server_error' if status >= 500 else 'rate_limit_error' if status == 429 else 'invalid_request_error'
    return {'error': {'message': message, 'type': kind, 'code': code, **details}, 'detail': message}


class Limiter:
    """In memory, because the backend is always a single process."""

    def __init__(self):
        self.calls = {}
        self.open = {}

    def _recent(self, name, now):
        calls = self.calls.setdefault(name, deque())
        while calls and calls[0] <= now - 60:
            calls.popleft()
        return calls

    def _check(self, name, limit, now):
        calls = self._recent(name, now)
        if len(calls) >= limit:
            wait = max(1, int(calls[0] + 60 - now) + 1)
            raise ApiError(429, 'rate_limited', f'请求过于频繁，请在 {wait} 秒后重试', retry=True, headers={'Retry-After': str(wait)})
        return calls

    def reject_flood(self, address):
        """Stop guessing before any key is compared."""
        now = time.monotonic()
        if len(self.calls) > 4096:
            for name in [n for n in self.calls if not self._recent(n, now)]:
                self.calls.pop(name, None)
        self._check('bad:' + address, BAD_KEYS_PER_MINUTE, now)

    def bad_key(self, address):
        now = time.monotonic()
        self._recent('bad:' + address, now).append(now)

    def enter(self, key_id):
        now = time.monotonic()
        calls = self._check('key:' + key_id, REQUESTS_PER_MINUTE, now)
        if self.open.get(key_id, 0) >= CONCURRENT_REQUESTS:
            raise ApiError(429, 'too_many_concurrent_requests', f'同一密钥最多同时处理 {CONCURRENT_REQUESTS} 个请求',
                           retry=True, headers={'Retry-After': '2'})
        calls.append(now)
        self.open[key_id] = self.open.get(key_id, 0) + 1

    def leave(self, key_id):
        left = self.open.get(key_id, 0) - 1
        if left > 0:
            self.open[key_id] = left
        else:
            self.open.pop(key_id, None)


def _signature(key, image_id, expires):
    # The stored key hash is the secret, so revoking the key also ends its links.
    return hmac.new(key['hash'].encode(), f'{key["id"]}\n{image_id}\n{expires}'.encode(), hashlib.sha256).hexdigest()


def signed_link(origin, key, image_id):
    expires = int(time.time()) + LINK_SECONDS
    return f'{origin}/v1/images/{image_id}/content?key={key["id"]}&expires={expires}&signature={_signature(key, image_id, expires)}'


def link_owner(db, image_id, query):
    """The key that signed a link, or None if the link is altered, expired or its key was revoked."""
    key = db.get('keys', query.get('key', ''))
    expires = query.get('expires', '')
    if not key or key.get('revoked') or not expires.isascii() or not expires.isdigit() or len(expires) > 12 or int(expires) < time.time():
        return None
    if not hmac.compare_digest(_signature(key, image_id, int(expires)).encode(), query.get('signature', '').encode()):
        return None
    return key


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class Submissions:
    """Give a repeated request the task it already started, instead of a second generation."""

    def __init__(self):
        self.lock = asyncio.Lock()

    async def submit(self, db, request, principal, body_hash, start, joins=None):
        """start() creates the task. joins(task) also accepts a plain repeat of the same request."""
        name = request.headers.get('idempotency-key', '')
        if len(name) > 255:
            raise ApiError(400, 'invalid_idempotency_key', 'Idempotency-Key 不能超过 255 个字符')
        # OpenAI SDKs repeat a timed-out request by themselves and count the attempts here.
        retried = request.headers.get('x-stainless-retry-count', '0') not in ('', '0')
        ident = hashlib.sha256(f'{principal.owner_id}\n{"key" if name else "body"}\n{name or body_hash}'.encode()).hexdigest()
        async with self.lock:
            now = time.time()
            record = db.get('submissions', ident)
            running = db.active_tasks()
            unfinished = {row['id'] for row in running}
            # A task can wait for the GPU longer than the window, and must still be found.
            if record and (record['expires_at'] > now or record['task_id'] in unfinished):
                if name and record['body'] != body_hash:
                    raise ApiError(422, 'idempotency_key_reused', '此 Idempotency-Key 已用于另一个请求，请更换')
                task = db.get('tasks', record['task_id'])
                if task and (name or retried or (joins and joins(task))):
                    return task
            for old in db.list('submissions'):
                if old['expires_at'] <= now and old['task_id'] not in unfinished:
                    db.delete('submissions', old['id'])
            active = sum(1 for row in running if row.get('owner_id') == principal.owner_id)
            if active >= ACTIVE_TASKS:
                raise ApiError(429, 'too_many_active_tasks', f'同一密钥最多同时有 {ACTIVE_TASKS} 个未完成的任务，请等待或取消',
                               headers={'Retry-After': '15'}, retry=False)
            task = await start()
            db.save('submissions', {'id': ident, 'body': body_hash, 'task_id': task['id'], 'expires_at': now + RETRY_WINDOW})
            return task

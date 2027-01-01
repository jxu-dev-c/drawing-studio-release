"""Limits, retry protection and result links for programs that use an API key."""
import asyncio
from collections import deque
import hashlib
import hmac
import ipaddress
import json
import logging
import shutil
import time

from fastapi import HTTPException

from .prompt_skills import COMPILE_PATH, SKILLS_PATH, SKILL_PATH
from .workflow_catalog import CATALOG_PATH

log = logging.getLogger(__name__)

# Generous for one agent that polls, small enough that a leaked key cannot flood a single Mac and GPU.
REQUESTS_PER_MINUTE = 120
CONCURRENT_REQUESTS = 8
ACTIVE_TASKS = 4
BAD_KEYS_PER_MINUTE = 20
# Bytes that are really received. A client can leave out or falsify the headers that announce them.
MAX_JSON_BYTES = 32 * 1024 * 1024  # LLM requests may contain images.
MAX_TASK_BYTES = 256 * 1024  # Stored in the database with every task.
MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # Cloudflare accepts no more on the free plan.
MAX_IMAGES = 10
# Per key and UTC day. These bound what a leaked key can cost, not normal use.
TASKS_PER_DAY = 500
UPLOAD_BYTES_PER_DAY = 5 * 1024 ** 3
MIN_FREE_BYTES = 5 * 1024 ** 3
# Work still running this long after the GPU allowance of programs has ended is cancelled.
GPU_OVERRUN_SECONDS = 3600
# Cloudflare gives up after about 125 seconds without a response.
IMAGE_WAIT_SECONDS = 100
LINK_SECONDS = 3600
RETRY_WINDOW = 86400

# Everything a program may call. All other routes refuse every key.
API_ROUTES = {
    'GET': frozenset({
        '/v1/models', '/v1/models/{model_id:path}', '/v1/images/{image_id}/content',
        '/api/llm/v1/models', '/api/llm/v1/models/{model_id:path}',
        '/api/availability', '/api/models', CATALOG_PATH, SKILLS_PATH, SKILL_PATH, '/api/workflows', '/api/workflows/{workflow_id}',
        '/api/tasks', '/api/tasks/{task_id}', '/api/gallery/{image_id}/download', '/api/gallery/{image_id}/thumbnail',
    }),
    'POST': frozenset({'/api/tasks', '/api/tasks/{task_id}/cancel', '/api/uploads', COMPILE_PATH,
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


def body_limit(path):
    if path in ('/api/uploads', '/v1/images/edits'):
        return MAX_UPLOAD_BYTES
    if path.startswith(('/v1/', '/api/llm/v1/')) and path != '/v1/images/generations':
        return MAX_JSON_BYTES
    return MAX_TASK_BYTES


def too_large(limit):
    size = f'{limit // 1024 ** 2} MB' if limit >= 1024 ** 2 else f'{limit // 1024} KB'
    return ApiError(413, 'request_too_large', f'此请求不能超过 {size}，请先上传素材')


class BodyLimit:
    """Stop reading a body as soon as it is larger than request.state.body_limit."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        limit = scope.get('state', {}).get('body_limit')
        received = 0

        async def limited():
            nonlocal received
            message = await receive()
            received += len(message.get('body') or b'')
            if received > limit:
                raise too_large(limit)
            return message

        await self.app(scope, limited if limit else receive, send)


def client_network(address):
    """One IPv6 user usually owns a whole /64, and could otherwise change address for every guess."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)


class DailyQuota:
    """In the database, so an update or a restart does not reset it."""

    def __init__(self, db, key_id):
        self.db = db
        self.id = key_id + time.strftime(':%Y-%m-%d', time.gmtime())

    def check(self, field, limit, amount=1):
        used = (self.db.get('usage', self.id) or {}).get(field, 0)
        if used + amount > limit:
            wait = 86400 - int(time.time()) % 86400
            raise ApiError(429, 'daily_limit_reached', '此密钥今天的用量已达上限，UTC 零点后恢复', headers={'Retry-After': str(wait)})
        return used

    def add(self, field, limit, amount=1):
        used = self.check(field, limit, amount)
        self.db.save('usage', {'id': self.id, field: used + amount})
        self.db.trim('usage', 1000)


def check_storage(folder):
    if shutil.disk_usage(folder).free < MIN_FREE_BYTES:
        log.error('Refusing API uploads because the disk is nearly full')
        raise ApiError(503, 'storage_full', '服务器磁盘空间不足，请联系管理员')


class Limiter:
    """In memory, because the backend is always a single process."""

    def __init__(self):
        self.calls = {}
        self.open = {}
        self.next_prune = 0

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
        # Not on every request, because a flood from many addresses makes this list long.
        if now >= self.next_prune:
            self.next_prune = now + 60
            for name in [n for n in self.calls if not self._recent(n, now)]:
                self.calls.pop(name, None)
        self._check('bad:' + address, BAD_KEYS_PER_MINUTE, now)

    def bad_key(self, address):
        now = time.monotonic()
        calls = self._recent('bad:' + address, now)
        calls.append(now)
        if len(calls) == BAD_KEYS_PER_MINUTE:
            log.warning('Blocking %s for up to a minute after %d requests without a valid API key', address, len(calls))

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
            quota = DailyQuota(db, principal.session_id)
            quota.check('tasks', TASKS_PER_DAY)
            task = await start()
            quota.add('tasks', TASKS_PER_DAY)
            db.save('submissions', {'id': ident, 'body': body_hash, 'task_id': task['id'], 'expires_at': now + RETRY_WINDOW})
            return task

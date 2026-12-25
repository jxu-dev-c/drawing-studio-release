"""Two fixed roles, with Cloudflare Access as the only production identity provider."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import time

import httpx
from fastapi import HTTPException

from .database import task_summary
from .public_api import API_ROUTES


@dataclass(frozen=True)
class Principal:
    owner_id: str
    role: str
    method: str
    expires_at: float | None = None
    session_id: str = ''

    @property
    def admin(self):
        return self.role == 'admin'

    @property
    def scope(self):
        return None if self.admin else self.owner_id

    def require_owner(self, record):
        if not record or (not self.admin and record.get('owner_id') != self.owner_id):
            raise HTTPException(404, '资源不存在')
        return record


def _emails(values):
    if not isinstance(values, list) or any(not isinstance(v, str) or not re.fullmatch(r'[^@\s]+@[^@\s]+', v.strip()) for v in values):
        raise ValueError('Expected a list of email addresses')
    return frozenset(v.strip().lower() for v in values)


class CloudflareAccess:
    def __init__(self, config):
        self.host = config['host'].lower()
        # Optional second hostname for programs. It accepts only API keys, the workbench only Access.
        self.api_host = (config.get('api_host') or '').lower()
        team = config['team_domain'].lower()
        self.audience = config['audience'].strip()
        self.allowed = _emails(config['allowed_emails'])
        self.admins = _emails(config.get('admin_emails', []))
        hostname = r'[a-z0-9-]+(?:\.[a-z0-9-]+){2,}'
        if (not re.fullmatch(hostname, self.host) or self.api_host == self.host
                or (self.api_host and not re.fullmatch(hostname, self.api_host))
                or not re.fullmatch(r'[a-z0-9-]+\.cloudflareaccess\.com', team)
                or not self.allowed or not self.audience or not self.admins <= self.allowed):
            raise ValueError('Invalid Access configuration. Admins must also be allowlisted.')
        self.issuer = 'https://' + team
        self.origin = 'https://' + self.host
        self.api_origin = 'https://' + self.api_host if self.api_host else ''
        self._keys = {}
        self._refresh = asyncio.Lock()
        self._fetched = float('-inf')
        self._last_attempt = float('-inf')

    @classmethod
    def configured(cls):
        mode = os.environ.get('DRAWING_AUTH_MODE', 'local')
        path = os.environ.get('DRAWING_SERVICE_CONFIG')
        if mode == 'local' and not path:
            return None
        if mode != 'access' or not path:
            raise ValueError('Set DRAWING_AUTH_MODE=access and DRAWING_SERVICE_CONFIG together')
        return cls(json.loads(Path(path).read_text(encoding='utf-8')))

    def is_api(self, connection):
        return bool(self.api_host) and [v.lower() for v in connection.headers.getlist('host')] == [self.api_host]

    async def _signing_key(self, kid):
        import jwt
        # Never fetch a key URL from the token. Bound both cache lifetime and miss traffic.
        async with self._refresh:
            now = time.monotonic()
            if now - self._fetched < 3600 and kid in self._keys:
                return self._keys[kid]
            if now - self._last_attempt >= 10:
                self._last_attempt = now
                try:
                    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                        response = await client.get(self.issuer + '/cdn-cgi/access/certs')
                        response.raise_for_status()
                        keys = jwt.PyJWKSet.from_dict(response.json()).keys
                        self._keys = {k.key_id: k.key for k in keys if k.key_type == 'RSA' and k.public_key_use in ('sig', None)}
                        self._fetched = now
                except (httpx.HTTPError, jwt.PyJWTError, TypeError, ValueError, KeyError):
                    raise HTTPException(503, '暂时无法验证 Cloudflare Access 身份，请稍后重试') from None
            if now - self._fetched >= 3600:
                raise HTTPException(503, '暂时无法验证 Cloudflare Access 身份，请稍后重试')
            return self._keys.get(kid)

    async def verify(self, connection):
        import jwt
        if [v.lower() for v in connection.headers.getlist('host')] != [self.host]:
            raise HTTPException(403, '工作台域名不匹配')
        origins = connection.headers.getlist('origin')
        if connection.scope['type'] == 'websocket' or connection.method not in ('GET', 'HEAD', 'OPTIONS'):
            if origins and origins != [self.origin]:
                raise HTTPException(403, '请求来源不匹配')
        assertions = connection.headers.getlist('cf-access-jwt-assertion')
        invalid = HTTPException(401, '登录已过期或无效，请重新登录')
        if len(assertions) != 1 or not 0 < len(assertions[0]) <= 16384:
            raise invalid
        token = assertions[0]
        try:
            header = jwt.get_unverified_header(token)
            if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str) or not header['kid']:
                raise invalid
            key = await self._signing_key(header['kid'])
            if key is None:
                raise invalid
            claims = jwt.decode(token, key, algorithms=['RS256'], audience=self.audience, issuer=self.issuer,
                                options={'require': ['iss', 'aud', 'iat', 'exp', 'sub', 'email', 'type']})
            if claims['type'] != 'app' or not isinstance(claims['email'], str) or not claims['sub']:
                raise invalid
            email = claims['email'].strip().lower()
            if email not in self.allowed:
                raise HTTPException(403, '此账号无权访问工作台')
            owner = hashlib.sha256((self.issuer + '\0' + claims['sub']).encode()).hexdigest()
            return Principal('access:' + owner, 'admin' if email in self.admins else 'user',
                             'access', int(claims['exp']), hashlib.sha256(token.encode()).hexdigest())
        except (jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError):
            raise invalid from None


# Match the route template and HTTP method after routing. New handlers are admin-only.
USER_ROUTES = {
    'GET': frozenset({
        '/api/auth/status', '/api/availability', '/api/events', '/api/models', '/api/workflows',
        '/api/workflows/{workflow_id}', '/api/seedvr2/catalog',
        '/api/tasks', '/api/tasks/{task_id}', '/api/uploads/{filename}',
        '/api/gallery', '/api/gallery/projects', '/api/gallery/{image_id}',
        '/api/gallery/{image_id}/download', '/api/gallery/{image_id}/media',
        '/api/gallery/{image_id}/preview', '/api/gallery/{image_id}/thumbnail',
    }),
    'POST': frozenset({
        '/api/auth/logout', '/api/tasks', '/api/tasks/{task_id}/cancel', '/api/uploads',
        '/api/gallery/batch', '/api/gallery/concat', '/api/gallery/{image_id}/extract-frame',
    }),
    'PATCH': frozenset({'/api/gallery/{image_id}'}),
    'DELETE': frozenset({'/api/gallery/{image_id}'}),
}

def authorize(principal, method, route, params, db):
    if principal.admin:
        return
    if route not in (API_ROUTES if principal.method == 'key' else USER_ROUTES).get(method, ()):
        raise HTTPException(403, '需要管理员权限')
    for key, kind in (('task_id', 'tasks'), ('image_id', 'gallery'), ('filename', 'uploads')):
        if key in params:
            principal.require_owner(db.get(kind, params[key]))


def visible_task(row):
    """Remove control-plane information from task details, lists and live events."""
    result = task_summary(row)
    for field in ('owner_id', 'instance_id', 'prompt_id', 'worker_port', 'error_details', 'cancel_error',
                  'cu_balance_start', 'cu_balance_end', 'cu_rate_hourly', 'cu_actual_delta', 'cu_estimated',
                  'gpu', 'actual_gpu'):
        result.pop(field, None)
    for item in result['results']:
        if isinstance(item, dict):
            item.pop('comfy_output_key', None)
    if result.get('error'):
        result['error'] = '任务失败，请检查参数或联系管理员'
    return result


def visible_media(row):
    result = {k: v for k, v in row.items() if k not in {
        'local_path', 'drive_file_id', 'drive_parent_id', 'metadata_file_id', 'archive_error', 'owner_id',
        'key_id', 'plaintext_files',
    }}
    result['params'] = {k: v for k, v in (row.get('params') or {}).items()
                        if k not in {'model_snapshot', 'api_workflow', 'workflow_hash', 'comfy_prompt_id'}}
    if 'related' in row:
        result['related'] = [visible_media(other) for other in row['related']]
    return result


def visible_workflow(record):
    # Keep only the graph shape and defaults used by the form. Imported workflows
    # can also contain private prompts, arbitrary node credentials and local paths.
    result = {key: record[key] for key in ('id', 'name', 'mode', 'builtin', 'version', 'mapping',
              'requires_import', 'dependency', 'model_fields') if key in record}
    if 'workflow' in record:
        fields = {'width', 'height', 'steps', 'cfg', 'shift', 'sampler_name', 'scheduler', 'strength',
                  'strength_model', 'strength_clip', 'length', 'fps', 'denoise', 'batch_size',
                  'first_frame', 'last_frame', 'clip_name', 'clip_name1', 'clip_name2',
                  'ckpt_name', 'unet_name', 'vae_name', 'lora_name', 'model_name', 'upscale_model'}
        result['workflow'] = {
            key: {'class_type': node['class_type'], 'inputs': {
                name: value for name, value in node.get('inputs', {}).items()
                if name in fields or (isinstance(value, list) and len(value) == 2 and isinstance(value[1], int))
            }} for key, node in record['workflow'].items()
        }
    return result


def visible_model(record):
    return {key: record[key] for key in ('id', 'kind', 'filename', 'comfy_name', 'name', 'family',
            'status', 'size', 'tags', 'recommended_weight', 'trigger_words', 'favorite', 'default_vae') if key in record}


def visible_list(result, project):
    if isinstance(result, list):
        return [project(row) for row in result]
    if 'stats' in result and project is visible_task:
        result['stats'].pop('total_cu', None)
        result['stats'].pop('has_cu', None)
    for field in ('items', 'active_items'):
        if field in result:
            result[field] = [project(row) for row in result[field]]
    return result

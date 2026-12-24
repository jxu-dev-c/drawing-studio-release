"""Development password sessions and revocable non-admin bearer keys."""
import asyncio
import hashlib
import hmac
import math
import secrets
import time
from fastapi import HTTPException


LOGIN_RATE_LIMIT_WINDOW = 300.0
LOGIN_RATE_LIMIT_MAX_FAILURES = 10


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()


async def password_hash_async(password, salt=None):
    return await asyncio.to_thread(password_hash, password, salt)


class Auth:
    def __init__(self, db):
        self.db = db
        self.sessions = {}
        self._login_failures = {}
        self._load_sessions()

    def _load_sessions(self):
        if not hasattr(self.db, 'list'):
            return
        now = time.time()
        for row in self.db.list('sessions'):
            if not isinstance(row, dict):
                continue
            sid = str(row.get('id') or '').strip()
            if not sid:
                continue
            try:
                exp = float(row.get('expires_at') or 0)
            except (TypeError, ValueError):
                exp = 0.0
            if exp > now:
                self.sessions[sid] = exp
            elif hasattr(self.db, 'delete'):
                self.db.delete('sessions', sid)

    def _prune_failures(self, client_ip, now):
        cutoff = now - LOGIN_RATE_LIMIT_WINDOW
        recent = [ts for ts in self._login_failures.get(client_ip, ()) if ts > cutoff]
        if recent:
            self._login_failures[client_ip] = recent
        else:
            self._login_failures.pop(client_ip, None)
        if len(self._login_failures) > 4096:
            for ip in list(self._login_failures.keys()):
                if not any(ts > cutoff for ts in self._login_failures[ip]):
                    self._login_failures.pop(ip, None)
        return recent

    def check_login_rate_limit(self, client_ip):
        ip = str(client_ip or '').strip() or 'unknown'
        now = time.time()
        recent = self._prune_failures(ip, now)
        if len(recent) >= LOGIN_RATE_LIMIT_MAX_FAILURES:
            oldest = min(recent)
            retry_after = max(1, math.ceil(oldest + LOGIN_RATE_LIMIT_WINDOW - now))
            raise HTTPException(
                429,
                '登录尝试过于频繁，请稍后再试',
                headers={'Retry-After': str(retry_after)},
            )

    def issue_session(self, ttl=86400 * 30):
        now = time.time()
        for k, exp in list(self.sessions.items()):
            if exp <= now:
                self.sessions.pop(k, None)
                if hasattr(self.db, 'delete'):
                    self.db.delete('sessions', k)
        token = secrets.token_urlsafe(32)
        token_hash = digest(token)
        exp = now + ttl
        self.sessions[token_hash] = exp
        if hasattr(self.db, 'save'):
            self.db.save('sessions', {'id': token_hash, 'expires_at': exp})
        return token

    def revoke_session(self, token):
        if not isinstance(token, str) or not token:
            return
        token_hash = digest(token)
        self.sessions.pop(token_hash, None)
        if hasattr(self.db, 'delete'):
            self.db.delete('sessions', token_hash)

    def invalidate_sessions(self):
        self.sessions.clear()
        if hasattr(self.db, 'list') and hasattr(self.db, 'delete'):
            for row in list(self.db.list('sessions')):
                if isinstance(row, dict) and row.get('id'):
                    self.db.delete('sessions', row['id'])

    def has_session_token(self, token):
        return bool(isinstance(token, str) and token and self.sessions.get(digest(token), 0) > time.time())

    def _begin_login(self, client_ip):
        ip = (str(client_ip).strip() or 'unknown') if client_ip is not None else None
        if ip is not None:
            self.check_login_rate_limit(ip)
        settings = self.db.get('settings', 'main') or {}
        saved = settings.get('password_hash', '')
        return ip, saved

    def _finish_login(self, ok, ip):
        if not ok:
            if ip is not None:
                now = time.time()
                self._prune_failures(ip, now)
                self._login_failures.setdefault(ip, []).append(now)
            raise HTTPException(401, '密码错误')
        if ip is not None:
            self._login_failures.pop(ip, None)
        return self.issue_session()

    def login(self, password, *, client_ip=None):
        ip, saved = self._begin_login(client_ip)
        ok = bool(
            isinstance(password, str)
            and saved
            and ':' in saved
            and hmac.compare_digest(password_hash(password, saved.split(':', 1)[0]), saved)
        )
        return self._finish_login(ok, ip)

    async def login_async(self, password, *, client_ip=None):
        ip, saved = self._begin_login(client_ip)
        ok = False
        if isinstance(password, str) and saved and ':' in saved:
            candidate = await password_hash_async(password, saved.split(':', 1)[0])
            ok = hmac.compare_digest(candidate, saved)
        return self._finish_login(ok, ip)

    def check(self, request):
        header = request.headers.get('authorization', '')
        if header.startswith('Bearer '):
            token_hash = digest(header[7:])
            for key in self.db.list('keys'):
                if not key.get('revoked') and hmac.compare_digest(key.get('hash', ''), token_hash):
                    return key['id']
        else:
            session = request.cookies.get('drawing_session', '')
            if self.has_session_token(session):
                return 'session'
        raise HTTPException(401, '请先登录或提供有效 API Key')

    def key(self, name):
        token = 'ds-' + secrets.token_urlsafe(32)
        row = self.db.save('keys', {'name': name or 'API Key', 'hash': digest(token), 'prefix': token[:10], 'revoked': False})
        return {k: v for k, v in row.items() if k != 'hash'} | {'key': token}

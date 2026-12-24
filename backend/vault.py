"""age encryption for generated media kept in Google Drive.

Every object is an ordinary age v1 file, so `age -d -i <key backup> <file>` recovers it without this app.
The key file is itself an age identity file. Its last key encrypts new work, earlier keys only decrypt.
"""
import hashlib
import io
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .runtime import private_text

try:
    import pyrage
except ImportError:  # The Android and Termux packages have no pyrage build.
    pyrage = None

OBJECT = re.compile(r'ds1\.([0-9a-f]{12})\.([A-Za-z0-9_-]{1,64})\.(data|meta|project)\.age')
FOLDER = re.compile(r'ds1-[0-9a-f]{32}')


class VaultError(RuntimeError):
    pass


class MissingKey(VaultError):
    pass


def object_name(key_id, ident, role):
    name = f'ds1.{key_id}.{ident}.{role}.age'
    if not OBJECT.fullmatch(name):
        raise VaultError('作品标识无法用于加密归档')
    return name


def folder_name():
    return 'ds1-' + uuid.uuid4().hex


def _key_id(identity):
    return hashlib.sha256(str(identity.to_public()).encode()).hexdigest()[:12]


def _parse(text):
    """Never include the input in an error. It may reach a log or an API response."""
    keys = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            try:
                identity = pyrage.x25519.Identity.from_str(line)
            except pyrage.IdentityError:
                raise ValueError('密钥格式无效，应为 AGE-SECRET-KEY-1 开头的 age 密钥') from None
            keys[_key_id(identity)] = identity
    return keys


class Vault:
    def __init__(self, path=lambda: None):
        self.path = path
        self.lock = threading.Lock()

    def _keys(self):
        path = self.path()
        if pyrage is None or path is None:
            return {}
        try:
            return _parse(Path(path).read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise VaultError('服务器上的密钥文件无法读取，请检查文件权限或内容') from None

    def key_ids(self):
        """Oldest first. The last one is active."""
        return list(self._keys())

    def active(self):
        ids = self.key_ids()
        if not ids:
            raise MissingKey('尚未设置加密密钥。作品会保留在本机，设置密钥后自动加密归档')
        return ids[-1]

    @staticmethod
    def generate():
        """Return a backup file without storing it. Importing that backup is the only way to enable a key."""
        if pyrage is None:
            raise VaultError('当前运行环境不支持加密归档')
        identity = pyrage.x25519.Identity.generate()
        key_id = _key_id(identity)
        created = datetime.now(timezone.utc).isoformat(timespec='seconds')
        return key_id, (f'# Drawing Studio 加密密钥，请离线保存，丢失后无法恢复作品\n'
                        f'# 密钥标识: {key_id}\n# 创建时间: {created}\n{identity}\n')

    def add(self, text):
        if pyrage is None or self.path() is None:
            raise VaultError('当前运行环境不支持加密归档')
        added = _parse(text)
        if len(added) != 1:
            raise ValueError('请提供一份只包含单个密钥的备份')
        with self.lock:
            # An unreadable existing file raises here, so it is never overwritten.
            keys = self._keys()
            for key_id, identity in added.items():
                keys.pop(key_id, None)
                keys[key_id] = identity
            private_text(Path(self.path()), ''.join(f'{identity}\n' for identity in keys.values()))
        return next(iter(added))

    def encrypt(self, source, destination, key_id):
        """Stream a path, or seal small in-memory metadata, and publish only a complete file."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        recipient = self._require(key_id)[key_id].to_public()
        partial = destination.with_name(destination.name + '.part')
        try:
            # The *_io calls release the GIL between chunks. The *_file calls block the event loop.
            with (io.BytesIO(source) if isinstance(source, bytes) else open(source, 'rb')) as src, partial.open('wb') as out:
                pyrage.encrypt_io(src, out, [recipient])
            partial.replace(destination)
        finally:
            partial.unlink(missing_ok=True)

    def decrypt(self, source, destination, key_id):
        destination = Path(destination)
        partial = destination.with_name(destination.name + '.part')
        try:
            with open(source, 'rb') as src, partial.open('wb') as out:
                self._decrypt(src, out, key_id)
            partial.replace(destination)
        finally:
            partial.unlink(missing_ok=True)

    def decrypt_bytes(self, data, key_id):
        out = io.BytesIO()
        self._decrypt(io.BytesIO(data), out, key_id)
        return out.getvalue()

    def _require(self, key_id):
        keys = self._keys()
        if key_id not in keys:
            raise MissingKey(f'缺少密钥 {key_id}，请由管理员导入对应的备份')
        return keys

    def require(self, key_id):
        self._require(key_id)

    def _decrypt(self, source, out, key_id):
        keys = self._require(key_id)
        try:
            pyrage.decrypt_io(source, out, list(keys.values()))
        except (pyrage.DecryptError, OSError) as exc:
            if getattr(exc, 'errno', None):
                raise
            raise VaultError('解密失败，密钥不匹配或 Drive 文件已损坏') from None

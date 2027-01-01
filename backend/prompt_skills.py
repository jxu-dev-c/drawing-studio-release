"""Official prompt guidance. Only the fixed text files below can reach GitHub."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import time

import httpx

from .moss_prompt import compile_caption, compile_layout
from .runtime import private_json

SKILLS_PATH = '/api/prompt-skills'
SKILL_PATH = SKILLS_PATH + '/{skill_id}'
COMPILE_PATH = SKILL_PATH + '/compile'
CHECK_INTERVAL = 24 * 3600
RETRY_INTERVAL = 60
MAX_FILE_BYTES = 128 * 1024
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Source:
    model: str
    repo: str
    root: str
    kind: str = 'skill'


@dataclass(frozen=True)
class Guide:
    source: Source
    usage: str
    files: tuple[str, ...]
    compiler: Callable[[bytes], dict] | None = None


MOSS = Source('MOSS Image', 'OpenMOSS/MOSS-Image', 'skills/moss-image-prompt-enhancer')
H3 = Source('MiniMax H3', 'MiniMax-AI/MiniMax-H3', 'skills/h3-prompt-writing')
QWEN = Source('Qwen Image 2.1', 'QwenLM/Qwen-Image-2.1', 'prompt_rewrite/prompts', 'system_prompt')
KREA = Source('Krea 2', 'krea-ai/skills', 'krea-generate/references/models', 'reference')

GUIDES = {
    'moss-caption': Guide(MOSS, '画面描述', ('SKILL.md',), compile_caption),
    'moss-layout': Guide(MOSS, '空间排版与文字定位', ('SKILL.md', 'references/layout.md'), compile_layout),
    'h3-base': Guide(H3, '文生视频、首尾帧与关键帧', ('SKILL.md', 'references/base-en.txt')),
    'h3-ref': Guide(H3, '多模态参考 Ref2VA', ('SKILL.md', 'references/ref-en.txt')),
    'qwen-edit': Guide(QWEN, '图像编辑', ('system_prompt_edit.txt',)),
    'qwen-t2i': Guide(QWEN, '文生图', ('system_prompt_t2i.txt',)),
    'krea2': Guide(KREA, '画面构图与风格参考', ('krea-2.md',)),
}


def describe(ident):
    guide = GUIDES[ident]
    source = guide.source
    info = {'id': ident, 'model': source.model, 'usage': guide.usage, 'kind': source.kind,
            'repo': source.repo, 'path': SKILL_PATH.format(skill_id=ident)}
    includes = [key for key, other in GUIDES.items()
                if other.source == source and set(other.files) < set(guide.files)]
    if includes:
        info['includes'] = includes
    if guide.compiler:
        info['compile'] = {'method': 'POST', 'path': COMPILE_PATH.format(skill_id=ident),
                           'content_type': 'application/json', 'body': 'draft.json', 'replaces': 'scripts/compile_prompt.py'}
    return info


def bundle(docs):
    """Keep each file's provenance, but send shared text only on its first occurrence."""
    owners = {}
    items = []
    for doc in docs:
        files = []
        for file in doc['files']:
            digest = file['sha256']
            if digest in owners:
                file = {**file, 'shared_from': owners[digest]}
                del file['content']
            else:
                owners[digest] = doc['id']
            files.append(file)
        items.append({**doc, 'files': files})
    return {'items': items}


class SkillUnavailable(Exception):
    pass


async def _read(client, url, content_type):
    async with client.stream('GET', url) as response:
        response.raise_for_status()
        mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
        if response.status_code != 200 or mime != content_type:
            raise ValueError('Unexpected response')
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > MAX_FILE_BYTES:
                raise ValueError('File too large')
            data.extend(chunk)
    return data.decode('utf-8')


def _file(source, revision, path, text):
    if (not text.strip() or text.lstrip().lower().startswith(('<html', '<!doctype html'))
            or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', text)):
        raise ValueError('Expected plain text')
    if path == 'SKILL.md':
        header, _, body = text.replace('\r\n', '\n').partition('\n---\n')
        if not header.startswith('---\n') or not body.strip() or f'name: {source.root.split("/")[-1]}' not in header.splitlines():
            raise ValueError('Unexpected skill identity')
    return {'path': path, 'url': f'https://github.com/{source.repo}/blob/{revision}/{source.root}/{path}',
            'sha256': hashlib.sha256(text.encode()).hexdigest(), 'content': text}


def _cached(path, guide):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        revision = data['revision']
        if not re.fullmatch('[0-9a-f]{40}', revision) or not 0 < data['checked_at'] <= time.time():
            return None
        # Never return a partial bundle, mismatched source or corrupt cache entry.
        files = [_file(guide.source, revision, name, data['files'][i]['content'])
                 for i, name in enumerate(guide.files)]
        if data['files'] == files:
            return {'revision': revision, 'checked_at': data['checked_at'], 'files': files}
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


async def _refresh(guide, cached, sibling):
    source = guide.source
    # Resolve main once. A moving branch cannot mix instructions and references from different commits.
    async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False,
                                 headers={'Accept-Encoding': 'identity'}) as client:
        if sibling:
            revision, checked_at = sibling['revision'], sibling['checked_at']
        else:
            ref = await _read(client, f'https://api.github.com/repos/{source.repo}/git/ref/heads/main', 'application/json')
            revision = json.loads(ref)['object']['sha']
            if not re.fullmatch('[0-9a-f]{40}', revision):
                raise ValueError('Invalid revision')
            checked_at = int(time.time())
        known = {file['path']: file for snap in (cached, sibling) if snap and snap['revision'] == revision
                 for file in snap['files']}
        files = []
        for path in guide.files:
            if path in known:
                files.append(known[path])
                continue
            url = f'https://raw.githubusercontent.com/{source.repo}/{revision}/{source.root}/{path}'
            text = await _read(client, url, 'text/plain')
            files.append(_file(source, revision, path, text))
        return {'revision': revision, 'checked_at': checked_at, 'files': files}


class PromptSkills:
    """Keep independent guide snapshots and serialize refreshes that share a source."""

    def __init__(self, data_dir: Path):
        self.directory = data_dir / 'cache' / 'prompt-skills'
        self.locks = {}
        self.snapshots = {}
        self.retry_after = {}

    def _load_source(self, source):
        return {key: snapshot for key, guide in GUIDES.items()
                if guide.source == source and (snapshot := _cached(self.directory / f'{key}.json', guide))}

    async def get(self, ident):
        guide = GUIDES[ident]
        path = self.directory / f'{ident}.json'
        async with self.locks.setdefault(guide.source, asyncio.Lock()):
            if guide.source not in self.snapshots:
                self.snapshots[guide.source] = await asyncio.to_thread(self._load_source, guide.source)
            snapshots = self.snapshots[guide.source]
            cached = snapshots.get(ident)
            info = describe(ident)
            cutoff = time.time() - CHECK_INTERVAL
            if cached and cached['checked_at'] > cutoff:
                return {**info, **cached, 'stale': False}
            if time.monotonic() >= self.retry_after.get(path, 0):
                # Reuse a checked commit without extending its original 24-hour lifetime.
                sibling = max((snap for snap in snapshots.values() if snap['checked_at'] > cutoff),
                              key=lambda snap: snap['checked_at'], default=None)
                try:
                    data = await asyncio.wait_for(_refresh(guide, cached, sibling), timeout=15)
                except (httpx.HTTPError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
                    log.warning('Cannot refresh %s (%s)', path.stem, type(exc).__name__)
                    self.retry_after[path] = time.monotonic() + RETRY_INTERVAL
                else:
                    snapshots[ident] = data
                    try:
                        await asyncio.to_thread(private_json, path, data)
                    except OSError:
                        log.warning('Cannot persist %s', path.stem)
                    return {**info, **data, 'stale': False}
            if cached:
                return {**info, **cached, 'stale': True}
            raise SkillUnavailable

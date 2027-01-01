#!/usr/bin/env python3
"""Read one or more official prompt guides from Drawing Studio. Standard library only."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def fetch(url, key, draft=None):
    request = Request(url, data=draft, headers={'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (DrawingStudio-CLI)'})
    if draft is not None:
        request.add_header('Content-Type', 'application/json')
    request.add_unredirected_header('Authorization', 'Bearer ' + key)
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def read_guides(url, key, ids, expand):
    if len(ids) == 1:
        return [fetch(url + '/' + ids[0], key)]
    docs = fetch(url + '?ids=' + ','.join(ids), key)['items']
    if not all('files' in doc for doc in docs):  # Older servers ignore ?ids and return the catalog.
        return [fetch(url + '/' + ident, key) for ident in ids]
    if expand:
        # Preserve the existing CLI JSON contract: each document is self-contained.
        contents = {}
        for doc in docs:
            for file in doc['files']:
                if 'shared_from' in file:
                    file['content'] = contents[file['sha256']]
                    del file['shared_from']
                else:
                    contents[file['sha256']] = file['content']
    return docs


def main(argv=None):
    parser = argparse.ArgumentParser(description='按需读取官方提示词指南，无需安装 skill')
    parser.add_argument('guides', nargs='*', metavar='ID', help='一个或多个指南 ID，例如 krea2 moss-caption')
    parser.add_argument('--list', action='store_true', help='列出可用指南（默认）')
    parser.add_argument('--compile', metavar='DRAFT', help='把 JSON 草稿交给 Studio 编译为提示词，- 表示标准输入')
    parser.add_argument('--json', action='store_true', help='输出含来源和版本的 JSON')
    parser.add_argument('--base-url', default=os.environ.get('DRAWING_API') or os.environ.get('DRAWING_URL')
                        or 'http://127.0.0.1:8790', help='Drawing Studio 地址，默认读取 DRAWING_API 或 DRAWING_URL')
    args = parser.parse_args(argv)
    if args.list and args.guides:
        parser.error('--list 不接受指南 ID')
    if args.compile is not None and len(args.guides) != 1:
        parser.error('--compile 需要一个指南 ID')
    if any(not re.fullmatch(r'[a-z0-9-]+', ident) for ident in args.guides):
        parser.error('请使用 --list 返回的指南 ID')
    key = os.environ.get('DRAWING_API_KEY', '').strip()
    if not key:
        parser.error('请设置 DRAWING_API_KEY')
    base = urlsplit(args.base_url)
    local = base.scheme == 'http' and base.hostname in ('127.0.0.1', '::1', 'localhost')
    if (not base.hostname or base.username is not None or base.query or base.fragment
            or (base.scheme != 'https' and not local)):
        parser.error('请使用 HTTPS 服务地址，本机调试可用 http://127.0.0.1:8790')
    url = args.base_url.rstrip('/') + '/api/prompt-skills'
    try:
        if args.compile is not None:
            draft = sys.stdin.buffer.read() if args.compile == '-' else Path(args.compile).read_bytes()
            result = fetch(url + '/' + args.guides[0] + '/compile', key, draft)
            print(json.dumps(result, ensure_ascii=False) if args.json else result['prompt'])
            return 0
        if not args.guides:
            index = fetch(url, key)
            if args.json:
                print(json.dumps(index, ensure_ascii=False))
            else:
                for item in index['items']:
                    usage = item['usage']
                    if item.get('includes'):
                        usage += '（含 ' + ', '.join(item['includes']) + '）'
                    if 'compile' in item:
                        usage += '  --compile draft.json'
                    print(f"{item['id']}\t{item['model']}\t{usage}")
            return 0
        docs = read_guides(url, key, list(dict.fromkeys(args.guides)), args.json)
        if args.json:
            print(json.dumps(docs[0] if len(docs) == 1 else {'items': docs}, ensure_ascii=False))
        else:
            for doc in docs:
                print(f"{doc['repo']}@{doc['revision']}", file=sys.stderr)
                if doc['stale']:
                    print(f"{doc['id']} 正在使用上次缓存的版本。", file=sys.stderr)
                if 'compile' in doc:
                    print(f"{doc['id']} --compile draft.json", file=sys.stderr)
                if all('shared_from' in file for file in doc['files']):
                    continue
                if len(docs) > 1:
                    print(f"\n# {doc['id']}\n")
                for i, file in enumerate(doc['files']):
                    if 'shared_from' in file:
                        continue
                    if i:
                        print(f"\n## {file['path']}\n")
                    print(file['content'].rstrip('\n'))
    except HTTPError as exc:
        try:
            detail = json.load(exc)['error']['message']
        except (KeyError, TypeError, ValueError):
            detail = exc.reason
        print(f'HTTP {exc.code} {detail}', file=sys.stderr)
        return 1
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f'读取提示词指南失败（{type(exc).__name__}）', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

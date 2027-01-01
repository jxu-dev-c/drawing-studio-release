#!/usr/bin/env python3
"""Read one or more official prompt guides from Drawing Studio. Standard library only."""
import argparse
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def fetch(url, key):
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (DrawingStudio-CLI)'})
    request.add_unredirected_header('Authorization', 'Bearer ' + key)
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def main(argv=None):
    parser = argparse.ArgumentParser(description='按需读取官方提示词指南，无需安装 skill')
    parser.add_argument('guides', nargs='*', metavar='ID', help='一个或多个指南 ID，例如 krea2 moss-caption')
    parser.add_argument('--list', action='store_true', help='列出可用指南（默认）')
    parser.add_argument('--json', action='store_true', help='输出含来源和版本的 JSON')
    parser.add_argument('--base-url', default=os.environ.get('DRAWING_API') or os.environ.get('DRAWING_URL')
                        or 'http://127.0.0.1:8790', help='Drawing Studio 地址，默认读取 DRAWING_API 或 DRAWING_URL')
    args = parser.parse_args(argv)
    if args.list and args.guides:
        parser.error('--list 不接受指南 ID')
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
        if not args.guides:
            index = fetch(url, key)
            if args.json:
                print(json.dumps(index, ensure_ascii=False))
            else:
                for item in index['items']:
                    print(f"{item['id']}\t{item['model']}\t{item['usage']}")
            return 0
        docs = [fetch(url + '/' + ident, key) for ident in dict.fromkeys(args.guides)]
        if args.json:
            print(json.dumps(docs[0] if len(docs) == 1 else {'items': docs}, ensure_ascii=False))
        else:
            for doc in docs:
                print(f"{doc['repo']}@{doc['revision']}", file=sys.stderr)
                if doc['stale']:
                    print(f"{doc['id']} 正在使用上次缓存的版本。", file=sys.stderr)
                if len(docs) > 1:
                    print(f"\n# {doc['id']}\n")
                for i, file in enumerate(doc['files']):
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

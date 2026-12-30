"""Agent-facing discovery only. Catalog visibility never changes workflow execution."""
import json
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import urlencode

from pydantic import BaseModel, StrictStr, conint, constr

CATALOG_PATH = '/api/workflow-catalog'
DEFAULT_CONFIG = Path(__file__).with_suffix('.json')


Identifier = constr(strict=True, strip_whitespace=True, min_length=1)


class Entry(BaseModel, extra='forbid'):
    group: constr(strict=True, strip_whitespace=True, min_length=1, max_length=32)
    usage: StrictStr = ''
    keywords: StrictStr = ''


class Catalog(BaseModel, extra='forbid'):
    page_size: conint(strict=True, ge=1, le=50)
    featured: list[Identifier]
    hidden: list[Identifier]
    workflows: dict[Identifier, Entry]


def load_catalog(data_dir):
    """Read live overrides outside the release tree. Lists replace defaults, rules merge by ID."""
    config = json.loads(DEFAULT_CONFIG.read_text(encoding='utf-8'))
    try:
        local = (data_dir / DEFAULT_CONFIG.name).read_text(encoding='utf-8')
    except FileNotFoundError:
        return Catalog(**config)
    override = json.loads(local)
    if not isinstance(override, dict) or not isinstance(override.get('workflows', {}), dict):
        raise ValueError('Expected a catalog object with a workflows map')
    for key, fields in override.pop('workflows', {}).items():
        if not isinstance(fields, dict):
            raise ValueError('Expected workflow metadata')
        config['workflows'][key] = {**config['workflows'].get(key, {}), **fields}
    return Catalog(**{**config, **override})


def workflow_catalog(records, config, *, group='', q='', offset=None):
    """Search public labels and curated hints only, never graph contents or imported notes."""
    q = q.strip()
    group = group.strip()
    terms = q.casefold().split()
    counts = Counter()
    matches = []
    priority = {ident: index for index, ident in enumerate(dict.fromkeys(config.featured))}
    fallback = Entry(group='custom')
    patterns = [(key, value) for key, value in config.workflows.items() if '*' in key]
    for record in records:
        ident = record['id']
        if any(fnmatchcase(ident, pattern) for pattern in config.hidden):
            continue
        meta = config.workflows.get(ident)
        if meta is None:
            meta = next((rule for pattern, rule in patterns if fnmatchcase(ident, pattern)), fallback)
        counts[meta.group] += 1
        if group and meta.group != group:
            continue
        name = record.get('name')
        if not isinstance(name, str) or not name.strip():
            name = ident
        label = f'{ident} {name} {meta.group} {meta.usage} {meta.keywords}'.casefold()
        if not all(term in label for term in terms):
            continue
        item = {'id': ident, 'name': name, 'group': meta.group}
        if meta.usage:
            item['usage'] = meta.usage
        if record.get('requires_import'):
            item['requires_import'] = True
        matches.append(item)

    exact = q.casefold()
    matches.sort(key=lambda item: (item['id'].casefold() != exact,
                                   priority.get(item['id'], len(priority)), item['id']))
    start = offset or 0
    end = start + config.page_size
    landing = not group and not terms and offset is None
    if landing:
        # Never promote an unfeatured variant just because a featured ID is absent.
        # An explicit offset=0 browses the list even with an empty featured section.
        end = min(end, sum(item['id'] in priority for item in matches))
    result = {'items': matches[start:end], 'total': len(matches), 'next': None}
    if end < len(matches):
        params = {k: v for k, v in [('group', group), ('q', q)] if v}
        result['next'] = CATALOG_PATH + '?' + urlencode({**params, 'offset': end})
    if landing:
        result['groups'] = counts
        result['browse'] = CATALOG_PATH + '?group={group}'
        result['search'] = CATALOG_PATH + '?q={keywords}'
        result['detail'] = '/api/workflows/{id}'
    return result

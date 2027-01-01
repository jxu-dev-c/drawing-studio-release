"""Compile MOSS drafts in memory, following OpenMOSS's references/layout.md."""
import json
import math


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('草稿中存在重复的 JSON 字段')
    return obj


def _fields(obj, where, allowed):
    if not isinstance(obj, dict) or obj.keys() - allowed:
        raise ValueError(f'{where} 必须是 JSON 对象，且只能包含 {", ".join(sorted(allowed))}')


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{where} 必须是非空字符串')
    value.encode('utf-8')  # Reject unpaired surrogates before encoding the response.


def _description(obj, where, tags):
    _text(obj.get('caption'), f'{where}.caption')
    for key in (tags, 'palette'):
        values = obj.get(key, [])
        if not isinstance(values, list):
            raise ValueError(f'{where}.{key} 必须是字符串数组')
        for i, value in enumerate(values):
            _text(value, f'{where}.{key}[{i}]')


def _box(box, width, height, where):
    if (not isinstance(box, list) or len(box) != 4
            or any(type(n) not in (int, float) or not math.isfinite(n) for n in box)):
        raise ValueError(f'{where} 必须是四个有限数值 [x1,y1,x2,y2]')
    x1, y1, x2, y2 = box
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError(f'{where} 必须有正宽高且位于画布内')
    # Enclose fractional edges in pixels, then switch to a centered y,x coordinate system.
    left, top = (math.floor(round(n, 9)) for n in (x1, y1))
    right, bottom = (math.ceil(round(n, 9)) for n in (x2, y2))
    if left >= right or top >= bottom:
        raise ValueError(f'{where} 的范围过小')
    cx, cy = width // 2, height // 2
    return [top - cy, left - cx, bottom - cy, right - cx]


def compile_caption(raw):
    draft = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    _fields(draft, '草稿', {'caption'})
    _text(draft.get('caption'), 'caption')
    return {'prompt': draft['caption']}


def compile_layout(raw):
    draft = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    _fields(draft, '草稿', {'width', 'height', 'summary', 'items', 'bbox_format', 'bbox_coord_space'})
    for key in ('width', 'height'):
        size = draft.get(key)
        if type(size) is not int or size <= 0 or size % 16:
            raise ValueError(f'{key} 必须是 16 的正整数倍')
    width, height = draft['width'], draft['height']
    if draft.get('bbox_coord_space') != 'abs' or draft.get('bbox_format') != 'xyxy':
        raise ValueError('草稿需要 bbox_coord_space="abs" 和 bbox_format="xyxy"')
    summary = draft.get('summary')
    _fields(summary, 'summary', {'caption', 'meta', 'canvas', 'palette'})
    _description(summary, 'summary', 'meta')
    if 'canvas' in summary and summary['canvas'] not in ('single', 'multi_panel', 'collage'):
        raise ValueError('summary.canvas 必须是 single、multi_panel 或 collage')
    items = draft.get('items')
    if not isinstance(items, list) or not items:
        raise ValueError('items 必须是非空数组')
    for index, item in enumerate(items):
        where = f'items[{index}]'
        _fields(item, where, {'label', 'caption', 'bbox', 'text', 'tags', 'palette'})
        _description(item, where, 'tags')
        if item.get('label') not in ('object', 'character', 'text'):
            raise ValueError(f'{where}.label 必须是 object、character 或 text')
        if item['label'] == 'text' or 'text' in item:
            _text(item.get('text'), f'{where}.text')
        item['bbox'] = _box(item.get('bbox'), width, height, f'{where}.bbox')

    layout = {'summary': summary, 'items': items, 'bbox_coord_space': 'abs_centralized', 'bbox_format': 'yxyx'}
    return {'prompt': json.dumps(layout, ensure_ascii=False, separators=(',', ':'), allow_nan=False),
            'width': width, 'height': height}

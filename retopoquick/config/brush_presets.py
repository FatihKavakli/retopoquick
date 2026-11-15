# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''Brush presets of Sculpt and Relax: the option '<tool> presets' ([{'name', 'radius', 'strength',
'falloff'}]), a list the user grows, names and orders (the sidebar list: ui/presets.py).'''

from .options import options

TOOLS = {'Tweak': 'tweak', 'Relax': 'relax'}            # RQTool name -> option prefix
FIELDS = ('radius', 'strength', 'falloff')


def presets(tool): return list(options[f'{TOOLS[tool]} presets'])


def _write(tool, items): options[f'{TOOLS[tool]} presets'] = [dict(p) for p in items]


def current(tool):
    k = TOOLS[tool]
    return {f: options[f'{k} {f}'] for f in FIELDS}


def is_current(tool, p):
    c = current(tool)
    return all(abs(float(p.get(f, 0)) - float(c[f])) < 1e-6 for f in FIELDS)


def add(tool):
    items = presets(tool)
    names = {p['name'] for p in items}
    n = len(items) + 1
    while f'Preset {n}' in names: n += 1
    items.append({'name': f'Preset {n}', **current(tool)})
    _write(tool, items)
    return len(items) - 1


def remove(tool, i):
    items = presets(tool)
    if 0 <= i < len(items): del items[i]; _write(tool, items)


def save(tool, i):
    items = presets(tool)
    if 0 <= i < len(items): items[i] = {**items[i], **current(tool)}; _write(tool, items)


def apply(tool, i):
    items = presets(tool)
    if not 0 <= i < len(items): return
    k = TOOLS[tool]
    options[f'{k} radius'] = int(items[i]['radius'])
    options[f'{k} strength'] = float(items[i]['strength'])
    options[f'{k} falloff'] = float(items[i]['falloff'])


def move(tool, i, d):
    items = presets(tool)
    j = i + d
    if 0 <= i < len(items) and 0 <= j < len(items):
        items[i], items[j] = items[j], items[i]; _write(tool, items)
        return j
    return i


def rename(tool, i, name):
    items = presets(tool)
    name = name.strip()
    if 0 <= i < len(items) and name: items[i] = {**items[i], 'name': name}; _write(tool, items)


def reset_brush(tool):
    k = TOOLS[tool]
    options.reset(keys={f'{k} {f}' for f in FIELDS})

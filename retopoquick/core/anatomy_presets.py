# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''The user's topology presets of the Anatomy tool: one JSON file each (geometry/anatomy_preset.py) in a folder of
Blender's user data, so an update of the add-on keeps them and a copied file is a shared preset.'''

import json
import os
import re
import time

import bpy

from ..geometry import anatomy_preset

FOLDER = 'RetopoQuick_anatomy'
MAX_BYTES = 8_000_000
FRESH = 0.25                            # seconds before a file is looked at again: one redraw asks over a hundred times
UNSAFE = r'[\x00-\x1f<>:"/\\|?*]'          # what the name of a file cannot have
RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'{d}{i}' for d in ('COM', 'LPT') for i in range(1, 10))}

_shapes = {}                            # name -> (time to look again, stamp of the file, Shape or the text of its problem)
_renamed = {}                           # old name -> new name, for a widget an undo brings back


def folder():
    '''The folder of the presets, made when it is missing.'''
    path = bpy.utils.user_resource('DATAFILES', path=FOLDER, create=True)
    if not path: raise OSError('the folder of the presets cannot be made')
    return path


def _path(name):
    '''The file of a preset; OSError for a name that would lead out of the folder (a .blend file can have any).'''
    if re.search(UNSAFE, name): raise OSError(f'{name!r} is not a name of a preset')
    return os.path.join(folder(), f'{name}.json')


def clean(name):
    '''The name as a file can have it, or an empty text.'''
    name = re.sub(UNSAFE, '', name)[:anatomy_preset.MAX_NAME].strip(' .')
    return f'{name}_' if name.split('.')[0].upper() in RESERVED else name


def names():
    '''The names of all files, in order.'''
    try: files = os.listdir(folder())
    except OSError: return []
    return sorted((f[:-5] for f in files if f.lower().endswith('.json')), key=str.lower)


def _load(name):
    '''The Shape in a file, or the text that says why there is none.'''
    now, (until, was, out) = time.monotonic(), _shapes.get(name, (0, None, ''))
    if now < until: return out
    try:
        stat = os.stat(_path(name))
        stamp = stat.st_mtime_ns, stat.st_size
        if stamp != was:
            if stat.st_size > MAX_BYTES: raise ValueError('the file is too large')
            with open(_path(name), encoding='utf-8') as f: out = anatomy_preset.read(json.load(f))
    except OSError: stamp, out = None, 'the file cannot be opened'
    except anatomy_preset.PresetError as x: out = str(x)
    except (ValueError, RecursionError): out = 'the file cannot be read'
    _shapes[name] = now + FRESH, stamp, out
    return out


def get(name):
    '''The Shape of a preset, or None.'''
    out = _load(name)
    return None if isinstance(out, str) else out


def current(name):
    '''The name a preset has now, after it was renamed in this session.'''
    while name in _renamed and get(name) is None: name = _renamed[name]
    return name


def problem(name):
    '''Why a preset cannot be used, or an empty text.'''
    out = _load(name)
    return out if isinstance(out, str) else ''


def usable():
    '''The names of the presets that can be used.'''
    return [n for n in names() if get(n) is not None]


def free(name):
    '''The name, with a number when a preset has it already.'''
    name = clean(name) or 'Preset'
    taken, out, n = {x.lower() for x in names()}, name, 2
    while out.lower() in taken: out, n = f'{name} {n}', n + 1
    return out


def save(name, shape):
    '''Writes a preset; a failure leaves the old file as it was.'''
    path = _path(name)
    try:
        with open(path + '.tmp', 'w', encoding='utf-8') as f: json.dump(shape.data(), f)
        os.replace(path + '.tmp', path)
    finally:
        if os.path.exists(path + '.tmp'): os.remove(path + '.tmp')
    _shapes.pop(name, None)
    _renamed.pop(name, None)


def add(name, shape):
    '''Writes a new preset and returns the name it got.'''
    name = free(name)
    save(name, shape)
    return name


def remove(name):
    '''Deletes the file of a preset.'''
    os.remove(_path(name))
    _shapes.pop(name, None)


def rename(name, new):
    '''Gives a preset another name and returns the name it got.'''
    new = clean(new)
    if not new or new == name: return name
    if new.lower() != name.lower() or os.path.exists(_path(new)) and not os.path.samefile(_path(name), _path(new)): new = free(new)
    os.rename(_path(name), _path(new))
    for n in (name, new): _shapes.pop(n, None)
    _renamed.pop(new, None)
    _renamed[name] = new
    return new

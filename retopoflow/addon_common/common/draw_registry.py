'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.
'''

'''
One registry for every viewport draw handler and redraw timer the add-on installs.

- Each handler/timer belongs to an owner (a modal session). `remove_owner(owner)` removes all of
  them, every removal isolated, so one failure cannot leave the others installed.
- `remove_all()` is called when the add-on is unregistered: nothing the add-on drew survives a
  shutdown, even if a session never got to clean up.
- `GPUStateGuard` restores the GPU state Blender's own drawing expects (depth test, depth
  write, blending, line width, point size, face culling) after a callback, whatever it changed.

bpy / gpu are looked up when used (attribute access at call time), so code that wraps
`draw_handler_add` (tests counting handlers) still sees every call.
'''

import itertools

_LIVE = {}          # token -> dict(kind, owner, ...)
_tokens = itertools.count(1)


def add_draw_handler(owner, space, fn, args, region_type, draw_type):
    '''space.draw_handler_add(...) recorded under `owner`. Returns a token.'''
    handle = space.draw_handler_add(fn, args, region_type, draw_type)
    token = next(_tokens)
    _LIVE[token] = dict(kind='draw', owner=owner, space=space, handle=handle,
                        region_type=region_type, draw_type=draw_type)
    return token


def add_timer(owner, fn, first_interval):
    '''bpy.app.timers.register(fn, ...) recorded under `owner`. Returns a token.'''
    import bpy
    bpy.app.timers.register(fn, first_interval=first_interval)
    token = next(_tokens)
    _LIVE[token] = dict(kind='timer', owner=owner, fn=fn)
    return token


def _remove_entry(entry):
    if entry['kind'] == 'draw':
        entry['space'].draw_handler_remove(entry['handle'], entry['region_type'])
    else:
        import bpy
        if bpy.app.timers.is_registered(entry['fn']):
            bpy.app.timers.unregister(entry['fn'])


def remove(token):
    '''Remove one handler/timer. Returns None, or the error message if removal failed.'''
    entry = _LIVE.pop(token, None)
    if entry is None:
        return None
    try:
        _remove_entry(entry)
    except Exception as e:
        return f'{type(e).__name__}: {e}'
    return None


def forget_timer(token):
    '''A timer that finished by itself (returned None) is no longer registered.'''
    entry = _LIVE.get(token)
    if entry and entry['kind'] == 'timer':
        del _LIVE[token]


def remove_owner(owner, *, kind=None):
    '''Remove everything `owner` installed (optionally only 'draw' or 'timer'). Returns failures.'''
    failures = {}
    for token in [t for t, e in _LIVE.items() if e['owner'] is owner and (kind is None or e['kind'] == kind)]:
        err = remove(token)
        if err:
            failures[token] = err
    return failures


def remove_all():
    '''Remove every handler and timer of the add-on (unregister / shutdown). Returns failures.'''
    failures = {}
    for token in list(_LIVE):
        err = remove(token)
        if err:
            failures[token] = err
    return failures


def live(owner=None, kind=None):
    '''Number of installed handlers/timers (of one owner / kind).'''
    return sum(1 for e in _LIVE.values()
               if (owner is None or e['owner'] is owner) and (kind is None or e['kind'] == kind))


def describe(owner=None):
    return [(e['kind'], e.get('draw_type') or getattr(e.get('fn'), '__name__', '?'))
            for e in _LIVE.values() if owner is None or e['owner'] is owner]


class GPUStateGuard:
    '''
    with GPUStateGuard(): draw()
    restores depth test, depth mask, blend mode and line width to what they were, and point size
    and face culling to Blender's defaults (gpu.state has no getters for those two).
    '''

    def __enter__(self):
        import gpu
        st = gpu.state
        try:
            self._saved = (st.depth_test_get(), st.depth_mask_get(), st.blend_get(), st.line_width_get())
        except Exception:
            self._saved = None              # no GPU context (background mode)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._saved is None:
            return False
        import gpu
        st = gpu.state
        depth_test, depth_mask, blend, line_width = self._saved
        st.depth_test_set(depth_test)
        st.depth_mask_set(depth_mask)
        st.blend_set(blend)
        st.line_width_set(line_width)
        st.point_size_set(1.0)
        st.face_culling_set('NONE')
        return False

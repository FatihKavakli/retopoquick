'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore
Modified for RetopoQuick by Fatih Kavaklı, 2026 (see README.md, Attribution).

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
The guide curves of a retopo object, stored on it and following Blender's undo.

The curves are JSON in an object property. Edit Mode undo restores the edit mesh only, not object
properties, so every write also names one custom data layer after its revision: undo and redo bring
that name back, and `on_undo` puts the matching JSON into the property again. The layer sits on the
face corners because adding a vertex layer would invalidate every BMVert held elsewhere.
'''

import random

import bmesh
import bpy

from ..geometry.guide_curve import GuideError, GuideSet, loads

KEY = 'retopoquick_guides'
LAYER = '.rq_guide_'
KEEP = 512

# revision -> JSON of this session's writes, and object name -> JSON from before its first layer
_revisions = {}
_base = {}


def text(ob):
    '''The stored JSON of the object ('' without guides).'''
    v = ob.get(KEY, '')
    return v if isinstance(v, str) else ''


def read(ob):
    '''(GuideSet, error text or None) of the object; damaged data gives an empty set.'''
    t = text(ob)
    if not t: return GuideSet(), None
    try:
        return loads(t), None
    except GuideError as e:
        return GuideSet(), str(e)


def _layer_names(bm):
    '''Names of the revision layers in the mesh.'''
    return [k for k in bm.loops.layers.int.keys() if k.startswith(LAYER)]


def _revision_in(bm):
    '''The revision the mesh carries, or None.'''
    for k in _layer_names(bm):
        if k[len(LAYER):].isdigit(): return int(k[len(LAYER):])
    return None


def write(ob, bm, guides):
    '''Stores the guides as a new revision, in the object and in its edit mesh.'''
    before, current = text(ob), _revision_in(bm)
    if current is None: _base[ob.name] = before
    else: _revisions.setdefault(current, before)
    guides.revision = random.getrandbits(31) or 1
    t = guides.dumps()
    _revisions[guides.revision] = t
    while len(_revisions) > KEEP: del _revisions[next(iter(_revisions))]
    layers = bm.loops.layers.int
    for k in _layer_names(bm): layers.remove(layers[k])
    layers.new(f'{LAYER}{guides.revision}')
    ob[KEY] = t
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)


def on_undo():
    '''After Blender's undo or redo: the property follows the revision the edit mesh now carries.'''
    for ob in bpy.context.view_layer.objects:
        if ob.type != 'MESH' or ob.mode != 'EDIT': continue
        now, current = text(ob), _revision_in(bmesh.from_edit_mesh(ob.data))
        if current is not None: t = _revisions.get(current, now)
        elif any(now == v for v in _revisions.values()): t = _base.get(ob.name, now)
        else: t = now
        if t == now: continue
        if t: ob[KEY] = t
        else: del ob[KEY]

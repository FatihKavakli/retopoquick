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
Tool states of a retopo object (guide curves, anatomy widget), stored on it and following Blender's undo.

A state is JSON in an object property. Edit Mode undo restores the edit mesh only, not object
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


class Store:
    '''One JSON property `key` whose revisions are layers named `layer` + number.'''

    def __init__(self, key, layer):
        self.key, self.layer = key, layer
        self.revisions = {}             # revision -> JSON of this session's writes
        self.base = {}                  # object name -> JSON from before its first layer

    def text(self, ob):
        '''The stored JSON of the object ('' without any).'''
        v = ob.get(self.key, '')
        return v if isinstance(v, str) else ''

    def _put(self, ob, t):
        '''Sets the property, or removes it for ''.'''
        if t: ob[self.key] = t
        elif self.key in ob: del ob[self.key]

    def _names(self, bm):
        '''Names of the revision layers in the mesh.'''
        return [k for k in bm.loops.layers.int.keys() if k.startswith(self.layer)]

    def _revision_in(self, bm):
        '''The revision the mesh carries, or None.'''
        for k in self._names(bm):
            if k[len(self.layer):].isdigit(): return int(k[len(self.layer):])
        return None

    def write(self, ob, bm, t, revision=None):
        '''Stores the JSON under a new revision, in the object and in its edit mesh; returns the revision.'''
        revision = revision or new_revision()
        before, current = self.text(ob), self._revision_in(bm)
        if current is None: self.base[ob.name] = before
        else: self.revisions.setdefault(current, before)
        self.revisions[revision] = t
        while len(self.revisions) > KEEP: del self.revisions[next(iter(self.revisions))]
        layers = bm.loops.layers.int
        for k in self._names(bm): layers.remove(layers[k])
        layers.new(f'{self.layer}{revision}')
        self._put(ob, t)
        bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
        return revision

    def on_undo(self, ob):
        '''The property follows the revision the edit mesh now carries.'''
        now, current = self.text(ob), self._revision_in(bmesh.from_edit_mesh(ob.data))
        if current is not None: t = self.revisions.get(current, now)
        elif any(now == v for v in self.revisions.values()): t = self.base.get(ob.name, now)
        else: t = now
        if t != now: self._put(ob, t)


GUIDES = Store(KEY, LAYER)
ANATOMY = Store('retopoquick_anatomy', '.rq_anatomy_')


def new_revision():
    '''A number no other write has.'''
    return random.getrandbits(31) or 1


def text(ob):
    '''The stored guide curve JSON of the object ('' without guides).'''
    return GUIDES.text(ob)


def read(ob):
    '''(GuideSet, error text or None) of the object; damaged data gives an empty set.'''
    t = text(ob)
    if not t: return GuideSet(), None
    try:
        return loads(t), None
    except GuideError as e:
        return GuideSet(), str(e)


def write(ob, bm, guides):
    '''Stores the guides as a new revision, in the object and in its edit mesh.'''
    guides.revision = new_revision()
    GUIDES.write(ob, bm, guides.dumps(), guides.revision)


def on_undo():
    '''After Blender's undo or redo: every stored state follows the edit meshes.'''
    for ob in bpy.context.view_layer.objects:
        if ob.type != 'MESH' or ob.mode != 'EDIT': continue
        for store in (GUIDES, ANATOMY): store.on_undo(ob)

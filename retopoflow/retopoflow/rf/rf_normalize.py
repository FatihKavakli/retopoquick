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

import os
import bpy
import json
import time
import functools
from datetime import datetime
from itertools import chain
from mathutils import Matrix, Vector
from bpy_extras.object_utils import object_data_add

from .rf_blender_objects import RetopoFlow_Blender_Objects
from ...config.options import sessionoptions, options

from ...addon_common.cookiecutter.cookiecutter_blender import CookieCutter_Blender
from ...addon_common.common.globals import Globals
from ...addon_common.common.decorators import blender_version_wrapper
from ...addon_common.common.blender import set_object_selection, set_active_object, get_active_object, get_view3d_space
from ...addon_common.common.blender import toggle_screen_header, toggle_screen_toolbar, toggle_screen_properties, toggle_screen_lastop
from ...addon_common.common.maths import BBox, XForm, Point
from ...addon_common.common.debug import dprint

class RetopoFlow_Normalize:
    '''
    allows RetopoQuick to work with normalized lengths
    '''

    def update_view_sessionoptions(self, context):
        space = get_view3d_space(context)
        r3d = space.region_3d
        normalize_opts = sessionoptions['normalize']
        fac = normalize_opts['view scaling factor']
        view_opts = normalize_opts['view']
        view_opts['distance'] = r3d.view_distance / fac
        view_opts['location'] = list(r3d.view_location / fac)

    @CookieCutter_Blender.blender_change_callback
    def blenderui_change_callback(self, storage):
        sessionoptions['blender'] = dict(storage)



    @staticmethod
    def _normalize_set(
        *,
        factor=None,                            # ignored if None or <= 0
        context=None, space=None,
        restore_all=False,
        keep_view=False,                        # with restore_all: do not touch view and clip
        view='SCALE',                           # {'SCALE', 'OVERRIDE', 'RESTORE', 'IGNORE'}
        view_distance=None, view_location=None, # ignored if view != 'OVERRIDE'
        clip='SCALE',                           # {'SCALE', 'OVERRIDE', 'RESTORE', 'IGNORE'}
        clip_start=None, clip_end=None,         # ignored if clip != 'OVERRIDE'
        mesh='SCALE',                           # {'SCALE', 'RESTORE', 'IGNORE'}
    ):
        assert context or space, f'Must specify either context or space'
        if restore_all:
            view = clip = mesh = 'RESTORE'
            factor = 1.0
            if keep_view: view = clip = 'IGNORE'
        if not space and not keep_view: space = get_view3d_space(context)
        if space is not None:
            assert space.type == 'VIEW_3D', f"space.type must be 'VIEW_3D', not '{space.type}'"
        r3d = space.region_3d if space is not None else None

        normalize_opts = sessionoptions['normalize']

        rf_target = RetopoFlow_Blender_Objects.get_target()

        sessionoptions['retopoflow']['target'] = rf_target.name
        print(f'RetopoQuick: scaling to {factor=}, {view=}, {clip=}, {mesh=}')

        # scale view
        orig_view = normalize_opts['view']
        if view in {'SCALE', 'RESTORE'}:
            fac = factor if view == 'SCALE' else 1.0
            if fac and fac > 0.0:
                r3d.view_distance = orig_view['distance'] * fac
                r3d.view_location = Vector(orig_view['location']) * fac
            normalize_opts['view scaling factor'] = fac
        elif view == 'OVERRIDE':
            if view_distance is not None: r3d.view_distance = view_distance
            if view_location is not None: r3d.view_location = view_location
        elif view == 'IGNORE':
            pass
        else:
            assert False, f'unexpected view ({view})'

        # scale clip start and end
        orig_clip = normalize_opts['clip distances']
        if clip in {'SCALE', 'RESTORE'}:
            fac = (factor if clip == 'SCALE' else 1.0) or 0.0
            if fac > 0.0:
                space.clip_start = orig_clip['start'] * fac
                space.clip_end   = orig_clip['end']   * fac
        elif clip == 'OVERRIDE':
            if clip_start is not None: space.clip_start = clip_start
            if clip_end   is not None: space.clip_end   = clip_end
        elif clip == 'IGNORE':
            pass
        else:
            assert False, f'unexpected clip ({clip})'

        # scale meshes
        if mesh in {'SCALE', 'RESTORE'}:
            fac = (factor if mesh == 'SCALE' else 1.0) or 0.0
            if fac > 0.0:
                prev_factor = normalize_opts['mesh scaling factor']
                sources = RetopoFlow_Blender_Objects.get_sources()
                targets = [rf_target]

                mesh_matrices = normalize_opts.get('mesh matrices', None)
                if mesh == 'RESTORE' and mesh_matrices:
                    # restore the exact original world matrices (parents before children, so a
                    # child is not moved again by its parent afterwards)
                    RetopoFlow_Normalize._restore_matrices(mesh_matrices)
                elif mesh == 'RESTORE':
                    # legacy session data (no stored matrices): restore original scales from ratios
                    mesh_scales = normalize_opts.get('mesh scales', {})
                    for obj in chain(sources, targets):
                        if not obj:
                            continue
                        if obj.name not in mesh_scales:
                            continue
                        before_scale = obj.scale.copy()
                        orig_scale = mesh_scales[obj.name]
                        # Calculate the scale_ratio needed to restore original scale.
                        if all(s != 0 for s in before_scale):
                            # Average per-axis ratios for uniform scaling.
                            ratios = [orig_scale[i] / before_scale[i] for i in range(3)]
                            scale_ratio = sum(ratios) / 3.0
                        else:
                            # If any axis is zero, use 1.0 to avoid division by zero.
                            scale_ratio = 1.0
                        M = Matrix.Scale(scale_ratio, 4)
                        armature = next((mod.object for mod in obj.modifiers if mod.type == 'ARMATURE'), None)
                        if not armature:
                            obj.matrix_world = M @ obj.matrix_world
                        else:
                            print(f'  {obj.name} has an armature modifier with object {armature.name}')
                            obj.matrix_world = M @ obj.matrix_world
                        print(f'  {obj.name} scale from: {before_scale} to: {obj.scale} (target: {orig_scale})')
                else:
                    # Scale to unit box
                    scale_ratio = fac / prev_factor
                    M = Matrix.Scale(scale_ratio, 4)
                    # objects whose parent is also scaled inherit the change; scaling them too
                    # used to scale them twice
                    for obj in RetopoFlow_Normalize._top_level_objects(chain(sources, targets)):
                        if not obj: continue
                        before_scale = obj.scale.copy()
                        armature = next((mod.object for mod in obj.modifiers if mod.type == 'ARMATURE'), None)
                        if not armature:
                            obj.matrix_world = M @ obj.matrix_world
                        else:
                            print(f'  {obj.name} has an armature modifier with object {armature.name}')
                            obj.matrix_world = M @ obj.matrix_world
                        print(f'  {obj.name} scale from: {before_scale} to: {obj.scale}')
                normalize_opts['mesh scaling factor'] = fac
        elif mesh == 'IGNORE':
            pass
        else:
            assert False, f'unexpected mesh ({mesh})'

    @staticmethod
    def _top_level_objects(objs):
        objs = [o for o in objs if o]
        scaled = set(objs)
        def has_scaled_ancestor(o):
            p = o.parent
            while p is not None:
                if p in scaled: return True
                p = p.parent
            return False
        return sorted((o for o in scaled if not has_scaled_ancestor(o)), key=lambda o: o.name)

    @staticmethod
    def _store_matrices(objs):
        return {o.name: [x for row in o.matrix_world for x in row] for o in objs if o}

    @staticmethod
    def _restore_matrices(mesh_matrices):
        def depth(o):
            d = 0
            while o.parent is not None: o, d = o.parent, d + 1
            return d
        objs = [(bpy.data.objects.get(name), m) for name, m in mesh_matrices.items()]
        objs = [(o, m) for (o, m) in objs if o is not None]       # deleted objects are skipped
        for obj, m in sorted(objs, key=lambda om: depth(om[0])):
            obj.matrix_world = Matrix([m[0:4], m[4:8], m[8:12], m[12:16]])

    @property
    def unit_scaling_factor(self):
        normalize_opts = sessionoptions['normalize']
        return normalize_opts['unit scaling factor']

    @staticmethod
    def end_normalize(context):
        print('RetopoQuick: unscaling from unit box')
        # the view and clip distances belong to the session's 3D View; if it was closed, only
        # object scales are restored (RF3 'restored' the view of whichever 3D View remained)
        from ...addon_common.common.blender import BlenderSettings
        try:
            space = BlenderSettings._space()
        except (LookupError, StopIteration):
            space = None
        if space is not None:
            RetopoFlow_Normalize._normalize_set(space=space, restore_all=True)
        else:
            print('RetopoQuick: the 3D View of the session is closed; view and clip distances are not restored')
            RetopoFlow_Normalize._normalize_set(context=context, restore_all=True, keep_view=True)

    def start_normalize(self):
        print('RetopoQuick: scaling to unit box')
        self._normalize_set(
            factor=self.unit_scaling_factor,
            space=self.context.space_data,
            clip='OVERRIDE' if options['clip override'] else 'SCALE',
            clip_start=options['clip start override'],
            clip_end=options['clip end override'],
        )
        self.scene_scale_set(1.0)

    def init_normalize(self):
        '''
        initializes normalize functions
        call only once!
        '''

        self.blender_change_init(sessionoptions['blender'])
        normalize_opts = sessionoptions['normalize']

        space = self.context.space_data
        assert space.type == 'VIEW_3D', f"space.type must be 'VIEW_3D', not '{space.type}'"
        r3d = space.region_3d

        # store original clip distances
        print(f'RetopoQuick: storing clip distances: {space.clip_start} {space.clip_end}')
        normalize_opts['clip distances'] = {
            'start': space.clip_start,
            'end':   space.clip_end,
        }

        # store original view
        print(f'RetopoQuick: storing view: {r3d.view_location} {r3d.view_distance}')
        normalize_opts['view'] = {
            'distance': r3d.view_distance,
            # a copy: r3d.view_location is a live reference to the 3D View's data, so storing
            # it directly made the "original" change when the view was scaled, and the view was
            # not restored if the session ended before the first view update (e.g. start-up error)
            'location': list(r3d.view_location),
        }

        # store original mesh scales
        print('RetopoQuick: storing original mesh scales')
        sources = RetopoFlow_Blender_Objects.get_sources()
        rf_target = RetopoFlow_Blender_Objects.get_target()
        mesh_scales = {}
        for obj in chain(sources, [rf_target] if rf_target else []):
            if obj:
                mesh_scales[obj.name] = obj.scale.copy()
                print(f'  {obj.name}: {obj.scale}')
        normalize_opts['mesh scales'] = mesh_scales
        # written through SessionOptions so it is saved in the .blend for crash recovery
        sessionoptions['normalize', 'mesh matrices'] = self._store_matrices(chain(sources, [rf_target] if rf_target else []))

        print('RetopoQuick: computing unit scaling factor')
        normalize_opts['unit scaling factor'] = self._compute_unit_scaling_factor()
        print(f'  Unit scaling factor: {self.unit_scaling_factor}')

        self.start_normalize()


    @staticmethod
    def _compute_unit_scaling_factor():
        def get_source_bbox(s):
            verts = [s.matrix_world @ Vector((v[0], v[1], v[2], 1)) for v in s.bound_box]
            verts = [(v[0] / v[3], v[1] / v[3], v[2] / v[3]) for v in verts]
            return BBox(from_coords=verts)
        sources = RetopoFlow_Blender_Objects.get_sources()
        if not sources: return 1.0
        bbox = BBox.merge( get_source_bbox(s) for s in sources )
        max_length = bbox.get_max_dimension()
        scene_scale = 1.0 # bpy.context.scene.unit_settings.scale_length
        magic_scale = 10.0  # to make the unit box manageable
        return (scene_scale * magic_scale) / max_length









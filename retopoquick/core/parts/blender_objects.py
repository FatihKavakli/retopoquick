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
from datetime import datetime
from mathutils import Matrix

from ...config.options import (
    options,
    datablock_names,
    product_info,
)

from ...lib.globals import Globals
from ...lib.decorators import blender_version_wrapper
from ...lib.blender import (
    set_object_selection,
    get_active_object, set_active_object,
    toggle_screen_header,
    toggle_screen_toolbar,
    toggle_screen_properties,
    toggle_screen_lastop,
)
from ...lib.blender_preferences import get_preferences
from ...lib.maths import BBox
from ...geometry.source_query import SourceFilter, is_source_candidate
from ...lib.debug import dprint

class RQContext_Blender_Objects:
    @staticmethod
    def is_valid_source(o, *, test_poly_count=True, context=None, ignore_unused_mark=False):
        if not o: return False
        context = context or bpy.context
        mark = RQContext_Blender_Objects.get_sources_target_mark(o)
        # Fix 1647: 'ignore_unused_mark' – ignore leftover "unused" mark in RetopoFlow custom prop
        # when starting/polling (valid sources may retain it due to prior RF errors).
        if ignore_unused_mark and mark == 'unused':
            mark = None
        if mark is not None: return mark == 'source'
        if type(o) is not bpy.types.Object: return False
        # shared source rules (source_query): visible in the view layer, not being edited,
        # mesh with faces; RetopoFlow 3 draws sources as BMeshes, so meshes only
        if type(o.data) is not bpy.types.Mesh: return False
        if o == context.edit_object: return False
        if test_poly_count and not o.data.polygons: return False
        if not is_source_candidate(o, view_layer=context.view_layer, mesh_only=True,
                                   exclude=[context.edit_object] if context.edit_object else []):
            return False
        # a target made with Add > Mesh > RetopoQuick knows its source: only that object, while it is usable
        assigned = RQContext_Blender_Objects.assigned_source(context)
        if assigned is not None: return o == assigned
        return RQContext_Blender_Objects.source_filter().accepts(o, context.view_layer)

    @staticmethod
    def assigned_source(context=None):
        '''The source object stored on the edited target (Object.retopoquick_source), if it can still
        be a source (in the view layer, visible, a mesh with faces); else None: the normal rules apply.'''
        context = context or bpy.context
        tgt = context.edit_object
        src = getattr(tgt, 'retopoquick_source', None) if tgt else None
        if src is None or src == tgt or type(src.data) is not bpy.types.Mesh or not src.data.polygons: return None
        if not is_source_candidate(src, view_layer=context.view_layer, mesh_only=True, exclude=[tgt]): return None
        return src

    @staticmethod
    def source_filter():
        '''User's source filter (Options > Sources): all / object / collection / selected / selectable.'''
        return SourceFilter(options['source filter mode'], options['source filter name'])

    @staticmethod
    def is_valid_target(o, *, ignore_edit_mode=False, context=None):
        if not o: return False
        context = context or bpy.context
        mark = RQContext_Blender_Objects.get_sources_target_mark(o)
        if mark is not None: return mark == 'target'
        # if o != get_active_object(): return False
        if not ignore_edit_mode and o != context.edit_object: return False
        if not o.visible_get(): return False
        if type(o) is not bpy.types.Object: return False
        if type(o.data) is not bpy.types.Mesh: return False
        return True

    @staticmethod
    def get_sources_target_mark(obj):
        if 'RetopoQuick' not in obj: return None
        return obj['RetopoQuick']

    @staticmethod
    def get_sources(*, ignore_active=False, ignore_unused_mark=False):
        is_valid = RQContext_Blender_Objects.is_valid_source
        active = bpy.context.active_object
        is_ignored = lambda o: (ignore_active and o == active)
        return [ o for o in bpy.data.objects if is_valid(o, ignore_unused_mark=ignore_unused_mark) and not is_ignored(o) ]

    @staticmethod
    def get_target():
        is_valid = RQContext_Blender_Objects.is_valid_target
        return next(( o for o in bpy.data.objects if is_valid(o) ), None)


    ####################################################
    # methods for rotating about selection

    @staticmethod
    def end_rotate_about_active(*, reset_active=True):
        # IMPORTANT: changes here should also go in rf_blender_save.backup_recover()
        name = datablock_names['rotate object']
        if name not in bpy.data.objects: return
        is_active = (bpy.context.view_layer.objects.active == bpy.data.objects[name])
        # delete rotate object
        bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)
        if is_active and reset_active:
            bpy.context.view_layer.objects.active = RQContext_Blender_Objects.get_target()




'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore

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

import gc
import os
import sys
import json
import time
import shutil
import inspect
from datetime import datetime
import contextlib


import urllib.request

import bpy

from ...addon_common.cookiecutter.cookiecutter import CookieCutter
from ...addon_common.common.boundvar import BoundVar, BoundBool, BoundFloat, BoundString, BoundInt
from ...addon_common.common.utils import delay_exec, run_isolated
from ...addon_common.common.globals import Globals
from ...addon_common.common.blender import get_path_from_addon_root, tag_redraw_all
from ...addon_common.common.blender_preferences import get_preferences
from ...addon_common.common.ui_core import UI_Element
from ...addon_common.common.ui_styling import load_defaultstylings
from ...addon_common.common.profiler import profiler

from ...config.options import (
    options, themes, visualization,
    retopoflow_urls, retopoflow_product,   # these are needed for UI
    build_platform,
    platform_system, platform_node, platform_release, platform_version, platform_machine, platform_processor,
)


class RetopoFlow_UI:
    @CookieCutter.Exception_Callback
    def handle_exception(self, e):
        print(f'RF_UI.handle_exception: {e}')
        if False:
            for entry in inspect.stack():
                print(f'  {entry}')
        message,h = Globals.debugger.get_exception_info_and_hash()
        message = '\n'.join(f'- {l}' for l in message.splitlines())
        # a running tool operation is undone before the tool is reset (the reset would end it
        # without restoring the mesh); undo_rollback_failed_action is idempotent per event
        try:
            self.undo_rollback_failed_action(e)
        except Exception as e2:
            print(f'RetopoQuick: rolling back the failed action failed: {e2}')
        self.alert_user(title=self.rftool.label if self.rftool else None, message=message, level='exception', msghash=h)
        self.rftool._reset()


    #################################
    # pie menu

    def setup_pie_menu(self):
        path_pie_menu_html = get_path_from_addon_root('retopoflow', 'html', 'pie_menu.html')
        self.ui_pie_menu = UI_Element.fromHTMLFile(path_pie_menu_html)[0]
        self.ui_pie_menu.can_hover = False
        self.document.body.append_child(self.ui_pie_menu)

    def show_pie_menu(self, options, fn_callback, highlighted=None, release=None, always_callback=False, rotate=0):
        if len(options) == 0: return
        self.pie_menu_rotation = rotate - 90
        self.pie_menu_callback = fn_callback
        self.pie_menu_options = list(options)
        self.pie_menu_highlighted = highlighted
        self.pie_menu_release = release or 'pie menu'
        self.pie_menu_always_callback = always_callback
        self.fsm.force_set_state('pie menu')


    #################################
    # ui

    def blender_ui_set(self, scale_to_unit_box=True, add_rotate=True, hide_target=True):
        # print('RetopoFlow: blender_ui_set', 'scale_to_unit_box='+str(scale_to_unit_box), 'add_rotate='+str(add_rotate))
        if not options['edit mesh session']: bpy.ops.object.mode_set(mode='OBJECT')   # (3a: the target stays in Edit Mode)
        if scale_to_unit_box:
            self.start_normalize()
            self.scene_scale_set(1.0)
        self.viewaa_simplify()

        if self.shading_type_get() in {'WIREFRAME', 'RENDERED'}:
            self.shading_type_set('SOLID')

        self.gizmo_hide()

        # (Blender's toolbar, sidebar and header stay: the RetopoQuick settings are in Properties / the sidebar)
        if options['hide overlays']:
            self.overlays_hide()
        self.blender_shading_update()
        self.quadview_hide()
        self.header_text_set('RetopoQuick')
        self.statusbar_text_set('')
        if add_rotate: self.setup_rotate_about_active()
        if hide_target: self.hide_target()

    def blender_shading_update(self):
        if options['override shading'] == 'off':
            self.shading_restore()
            return

        # common optimizations
        self.shading_type_set(options['shading view'])
        self.shading_backface_set(options['shading backface culling'])
        self.shading_shadows_set(options['shading shadows'])
        self.shading_xray_set(options['shading xray'])
        self.shading_cavity_set(options['shading cavity'])
        self.shading_outline_set(options['shading outline'])

        # theme-based optimizations
        matcap = None
        if options['override shading'] == 'light':
            self.shading_color_set(options['shading color light'])
            self.shading_colortype_set(options['shading colortype'])
            matcap = options['shading matcap light']
        elif options['override shading'] == 'dark':
            self.shading_color_set(options['shading color dark'])
            self.shading_colortype_set(options['shading colortype'])
            matcap = options['shading matcap dark']
        if matcap:
            if matcap not in bpy.context.preferences.studio_lights:
                path_rf_matcap = os.path.join(get_path_from_addon_root('matcaps'), matcap)
                print(f'RetopoQuick: Loading maptcap {matcap} {path_rf_matcap}')
                ret = bpy.context.preferences.studio_lights.load(path_rf_matcap, 'MATCAP')
                if not ret: matcap = None
            if matcap:
                self.shading_light_set(options['shading light'])
                self.shading_matcap_set(matcap)

    def blender_ui_reset(self, *, ignore_panels=False):
        # IMPORTANT: changes here should also go in rf_blender_save.backup_recover()
        # every step runs even if an earlier one fails (missing object, closed area, ...)
        ignore = set(self.EDIT_MODE_KEYS) | ({'panels'} if ignore_panels else set())
        def restore_edit_mode_keys():
            for key in self.EDIT_MODE_KEYS:
                self._storerestore.restore(key)
        return run_isolated('RetopoQuick: restoring Blender state', [
            ('rotate object',      self.end_rotate_about_active),
            ('target visibility',  self.teardown_target),
            ('object scales',      lambda: self.end_normalize(self.context)),
            ('blender settings',   lambda: self._cc_blenderui_end(ignore=ignore)),
            ('edit mode',          lambda: bpy.ops.object.mode_set(mode='EDIT')),
            ('edit mode settings', restore_edit_mode_keys),     # e.g. active tool: needs Edit Mode
        ])

    @contextlib.contextmanager
    def blender_ui_pause(self, *, ignore_panels=False):
        self.blender_ui_reset(ignore_panels=ignore_panels)
        yield None
        self.blender_ui_set()
        self.update_clip_settings(rescale=False)

    def setup_ui_blender(self):
        self.blender_ui_set(scale_to_unit_box=False, add_rotate=False, hide_target=False)





    def update_ui(self):
        # the tool settings are in Properties > Tool > RetopoQuick (native_ui): nothing to show here
        tag_redraw_all('RetopoQuick tool / settings changed')

    def setup_ui(self):
        # NOTE: lambda is needed on next line so that RF keymaps are bound!
        humanread = lambda x: self.actions.to_human_readable(x, sep=' / ')

        self.hide_target()

        # load ui.css
        self.reload_stylings()
        self.ui_hide = False

        rf_starting_tool = getattr(self, 'rf_starting_tool', None) or options['starting tool']

        # Native UI phase 2: no in-viewport windows (tool buttons, options, geometry counts). Their
        # tools and settings are in the Edit Mode toolbar and Properties > Tool > RetopoQuick
        # (native_ui). What stays in the viewport is what belongs to the interaction there: the pie
        # menus, the quit / delete menus, alerts and help.
        self.ui_main = self.ui_tiny = self.ui_options = self.ui_options_min = None
        self.ui_geometry = self.ui_geometry_min = None
        self.setup_pie_menu()

        def setup_quit_ui():
            def hide_ui_quit():
                self.ui_quit.is_visible = False
                self.document.sticky_element = None
                self.document.clear_last_under()
            def mouseleave_event():
                if self.ui_quit.is_hovered: return
                hide_ui_quit()
            def key(e):
                if e.key in {'ESC', 'TAB'}: hide_ui_quit()
                if e.key in {'RET', 'NUMPAD_ENTER'}: self.done()

            self.ui_quit = UI_Element.fromHTMLFile(get_path_from_addon_root('retopoflow', 'html', 'quit_dialog.html'))[0]
            self.ui_quit.is_visible = False
            self.document.body.append_child(self.ui_quit)

        def setup_delete_ui():
            def hide_ui_delete():
                self.ui_delete.is_visible = False
                self.document.sticky_element = None
                self.document.clear_last_under()
            def mouseleave_event():
                if self.ui_delete.is_hovered: return
                hide_ui_delete()
            def key(e):
                if e.key == 'ESC': hide_ui_delete()
            def act(opt):
                self.delete_dissolve_collapse_option(opt)
                hide_ui_delete()

            self.ui_delete = UI_Element.fromHTMLFile(get_path_from_addon_root('retopoflow', 'html', 'delete_dialog.html'))[0]
            self.ui_delete.is_visible = False
            self.document.body.append_child(self.ui_delete)

        setup_quit_ui()
        setup_delete_ui()

        for rftool in self.rftools:
            if rftool.name == rf_starting_tool:
                self.select_rftool(rftool)

        self.update_ui()

    def show_welcome_message(self):
        show = options['welcome'] or options['version update']
        if not show: return
        options['version update'] = False
        self.document.defer_cleaning = True
        self.helpsystem_open('welcome.md')
        self.document.defer_cleaning = False

    def show_quit_dialog(self):
        w,h = self.actions.region.width,self.actions.region.height
        self.ui_quit.reposition(
            left = self.actions.mouse.x - 100,
            top = self.actions.mouse.y - h + 20,
        )
        self.ui_quit.is_visible = True
        self.document.focus(self.ui_quit)
        self.document.sticky_element = self.ui_quit


    def show_delete_dialog(self):
        if not self.any_selected():
            self.alert_user('No geometry selected to delete/dissolve', title='Delete/Dissolve')
            return

        w,h = self.actions.region.width,self.actions.region.height
        self.ui_delete.reposition(
            left = self.actions.mouse.x - 100,
            top = self.actions.mouse.y - h + 20,
        )
        self.ui_delete.is_visible = True
        self.document.focus(self.ui_delete)
        self.document.sticky_element = self.ui_delete

        # # The following is what is done with dialogs
        # self.document.force_clean(self.actions.context)
        # self.document.center_on_mouse(win)
        # self.document.sticky_element = win

    def show_merge_dialog(self):
        if not self.any_selected():
            self.alert_user('No geometry selected to merge', title='Merge')
            return

        w,h = self.actions.region.width,self.actions.region.height
        self.ui_delete.reposition(
            left = self.actions.mouse.x - 100,
            top = self.actions.mouse.y - h + 20,
        )
        self.ui_delete.is_visible = True
        self.document.focus(self.ui_delete)
        self.document.sticky_element = self.ui_delete


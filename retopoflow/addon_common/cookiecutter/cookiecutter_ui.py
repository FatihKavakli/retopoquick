'''
Copyright (C) 2023 CG Cookie

https://github.com/CGCookie/retopoflow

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

import math
import random

import bpy
from bpy.types import SpaceView3D
from mathutils import Matrix

from ..common import gpustate
from ..common import draw_registry
from ..common.draw_registry import GPUStateGuard
from ..common.globals import Globals
from ..common.gpustate import ScissorStack
from ..common.blender import bversion, tag_redraw_all, get_view3d_area, get_view3d_region, get_view3d_space
from ..common.decorators import blender_version_wrapper
from ..common.debug import debugger, tprint
from ..common.drawing import Drawing, DrawCallbacks
from ..common.ui_core_images import preload_image
from ..common.ui_document import UI_Document


if not bpy.app.background:
    import gpu
    from gpu_extras.batch import batch_for_shader

    # https://docs.blender.org/api/blender2.8/gpu.html#triangle-with-custom-shader
    cover_vshader = '''
        in vec2 position;
        void main() {
            gl_Position = vec4(position, 0.0f, 1.0f);
        }
    '''
    cover_fshader = '''
        uniform float darken;
        out vec4 outColor;
        void main() {
            // float r = length(gl_FragCoord.xy - vec2(0.5, 0.5));
            if(mod(floor(gl_FragCoord.x+gl_FragCoord.y), 2.0) == 0) {
                outColor = vec4(0.0,0.0,0.0,1.0);
            } else {
                outColor = vec4(0.0f, 0.0f, 0.0f, darken);
            }
        }
    '''
    Drawing.glCheckError(f'Pre-compile check: cover shader')
    shader, _ = gpustate.gpu_shader(f'blender ui cover', cover_vshader, cover_fshader)
    Drawing.glCheckError(f'Post-compile check: cover shader')

    # create batch to draw large triangle that covers entire clip space (-1,-1)--(+1,+1)
    batch_full = batch_for_shader(shader, 'TRIS', {"position": [(-100, -100), (300, -100), (-100, 300)]})



class CookieCutter_UI:
    '''
    Assumes that direct subclass will have singleton instance (shared CookieCutter among all instances of that subclass and any subclasses)
    '''

    def _cc_ui_init(self):
        # preload images
        preload_image(
            'checkmark.png', 'close.png', 'collapse_close.png', 'collapse_open.png', 'radio.png'
        )
        self._cc_ui_inited = True           # teardown may now restore this session's state
        self.document = Globals.ui_document # UI_Document(self.context)
        self.document.init(self.context)
        self.document.add_exception_callback(lambda e: self._handle_exception(e, 'handle exception caught by UI'))
        self.drawing = Globals.drawing
        area = get_view3d_area()
        space = get_view3d_space()
        region = get_view3d_region()
        self.drawing.set_region(area, space, region, space.region_3d, bpy.context.window)
        self.drawcallbacks = DrawCallbacks(self)
        self._cc_blenderui_init()
        self._ignore_ui_events = False
        self._hover_ui = False
        tag_redraw_all('CC ui_init', only_tag=False)

    @property
    def ignore_ui_events(self):
        return self._ignore_ui_events
    @ignore_ui_events.setter
    def ignore_ui_events(self, v):
        self._ignore_ui_events = bool(v)

    def _cc_draw_in_own_region(self):
        '''
        Draw handlers are installed for every 3D View; only the one this session runs in shows
        its overlays (other 3D Views, e.g. a second window, are left untouched).
        '''
        own = getattr(getattr(self, 'actions', None), 'region', None)
        cur = bpy.context.region
        if own is None or cur is None: return True
        try:
            return cur.as_pointer() == own.as_pointer()
        except ReferenceError:
            return True

    def _cc_ui_start(self):
        stats = self._cc_draw_stats = {'pre3d': 0, 'post3d': 0, 'post2d': 0, 'other region': 0, 'errors': 0}
        def phase(name, fn):
            def draw():
                if not self._cc_draw_in_own_region():
                    stats['other region'] += 1
                    return
                stats[name] += 1
                self._cc_drawing = True
                try:
                    with GPUStateGuard():       # leave Blender's GPU state as it was
                        fn()
                finally:
                    self._cc_drawing = False
            return draw
        def preview():
            try: self.drawcallbacks.pre3d()
            except Exception as e:
                stats['errors'] += 1
                self._handle_exception(e, 'draw pre3d')
                ScissorStack.end(force=True)
        def postview():
            # print('***** postview')
            try: self.drawcallbacks.post3d()
            except Exception as e:
                stats['errors'] += 1
                self._handle_exception(e, 'draw post3d')
                ScissorStack.end(force=True)
        def postpixel():
            # print('***** postpixel')
            gpustate.blend('ALPHA')
            try: self.drawcallbacks.post2d()
            except Exception as e:
                stats['errors'] += 1
                self._handle_exception(e, 'draw post2d')
                ScissorStack.end(force=True)
            try: self.document.draw(self.context)
            except Exception as e:
                stats['errors'] += 1
                self._handle_exception(e, 'draw window UI')
                ScissorStack.end(force=True)
                self._done = True               # consider this a fatal failure

        space = bpy.types.SpaceView3D
        add = draw_registry.add_draw_handler
        self._handle_preview   = add(self, space, phase('pre3d',  preview),   tuple(), 'WINDOW', 'PRE_VIEW')
        self._handle_postview  = add(self, space, phase('post3d', postview),  tuple(), 'WINDOW', 'POST_VIEW')
        self._handle_postpixel = add(self, space, phase('post2d', postpixel), tuple(), 'WINDOW', 'POST_PIXEL')
        tag_redraw_all('CC ui_start', only_tag=False)

    def _cc_ui_update(self):
        self.drawing.update_dpi()
        if self.ignore_ui_events: return False
        ret = self.document.update(self.context, self.event)
        self._hover_ui = ret and 'hover' in ret
        return self._hover_ui

    def _cc_ui_end(self):
        # each step is independent: a failure (or a step that never ran) must not keep the
        # remaining handlers registered
        try: self._cc_blenderui_end()
        except Exception as e: print(f'CookieCutter: restoring Blender settings failed: {e}')
        for attr in ('_handle_preview', '_handle_postview', '_handle_postpixel'):
            token = getattr(self, attr, None)
            if token is None: continue
            err = draw_registry.remove(token)
            if err: print(f'CookieCutter: removing {attr} failed: {err}')
            setattr(self, attr, None)
        for fn in (self.region_restore, lambda: self.context.workspace.status_text_set(None)):
            try: fn()
            except Exception as e: print(f'CookieCutter: ui end step failed: {e}')
        # anything else this session installed (overlay timers, ...): nothing outlives it
        for token, err in draw_registry.remove_owner(self).items():
            print(f'CookieCutter: removing handler {token} failed: {err}')
        self.unbind_session()
        tag_redraw_all('CC ui_end', only_tag=False)


    #########################################
    # Region Darkening

    def _cc_region_draw_cover(self, a):
        gpustate.blend('ALPHA')
        gpustate.depth_test('NONE')
        shader.bind()
        shader.uniform_float("darken", 0.50)
        batch_full.draw(shader)
        gpu.shader.unbind()

    def region_darken(self):
        if hasattr(self, '_region_darkened'): return    # already darkened!
        self._region_darkened = True
        self._postpixel_callbacks = []

        # darken all spaces
        spaces = [(getattr(bpy.types, n), n) for n in dir(bpy.types) if n.startswith('Space')]
        spaces = [(s,n) for (s,n) in spaces if hasattr(s, 'draw_handler_add')]

        # https://docs.blender.org/api/blender2.8/bpy.types.Region.html#bpy.types.Region.type
        #     ['WINDOW', 'HEADER', 'CHANNELS', 'TEMPORARY', 'UI', 'TOOLS', 'TOOL_PROPS', 'PREVIEW', 'NAVIGATION_BAR', 'EXECUTE']
        # NOTE: b280 has no TOOL_PROPS region for SpaceView3D!
        # handling SpaceView3D differently!
        general_areas  = ['WINDOW', 'HEADER', 'CHANNELS', 'TEMPORARY', 'UI', 'TOOLS', 'TOOL_PROPS', 'PREVIEW', 'HUD', 'NAVIGATION_BAR', 'EXECUTE', 'FOOTER', 'TOOL_HEADER'] #['WINDOW', 'HEADER', 'UI', 'TOOLS', 'NAVIGATION_BAR']
        SpaceView3D_areas = ['TOOLS', 'UI', 'HEADER', 'TOOL_PROPS']

        for (s,n) in spaces:
            areas = SpaceView3D_areas if n == 'SpaceView3D' else general_areas
            for a in areas:
                try:
                    token = draw_registry.add_draw_handler(self, s, self._cc_region_draw_cover, (a,), a, 'POST_PIXEL')
                    self._postpixel_callbacks += [token]
                except:
                    pass

        tag_redraw_all('CC region_darken', only_tag=False)

    def region_restore(self):
        # remove callback handlers
        if hasattr(self, '_postpixel_callbacks'):
            # each removal isolated: one failure must not keep the other covers installed
            for token in self._postpixel_callbacks:
                err = draw_registry.remove(token)
                if err: print(f'CookieCutter: removing region cover failed: {err}')
            del self._postpixel_callbacks
        if hasattr(self, '_region_darkened'):
            del self._region_darkened
        tag_redraw_all('CC region_restore', only_tag=False)



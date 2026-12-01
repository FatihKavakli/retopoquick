# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
R in Edit Mode: a tap is Blender's Rotate as always; held, a ring of the RetopoQuick tools opens
around the mouse (an empty middle, one slice per tool). The slice under the mouse moves out and
turns the theme color; releasing R or clicking picks it. Esc / RMB close it. Added to the
add-on's Mesh keymap, so it works with any tool.

Blender's pie menu cannot be styled like this, so the ring is drawn here (gpu, blf); the icons
are the toolbar's own (assets/icons/*.dat, Blender's triangle icon format).
'''

import math

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from ..config import identity

HOLD = 0.22                      # seconds: shorter is a tap (Rotate)
INNER, OUTER, POP, GAP = 46, 132, 10, 1.5           # px (times the UI scale); GAP: degrees between slices
ICON, FONT = 34, 11
BASE = (0.10, 0.10, 0.11, 0.88)
CURRENT = (0.20, 0.20, 0.22, 0.92)
_keymaps = []
_icons = {}                      # .dat path -> [(x, y, r, g, b, a)] triangles, 0..1


def _icon_tris(path):
    '''Blender's triangle icon file: "VCO", version, w, h, x, y, then x y bytes per vertex and
    r g b a bytes per vertex (three vertices per triangle).'''
    if path not in _icons:
        try:
            data = open(path + '.dat', 'rb').read()
            w, h = data[4] or 256, data[5] or 256
            body = data[8:]
            n = len(body) // 6
            co, col = body[:n * 2], body[n * 2:n * 6]
            _icons[path] = [(co[i * 2] / w, co[i * 2 + 1] / h, *(c / 255 for c in col[i * 4:i * 4 + 4])) for i in range(n)]
        except Exception as e:
            print(f'RetopoQuick tool ring: icon {path}: {e}')
            _icons[path] = []
    return _icons[path]


def _items():
    from .interface import TOOLS
    return [(idname, identity.tool_label(name), icon) for idname, name, icon in TOOLS] + \
           [('builtin.select_box', 'Select', None)]


def _accent():
    from .retopology_view import target_color
    return target_color()


def _sector(cx, cy, r0, r1, a0, a1, steps=12):
    tris = []
    pts = [(math.radians(a0 + (a1 - a0) * k / steps)) for k in range(steps + 1)]
    for p, q in zip(pts, pts[1:]):
        i0 = (cx + r0 * math.cos(p), cy + r0 * math.sin(p)); o0 = (cx + r1 * math.cos(p), cy + r1 * math.sin(p))
        i1 = (cx + r0 * math.cos(q), cy + r0 * math.sin(q)); o1 = (cx + r1 * math.cos(q), cy + r1 * math.sin(q))
        tris += [i0, o0, o1, i0, o1, i1]
    return tris


def _draw(op):
    items, n, s = op.items, len(op.items), op.scale
    span = 360 / n
    cx, cy = op.center
    gpu.state.blend_set('ALPHA')
    flat = gpu.shader.from_builtin('UNIFORM_COLOR')
    smooth = gpu.shader.from_builtin('SMOOTH_COLOR')
    font = 0
    blf.size(font, FONT * s)
    for i, (idname, label, icon) in enumerate(items):
        mid = 90 - i * span                                   # (the first tool at the top, then clockwise)
        hot = i == op.hover
        off = POP * s if hot else 0
        ox, oy = off * math.cos(math.radians(mid)), off * math.sin(math.radians(mid))
        color = _accent() if hot else (CURRENT if idname == op.current else BASE)
        tris = _sector(cx + ox, cy + oy, INNER * s, (OUTER + (4 if hot else 0)) * s, mid - span / 2 + GAP, mid + span / 2 - GAP)
        flat.uniform_float('color', color)
        batch_for_shader(flat, 'TRIS', {'pos': tris}).draw(flat)
        # the icon and the name, in the middle of the slice
        rm = (INNER + OUTER) / 2 * s
        px, py = cx + ox + rm * math.cos(math.radians(mid)), cy + oy + rm * math.sin(math.radians(mid))
        isz = ICON * s
        tri = _icon_tris(icon) if icon else []
        if tri:
            pos = [(px + (x - 0.5) * isz, py + 5 * s + (y - 0.5) * isz) for x, y, *_ in tri]
            cols = [(0.08, 0.08, 0.08, a) if hot else (r, g, b, a) for *_, r, g, b, a in tri]   # (dark on the accent)
            batch_for_shader(smooth, 'TRIS', {'pos': pos, 'color': cols}).draw(smooth)
        tw, th = blf.dimensions(font, label)
        ty = py - isz / 2 - 2 * s - th if tri else py - th / 2
        blf.color(font, *((0.08, 0.08, 0.08, 1) if hot else (0.92, 0.92, 0.92, 1)))
        blf.position(font, px - tw / 2, ty, 0)
        blf.draw(font, label)
    gpu.state.blend_set('NONE')


class RETOPOQUICK_OT_tool_pie(bpy.types.Operator):
    '''Tap: rotate. Hold: the ring of the RetopoQuick tools'''
    bl_idname = 'retopoquick.tool_pie'
    bl_label = 'RetopoQuick Tool Ring'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context): return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        self.key = event.type
        self.timer = context.window_manager.event_timer_add(0.02, window=context.window)
        self.t, self.ring, self.handle, self.hover = 0.0, False, None, None
        self.center = (event.mouse_region_x, event.mouse_region_y)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _open(self, context):
        from .interface import active_tool_idname
        self.items = _items()
        self.current = active_tool_idname(context)
        self.scale = context.preferences.system.ui_scale
        self.ring = True
        self.handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (self,), 'WINDOW', 'POST_PIXEL')
        context.area.tag_redraw()

    def _end(self, context):
        if self.timer: context.window_manager.event_timer_remove(self.timer); self.timer = None
        if self.handle: bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW'); self.handle = None
        context.area.tag_redraw()

    def _hover(self, event):
        dx, dy = event.mouse_region_x - self.center[0], event.mouse_region_y - self.center[1]
        if math.hypot(dx, dy) < INNER * self.scale * 0.5: return None      # (the empty middle: nothing)
        span = 360 / len(self.items)
        return round((90 - math.degrees(math.atan2(dy, dx))) / span) % len(self.items)

    def _pick(self, context):
        idname = self.items[self.hover][0]
        self._end(context)
        bpy.ops.wm.tool_set_by_id(name=idname)
        return {'FINISHED'}

    def modal(self, context, event):
        if not self.ring:
            if event.type == self.key and event.value == 'RELEASE':      # a tap: Blender's Rotate
                self._end(context)
                bpy.ops.transform.rotate('INVOKE_DEFAULT')
                return {'FINISHED'}
            if event.type == 'TIMER':
                self.t += 0.02
                if self.t >= HOLD: self._open(context)
            return {'RUNNING_MODAL'}                                      # (key repeats and the rest wait)
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            h = self._hover(event)
            if h != self.hover: self.hover = h; context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self._end(context); return {'CANCELLED'}
        if (event.type == self.key and event.value == 'RELEASE') or (event.type == 'LEFTMOUSE' and event.value == 'PRESS'):
            self.hover = self._hover(event)
            if self.hover is not None: return self._pick(context)
            if event.type == 'LEFTMOUSE': self._end(context); return {'CANCELLED'}
            # (R released in the middle: the ring stays open for a click)
        return {'RUNNING_MODAL'}


CLASSES = [RETOPOQUICK_OT_tool_pie]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None: return                  # (background mode)
    km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
    _keymaps.append((km, km.keymap_items.new(RETOPOQUICK_OT_tool_pie.bl_idname, 'R', 'PRESS')))


def unregister():
    for km, kmi in _keymaps:
        try: km.keymap_items.remove(kmi)
        except Exception: pass
    _keymaps.clear()
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass

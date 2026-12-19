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
import time

import blf
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from ..config import identity

HOLD = 0.15                      # seconds: shorter is a tap (Rotate)
INNER, OUTER, POP, GAP = 46, 132, 10, 1.5           # px (times the UI scale); GAP: degrees between slices
ICON, FONT = 34, 11
BASE = (0.10, 0.10, 0.11, 0.88)
CURRENT = (0.20, 0.20, 0.22, 0.92)
_keymaps = []
_icons = {}                      # .dat path -> (positions centred on 0, n x 2; colors, n x 4), floats 0..1 / -0.5..0.5


def _icon_tris(path):
    '''Blender's triangle icon file: "VCO", version, w, h, x, y, then x y bytes per vertex and
    r g b a bytes per vertex (three vertices per triangle).'''
    if path not in _icons:
        try:
            data = open(path + '.dat', 'rb').read()
            w, h = data[4] or 256, data[5] or 256
            body = data[8:]
            n = len(body) // 6
            raw = np.frombuffer(body, dtype=np.uint8, count=n * 6).astype(np.float32)
            pos = raw[:n * 2].reshape(n, 2) / (w, h) - 0.5
            _icons[path] = (pos.astype(np.float32), raw[n * 2:].reshape(n, 4) / 255)
        except Exception as e:
            print(f'RetopoQuick tool ring: icon {path}: {e}')
            _icons[path] = None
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


OPEN_T, STAGGER, CLOSE_T = 0.14, 0.008, 0.12       # seconds: the open pop (per slice, one after another), the close


def _clamp(x): return 0.0 if x < 0 else 1.0 if x > 1 else x
def _out_back(k, o=1.9): k -= 1; return 1 + k * k * ((o + 1) * k + o)       # (overshoots, then settles)
def _out_cubic(k): return 1 - (1 - k) ** 3
def _mix(a, b, k): return tuple(x + (y - x) * k for x, y in zip(a, b))


def _draw(op):
    items, n, s = op.items, len(op.items), op.scale
    span = 360 / n
    cx, cy = op.center
    now = time.perf_counter()
    closing = op.closed_at is not None
    kc = _clamp((now - op.closed_at) / CLOSE_T) if closing else 0.0
    accent = _accent()
    gpu.state.blend_set('ALPHA')
    flat = gpu.shader.from_builtin('UNIFORM_COLOR')
    smooth = gpu.shader.from_builtin('SMOOTH_COLOR')
    font = 0
    for i, (idname, label, icon) in enumerate(items):
        ko = _clamp((now - op.opened_at - i * STAGGER) / OPEN_T)
        grow = _out_back(ko)                                  # (0 -> a little over 1 -> 1)
        fade = _out_cubic(ko)
        hot = op.pop[i]                                       # (eased 0..1 toward the hover)
        picked = closing and i == op.picked
        if closing:
            if picked: grow *= 1 + 0.18 * _out_cubic(kc); fade *= 1 - kc ** 2
            else: grow *= 1 - 0.35 * _out_cubic(kc); fade *= 1 - _out_cubic(kc)
        if fade <= 0.01: continue
        mid = 90 - i * span - 10 * (1 - _out_cubic(ko))       # (first tool at the top, clockwise; a small swirl in)
        off = (POP * hot + (6 if picked else 0)) * s
        ox, oy = off * math.cos(math.radians(mid)), off * math.sin(math.radians(mid))
        r0 = INNER * s * (0.55 + 0.45 * grow)
        r1 = (OUTER + 5 * hot) * s * grow
        base = CURRENT if idname == op.current else BASE
        color = _mix(base, accent, 1.0 if picked else hot)
        color = (*color[:3], color[3] * fade)
        flat.uniform_float('color', color)
        batch_for_shader(flat, 'TRIS', {'pos': _sector(cx + ox, cy + oy, r0, r1, mid - span / 2 + GAP, mid + span / 2 - GAP)}).draw(flat)
        if hot > 0.01 and not closing:                         # (a soft glow just outside the hot slice)
            glow = (*accent[:3], 0.28 * hot * fade)
            flat.uniform_float('color', glow)
            batch_for_shader(flat, 'TRIS', {'pos': _sector(cx + ox, cy + oy, r1 + 2 * s, r1 + 7 * s, mid - span / 2 + GAP, mid + span / 2 - GAP)}).draw(flat)
        # the icon and the name, in the middle of the slice
        rm = (r0 + r1) / 2
        px, py = cx + ox + rm * math.cos(math.radians(mid)), cy + oy + rm * math.sin(math.radians(mid))
        isz = ICON * s * grow * (1 + 0.12 * hot)
        tri = _icon_tris(icon) if icon else None
        dark = max(hot, 1.0 if picked else 0.0)
        if tri is not None:
            ipos, icol = tri
            cols = icol.copy()
            cols[:, :3] += (0.08 - cols[:, :3]) * dark                      # (dark on the accent)
            cols[:, 3] *= fade
            batch_for_shader(smooth, 'TRIS', {'pos': ipos * np.float32(isz) + np.array((px, py + 5 * s), np.float32), 'color': cols}).draw(smooth)
        blf.size(font, FONT * s * max(grow, 0.01))
        tw, th = blf.dimensions(font, label)
        ty = py - isz / 2 - 2 * s - th if tri is not None else py - th / 2
        blf.color(font, *_mix((0.92, 0.92, 0.92), (0.08, 0.08, 0.08), dark), fade)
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
        self.timer = context.window_manager.event_timer_add(1 / 60, window=context.window)
        self.t, self.ring, self.handle, self.hover = 0.0, False, None, None
        self.closed_at = self.picked = None
        self.started = self.last = time.perf_counter()
        self.center = (event.mouse_region_x, event.mouse_region_y)
        self.area = context.area
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _open(self, context):
        from .interface import active_tool_idname
        self.items = _items()
        self.pop = [0.0] * len(self.items)
        self.current = active_tool_idname(context)
        self.scale = context.preferences.system.ui_scale
        self.ring = True
        self.opened_at = time.perf_counter()
        self.handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (self,), 'WINDOW', 'POST_PIXEL')
        self.area.tag_redraw()

    def _end(self, context):
        if self.timer: context.window_manager.event_timer_remove(self.timer); self.timer = None
        if self.handle: bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW'); self.handle = None
        self.area.tag_redraw()

    def _hover(self, event):
        dx, dy = event.mouse_region_x - self.center[0], event.mouse_region_y - self.center[1]
        if math.hypot(dx, dy) < INNER * self.scale * 0.5: return None      # (the empty middle: nothing)
        span = 360 / len(self.items)
        return round((90 - math.degrees(math.atan2(dy, dx))) / span) % len(self.items)

    def _close(self, picked=None):
        self.closed_at, self.picked, self.hover = time.perf_counter(), picked, None

    def _pick(self, context):
        i = self.hover
        bpy.ops.wm.tool_set_by_id(name=self.items[i][0])          # (at once; the ring only animates away)
        self._close(i)
        return {'RUNNING_MODAL'}

    def _tick(self):
        now = time.perf_counter()
        dt, self.last = now - self.last, now
        k = 1 - math.exp(-dt * 40)                                   # (frame-rate independent easing)
        for i in range(len(self.pop)):
            self.pop[i] += ((1.0 if i == self.hover else 0.0) - self.pop[i]) * k
        self.area.tag_redraw()

    def modal(self, context, event):
        if not self.ring:
            if event.type == self.key and event.value == 'RELEASE':      # a tap: the tool's own R (Contours), else Blender's Rotate
                self._end(context)
                from ..core.context import _native_tool_name, tool_uses_key
                name = _native_tool_name(context)
                if name and tool_uses_key(name, self.key): bpy.ops.retopoquick.gesture('INVOKE_DEFAULT', press_key=self.key)
                else: bpy.ops.transform.rotate('INVOKE_DEFAULT')
                return {'FINISHED'}
            if event.type == 'TIMER' and time.perf_counter() - self.started >= HOLD: self._open(context)
            return {'RUNNING_MODAL'}                                      # (key repeats and the rest wait)
        if self.closed_at is not None:                                    # (closing: only the animation, the rest is Blender's)
            if event.type == 'TIMER':
                self._tick()
                if time.perf_counter() - self.closed_at >= CLOSE_T:
                    self._end(context); return {'FINISHED'}
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if event.type == 'TIMER':
            self._tick(); return {'RUNNING_MODAL'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            self.hover = self._hover(event)
            return {'RUNNING_MODAL'}
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self._close(); return {'RUNNING_MODAL'}
        if (event.type == self.key and event.value == 'RELEASE') or (event.type == 'LEFTMOUSE' and event.value == 'PRESS'):
            self.hover = self._hover(event)
            if self.hover is not None: return self._pick(context)
            self._close(); return {'RUNNING_MODAL'}                     # (released / clicked in the middle: closes)
        return {'RUNNING_MODAL'}


CLASSES = [RETOPOQUICK_OT_tool_pie]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None: return                  # (background mode)
    from ..core.context import RING_KEY
    km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
    _keymaps.append((km, km.keymap_items.new(RETOPOQUICK_OT_tool_pie.bl_idname, RING_KEY, 'PRESS')))


def unregister():
    for km, kmi in _keymaps:
        try: km.keymap_items.remove(kmi)
        except Exception: pass
    _keymaps.clear()
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass

# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
The active tool's main settings (interface.HEADER) as a bar at the bottom of the 3D view, in the look
of the tool ring: one frame, a group per setting. Modes are icons picked with a click (the name shows
above the frame), numbers are dragged or stepped with their arrows.

It is a gizmo: Blender gives a gizmo the click before the tool under it, so a click on the bar never
draws, and Show Gizmo in the view's header hides it.
'''

import math
import textwrap
from collections import namedtuple

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from .bar_icons import ICONS
from .tool_pie import BASE, CURRENT, FONT, _accent, _mix

HEIGHT, PAD, GAP, SPLIT, ROW_GAP, ARROW, ROUND = 30, 11, 3, 17, 6, 16, 6       # px (times the UI scale)
INSET, ICON, LINE, TIP_WIDTH = 7, 20, 1.6, 56                                 # px: frame to its settings, icon, its lines; letters in a tip line
MARGIN_X, MARGIN_Y = 12, 18                                                   # px to the edges of the view
MIN_FIT = 0.6                                                                 # smallest shrink in a narrow view
DRAG = 3                                                                      # px: less is a click
LIVE = {'Contours': ('guide_rings', 'guide_count')}                           # session values of the tool shown while they apply
EDGE = (0.30, 0.30, 0.32, 1.0)                                               # the outline of the frame and its dividers
TEXT, DARK_TEXT, DIM_TEXT = (0.92, 0.92, 0.92), (0.08, 0.08, 0.08), (0.58, 0.58, 0.60)

# `live`: a value of the running tool, each change is an undo step
Item = namedtuple('Item', 'kind prop label extra live tip')
# `value`: the enum item; `tip`: what it does; role 'frame' (no item): the frame between the settings
Cell = namedtuple('Cell', 'x y w h item role value text tip')


def bar_items(name):
    '''The settings the bar shows for a tool, in order.'''
    from . import interface as ui
    out = [Item(kind, ui.prop_name(key), label, extra, False, tip) for _, kind, key, label, tip, extra in ui.header_controls(name)]
    tool = ui.session_tool(name)
    live = [Item(kind, ui.session_prop_name(name, attr), label, (lo, hi), True, tip)
            for attr, kind, label, tip, lo, hi in ui.SESSION_VALUES.get(name, ())
            if attr in LIVE.get(name, ()) and tool is not None and all(ui._panel_state(tool, attr))]
    if live: out = [i for i in out if i.prop != ui.prop_name('contours count')] + live      # (the initial count is for a new curve)
    return out


def layout(items, width, measure, scale):
    '''(cells, fit scale) centred on x = 0 from y = 0 up; settings that do not fit go to a new row.'''
    def groups(s):
        for item in items:
            if item.kind == 'enum':
                parts = [('pick', str(e[0]), str(e[1]), str(e[2] or '')) for e in item.extra]
            else:
                parts = [('toggle' if item.kind == 'bool' else 'number', None, item.label, item.tip)]
            cells = []
            for role, value, text, tip in parts:
                w = HEIGHT * s if role != 'number' and (value or item.prop) in ICONS else measure(text, s) + 2 * PAD * s
                if role == 'number': w += measure(' 000.0', s) + 2 * ARROW * s
                cells.append((w, item, role, value, text, tip))
            yield cells, sum(c[0] for c in cells) + GAP * s * (len(cells) - 1)

    widest = max((w for _, w in groups(scale)), default=0)
    s = scale * min(1.0, max(MIN_FIT, width / widest)) if widest else scale
    rows = []
    for cells, w in groups(s):
        if rows and rows[-1][1] + SPLIT * s + w <= width: rows[-1] = (rows[-1][0] + [cells], rows[-1][1] + SPLIT * s + w)
        else: rows.append(([cells], w))
    out = []
    for r, (row, total) in enumerate(rows):
        x, y = -total / 2, (len(rows) - 1 - r) * (HEIGHT + ROW_GAP) * s
        for cells in row:
            for w, *rest in cells:
                out.append(Cell(x, y, w, HEIGHT * s, *rest))
                x += w + GAP * s
            x += (SPLIT - GAP) * s
    return out, s


def frame(cells, scale):
    '''The frame around the settings, as a cell.'''
    pad = INSET * scale
    x, y = min(c.x for c in cells) - pad, min(c.y for c in cells) - pad
    return Cell(x, y, max(c.x + c.w for c in cells) + pad - x, max(c.y + c.h for c in cells) + pad - y, None, 'frame', None, '', '')


def free_area(area, region):
    '''(x0, x1, y0) of the view that the toolbar, the sidebar and a header at the bottom leave free.'''
    x0, x1, y0 = 0, region.width, 0
    for r in area.regions:
        if r.type == 'WINDOW' or r.width <= 1 or r.height <= 1: continue
        if r.alignment == 'LEFT': x0 = max(x0, r.x + r.width - region.x)
        elif r.alignment == 'RIGHT': x1 = min(x1, r.x - region.x)
        elif r.alignment == 'BOTTOM': y0 = max(y0, r.y + r.height - region.y)
    return x0, x1, y0


def _measure(text, scale):
    blf.size(0, FONT * scale)
    return blf.dimensions(0, text)[0]


def bar_cells(context):
    '''(cells in region pixels, scale) of the active tool's bar.'''
    from ..core.context import _native_tool_name
    x0, x1, y0 = free_area(context.area, context.region)
    ui_scale = context.preferences.system.ui_scale
    cells, s = layout(bar_items(_native_tool_name(context)), x1 - x0 - 2 * (MARGIN_X + INSET) * ui_scale, _measure, ui_scale)
    cx, y = round((x0 + x1) / 2), y0 + round(MARGIN_Y * ui_scale)
    return [c._replace(x=c.x + cx, y=c.y + y) for c in cells], s


def hit(cells, scale, x, y):
    '''(cell, step) under the mouse, step -1 / 1 on an arrow of a number; None outside the frame.'''
    if not cells: return None
    for c in (*cells, frame(cells, scale)):           # (the frame takes the clicks between: they must not draw)
        if c.x <= x <= c.x + c.w and c.y <= y <= c.y + c.h:
            if c.role != 'number': return c, 0
            return c, -1 if x < c.x + ARROW * scale else 1 if x > c.x + c.w - ARROW * scale else 0
    return None


def _limit(item, value):
    lo, hi = item.extra or (None, None)
    if lo is not None: value = max(lo, value)
    if hi is not None: value = min(hi, value)
    return int(round(value)) if item.kind == 'int' else value


def _per_step(item): return 1 if item.kind == 'int' else (item.extra[1] - item.extra[0]) / 20


def _per_pixel(item, start):
    '''How much a dragged pixel changes a number: a count by its size, a factor by its range.'''
    return max(abs(start), 8) / 60 if item.kind == 'int' else (item.extra[1] - item.extra[0]) / 200


def _rounded(x, y, w, h, r):
    '''The outline of a rectangle with rounded corners, a convex polygon.'''
    return [(cx + r * math.cos(math.radians(a + k * 18)), cy + r * math.sin(math.radians(a + k * 18)))
            for cx, cy, a in ((x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180), (x + w - r, y + r, 270)) for k in range(6)]


def tip_lines(cell):
    '''The text above the frame for the setting under the mouse: its name, then what it does.'''
    name = f'{cell.item.label}: {cell.text}' if cell.role == 'pick' else cell.text
    return [name] + ([] if cell.tip in ('', cell.text) else textwrap.wrap(cell.tip, TIP_WIDTH))


def _number_text(value): return str(value) if isinstance(value, int) else f'{value:.2f}' if abs(value) < 10 else f'{value:.1f}'


class RETOPOQUICK_GT_tool_bar(bpy.types.Gizmo):
    '''The settings bar: draws every setting of the active tool and takes the clicks on them'''
    bl_idname = 'RETOPOQUICK_GT_tool_bar'
    __slots__ = ('cells', 'scale', 'hover', 'pressed', 'start', 'start_x', 'value', 'dragged')

    def setup(self):
        self.cells, self.scale, self.hover, self.pressed, self.value = [], 1.0, None, None, None
        self.use_draw_modal = True

    def draw(self, context):
        s = context.window_manager.retopoquick
        self.cells, self.scale = bar_cells(context)
        if not self.cells: return
        accent, scale = _accent(), self.scale
        hot = self.pressed or self.hover
        hot_key = hot and hot[0].item and (hot[0].item.prop, hot[0].value)
        pos, colors, ends, end_colors, texts = [], [], [], [], []

        def fill(pts, color):
            tris = [p for a, b in zip(pts[1:], pts[2:]) for p in (pts[0], a, b)]
            pos.extend(tris); colors.extend([color] * len(tris))

        def line(pts, color):
            pairs = [p for ab in zip(pts, pts[1:]) for p in ab]
            ends.extend((x, y, 0) for x, y in pairs); end_colors.extend([color] * len(pairs))

        def panel(x, y, w, h):
            outline = _rounded(x, y, w, h, (ROUND + INSET / 2) * scale)
            fill(outline, BASE); line([*outline, outline[0]], EDGE)

        def icon(shape, x, y, ink):
            k = ICON * scale / 20
            def at(pts): return [(x + px * k, y + py * k) for px, py in pts]
            for pts in shape.fills: fill(at(pts), (*ink, 0.35))
            for pts in shape.lines: line(at(pts), (*ink, 1.0))
            for px, py in shape.dots: fill(_rounded(x + (px - 2.2) * k, y + (py - 2.2) * k, 4.4 * k, 4.4 * k, 2.2 * k), (*ink, 1.0))

        box = frame(self.cells, scale)
        panel(*box[:4])
        for a, b in zip(self.cells, self.cells[1:]):
            if a.y == b.y and a.item is not b.item:
                x = (a.x + a.w + b.x) / 2
                line([(x, a.y + 4 * scale), (x, a.y + a.h - 4 * scale)], EDGE)
        for c in self.cells:
            over = hot_key == (c.item.prop, c.value)
            now = getattr(s, c.item.prop)
            on = now == c.value if c.role == 'pick' else bool(now) if c.role == 'toggle' else False
            fill(_rounded(c.x, c.y, c.w, c.h, ROUND * scale), _mix(CURRENT, accent, 1.0 if on else 0.35 if over else 0.0))
            ink, middle, shape = DARK_TEXT if on else TEXT, c.y + c.h / 2, ICONS.get(c.value or c.item.prop)
            if c.role == 'number':
                if self.pressed is not None and over and self.value is not None: now = self.value
                for side, x in ((-1, c.x + ARROW * scale * 0.65), (1, c.x + c.w - ARROW * scale * 0.65)):
                    a = 3.5 * scale
                    fill([(x + side * a * 0.6, middle), (x - side * a * 0.6, middle + a), (x - side * a * 0.6, middle - a)],
                         accent if over and hot[1] == side else (*DIM_TEXT, 1.0))
                left, right = c.x + (ARROW + PAD / 2) * scale, c.x + c.w - (ARROW + PAD / 2) * scale
                value = _number_text(now)
                texts.append((left, middle, c.text, DIM_TEXT))
                texts.append((right - _measure(value, scale), middle, value, ink))
            elif shape is not None: icon(shape, c.x + c.w / 2, middle, ink)
            else: texts.append((c.x + (c.w - _measure(c.text, scale)) / 2, middle, c.text, ink))
            if over and self.pressed is None:
                rows, step = tip_lines(c), (FONT + 6) * scale
                w, h = max(_measure(t, scale) for t in rows) + 2 * PAD * scale, len(rows) * step + PAD * scale
                x0, x1, _ = free_area(context.area, context.region)
                x, y = max(x0, min(c.x + (c.w - w) / 2, x1 - w)), box.y + box.h + 6 * scale
                panel(x, y, w, h)
                for i, t in enumerate(rows): texts.append((x + PAD * scale, y + h - PAD / 2 * scale - (i + 0.5) * step, t, DIM_TEXT if i else TEXT))
        gpu.state.blend_set('ALPHA')
        shader = gpu.shader.from_builtin('SMOOTH_COLOR')
        batch_for_shader(shader, 'TRIS', {'pos': pos, 'color': colors}).draw(shader)
        shader = gpu.shader.from_builtin('POLYLINE_SMOOTH_COLOR')
        shader.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
        shader.uniform_float('lineWidth', LINE * scale)
        batch_for_shader(shader, 'LINES', {'pos': ends, 'color': end_colors}).draw(shader)
        blf.size(0, FONT * scale)
        rise = blf.dimensions(0, 'x')[1] / 2 + 1 * scale
        for x, y, text, color in texts:
            blf.color(0, *color, 1.0)
            blf.position(0, round(x), round(y - rise), 0)
            blf.draw(0, text)
        gpu.state.blend_set('NONE')

    def test_select(self, context, location):
        found = hit(self.cells, self.scale, *location)
        if found != self.hover:
            self.hover = found
            context.area.tag_redraw()
        return -1 if found is None else 0

    def invoke(self, context, event):
        self.hover = self.pressed = hit(self.cells, self.scale, event.mouse_region_x, event.mouse_region_y)
        self.start_x, self.dragged, self.value = event.mouse_region_x, False, None
        if self.pressed is not None:
            cell, s = self.pressed[0], context.window_manager.retopoquick
            if cell.role == 'number': self.start = getattr(s, cell.item.prop)
            elif cell.role == 'pick': setattr(s, cell.item.prop, cell.value)
            elif cell.role == 'toggle': setattr(s, cell.item.prop, not getattr(s, cell.item.prop))
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}                       # (anything else gives the click to the tool)

    def modal(self, context, event, tweak):
        if self.pressed is None or self.pressed[0].role != 'number': return {'RUNNING_MODAL'}
        item, dx = self.pressed[0].item, event.mouse_region_x - self.start_x
        self.dragged = self.dragged or abs(dx) > DRAG * self.scale
        if self.dragged:
            slow = 0.1 if 'PRECISE' in tweak else 1.0
            self.value = _limit(item, self.start + dx * slow * _per_pixel(item, self.start))
            if not item.live: setattr(context.window_manager.retopoquick, item.prop, self.value)
            context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def exit(self, context, cancel):
        pressed, self.pressed = self.pressed, None
        if pressed is not None and pressed[0].role == 'number':
            item, s = pressed[0].item, context.window_manager.retopoquick
            if cancel: value = self.start
            elif self.dragged: value = self.value
            else: value = _limit(item, self.start + pressed[1] * _per_step(item))
            if value != getattr(s, item.prop): setattr(s, item.prop, value)
        self.value = None
        if context.area is not None: context.area.tag_redraw()


class RETOPOQUICK_GGT_tool_bar(bpy.types.GizmoGroup):
    '''Shows the settings bar while a RetopoQuick tool is active in Edit Mode'''
    bl_idname = 'RETOPOQUICK_GGT_tool_bar'
    bl_label = 'RetopoQuick Tool Settings'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        from ..core.context import _native_tool_name
        return context.mode == 'EDIT_MESH' and context.space_data.show_gizmo and _native_tool_name(context) is not None

    def setup(self, context): self.gizmos.new(RETOPOQUICK_GT_tool_bar.bl_idname)


CLASSES = [RETOPOQUICK_GT_tool_bar, RETOPOQUICK_GGT_tool_bar]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass

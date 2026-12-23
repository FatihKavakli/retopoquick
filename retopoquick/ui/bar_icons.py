# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''The icons of the settings bar: one per mode of a tool, as lines, filled shapes and dots in a -10..10 square.'''

import math
from collections import namedtuple

# `lines`: open polylines; `fills`: convex polygons; `dots`: centres of small vertices
Icon = namedtuple('Icon', 'lines fills dots', defaults=((), (), ()))


def _oval(x, y, rx, ry, a0=0, a1=360, n=16):
    '''Points of an ellipse (or an arc of it, in degrees).'''
    angles = [math.radians(a0 + (a1 - a0) * k / n) for k in range(n + 1)]
    return [(x + rx * math.cos(a), y + ry * math.sin(a)) for a in angles]


def _arrow(x0, y0, x1, y1, head=3.6):
    '''The polylines of an arrow that points at (x1, y1).'''
    a = math.atan2(y0 - y1, x0 - x1)
    tips = [(x1 + head * math.cos(a + d), y1 + head * math.sin(a + d)) for d in (0.65, -0.65)]
    return [[(x0, y0), (x1, y1)], [tips[0], (x1, y1), tips[1]]]


def _closed(*pts): return [*pts, pts[0]]


def _bezier(a, b, c, d, n=14):
    '''Points of a cubic curve.'''
    return [tuple((1 - t) ** 3 * p + 3 * (1 - t) ** 2 * t * q + 3 * (1 - t) * t * t * r + t ** 3 * s for p, q, r, s in zip(a, b, c, d))
            for t in (k / n for k in range(n + 1))]


_QUAD = [(-7, -7), (7, -7), (7, 7), (-7, 7)]
_TRI = [(-8, -6.5), (8, -6.5), (0, 7.5)]
_HALF_QUAD, _HALF_TRI = [(-9, -6), (0, -6), (0, 6), (-9, 6)], [(0, -6), (9, 0), (0, 6)]
_CURVE = _bezier((-8, -6), (-4, 10), (4, -10), (8, 6))
_BRUSH = Icon([_oval(0, 0, 9, 9, n=24), *_arrow(0, 0, -6.5, 0, 3), *_arrow(0, 0, 6.5, 0, 3)])
_LENGTH = Icon([[(-9, -6), (-9, 6)], [(9, -6), (9, 6)], *_arrow(0, 0, -6.5, 0), *_arrow(0, 0, 6.5, 0)])

# by the value of a mode, or by the property of an on / off setting
ICONS = {
    'Tri/Quad':    Icon([_closed(*_HALF_QUAD), _closed(*_HALF_TRI)], [_HALF_TRI]),
    'Quad-Only':   Icon([_closed(*_QUAD)], [_QUAD], _QUAD),
    'Tri-Only':    Icon([_closed(*_TRI)], [_TRI], _TRI),
    'Edge-Only':   Icon([[(-7, -6), (7, 6)]], (), [(-7, -6), (7, 6)]),
    'Vertex-Only': Icon([_oval(0, 0, 6, 6)], (), [(0, 0)]),
    'o_polypen_automerge': Icon([*_arrow(-10, 0, -4, 0), *_arrow(10, 0, 4, 0), [(0, 3), (0, 9)], [(0, -3), (0, -9)]], (), [(0, 0)]),
    'SNAPPED':     Icon([_CURVE], (), [(-8, -6), (0, 0), (8, 6)]),
    'BRUSH':       _BRUSH,
    'FIXED':       _LENGTH,
    'Brush Size':  _BRUSH,
    'Fixed':       Icon([_closed((-9, -4.5), (9, -4.5), (9, 4.5), (-9, 4.5)), *([(x, -4.5), (x, 4.5)] for x in (-4.5, 0, 4.5))]),
    'Average':     Icon([[(-7, -8), (-7, 8)], [(0, -8), (0, -2)], [(7, -8), (7, 4)], [(-10, 1), (10, 1)]]),
    'Length':      _LENGTH,
    'GUIDE':       Icon([[(-10, 0), (10, 0)], *(_oval(x, 0, 2.6, 8) for x in (-6, 0, 6))], (), [(-10, 0), (10, 0)]),
    'CUT':         Icon([[(-9, 5), (9, 5)], [(-9, -5), (9, -5)], [(-3, -9), (3, 9)]], (), [(-3, -9), (3, 9)]),
    'GRAB':        Icon([a for x, y in ((9, 0), (-9, 0), (0, 9), (0, -9)) for a in _arrow(0, 0, x, y)]),
    'NUDGE':       Icon([_oval(-4, 0, 5, 5), *_arrow(1, 0, 10, 0)], [_oval(-4, 0, 5, 5)]),
    'NUDGE_LOOPS': Icon([_oval(0, y, 8.5, 2.8) for y in (6, 0, -6)]),
    'PINCH':       Icon([a for x in (-1, 1) for y in (-1, 1) for a in _arrow(9 * x, 9 * y, 2.5 * x, 2.5 * y)]),
    'MAGNIFY':     Icon([a for x in (-1, 1) for y in (-1, 1) for a in _arrow(2.5 * x, 2.5 * y, 9 * x, 9 * y)]),
    'ELBOW':       Icon([[(-6, 9), (-6, -1), (-1, -6), (9, -6)], [(1, 9), (1, 3), (3, 1), (9, 1)], [(-6, 5), (1, 5)], [(5, -6), (5, 1)], [(-3.5, -3.5), (1.8, 2.2)]]),
    'KNEE':        Icon([[(-5, 9), (-6, 3), (-5, -2), (-3, -9)], [(4, 9), (3, 1), (5, -9)], _oval(-4, 1, 2.5, 3.5)]),
    'EXTRA_-1':    Icon([_oval(0, 0, 6, 5), _oval(0, 0, 2.5, 2), [(-9, 0), (-6, 0)], [(6, 0), (9, 0)], [(-9, 9), (9, 9)], [(-9, -9), (9, -9)]]),
    'EXTRA_0':     Icon([[(-8, y), (8, y)] for y in (6, 0, -6)]),
    'EXTRA_2':     Icon([[(-8, 6), (8, 6)], [(-8, -6), (8, -6)], [(-8, 0), (0, 0)], [(8, 2.5), (3, 2.5), (0, 0), (3, -2.5), (8, -2.5)]]),
    'EXTRA_4':     Icon([[(-8, 8), (8, 8)], [(-8, -8), (8, -8)], [(-8, 0), (0, 0)], [(8, 5), (3, 5), (0, 0), (3, -5), (8, -5)], [(8, 1.7), (3, 1.7), (0, 0), (3, -1.7), (8, -1.7)]]),
}

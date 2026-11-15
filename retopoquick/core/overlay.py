'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson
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
Viewport overlay logic shared by RetopoQuick's drawing (no bpy / gpu needed, headless-testable).

- Color roles: one named role per kind of overlay (selection, hover, snapping, previews, brush,
  boundary, error, ...). Every color RetopoQuick draws is looked up by role, so a single option
  ('overlay color overrides') can change any of them. Values are validated and normalized.
- Screen scale: sizes are given in logical pixels and scaled by Blender's UI scale
  (Preferences > Interface > Resolution Scale, OS DPI) and line widths by its pixel size.
- Transient overlays: short-lived feedback (snap marker, error message) with an expiry time and
  the delay until the next one expires, so the caller schedules exactly one redraw to remove it
  (no stale overlay that waits for the next mouse move).
- Draw memo: caches a value for as long as a version key is unchanged, for results that draw
  callbacks would otherwise recompute every frame.
'''

import time

from ..config.overlay_theme import ROLE_DEFAULTS, ROLES, MISSING_ROLE, normalize_color, OverlayTheme


class ScreenScale:
    '''
    Logical pixels -> screen pixels. `ui_scale` is Blender's preferences.system.ui_scale (OS DPI x
    resolution scale; 0 in background mode), `pixel_size` its preferences.system.pixel_size
    (suggested line width), `custom` RetopoQuick's own multiplier.
    '''
    MIN_SCALE = 0.25

    def __init__(self, ui_scale=1.0, pixel_size=1.0, custom=1.0):
        self.ui_scale = max(self.MIN_SCALE, float(ui_scale or 0.0)) * max(self.MIN_SCALE, float(custom or 1.0))
        self.pixel_size = max(1.0, float(pixel_size or 1.0))

    @classmethod
    def from_preferences(cls, prefs, custom=1.0):
        system = getattr(prefs, 'system', None)
        return cls(getattr(system, 'ui_scale', 1.0), getattr(system, 'pixel_size', 1.0), custom)

    def size(self, px):
        '''Point radius, offset or distance in logical pixels.'''
        return px * self.ui_scale

    def width(self, px):
        '''Line width: never thinner than one device pixel.'''
        return max(1.0, px * self.pixel_size)

    def unscale(self, px):
        return px / self.ui_scale


class TransientOverlays:
    '''Short-lived overlays with an expiry time (`now` is injectable for tests).'''

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._items = {}

    def push(self, kind, data, duration):
        self._items[kind] = (data, self._clock() + max(0.0, float(duration)))

    def get(self, kind):
        item = self._items.get(kind)
        if item is None:
            return None
        if self._clock() >= item[1]:
            del self._items[kind]
            return None
        return item[0]

    def active(self):
        now = self._clock()
        for kind in [k for k, (_, t) in self._items.items() if now >= t]:
            del self._items[kind]
        return {k: d for k, (d, _) in self._items.items()}

    def next_expiry(self):
        '''Seconds until the next overlay expires (when a redraw is needed), or None.'''
        if not self._items:
            return None
        return max(0.0, min(t for _, t in self._items.values()) - self._clock())

    def remove(self, kind):
        self._items.pop(kind, None)

    def clear(self):
        self._items.clear()

    def __len__(self):
        return len(self.active())


class DrawMemo:
    '''
    Values computed once per version key. Draw callbacks look results up here instead of
    recomputing every frame; the key must include everything the value depends on.
    `is_valid(value)` can reject a cached value (e.g. a deleted mesh element).
    '''

    def __init__(self, max_entries=64):
        self.max_entries = max_entries
        self._data = {}
        self.hits = 0
        self.misses = 0

    def get(self, key, compute, is_valid=None):
        if key in self._data:
            value = self._data[key]
            if is_valid is None or is_valid(value):
                self.hits += 1
                return value
        self.misses += 1
        value = compute()
        if len(self._data) >= self.max_entries:
            self._data.clear()
        self._data[key] = value
        return value

    def clear(self):
        self._data.clear()

    def __len__(self):
        return len(self._data)

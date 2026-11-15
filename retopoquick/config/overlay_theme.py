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
Overlay color roles (pure Python, no bpy; also used by config.options.Themes).

Every color RetopoQuick draws in the viewport has a named role. Defaults reproduce RetopoQuick 3's
look; the color theme option and the 'overlay color overrides' option replace them per role.
Values are validated and normalized to RGBA floats in [0, 1].
'''

# role -> RGBA, the defaults match RetopoFlow 3's look (see config/options.py Themes)
ROLE_DEFAULTS = {
    # target geometry (selection colors follow the chosen color theme)
    'mesh':              (1.000, 1.000, 1.000, 1.000),
    'select':            (0.306, 0.812, 0.318, 1.000),
    'new':               (0.157, 1.000, 0.157, 1.000),
    'highlight':         (1.000, 1.000, 0.098, 1.000),     # hover / under the mouse
    'warn':              (0.430, 0.072, 0.030, 1.000),     # non-manifold / boundary problems
    'seam':              (0.859, 0.145, 0.071, 1.000),
    'pin':               (0.851, 0.784, 0.071, 1.000),
    'warning':           (0.714, 0.122, 0.000, 0.502),
    # selection box / paint
    'set select':        (1.000, 1.000, 1.000, 0.753),
    'add select':        (0.502, 1.000, 0.502, 0.753),
    'del select':        (1.000, 0.502, 0.502, 0.753),
    # tool previews and widgets
    'stroke':            (1.000, 1.000, 0.000, 1.000),
    'polystrips':        (0.000, 0.392, 0.098, 0.588),
    'strokes':           (0.000, 0.392, 0.353, 0.588),
    'tweak':             (0.898, 0.537, 0.102, 1.000),
    'relax':             (0.000, 0.529, 1.000, 1.000),
    'curve handle':      (1.000, 1.000, 1.000, 0.800),
    'boundary':          (1.000, 0.400, 0.100, 1.000),
    'projection':        (0.600, 0.800, 1.000, 0.600),     # surface projection preview
    # snapping feedback
    'snap vertex':       (1.000, 0.550, 0.100, 1.000),
    'snap edge':         (0.150, 0.850, 1.000, 1.000),
    'snap midpoint':     (1.000, 0.950, 0.200, 1.000),
    'snap border':       (0.000, 0.000, 0.000, 0.800),
    # symmetry planes (alpha comes from the symmetry effect option)
    'symmetry x':        (1.000, 0.200, 0.200, 1.000),
    'symmetry y':        (0.200, 1.000, 0.200, 1.000),
    'symmetry z':        (0.200, 0.200, 1.000, 1.000),
    # error feedback
    'error':             (1.000, 0.250, 0.250, 1.000),
    'error text':        (1.000, 1.000, 1.000, 1.000),
    'error background':  (0.150, 0.000, 0.000, 0.850),
}
ROLES = tuple(ROLE_DEFAULTS)

# color for a role that does not exist: loud on purpose
MISSING_ROLE = (1.000, 0.251, 1.000, 1.000)

SNAP_KIND_ROLES = {
    'FEATURE_VERTEX':   'snap vertex',
    'SOURCE_VERTEX':    'snap vertex',
    'TARGET_VERTEX':    'snap vertex',
    'FEATURE_EDGE':     'snap edge',
    'TARGET_EDGE':      'snap edge',
    'FEATURE_MIDPOINT': 'snap midpoint',
    'TARGET_MIDPOINT':  'snap midpoint',
}


def normalize_color(value):
    '''
    RGBA tuple of floats in [0, 1] from 3 or 4 numbers (0..1 floats, or 0..255 ints when any
    component is above 1), or a '#RRGGBB' / '#RRGGBBAA' string. Raises ValueError otherwise.
    '''
    if isinstance(value, str):
        h = value.strip().lstrip('#')
        if len(h) not in (6, 8) or any(c not in '0123456789abcdefABCDEF' for c in h):
            raise ValueError(f'invalid hex color {value!r}')
        comps = [int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2)]
    else:
        try:
            comps = [float(c) for c in value]
        except (TypeError, ValueError):
            raise ValueError(f'invalid color {value!r}') from None
        if len(comps) not in (3, 4):
            raise ValueError(f'color needs 3 or 4 components, got {len(comps)}')
        if any(c != c or c in (float('inf'), float('-inf')) for c in comps):
            raise ValueError(f'color has non-finite components: {value!r}')
        if any(c > 1.0 for c in comps):
            comps = [c / 255 for c in comps]
    if len(comps) == 3:
        comps.append(1.0)
    return tuple(min(1.0, max(0.0, c)) for c in comps)


class OverlayTheme:
    '''
    Colors by role: built-in defaults, then the theme (e.g. the chosen selection color), then
    user overrides. Invalid overrides are ignored and reported in `problems`.
    '''

    def __init__(self, theme=None, overrides=None):
        self.problems = []
        self._colors = dict(ROLE_DEFAULTS)
        for source, values in (('theme', theme or {}), ('override', overrides or {})):
            for role, value in values.items():
                if role not in ROLE_DEFAULTS:
                    self.problems.append(f'{source}: unknown role {role!r}')
                    continue
                try:
                    self._colors[role] = normalize_color(value)
                except ValueError as e:
                    self.problems.append(f'{source} {role!r}: {e}')

    def __getitem__(self, role):
        return self._colors.get(role, MISSING_ROLE)

    def color(self, role, alpha=None):
        c = self[role]
        return c if alpha is None else (*c[:3], max(0.0, min(1.0, float(alpha))))

    def snap_color(self, kind):
        return self[SNAP_KIND_ROLES.get(kind, 'snap vertex')]

    def as_dict(self):
        return dict(self._colors)

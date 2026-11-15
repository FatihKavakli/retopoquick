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
Contextual status bar (M21). One place decides what Blender's status bar says during a session:

    curve handle under the mouse  >  widget state (stroke, box, line, brush sizing)  >
    tool state (moving, brushing, insert preview)  >  the tool's idle text (RQTool.statusbar)

Texts use {{keymap action}} references, substituted with the user's current keys. The status bar
is only written when the resolved text changes (checked once per event, no redraw otherwise).
RF-level operations (rotate / scale selected) write their own text and are left alone.
'''

import re

from ...config.options import options

MOVE = '{{confirm}} Confirm (or release the drag)\t{{cancel}} Cancel'

# tool state -> text, for every tool (a tool's `statusbar_states` overrides / adds)
TOOL_STATES = {
    'move':              'Moving: ' + MOVE,
    'grab':              'Moving: ' + MOVE,
    'move all':          'Moving: ' + MOVE,
    'move handle':       'Moving handle: ' + MOVE,
    'move after select': 'Moving: release to confirm\t{{cancel}} Cancel',
    'loop slide':        'Sliding loop: ' + MOVE,
    'rotate':            'Rotating: ' + MOVE,
    'scale':             'Scaling: ' + MOVE,
}

# widget state -> text (the widget runs before the tool)
WIDGET_STATES = {
    'stroking':     'Drawing stroke: release to create geometry\t{{cancel}} Cancel',
    'brush sizing': 'Brush size: move the mouse\t{{confirm}} Confirm\t{{cancel}} Cancel',
    'change':       'Adjusting brush: move the mouse\t{{confirm}} Confirm\t{{cancel}} Cancel',
    'line':         'Drawing cut line: release to cut\t{{cancel}} Cancel',
    'box':          'Box select: release to select\t{{cancel}} Cancel',
}

CURVE_HOVER = {
    'point':  'Curve point: drag to move\t{{curve handle type}} Handle type\t{{curve handle remove}} Remove point',
    'handle': 'Curve handle: drag to shape the curve',
    'curve':  '{{curve handle insert}} Insert a curve point here (double-click and hold: insert and drag)',
}
CURVE_DRAG = 'Dragging curve handle: release to confirm\t{{cancel}} Cancel'


class RQContext_StatusBar:

    def substitute_keymaps(self, mdown, wrap='`', pre='', post='', separator=', ', onlyfirst=None):
        if type(wrap) is str: wrap_pre, wrap_post = wrap, wrap
        else: wrap_pre, wrap_post = wrap
        while True:
            m = re.search(r'{{(?P<action>[^}]+)}}', mdown)
            if not m: break
            action = { s.strip() for s in m.group('action').split(',') }
            sub = f'{pre}{wrap_pre}' + self.actions.to_human_readable(action, sep=f'{wrap_post}{separator}{wrap_pre}', onlyfirst=onlyfirst) + f'{wrap_post}{post}'
            mdown = mdown[:m.start()] + sub + mdown[m.end():]
        return mdown


    def statusbar_text(self):
        '''The raw status text (with {{keymap}} references) for the current state.'''
        rftool = self.rftool
        state = self.fsm.state
        if state == 'curve handle':
            return CURVE_DRAG
        if state != 'main':
            return None                                     # RF-level operation: it writes its own text
        hov = getattr(self, '_ch_hover', None)
        if hov is not None and self.ch_visible():
            return CURVE_HOVER.get(hov[1])
        if self.__dict__.get('_rg_hover') is not None:          # (a plain dict lookup: this runs every event)
            rg = self.rg_status()
            if rg: return rg
        w = rftool.rfwidget
        if w is not None and w._fsm.state in WIDGET_STATES:
            return WIDGET_STATES[w._fsm.state]
        tstate = rftool._fsm.state
        own = getattr(rftool, 'statusbar_states', {})
        text = own.get(tstate, TOOL_STATES.get(tstate))
        if callable(text): text = text(rftool)
        if text: return f'{rftool.label}: {text}'
        text = rftool.statusbar
        if self.ch_option_key() in options.default_options and rftool.name not in ('Tweak', 'Relax'):
            text += '\t{{curve handles toggle}} ' + ('Hide' if self.ch_visible() else 'Show') + ' Curve'
            note = getattr(self, '_ch_note', None) if self.ch_visible() else None
            if note: text += '\t' + note
        ret = getattr(self, '_rftool_return', None)
        prefix = f'{ret.label} → {rftool.label}' if ret and ret != rftool else rftool.label
        return f'{prefix}: {text}'

    def update_statusbar(self, *, force=False):
        raw = self.statusbar_text()
        if raw is None: return
        if not force and raw == getattr(self, '_statusbar_raw', None): return
        self._statusbar_raw = raw
        text = self.substitute_keymaps(raw, wrap='', pre='', post=':', separator='/', onlyfirst=2)
        self.context.workspace.status_text_set(text.replace('\t', '    '))

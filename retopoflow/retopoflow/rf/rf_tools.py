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

# the order of these tools dictates the order tools show in UI
from ..rftool_select.select         import Select
from ..rftool_contours.contours     import Contours
from ..rftool_polystrips.polystrips import PolyStrips
from ..rftool_strokes.strokes       import Strokes
from ..rftool_patches.patches       import Patches
from ..rftool_polypen.polypen       import PolyPen
from ..rftool_knife.knife           import Knife
from ..rftool_tweak.tweak           import Tweak
from ..rftool_relax.relax           import Relax

from ..rftool import RFTool

from ...config.options import options
from ...config import identity

class RetopoFlow_Tools:

    def setup_rftools(self):
        self.rftool = None

        # Set class-level flag before creating any tools
        RFTool.defer_recomputing = True

        # Init tools
        self.rftools = [rftool(self) for rftool in RFTool.registry]

        self._rftool_return = None

        # Now allow computations
        RFTool.defer_recomputing = False

        # Force update on the tool that will be active
        # starting_tool = next((t for t in self.rftools if t.name == options['starting tool']), self.rftools[0])
        # if hasattr(starting_tool, 'update'):
        #     starting_tool.update()

    def reset_rftool(self):
        self.rftool._reset()

    def _select_rftool(self, rftool, *, reset=True, quick=False):
        assert rftool in self.rftools

        # return if tool already set
        if rftool == self.rftool:
            if reset: self.reset_rftool()
            return False

        # the previous tool stops being active: an unfinished operation is cancelled and its
        # timers/widget states end with it (nothing keeps running for an invisible tool)
        if self.rftool is not None:
            self.rftool.deactivate('quick switch' if quick else 'tool switch')
        self.rftool = rftool
        self.rftool.activate('quick switch' if quick else 'tool switch')
        if reset:
            self.reset_rftool()
        self._update_rftool_ui()
        self.update_ui()
        if quick:
            self.rftool._callback('quickswitch start')
        return True

    def _update_rftool_ui(self):
        rftool = self.rftool
        shown = self._rftool_return if (rftool.embedded and self._rftool_return) else rftool     # (an embedded tool: its host's button)
        for ui, prefix in ((self.ui_main, 'tool'), (self.ui_tiny, 'ttool')):
            e = ui.getElementById(f'{prefix}-{shown.name.lower()}')
            if e is not None: e.checked = True       # (an embedded tool before its host is known: no button)
        self.ui_main.dirty(cause='changed tools', children=True)
        self.ui_tiny.dirty(cause='changed tools', children=True)

        self.update_statusbar(force=True)       # M21: contextual status bar (rf_statusbar.py)
        ret = self._rftool_return
        self.header_text_set(f'{identity.PRODUCT_NAME}: {ret.label} → {rftool.label} (quick switch)' if ret and ret != rftool else f'{identity.PRODUCT_NAME}: {rftool.label}')

    def select_rftool(self, rftool, *, reset=True):
        self._rftool_return = None          # was `self.rftool_return` (typo, RF3-011)
        if self._select_rftool(rftool, reset=reset):
            # remember this tool as last used, so clicking diamond can start with this tool
            options['starting tool'] = rftool.name
            return True
        return False

    def quick_select_rftool(self, rftool, *, reset=True):
        prev_tool = self.rftool
        if self._select_rftool(rftool, reset=reset, quick=True):
            self._rftool_return = prev_tool
            self._update_rftool_ui()

    def quick_restore_rftool(self, *, reset=True):
        if not self._rftool_return: return
        self.select_rftool(self._rftool_return, reset=reset)    # clears _rftool_return
        self._update_rftool_ui()                                 # drop the "A -> B" status text


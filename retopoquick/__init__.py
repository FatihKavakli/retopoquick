'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore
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


# initialize deep debugging as early as possible
from .lib.deepdebug import DeepDebug
DeepDebug.init(
    fn_debug='RetopoQuick_debug.txt',
    clear=True,                         # clear deep debugging file every Blender session
    enable_only_once=True,              # only allow this feature to be enabled for one session
)



#################################################################################################################################
# (for a legacy add-on install; as an extension Blender reads blender_manifest.toml)
bl_info = {
    "name":         "RetopoQuick",
    "description":  "A suite of retopology tools for Blender through a unified retopology mode",
    "author":       "Fatih Kavaklı (based on RetopoFlow by Orange Turbine)",
    "blender":      (3, 6, 0),
    "version":      (1, 0, 0),
    "location":     "View 3D > Header",
    "category":     "3D View",
}


import bpy
def register():   pass
def unregister(): pass


from .lib import term_printer
if bpy.app.background:
    term_printer.boxed(
        f'Blender is running in background',
        f'Skipping any further initialization',
        title='RetopoQuick', margin=' ', sides='double', color='black', highlight='blue',
    )

else:
    from . import registration
    def register():   registration.register()
    def unregister(): registration.unregister()

'''
Copyright (C) 2023 CG Cookie
Modified for RetopoQuick by Fatih Kavaklı, 2026 (see README.md, Attribution).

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

from inspect import signature

import bpy

from .blender import BlenderSettings



class BlenderContext(BlenderSettings):

    def register_blender_change_callback(self, fn):
        self._storerestore.register_storage_change_callback(fn)



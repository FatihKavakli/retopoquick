# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
RetopoQuick: How to Use. The guide ships inside the add-on (help/index.html is the overview, help/<tool>.html
the full page of each tool, sharing style.css and guide.js) and opens in the system's web browser; no website needed.
'''

from pathlib import Path

import bpy
from bpy.props import StringProperty

HELP_DIR = Path(__file__).resolve().parent.parent / 'help'


def help_page(page=''):
    '''The guide's file for `page` (a tool's display name such as 'Build', or '' for the whole guide).'''
    name = (page or 'index').strip().lower()
    path = HELP_DIR / f'{name}.html'
    return path if path.is_file() else HELP_DIR / 'index.html'


class RETOPOQUICK_OT_how_to_use(bpy.types.Operator):
    """Open the RetopoQuick guide in your web browser"""
    bl_idname = 'retopoquick.how_to_use'
    bl_label = 'How to Use'
    bl_options = {'INTERNAL'}

    page: StringProperty(name='Page', description='Tool to open the guide at (empty: the whole guide)', default='')

    @classmethod
    def description(cls, context, properties):
        return f'Open the guide at {properties.page} in your web browser' if properties.page else cls.__doc__

    def execute(self, context):
        path = help_page(self.page)
        if not path.is_file():
            self.report({'ERROR'}, f'RetopoQuick: the guide is missing ({path})')
            return {'CANCELLED'}
        bpy.ops.wm.url_open(url=path.as_uri())
        return {'FINISHED'}


CLASSES = [RETOPOQUICK_OT_how_to_use]

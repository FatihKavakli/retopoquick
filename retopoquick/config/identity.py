# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''
Product identity (pure Python, no bpy): the user-facing product name and the display names and
descriptions of the tools.

Some internal identifiers stay as they were, because the user's saved settings use them: the
tool `name` ('PolyStrips'), option keys such as 'polystrips radius', keymap actions such as
'polystrips tool'. Package, modules, classes, operator ids (`retopoquick.*`) and settings files
(RetopoQuick_*.json; the legacy RetopoFlow_*.json are adopted) carry RetopoQuick's own names.
Only what the user reads goes through this module:

    internal id ('PolyStrips') -> TOOLS -> display name ('Build') -> UI

RetopoQuick is based on RetopoFlow by CG Cookie / Orange Turbine (GPL); UPSTREAM_NAME is used where
the text really means that project (attribution, its website, issue tracker and update server).
'''

PRODUCT_NAME = 'RetopoQuick'
UPSTREAM_NAME = 'RetopoFlow'
ATTRIBUTION = f'{PRODUCT_NAME} is based on {UPSTREAM_NAME} by CG Cookie / Orange Turbine (GNU GPL).'

# internal tool name -> (display name, description). Descriptions say what the tool does now.
TOOLS = {
    'PolyPen':    ('Draw',    'Create and edit topology directly on the surface, vertex by vertex'),
    'PolyStrips': ('Build',   'Build connected strips of quads by drawing strokes on the surface'),
    'Strokes':    ('Trace',   'Create topology by tracing a path across the surface'),
    'Contours':   ('Contour', 'Generate loops around cylindrical forms from surface contours'),
    'Patches':    ('Patch',   'Create controlled topology patches inside selected boundaries'),
    'Tweak':      ('Sculpt',  'Move and reshape topology with interactive brush controls'),
    'Relax':      ('Relax',   'Even out topology while preserving the surface shape'),
    'Anatomy':    ('Anatomy', 'Place ready-made joint topology on a limb and adjust it before it becomes mesh'),
    'Knife':      ('Cut',     'Cut topology across the surface'),
}

# features that are not RFTools (status bar, panels, operators, help)
FEATURES = {
    'regional':        'Smart Fill',       # Regional Auto Retopo
    'curve handles':   'Curve',
    'mirror':          'Symmetry',
    'cleanup':         'Repair',           # Mesh Cleanup
    'health':          'Topology Health',
    'autofill':        'Auto Fill',
    'even':            'Even',             # Even Selection
    'diamond':         'Diamond',          # Diamond Bevel / Diamond Junction
    'twist':           'Twist',            # Twist Loops
    'edit as curve':   'Curve Edit',
    'rotate topology': 'Flow Rotate',
}

DESCRIPTIONS = {
    'Smart Fill':      'Automatically generate topology for an empty region',
    'Curve':           'Edit and manipulate curve-based topology paths',
    'Symmetry':        'Mirror topology across the selected symmetry axis',
    'Repair':          'Analyze and repair common mesh topology problems',
    'Topology Health': 'Inspect topology quality and identify potential issues',
    'Auto Fill':       'Automatically fill a valid boundary using topology-aware generation',
    'Even':            'Redistribute the selected topology evenly',
    'Diamond':         'Crease an edge chain with two parallel edge rows capped by diamond quads',
    'Twist':           'Twist the selected edge loops about their own axes',
    'Curve Edit':      'Edit the selected topology as a curve',
    'Flow Rotate':     'Rotate the topology flow of a face region inside its boundary',
}


def tool_label(name):
    '''Display name of a tool from its internal name (unknown names are returned unchanged).'''
    return TOOLS.get(name, (name, ''))[0]


def tool_description(name, default=''):
    return TOOLS.get(name, (None, default))[1] or default


# Old user-facing names that must not appear in user-facing text any more (terminology test).
OBSOLETE_TERMS = (
    'RetopoFlow', 'Retopoflow', 'RETOPOFLOW', 'Retopo Flow',
    'PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Patches', 'Regional Auto Retopo', 'Tweak',
    'Knife', 'Curve Handles', 'Curve handles', 'Mesh Cleanup', 'AutoFill', 'Even Selection',
    'Diamond Junction', 'Diamond Bevel', 'Twist Loops', 'Edit as Curve', 'Topology Rotate', 'Rotate Topology',
)

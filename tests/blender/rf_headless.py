"""Load RetopoFlow 3 modules in Blender background mode (test-only shim, no add-on changes).

RF3 cannot be imported headless as shipped (known issue RF3-018):
  1. config/options.py queries GPU info at import time -> needs `gpu.init()` in background.
  2. ui_document.py builds a UI_Document at import time, which reads Globals.drawing,
     and Drawing.initialize() is skipped when bpy.app.background is True.

`load()` works around both *in the test process only*: it calls gpu.init() and registers a
minimal stand-in for the Drawing singleton that answers get_dpi_mult(). Anything else
the stand-in is asked for raises, so tests can never silently depend on real drawing.

The add-on folder is imported as the package `retopoflow` from the repository root.
"""

import importlib
import sys

from tests.common import REPO_DIR

_loaded = False


class HeadlessDrawingStub:
    """Answers only what module import needs; everything else raises."""

    def get_dpi_mult(self):
        return 1.0

    def __getattr__(self, name):
        raise AttributeError(f'HeadlessDrawingStub has no {name!r}: this code path needs a real 3D View')


def load():
    global _loaded
    if _loaded:
        return sys.modules['retopoflow']
    import gpu
    gpu.init()
    if str(REPO_DIR) not in sys.path:
        sys.path.insert(0, str(REPO_DIR))
    from retopoflow.addon_common.common.globals import Globals
    if Globals.drawing is None:
        Globals.set(HeadlessDrawingStub(), 'drawing')
    importlib.import_module('retopoflow.config.options')
    _loaded = True
    return sys.modules['retopoflow']


def module(name):
    """Import `retopoflow.<name>` after load()."""
    load()
    return importlib.import_module(f'retopoflow.{name}')

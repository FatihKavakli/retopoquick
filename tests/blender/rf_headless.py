"""Load RetopoFlow modules in Blender background mode for tests.

Since Milestone 03 (RF3-018 fixed) the add-on imports headless as shipped: no gpu.init(),
no Drawing stand-in. This helper only puts the repository root on sys.path and imports the
add-on folder as the package `retopoflow`.
"""

import importlib
import sys

from tests.common import REPO_DIR


def load():
    if str(REPO_DIR) not in sys.path:
        sys.path.insert(0, str(REPO_DIR))
    importlib.import_module('retopoquick.config.options')
    return sys.modules['retopoquick']


def module(name):
    """Import `retopoquick.<name>` after load()."""
    load()
    return importlib.import_module(f'retopoquick.{name}')

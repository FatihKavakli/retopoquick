"""Shared helpers for the unit (U) and Blender background (B) test suites."""

from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = TESTS_DIR.parent
ADDON_DIR = REPO_DIR / 'retopoquick'
OUT_DIR = TESTS_DIR / '_out'

"""Backend-neutral mesh validation utilities (pure Python, usable inside and outside Blender)."""

from .integrity import (  # noqa: F401
    MeshData,
    MeshReport,
    check_mesh,
    compare_expectations,
    format_reports,
    geometry_fingerprint,
)

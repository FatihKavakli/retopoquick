"""Catalog of known RetopoFlow 3.4.11 defects and a decorator for tests that reproduce them.

A test decorated with `@known_issue('RF3-XXX')` asserts the *correct* behavior.
While the defect exists the test fails and is reported as XFAIL (expected failure).
When a later milestone fixes the defect the test passes, is reported as XPASS, and
the baseline comparison flags it so the decorator can be removed deliberately.

IDs refer to docs/milestones/RF3_Audit_M00.md (section 20) and RF4_Gap_Analysis_M01.md.
"""

import unittest

KNOWN_ISSUES = {
    'RF3-001': 'RFTarget._clean_mesh removes the previous Mesh datablock even when other objects use it '
               '(Blender then deletes those other objects)',
    'RF3-002': 'Normalization rescales source/target matrix_world; restore uses averaged ratio',
    'RF3-003': '@classmethod @property (RFTool.icon_id, SessionOptions.data) evaluates to a method on Python 3.13',
    'RF3-004': 'Emergency bail skips end(): target stays hidden, sources stay scaled',
    'RF3-005': 'RFTarget setup permanently adds Mirror and Displace modifiers to the target object',
    'RF3-006': 'RFMesh setup runs obj.data.validate() on user meshes (sources and target)',
    'RF3-007': 'RFMeshRender gathers BMesh data on worker threads (thread-unsafe)',
    'RF3-008': 'Undo stores full RFTarget deep copies (memory/time per step)',
    'RF3-009': 'blenderregister fallback panel imports from a non-existent relative path',
    'RF3-010': 'RetopoFlow_FSM.draw_rotate_post2d is defined twice; rotate visualization is shadowed',
    'RF3-011': 'select_rftool sets rftool_return (typo); quick_restore_rftool never clears _rftool_return',
    'RF3-012': 'RetopoFlow_Sources.get/set_source_snap reference undefined RFContext_Sources',
    'RF3-013': 'UndoStack.break_repeatable mutates an immutable namedtuple',
    'RF3-015': 'Strokes.extrude_t is a stub (only alerts "not handled, yet")',
    'RF3-017': 'Add-on register() is a no-op in background mode (add-on cannot be registered headless)',
    'RF3-018': 'Importing config.options requires an initialized GPU module and a Drawing instance',
    'RF3-019': 'Relative imports that point at missing modules (e.g. updater_ops -> .addon_updater; updater fails to initialize)',
}


# Defects fixed so far: id -> milestone. Their tests no longer carry @known_issue and now
# guard against regression as ordinary tests.
FIXED = {
    'RF3-016': 'M17 (empty 2D path removed; methods STEPS / RK4 implemented in rfmesh/relax_solver.py)',
    'RF3-014': 'M16 (Tweak rewritten on rfmesh/tweak_brush.py; the symmetry mask is applied through to_local / exclude)',
    'RF3-001': 'M03 (target written in place via rfmesh/mesh_io.py)',
    'RF3-003': 'M03 (classproperty descriptor)',
    'RF3-005': 'M03 (Mirror modifier created on demand; no Displace modifier)',
    'RF3-006': 'M03 (repair on a temporary copy in rfmesh/mesh_io.py)',
    'RF3-009': 'M03 (fallback panel import path)',
    'RF3-012': 'M03 (RetopoFlow_Sources name)',
    'RF3-018': 'M03 (gpu info queried only outside background mode; UI_Document tolerates no Drawing)',
    'RF3-011': 'M04 (select_rftool clears _rftool_return; quick restore updates status)',
    'RF3-004': 'M04 (end() runs on emergency bail, failed start and Blender-initiated cancel; verified by GUI test)',
    'RF3-015': 'M13 (T strips built by rfmesh/stroke_ops.extrude_t; Flat / Adapt extrapolation)',
    'RF3-019': 'Phase 3c (the modules with the broken imports, updater / session, are removed)',
    'RF3-010': 'Phase 3c (rf_fsm.py, the session state machine with the shadowed method, is removed)',
}


def known_issue(issue_id):
    """Mark a test as reproducing a known defect (reported as XFAIL until fixed)."""
    if issue_id not in KNOWN_ISSUES:
        raise KeyError(f'unknown issue id {issue_id}')

    def deco(fn):
        fn = unittest.expectedFailure(fn)
        fn.known_issue = issue_id
        return fn
    return deco

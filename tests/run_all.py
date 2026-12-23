"""Run every automated test and write one comparable results file.

    python tests/run_all.py [--blender PATH] [--no-perf] [--no-blender] [--save-baseline NAME]

Categories in the output:
    U  unit / static tests, system Python, no Blender
    B  Blender background tests (`blender -b --factory-startup`), real bpy/bmesh
Interactive viewport (I) and manual visual (V) checks are NOT automated; see tests/manual/.

Blender is located via --blender, the RF_BLENDER environment variable, or a list of
common install paths. If none is found, the B suite is reported as "not run" (never as passed).

Output: tests/_out/results_latest.json (+ a timestamped copy). With --save-baseline NAME the
file is also copied to tests/baseline/NAME.json for later comparison (tests/compare_results.py).
Exit code 1 if any test fails, errors or unexpectedly passes.
"""

import io
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tests.common import OUT_DIR  # noqa: E402
from tests.common.known_issues import KNOWN_ISSUES  # noqa: E402
from tests.common.results import run_suite, summarize  # noqa: E402

CANDIDATE_BLENDERS = [
    r'D:\SteamLibrary\steamapps\common\Blender\blender.exe',
    r'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe',
    r'C:\Program Files\Blender Foundation\Blender 4.2\blender.exe',
    r'C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe',
    '/Applications/Blender.app/Contents/MacOS/Blender',
    '/usr/bin/blender',
]


def find_blender(explicit):
    for c in [explicit, os.environ.get('RF_BLENDER')] + CANDIDATE_BLENDERS:
        if c and Path(c).is_file():
            return c
    return shutil.which('blender')


def git_info():
    def run(*a):
        try:
            return subprocess.run(['git', *a], cwd=REPO, capture_output=True, text=True, timeout=30).stdout.strip()
        except Exception:
            return None
    return {'commit': run('rev-parse', 'HEAD'), 'branch': run('rev-parse', '--abbrev-ref', 'HEAD'),
            'dirty': bool(run('status', '--porcelain'))}


def main():
    # the add-on's persisted options as they are before any test runs (restored at the end)
    options_file = REPO / 'retopoquick' / 'RetopoQuick_options.json'
    options_saved = options_file.read_bytes() if options_file.exists() else None
    argv = sys.argv[1:]
    opt = lambda k: argv[argv.index(k) + 1] if k in argv else None
    out = {
        'meta': {'started': time.strftime('%Y-%m-%dT%H:%M:%S'), 'host_python': sys.version.split()[0],
                 'platform': platform.platform(), 'git': git_info()},
        'known_issues': KNOWN_ISSUES,
        'not_automated': 'Interactive viewport (I) and manual visual (V) checks: see tests/manual/CHECKLIST.md',
    }

    # ---- U: unit/static tests in this Python --------------------------------------------
    suite = unittest.defaultTestLoader.discover(str(REPO / 'tests' / 'unit'), top_level_dir=str(REPO))
    buf = io.StringIO()
    out['tests'] = run_suite(suite, category='U', stream=buf)
    print(buf.getvalue())

    # ---- B: Blender background suite ------------------------------------------------------
    blender = None if '--no-blender' in argv else find_blender(opt('--blender'))
    if not blender:
        out['blender'] = {'status': 'not run',
                          'reason': 'Blender executable not found' if '--no-blender' not in argv else 'disabled by --no-blender'}
        print('\n*** Blender background tests NOT RUN:', out['blender']['reason'])
    else:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        bjson = OUT_DIR / 'blender_results.json'
        blog = OUT_DIR / 'blender_run.log'
        if bjson.exists():
            bjson.unlink()
        cmd = [blender, '-b', '--factory-startup', '--python',
               str(REPO / 'tests' / 'blender' / 'run_blender_suite.py'), '--', '--out', str(bjson)]
        if '--no-perf' in argv:
            cmd.append('--no-perf')
        t0 = time.perf_counter()
        with open(blog, 'w', encoding='utf-8', errors='replace') as log:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=3600)
        elapsed = round(time.perf_counter() - t0, 1)
        if bjson.exists():
            b = json.loads(bjson.read_text(encoding='utf-8'))
            out['blender'] = {'status': 'ran', 'exit_code': proc.returncode, 'elapsed_s': elapsed,
                              'log': str(blog.relative_to(REPO)), **b['meta']}
            out['tests'] += b['tests']
            for k in ('fixtures', 'perf', 'fixtures_error', 'perf_error'):
                if k in b:
                    out[k] = b[k]
        else:
            out['blender'] = {'status': 'crashed', 'exit_code': proc.returncode, 'elapsed_s': elapsed,
                              'log': str(blog.relative_to(REPO))}
            print(f'\n*** Blender suite produced no results (exit {proc.returncode}); see {blog}')

    # ---- G: GUI acceptance (windowed Blender; opt-in because a window opens) --------------
    # RetopoFlow persists its options in the add-on folder: every G script starts from the defaults
    # (tests changed options and the next script inherited them), the user's file is put back after.
    def gui_run(cmd, **kwargs):
        if options_file.exists(): options_file.unlink()
        # (the window is moved onto the test monitor: tests/common/test_window.py, RQ_TEST_WINDOW)
        from tests.common import test_window
        return test_window.run(cmd, **kwargs)
    if '--gui' in argv and blender:
        # (phase 3c: the session cycles went with the modal session; the native tool suites below cover the tools)
        out['gui'] = {'status': 'ran'}
        # picking probe (HOTFIX 13A): no element picked far from the mouse / on a hidden back side
        pjson = OUT_DIR / 'picking_probe.json'
        if pjson.exists():
            pjson.unlink()
        with open(OUT_DIR / 'picking_probe.log', 'w', encoding='utf-8', errors='replace') as log:
            gui_run([blender, '--factory-startup', '--python',
                            str(REPO / 'tests' / 'gui' / 'gui_probe_picking.py'), '--', '--out', str(pjson)],
                           stdout=log, stderr=subprocess.STDOUT, timeout=1200)
        if pjson.exists():
            pr = json.loads(pjson.read_text(encoding='utf-8'))
            for s in pr['setups']:
                bad = sum(s['far'].values()) + s.get('back_side', 0)
                out['tests'].append({
                    'id': 'tests.gui.picking_' + ''.join(ch if ch.isalnum() else '_' for ch in s['setup']).strip('_'),
                    'category': 'G', 'status': 'pass' if bad == 0 and sum(s['hits'].values()) > 0 else 'fail',
                    'duration_s': None, 'known_issue': None,
                    'description': 'click picking returns only elements near the mouse (mirror images in the target frame)',
                    'message': f"hits {s['hits']} far {s['far']} back side {s.get('back_side', 0)} {s['examples'][:2]}"[:2000],
                })
            if pr.get('errors'):
                out['tests'].append({'id': 'tests.gui.picking_script', 'category': 'G', 'status': 'error', 'duration_s': None,
                                     'known_issue': None, 'description': '', 'message': pr['errors'][0][:2000]})
        else:
            out['tests'].append({'id': 'tests.gui.picking_script', 'category': 'G', 'status': 'error', 'duration_s': None,
                                 'known_issue': None, 'description': '', 'message': 'picking probe produced no results'})
        # scenario scripts (HOTFIX 13A): one G test per scenario
        for script, prefix, desc in (
                ('gui_polystrips_hotfix.py', 'polystrips', 'PolyStrips stroke scenario (start position, duplicates, mirror, width)'),
                ('gui_strokes_hotfix.py', 'strokes', 'Strokes neighbour connection scenario'),
                ('gui_contours.py', 'contours', 'Contours (M14) method / extension / twist / count scenario'),
                ('gui_patches.py', 'patches', 'Patches / Patch Solver / AutoFill (M15) scenario'),
                ('gui_tweak.py', 'tweak', 'Tweak brush (M16) modes / masks / pins / occlusion / transform / mirror / dense scenario'),
                ('gui_relax.py', 'relax', 'Relax engine (M17) distribution / masks / curved / occlusion / transform / mirror / dense scenario'),
                ('gui_helper_operators.py', 'helper_ops', 'Standalone helper operators (M18): registration, poll, run, undo / redo, inside RetopoFlow'),
                ('gui_cleanup.py', 'cleanup', 'Mesh cleanup operators + Topology Health panel (M20): analyze, select, repairs, undo / redo, scope, scale, preview'),
                ('gui_curve_handles.py', 'curve_handles', 'Shared curve handles in RetopoFlow (M19): edge paths, face strips, patches, drag / cancel / undo, types, mirror, scale, dense'),
                ('gui_patch_controls.py', 'patch_controls', 'Patch revision: density rings, flow, smoothing, strategy, transition, corner drag, confirm / undo / redo, cancel, curved, mirror, drawing'),
                ('gui_regional.py', 'regional', 'Regional Auto Retopo: hover ghost fill, cache, single / double click, Esc, undo / redo, invalid, drawn boundary, mirror, dense'),
                ('gui_tool_fixes.py', 'tool_fixes', 'Critical tool fixes: shared proximity merge, PolyStrips rings / junctions / preview, Strokes circle seam, Tweak gestures, brush off the source, no Displace'),
                ('gui_ui_ux.py', 'ui_ux', 'UI / UX (M21): contextual status bar, header, settings persistence, panels, messages, pie menu, Blender menus / tooltips'),
                ('gui_input_events.py', 'input_events', 'Real window events (event simulation): curve point double-click insertion / drag / Esc / undo / redo; Patch Shift / Alt / Ctrl wheel, confirm, undo'),
                ('gui_add_mesh.py', 'add_mesh', 'Add > Mesh > RetopoQuick: empty target, source link, Draw on the empty mesh (real events), re-entry, save / reload, undo / redo, failures'),
                ('gui_native_ui.py', 'native_ui', 'Native UI phase 1: Edit Mode toolbar tools, Properties > Tool > RetopoQuick panels, session start / end, symmetry, repair, Add Mesh'),
                ('gui_native_draw.py', 'native_draw', 'Native tools phase 3b: Draw without a session (real events): Ctrl click, select, drag, Esc, Shift loop cut, Alt Cut, Smart Fill, Blender undo / redo'),
                ('gui_native_build.py', 'native_build', 'Native tools phase 3b: Build without a session (real events): strip, undo / redo, cut count keys and panel, curve handles, brush size, width, key pass-through'),
                ('gui_build_pen.py', 'build_pen', 'Build with the Snapped size method: the pen (click / drag points, Backspace, Esc, Enter, close on the first point)'),
                ('gui_build_pen3d.py', 'build_pen3d', 'Build pen: the curve is made in the model space (a perspective view of a sphere: the great circle)'),
                ('gui_native_trace.py', 'native_trace', 'Native tools phase 3b: Trace without a session (real events): strokes, strip beside a selection, = / -, the panel counts, span pie, drag, Blender undo'),
                ('gui_native_contour.py', 'native_contour', 'Native tools phase 3b: Contour without a session (real events): cut loops, ring, = / -, Twist panel action, R rotate, drag slide, Blender undo / redo'),
                ('gui_guide_contour.py', 'guide_contour', 'Contour guide curve (real events): add, drag, cancel, insert, remove, apply, undo / redo, save / open, reopen, panel values'),
                ('gui_native_patch.py', 'native_patch', 'Native tools phase 3b: Patch without a session (real events): Blender loop select, preview, strategy / rings keys, F, panel Create Patch / Density, key pass-through'),
                ('gui_native_brush.py', 'native_brush', 'Native tools phase 3b: Sculpt and Relax without a session (real events): strokes, brush timer while held, F brush size, Blender undo'),
                ('gui_native_extras.py', 'native_extras', 'Native phase 3c-1: pin / unpin keys, symmetry display, status bar hints, save warning, Keymap panel'),
                ('gui_retopology_view.py', 'retopology_view', 'Retopology View: Solid with object colors, Retopology overlay, dark sources, orange retopology mesh in front, and back'),
                ('gui_native_preview.py', 'native_preview', 'Live feedback: previews redrawn per mouse move (Draw Ctrl preview, Build / Trace / Contour strokes, Patch, brushes), continuous Relax, Escape, tool switch'),
                ('gui_topology_diagnostics.py', 'topology_diagnostics', 'Topology diagnostics: n-gons red, triangles yellow, live after Blender edits; the toggle'),
                ('gui_tool_icons.py', 'tool_icons', "RetopoQuick's own toolbar icons load and show (Draw)"),
                ('gui_anatomy.py', 'anatomy', 'Anatomy tool (real events): pick, handles, cancel, density, create, undo / redo, selected faces'),
                ('gui_anatomy_presets.py', 'anatomy_presets', 'topology presets (real events): made from faces, points, loop counts, bar, place, drag, create, undo'),
                ('gui_tool_bar.py', 'tool_bar', 'Settings bar in the view (real events): every tool, pick a mode, step / drag / cancel a number, no click reaches the tool')):
            if not (REPO / 'tests' / 'gui' / script).exists(): continue
            sjson = OUT_DIR / (Path(script).stem + '.json')
            if sjson.exists(): sjson.unlink()
            sim = ['--enable-event-simulate'] if script in ('gui_anatomy.py', 'gui_anatomy_presets.py', 'gui_tool_bar.py', 'gui_guide_contour.py', 'gui_input_events.py', 'gui_add_mesh.py', 'gui_native_ui.py', 'gui_native_draw.py', 'gui_native_build.py', 'gui_build_pen.py', 'gui_build_pen3d.py', 'gui_native_trace.py', 'gui_native_contour.py', 'gui_native_patch.py', 'gui_native_brush.py', 'gui_native_extras.py', 'gui_native_preview.py') else []    # (Blender then ignores real input)
            with open(OUT_DIR / (Path(script).stem + '.log'), 'w', encoding='utf-8', errors='replace') as log:
                gui_run([blender, '--factory-startup', *sim, '--python', str(REPO / 'tests' / 'gui' / script),
                                '--', '--out', str(sjson)], stdout=log, stderr=subprocess.STDOUT, timeout=1500)
            if not sjson.exists():
                out['tests'].append({'id': f'tests.gui.{prefix}_script', 'category': 'G', 'status': 'error', 'duration_s': None,
                                     'known_issue': None, 'description': desc, 'message': 'no results'})
                continue
            sr = json.loads(sjson.read_text(encoding='utf-8'))
            for sc in sr['scenarios']:
                out['tests'].append({
                    'id': f'tests.gui.{prefix}_' + ''.join(ch if ch.isalnum() else '_' for ch in sc['name']).strip('_'),
                    'category': 'G', 'status': 'pass' if sc['ok'] else 'fail', 'duration_s': None, 'known_issue': None,
                    'description': desc, 'message': json.dumps(sc['detail'], default=str)[:2000]})
            for err in sr.get('errors', []):
                out['tests'].append({'id': f'tests.gui.{prefix}_script', 'category': 'G', 'status': 'error', 'duration_s': None,
                                     'known_issue': None, 'description': desc, 'message': err[:2000]})
    else:
        out['gui'] = {'status': 'not run', 'reason': 'pass --gui to run (opens a Blender window)'}

    if options_saved is not None: options_file.write_bytes(options_saved)
    elif options_file.exists(): options_file.unlink()

    out['summary'] = {cat: summarize([t for t in out['tests'] if t['category'] == cat]) for cat in ('U', 'B', 'G')}
    stamp = time.strftime('%Y%m%d-%H%M%S')
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(out, indent=2, default=str)
    (OUT_DIR / 'results_latest.json').write_text(text, encoding='utf-8')
    (OUT_DIR / f'results_{stamp}.json').write_text(text, encoding='utf-8')
    if opt('--save-baseline'):
        dst = REPO / 'tests' / 'baseline' / f'{opt("--save-baseline")}.json'
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding='utf-8')
        print(f'baseline saved: {dst.relative_to(REPO)}')

    print('\n==== SUMMARY ====')
    for cat, s in out['summary'].items():
        print(f'  {cat}: {s or "no tests run"}')
    print(f'  Blender: {out["blender"]["status"]}')
    attention = [t for t in out['tests'] if t['status'] in {'fail', 'error', 'xpass'}]
    for t in attention:
        print(f'  !! {t["status"].upper()} {t["id"]}: {t["message"][:200]}')
    bad = bool(attention) or out['blender']['status'] == 'crashed' or 'fixtures_error' in out or 'perf_error' in out
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()

"""Blender background test runner (category B). Run through tests/run_all.py, or directly:

    blender -b --factory-startup --python tests/blender/run_blender_suite.py -- --out tests/_out/blender.json [--no-perf] [-k pattern]

Writes a JSON file with: meta, test records, fixture integrity reports and performance numbers.
Exit code 1 if any test fails, errors, or unexpectedly passes (XPASS).
"""

import json
import os
import platform
import sys
import time
import traceback
import unittest
from pathlib import Path

sys.dont_write_bytecode = True      # keep __pycache__ out of the add-on folder

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bpy  # noqa: E402

from tests.common.results import run_suite, summarize  # noqa: E402


def parse_args():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    args = {'out': str(REPO / 'tests' / '_out' / 'blender.json'), 'perf': True, 'pattern': None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--out': args['out'] = argv[i + 1]; i += 1
        elif a == '--no-perf': args['perf'] = False
        elif a == '-k': args['pattern'] = argv[i + 1]; i += 1
        i += 1
    return args


def filter_suite(suite, pattern):
    if not pattern:
        return suite
    out = unittest.TestSuite()
    for t in _iter(suite):
        if pattern in t.id():
            out.addTest(t)
    return out


def _iter(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _iter(t)
        else:
            yield t


def fixture_reports():
    from tests.blender import bl_mesh
    from tests.fixtures.generate import FIXTURES, build_fixture, remove_object
    from tests.meshcheck import compare_expectations
    out = {}
    for name, spec in FIXTURES.items():
        obj = build_fixture(name, obj_name=f'rep_{name}')
        try:
            rep = bl_mesh.report(obj)
            expect = dict(spec['expect'])
            poles = expect.pop('poles', None)
            mism = compare_expectations(rep, expect)
            if poles is not None and rep.poles != poles:
                mism.append(f'poles: expected {poles}, got {rep.poles}')
            out[name] = {
                'description': spec['description'],
                'report': rep.as_dict(),
                'problems': rep.problems(),
                'expectation_mismatches': mism,
                'fingerprint': bl_mesh.fingerprint(obj)['geometry'],
            }
        finally:
            remove_object(obj)
    return out


def main():
    args = parse_args()
    import gpu
    result = {
        'meta': {
            'suite': 'blender-background',
            'blender_version': bpy.app.version_string,
            'blender_binary': bpy.app.binary_path,
            'python': sys.version.split()[0],
            'platform': platform.platform(),
            'background': bpy.app.background,
            'started': time.strftime('%Y-%m-%dT%H:%M:%S'),
        },
    }
    loader = unittest.TestLoader()
    suite = filter_suite(loader.discover(str(REPO / 'tests' / 'blender'), pattern='test_*.py',
                                         top_level_dir=str(REPO)), args['pattern'])
    result['tests'] = run_suite(suite, category='B', stream=sys.stdout)
    result['summary'] = summarize(result['tests'])
    try:
        result['meta']['gpu_backend'] = gpu.platform.backend_type_get()
    except Exception as e:
        result['meta']['gpu_backend'] = f'unavailable ({e})'

    try:
        result['fixtures'] = fixture_reports()
    except Exception:
        result['fixtures_error'] = traceback.format_exc()

    if args['perf']:
        try:
            from tests.blender import perf_baseline
            result['perf'] = perf_baseline.run()
        except Exception:
            result['perf_error'] = traceback.format_exc()

    Path(args['out']).parent.mkdir(parents=True, exist_ok=True)
    with open(args['out'], 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, default=str)
    print(f'\nRESULT_JSON {args["out"]}  summary={result["summary"]}')
    bad = any(r['status'] in {'fail', 'error', 'xpass'} for r in result['tests'])
    bad = bad or 'fixtures_error' in result or 'perf_error' in result
    sys.stdout.flush()
    os._exit(1 if bad else 0)       # avoid add-on teardown noise changing the exit code


if __name__ == '__main__':
    main()

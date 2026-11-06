"""Launch the GUI acceptance test (category G): a real, windowed Blender runs RetopoFlow.

    python tests/gui/run_gui_acceptance.py [--blender PATH]

A Blender window opens for about a minute and closes itself. Exit code 0 only if every
cycle restored the original state with balanced draw handlers.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tests.run_all import find_blender  # noqa: E402


def main():
    argv = sys.argv[1:]
    blender = find_blender(argv[argv.index('--blender') + 1] if '--blender' in argv else None)
    if not blender:
        print('GUI acceptance test NOT RUN: Blender executable not found')
        sys.exit(2)
    out = REPO / 'tests' / '_out' / 'gui_results.json'
    log = REPO / 'tests' / '_out' / 'gui_run.log'
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    t0 = time.time()
    with open(log, 'w', encoding='utf-8', errors='replace') as f:
        proc = subprocess.run([blender, '--factory-startup', '--python',
                               str(REPO / 'tests' / 'gui' / 'gui_session_cycles.py'), '--', '--out', str(out)],
                              stdout=f, stderr=subprocess.STDOUT, timeout=1200)
    print(f'Blender exited with {proc.returncode} after {time.time() - t0:.0f} s; log: {log.relative_to(REPO)}')
    if not out.exists():
        print('No results written (Blender crashed or the script failed early).')
        sys.exit(1)
    res = json.loads(out.read_text(encoding='utf-8'))
    for err in res.get('errors', []):
        print('SCRIPT ERROR:\n' + err)
    for c in res['cycles']:
        print(f'cycle {c["cycle"]} [{c["kind"]}] ok={c.get("ok")} handlers={c.get("draw_handlers")}' + (' SESSION ENDED UNEXPECTEDLY' if c.get('ended_unexpectedly') else ''))
        for s in c['steps']:
            print(f'    - {s}')
        for d in c['state_diff']:
            print(f'    DIFF {d}')
    print(f'GUI acceptance: {"PASS" if res.get("ok") else "FAIL"}')
    sys.exit(0 if res.get('ok') else 1)


if __name__ == '__main__':
    main()

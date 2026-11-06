"""Compare two results files from tests/run_all.py.

    python tests/compare_results.py tests/baseline/m02_baseline.json tests/_out/results_latest.json [--perf-tolerance 0.25]

Reports:
  * test status changes (e.g. xfail -> xpass means a known issue was fixed; pass -> fail is a regression)
  * tests added / removed
  * fixture integrity changes (any report field, problems, expectation mismatches;
    floats compared with a 1e-7 relative tolerance because face order, and so summation
    order, differs between Blender runs)
  * performance changes larger than the tolerance (informational: timing is noisy)
Exit code 1 if there is any regression (pass/xfail -> fail/error, or a fixture report change).
"""

import json
import sys

REGRESSION = {('pass', 'fail'), ('pass', 'error'), ('xfail', 'fail'), ('xfail', 'error'), ('pass', 'xfail')}


def flatten(d, prefix=''):
    out = {}
    for k, v in (d or {}).items():
        key = f'{prefix}{k}'
        if isinstance(v, dict):
            out.update(flatten(v, key + '.'))
        else:
            out[key] = v
    return out


def same(a, b, rel=1e-7):
    """Equality with a relative tolerance for floats (summation order can differ between runs)."""
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= rel * max(abs(a), abs(b), 1e-12)
    return a == b


def main():
    args = sys.argv[1:]
    tol = float(args[args.index('--perf-tolerance') + 1]) if '--perf-tolerance' in args else 0.25
    paths = [a for a in args if a.endswith('.json')]
    old, new = (json.load(open(p, encoding='utf-8')) for p in paths[:2])
    regressions = 0

    print(f'OLD {paths[0]}  ({old["meta"].get("git", {}).get("commit")})')
    print(f'NEW {paths[1]}  ({new["meta"].get("git", {}).get("commit")})')

    ot = {t['id']: t for t in old.get('tests', [])}
    nt = {t['id']: t for t in new.get('tests', [])}
    print('\n== test status changes ==')
    changed = False
    for tid in sorted(set(ot) & set(nt)):
        a, b = ot[tid]['status'], nt[tid]['status']
        if a != b:
            changed = True
            tag = 'REGRESSION' if (a, b) in REGRESSION else ('FIXED?' if b == 'xpass' else 'changed')
            regressions += tag == 'REGRESSION'
            print(f'  [{tag}] {tid}: {a} -> {b}  {nt[tid].get("known_issue") or ""}')
    if not changed:
        print('  none')
    for label, ids in (('added', set(nt) - set(ot)), ('removed', set(ot) - set(nt))):
        if ids:
            print(f'\n== tests {label} ==')
            for tid in sorted(ids):
                print(f'  {tid} ({(nt.get(tid) or ot.get(tid))["status"]})')

    print('\n== fixture integrity changes ==')
    of, nf = old.get('fixtures', {}), new.get('fixtures', {})
    fchanged = False
    for name in sorted(set(of) | set(nf)):
        a, b = flatten(of.get(name)), flatten(nf.get(name))
        diffs = [(k, a.get(k), b.get(k)) for k in sorted(set(a) | set(b)) if not same(a.get(k), b.get(k))]
        if diffs:
            fchanged = True
            regressions += 1
            print(f'  {name}:')
            for k, x, y in diffs:
                print(f'    {k}: {x!r} -> {y!r}')
    if not fchanged:
        print('  none')

    print(f'\n== performance changes beyond {tol:.0%} (informational) ==')
    op, np_ = flatten(old.get('perf')), flatten(new.get('perf'))
    pchanged = False
    for k in sorted(set(op) & set(np_)):
        x, y = op[k], np_[k]
        if isinstance(x, (int, float)) and isinstance(y, (int, float)) and x and k.endswith('_s'):
            r = (y - x) / x
            if abs(r) > tol and max(x, y) > 0.01:
                pchanged = True
                print(f'  {k}: {x} -> {y} ({r:+.0%})')
    if not pchanged:
        print('  none')
    print(f'\n{"REGRESSIONS: " + str(regressions) if regressions else "no regressions"}')
    sys.exit(1 if regressions else 0)


if __name__ == '__main__':
    main()

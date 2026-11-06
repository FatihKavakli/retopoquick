"""unittest result collection into a JSON-friendly structure, shared by both runners."""

import time
import traceback
import unittest


def _test_method(test):
    return getattr(test, getattr(test, '_testMethodName', ''), None)


class RecordingResult(unittest.TextTestResult):
    """Records one entry per test: id, status, duration, known_issue, message."""

    def __init__(self, stream, descriptions, verbosity, *, category):
        super().__init__(stream, descriptions, verbosity)
        self.category = category
        self.records = []
        self._t0 = {}

    def startTest(self, test):
        self._t0[test.id()] = time.perf_counter()
        super().startTest(test)

    def _add(self, test, status, err=None, msg=''):
        if err is not None and not msg:
            msg = ''.join(traceback.format_exception_only(err[0], err[1])).strip()
        fn = _test_method(test)
        doc = (test.shortDescription() or '') if hasattr(test, 'shortDescription') else ''
        self.records.append({
            'id': test.id(),
            'category': self.category,
            'status': status,
            'duration_s': round(time.perf_counter() - self._t0.get(test.id(), time.perf_counter()), 4),
            'known_issue': getattr(fn, 'known_issue', None),
            'description': doc,
            'message': msg[:2000],
        })

    def addSuccess(self, test):
        super().addSuccess(test); self._add(test, 'pass')

    def addFailure(self, test, err):
        super().addFailure(test, err); self._add(test, 'fail', err)

    def addError(self, test, err):
        super().addError(test, err); self._add(test, 'error', err)

    def addSkip(self, test, reason):
        super().addSkip(test, reason); self._add(test, 'skip', msg=reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err); self._add(test, 'xfail', err)

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._add(test, 'xpass', msg='known issue no longer reproduces; review and remove @known_issue')


def run_suite(suite, *, category, stream=None, verbosity=2):
    import sys
    stream = stream or sys.stderr
    runner = unittest.TextTestRunner(
        stream=stream, verbosity=verbosity,
        resultclass=lambda s, d, v: RecordingResult(s, d, v, category=category),
    )
    result = runner.run(suite)
    return result.records


def summarize(records):
    counts = {}
    for r in records:
        counts[r['status']] = counts.get(r['status'], 0) + 1
    return counts

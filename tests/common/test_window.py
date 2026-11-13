"""Where the windowed (G) test Blenders open: moved onto one monitor so they stay off the others.

Blender opens its window where it last was (and clamps --window-geometry to that monitor), so the
window is moved with the Windows API as soon as it appears, without activating it.

    RQ_TEST_WINDOW="x y w h"   screen rectangle (default: the main display's working area)

As a command (runs Blender with the given arguments and moves its window):

    python tests/common/test_window.py <blender> <args...>
"""

import os
import subprocess
import sys
import threading
import time


def _target_rect():
    env = os.environ.get('RQ_TEST_WINDOW')
    if env:
        x, y, w, h = (int(v) for v in env.split())
        return x, y, w, h
    if sys.platform != 'win32': return None
    import ctypes
    from ctypes import wintypes
    rect = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030          # the main display's working area (without the taskbar)
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def _windows_of(pid):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            if 'Blender' in buf.value: found.append(h)
        return True
    user32.EnumWindows(PROC(cb), 0)
    return found


def _move_when_shown(proc, rect, timeout=30.0):
    import ctypes
    user32 = ctypes.windll.user32
    SW_RESTORE, SWP_NOZORDER, SWP_NOACTIVATE = 9, 0x0004, 0x0010
    t0 = time.time()
    while proc.poll() is None and time.time() - t0 < timeout:
        hs = _windows_of(proc.pid)
        if hs:
            x, y, w, h = rect
            for hw in hs:
                if user32.IsZoomed(hw): user32.ShowWindow(hw, SW_RESTORE)
                user32.SetWindowPos(hw, 0, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE)
                if os.environ.get('RQ_TEST_WINDOW_REPORT'):
                    from ctypes import wintypes
                    r = wintypes.RECT(); user32.GetWindowRect(hw, ctypes.byref(r))
                    print(f'TEST WINDOW at {r.left},{r.top} -> {r.right},{r.bottom}', file=sys.stderr, flush=True)
            return True
        time.sleep(0.05)
    return False


def run(cmd, **kwargs):
    '''subprocess.run(cmd, **kwargs), with the Blender window moved onto the test monitor.'''
    rect = _target_rect()
    if rect is None: return subprocess.run(cmd, **kwargs)
    timeout = kwargs.pop('timeout', None)
    proc = subprocess.Popen(cmd, **kwargs)
    mover = threading.Thread(target=_move_when_shown, args=(proc, rect), daemon=True)
    mover.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill(); proc.wait()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode)


if __name__ == '__main__':
    sys.exit(run(sys.argv[1:]).returncode)

"""Locale-free process liveness for the acceptance drivers.

`tasklist /FI "PID eq N"` returns text in the console code page. Under the harness shell its
output arrived mangled, so a *running* keeper looked gone and the watchdog terminated a healthy Pod
18 seconds after it started. OpenProcess + GetExitCodeProcess asks the kernel directly, with no
text to decode, and is the same check the product's own verifier uses.
"""

from __future__ import annotations

import os
import sys

STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def pid_alive(pid: int) -> bool:
    """Whether a live process exists for ``pid``. A pid <= 0 is never alive."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True

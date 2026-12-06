"""Keep the Windows host awake for the duration of a paid acceptance window.

The 6 Dec attempt lost ~$2.9 because the host went to sleep while a Pod was billing: the
driver, the watchdog and the product's own idle policy all live on this machine, so none of
them could stop it. This helper holds ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED through
SetThreadExecutionState for a bounded number of minutes and exits on its own.
"""

from __future__ import annotations

import argparse
import ctypes
import time

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=45)
    args = parser.parse_args()
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
    ctypes.windll.kernel32.SetThreadExecutionState(flags)
    deadline = time.time() + args.minutes * 60
    try:
        while time.time() < deadline:
            time.sleep(5)
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

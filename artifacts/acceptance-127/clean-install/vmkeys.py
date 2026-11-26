"""Type text into a VirtualBox guest with scan codes (no Guest Additions needed).

    python vmkeys.py --vm <name> --win-r --text "dir"
    python vmkeys.py --vm <name> --enter

Only the characters used by the bootstrap line are mapped; an unknown character is an error rather
than a silently wrong keystroke.
"""

from __future__ import annotations

import argparse
import subprocess
import time

VBM = r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"

BASE = {
    "a": 0x1E, "b": 0x30, "c": 0x2E, "d": 0x20, "e": 0x12, "f": 0x21, "g": 0x22, "h": 0x23,
    "i": 0x17, "j": 0x24, "k": 0x25, "l": 0x26, "m": 0x32, "n": 0x31, "o": 0x18, "p": 0x19,
    "q": 0x10, "r": 0x13, "s": 0x1F, "t": 0x14, "u": 0x16, "v": 0x2F, "w": 0x11, "x": 0x2D,
    "y": 0x15, "z": 0x2C,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09,
    "9": 0x0A, "0": 0x0B,
    " ": 0x39, "-": 0x0C, "=": 0x0D, "[": 0x1A, "]": 0x1B, ";": 0x27, "'": 0x28, ",": 0x33,
    ".": 0x34, "/": 0x35, "\\": 0x2B, "`": 0x29,
}

SHIFTED = {
    ":": ";", '"': "'", "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", "~": "`",
    "<": ",", ">": ".", "?": "/", "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
    "&": "7", "*": "8", "(": "9", ")": "0",
}

SHIFT_MAKE, SHIFT_BREAK = 0x2A, 0xAA
ENTER_MAKE, ENTER_BREAK = 0x1C, 0x9C
WIN_MAKE, WIN_BREAK = 0xE0, 0xDB  # with 0x5B/0xDB prefix below


def codes_for(text: str) -> list[str]:
    out: list[str] = []
    for char in text:
        shifted = char.isupper() or char in SHIFTED
        base = char.lower() if char.isalpha() else SHIFTED.get(char, char)
        if base not in BASE:
            raise SystemExit(f"unmapped character: {char!r}")
        make = BASE[base]
        break_code = make | 0x80
        if shifted:
            out += [f"{SHIFT_MAKE:02x}", f"{make:02x}", f"{break_code:02x}", f"{SHIFT_BREAK:02x}"]
        else:
            out += [f"{make:02x}", f"{break_code:02x}"]
    return out


def send(vm: str, codes: list[str], chunk: int = 6, pause: float = 0.06) -> None:
    """Send scan codes in small batches: a freshly opened dialog can drop the first keystrokes."""
    if not codes:
        return
    for start in range(0, len(codes), chunk):
        part = codes[start : start + chunk]
        subprocess.run(
            [VBM, "controlvm", vm, "keyboardputscancode", *part],
            check=True,
            capture_output=True,
        )
        time.sleep(pause)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vm", required=True)
    parser.add_argument("--text", default="")
    parser.add_argument("--win-r", action="store_true")
    parser.add_argument("--enter", action="store_true")
    args = parser.parse_args()

    if args.win_r:
        # Left Windows key (e0 5b) + R
        send(args.vm, ["e0", "5b", "13", "93", "e0", "db"])
    if args.text:
        send(args.vm, codes_for(args.text))
    if args.enter:
        send(args.vm, [f"{ENTER_MAKE:02x}", f"{ENTER_BREAK:02x}"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

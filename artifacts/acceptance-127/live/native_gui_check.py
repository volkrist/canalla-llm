"""Real native Windows Computer Use through the product's UIA bridge (A09, free half).

Launches Notepad, finds the window and its editor element through `uia.ps1`, writes a unique line
through UI Automation, saves with the keyboard, closes the window, verifies the file independently,
then reopens it and reads the text back through UIA. No GPU and no model are involved.

    python artifacts/acceptance-127/live/native_gui_check.py
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
UIA = REPO / "apps" / "desktop" / "src-tauri" / "src" / "uia.ps1"
OUT = Path(__file__).resolve().parent / "native-gui.json"
UNIQUE = f"CANALLA-NATIVE-{int(time.time())}-7f3a"


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def uia(action: str, allow_input: bool = False, **params) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        json.dump(params, handle, ensure_ascii=False)
        args_file = handle.name
    command = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(UIA),
        "-ArgsFile",
        args_file,
        "-Action",
        action,
        "-AllowInput",
        "1" if allow_input else "0",
    ]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    Path(args_file).unlink(missing_ok=True)
    text = (completed.stdout or "").strip()
    try:
        return json.loads(text.splitlines()[-1]) if text else {"ok": False, "error": "no output"}
    except (ValueError, IndexError):
        return {
            "ok": False,
            "error": (text or completed.stderr or "unparseable")[-500:],
            "returncode": completed.returncode,
        }


def find_window(stem: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = uia("list_windows")
        for window in result.get("windows") or []:
            if stem.lower() in str(window.get("title") or "").lower():
                return window
        time.sleep(0.5)
    return {}


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="canalla-native-"))
    target = work / f"canalla-native-{int(time.time())}.txt"
    target.write_text("", encoding="utf-8")
    result: dict = {"started_at": now(), "file": str(target), "unique": UNIQUE, "checks": {}}
    child = None
    try:
        child = subprocess.Popen(["notepad.exe", str(target)])
        window = find_window(target.stem)
        result["checks"]["window_appeared"] = bool(window)
        result["window"] = window
        if not window:
            return 2
        title = target.stem

        # The editor control differs between classic Notepad (Edit), the Windows 11 app
        # (RichEditD2DPT/Document) and localised builds. Retry because the UIA tree of a freshly
        # launched packaged app is incomplete for the first second or two.
        element = {}
        candidates = (
            {"class_name": "RichEdit"},
            {"class_name": "Edit"},
            {"control_type": "Document"},
            {"control_type": "Edit"},
            {"control_type": "Text"},
        )
        deadline = time.time() + 15
        lookup_attempts = []
        while time.time() < deadline and not element:
            for candidate in candidates:
                found = uia("find", window=title, **candidate)
                lookup_attempts.append({"candidate": candidate, "ok": found.get("ok"), "error": found.get("error")})
                if found.get("ok"):
                    element = found
                    result["element_lookup"] = candidate
                    break
            if not element:
                time.sleep(0.75)
        result["lookup_attempts"] = lookup_attempts[-10:]
        result["checks"]["editor_element_found"] = bool(element)
        if not element:
            return 3

        written = uia("set_value", window=title, value=UNIQUE, **result["element_lookup"])
        result["set_value"] = written
        if not written.get("ok"):
            # Fallback: focus the editor and type. This is still a real GUI action.
            written = uia("send_keys", allow_input=True, window=title, value=UNIQUE)
            result["send_keys"] = written
        result["checks"]["text_written_through_gui"] = bool(written.get("ok"))

        read_back = uia("get_text", window=title, **result["element_lookup"])
        result["get_text"] = read_back
        result["checks"]["text_visible_through_uia"] = UNIQUE in str(read_back.get("observed") or "")

        tree = uia("list_elements", window=title)
        result["elements"] = [
            {
                "name": element.get("name"),
                "control_type": element.get("control_type"),
                "automation_id": element.get("automation_id"),
                "class_name": element.get("class_name"),
                "enabled": element.get("enabled"),
            }
            for element in (tree.get("elements") or [])
            if element.get("control_type") in {"Button", "MenuItem", "MenuBar", "ToolBar", "SplitButton"}
        ][:80]
        result["element_count"] = len(tree.get("elements") or [])

        # Save through the application's own File -> Save control. A synthetic accelerator is not
        # reliable in a packaged app and can insert a literal character instead.
        focused = uia("focus", window=title)
        result["focus"] = focused
        result["checks"]["save_cleared_the_unsaved_marker"] = False
        # Open the real File menu and invoke the Save item from the tree; the file is still
        # written by the GUI, and no synthetic accelerator can corrupt the document.
        current: dict = {}
        for element in result.get("elements") or []:
            if str(element.get("control_type")) == "MenuItem" and str(
                element.get("name") or ""
            ).lower() in {"файл", "file"}:
                opened = uia(
                    "invoke",
                    window=title,
                    name=element.get("name"),
                    control_type="MenuItem",
                )
                result["file_menu"] = {"element": element, "result": opened}
                break
        time.sleep(0.6)
        expanded = uia("list_elements", window=title)
        result["elements_after_menu"] = [
            {
                "name": item.get("name"),
                "control_type": item.get("control_type"),
                "automation_id": item.get("automation_id"),
            }
            for item in (expanded.get("elements") or [])
            if item.get("control_type") in {"MenuItem", "Button"}
            and (
                "сохран" in str(item.get("name") or "").lower()
                or "save" in str(item.get("name") or "").lower()
            )
        ][:20]
        for item in expanded.get("elements") or []:
            name = str(item.get("name") or "")
            if "сохран" not in name.lower() and "save" not in name.lower():
                continue
            invoked = uia(
                "invoke",
                window=title,
                name=name,
                control_type=str(item.get("control_type") or ""),
            )
            result["save_via_element"] = {"element": item, "result": invoked}
            time.sleep(1.0)
            windows_after_invoke = uia("list_windows").get("windows") or []
            current = next(
                (
                    row
                    for row in windows_after_invoke
                    if title.lower() in str(row.get("title") or "").lower()
                ),
                {},
            )
            result["title_after_save"] = current.get("title")
            result["checks"]["save_cleared_the_unsaved_marker"] = bool(current) and not str(
                current.get("title") or ""
            ).startswith("*")
            if result["checks"]["save_cleared_the_unsaved_marker"]:
                break
        closed = uia("close_window", window=title)
        result["close"] = closed
        result["checks"]["window_closed"] = bool(closed.get("ok"))
        if child is not None:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.terminate()
        on_disk = target.read_text(encoding="utf-8", errors="replace")
        result["file_content"] = on_disk[:400]
        result["checks"]["file_saved_from_gui"] = UNIQUE in on_disk

        # Reopen: the saved text must still be there, read through UIA rather than from disk.
        child = subprocess.Popen(["notepad.exe", str(target)])
        reopened = find_window(target.stem)
        result["checks"]["reopened_window"] = bool(reopened)
        if reopened:
            again = uia("get_text", window=str(reopened.get("title") or title), **result["element_lookup"])
            result["reopen_get_text"] = again
            result["checks"]["text_persisted_after_reopen"] = UNIQUE in str(again.get("observed") or "")
            uia("close_window", window=str(reopened.get("title") or title))
    except Exception as error:  # noqa: BLE001 - the evidence is the failure
        result["error"] = f"{error.__class__.__name__}: {error}"
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
        result["finished_at"] = now()
        result["ok"] = all(result["checks"].values()) and "error" not in result
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 4


if __name__ == "__main__":
    raise SystemExit(main())

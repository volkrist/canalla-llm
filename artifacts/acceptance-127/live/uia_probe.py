"""Drive the real uia.ps1 against a real Notepad, with no model and no GPU.

The §12 defect was "the model reached a save flow but never produced the requested file". This
probe is the free half: it proves the shipped script can do the whole flow on this Windows build,
so the fix is based on observation instead of a guess.

It reproduces what the live run tripped over:
  * Windows 11 Notepad restores earlier windows, so several windows share a title;
  * the standard Save dialog is a `#32770` child of the app window, its file-name box is
    AutomationId 1001 and its default button is AutomationId 1.

    python artifacts/acceptance-127/live/uia_probe.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "apps" / "desktop" / "src-tauri" / "src" / "uia.ps1"
PS = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def run(action: str, allow_input: bool = True, **params) -> dict:
    with tempfile.TemporaryDirectory(prefix="uia-probe-") as tmp:
        args_file = Path(tmp) / "args.json"
        args_file.write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [
                PS,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(SCRIPT),
                "-ArgsFile",
                str(args_file),
                "-Action",
                action,
                "-AllowInput",
                "1" if allow_input else "0",
            ],
            capture_output=True,
            timeout=120,
        )
    text = (proc.stdout or b"").decode("utf-8", "replace").strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = {
            "ok": False,
            "raw": text[:800],
            "stderr": (proc.stderr or b"").decode("utf-8", "replace")[:800],
        }
    payload["_action"] = action
    return payload


def windows() -> list[dict]:
    return run("list_windows").get("windows") or []


def fresh_window(prefix: str = "") -> dict | None:
    """A Notepad window with an empty (fresh) tab.

    Windows 11 Notepad is a single-instance app with tabs: launching it again may add a tab to the
    existing window instead of creating a new top-level window, so the handle alone is not the
    identity of "the document I just opened". A fresh tab's title is "Без имени"/"Untitled".
    """
    before = {int(w["handle"]) for w in windows() if w.get("class_name") == "Notepad"}
    subprocess.Popen(["notepad.exe"], close_fds=True)
    deadline = time.time() + 15
    while time.time() < deadline:
        time.sleep(0.3)
        for window in windows():
            if window.get("class_name") != "Notepad":
                continue
            title = str(window.get("title") or "")
            if int(window["handle"]) not in before:
                return window
            if title.startswith("Без имени") or title.startswith("Untitled"):
                return window
    return None


def document_value(handle: int) -> str | None:
    tree = run("list_elements", handle=handle)
    for element in tree.get("elements") or []:
        if str(element.get("control_type")) == "Document":
            return element.get("value")
    return None


def main() -> int:
    target = Path(tempfile.gettempdir()) / "canalla-uia-probe.txt"
    target.unlink(missing_ok=True)
    report: dict = {"script": str(SCRIPT.relative_to(REPO)), "target": str(target)}

    notepad = fresh_window()
    if not notepad:
        print(json.dumps({"error": "no_new_notepad"}, ensure_ascii=False, indent=1))
        return 2
    handle = int(notepad["handle"])
    report["notepad"] = {"handle": handle, "title": notepad.get("title")}

    tree = run("list_elements", handle=handle)
    report["element_count"] = len(tree.get("elements") or [])
    focus = run("focus", handle=handle, control_type="Document", class_name="RichEditD2DPT")
    report["focus_document"] = {k: focus.get(k) for k in ("ok", "observed", "error")}

    typed = run("set_value", handle=handle, control_type="Document", value="CANALLA UIA PROBE")
    report["set_value_document"] = {k: typed.get(k) for k in ("ok", "observed", "error")}
    report["document_value"] = document_value(handle)

    # The keyboard route: Ctrl+S must reach the app as a shortcut, not as a literal "s".
    keys = run("send_keys", handle=handle, value="^s")
    report["send_keys_ctrl_s"] = {k: keys.get(k) for k in ("ok", "observed", "error")}
    time.sleep(1.0)
    tree = run("list_elements", handle=handle)
    report["save_dialog_via_ctrl_s"] = any(
        str(e.get("automation_id")) == "FileNameControlHost" for e in tree.get("elements") or []
    )
    if report["save_dialog_via_ctrl_s"]:
        # Cancel the dialog so the menu route is exercised on its own.
        run("invoke", handle=handle, automation_id="2", control_type="Pane")

    # The menu route, which does not depend on an accelerator table at all.
    run("expand", handle=handle, automation_id="File", control_type="MenuItem")
    time.sleep(0.4)
    invoked = run("invoke", handle=handle, name="Сохранить как", control_type="MenuItem")
    report["menu_save_as"] = {k: invoked.get(k) for k in ("ok", "observed", "error")}
    time.sleep(1.0)
    tree = run("list_elements", handle=handle)
    report["dialog_elements"] = [
        {
            "name": e.get("name"),
            "automation_id": e.get("automation_id"),
            "control_type": e.get("control_type"),
            "class_name": e.get("class_name"),
        }
        for e in (tree.get("elements") or [])
        if str(e.get("automation_id")) in {"1001", "1", "2", "FileNameControlHost"}
    ][:12]

    saved = run("save_dialog", handle=handle, path=str(target))
    report["save_dialog"] = {k: saved.get(k) for k in ("ok", "observed", "error", "saved_path")}

    time.sleep(0.8)
    report["file_exists"] = target.is_file()
    report["file_content"] = (
        target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
    )
    report["content_matches"] = report["file_content"] == "CANALLA UIA PROBE"

    target.unlink(missing_ok=True)
    run("close_window", handle=handle)
    time.sleep(0.4)
    if any(int(w["handle"]) == handle for w in windows()):
        run("invoke", handle=handle, automation_id="2", control_type="Pane")
        time.sleep(0.3)
        run("close_window", handle=handle)

    out = Path(__file__).with_name("uia-probe.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str)[:8000])
    return 0 if report["file_exists"] and report["content_matches"] else 1


if __name__ == "__main__":
    sys.exit(main())

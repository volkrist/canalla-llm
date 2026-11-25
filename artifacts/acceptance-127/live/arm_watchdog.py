"""Arm the detached LIVE watchdog (read-only monitoring; it may only terminate)."""
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
PY = pathlib.Path(__file__).resolve().parents[3] / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"

subprocess.Popen(
    [str(PY), str(HERE / "watchdog_arm.py"),
     "--max-minutes", "40", "--discover-seconds", "3600"],
    cwd=str(HERE),
    creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    close_fds=True,
)
print("watchdog armed (max 40 min, discovery 60 min)")

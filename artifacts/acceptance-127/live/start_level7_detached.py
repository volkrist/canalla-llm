"""Run the LEVEL 7 LIVE harness detached so it can wait out capacity while other work proceeds."""
import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
PY = pathlib.Path(__file__).resolve().parents[3] / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
log = HERE / "level7-detached.log"

with open(log, "wb") as handle:
    subprocess.Popen(
        [str(PY), str(HERE / "level7_gui.py")],
        cwd=str(HERE),
        stdout=handle,
        stderr=subprocess.STDOUT,
        creationflags=0x00000008 | 0x00000200,
        close_fds=True,
    )
print(f"level 7 harness started detached, log {log}")

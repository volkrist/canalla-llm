"""Start the capacity watch as a detached process so it can run while other work happens."""
import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
PY = pathlib.Path(__file__).resolve().parents[3] / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"

subprocess.Popen(
    [str(PY), str(HERE / "capacity_watch.py")],
    cwd=str(HERE),
    creationflags=0x00000008 | 0x00000200,
    close_fds=True,
)
print("capacity watch started (8-minute bound, read-only)")

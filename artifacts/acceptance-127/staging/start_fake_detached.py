"""Keep the staging inference server alive independently of this shell."""
import os
import pathlib
import subprocess

STAGE = pathlib.Path(os.environ["TEMP"]) / "canalla-127-stage"
PY = pathlib.Path(__file__).resolve().parents[3] / "apps" / "backend" / ".venv" / "Scripts" / "python.exe"
SCRIPT = pathlib.Path(__file__).resolve().parent / "fake_model.py"

subprocess.run(
    ["powershell", "-NoProfile", "-Command",
     "(Get-NetTCPConnection -LocalPort 18081 -State Listen -ErrorAction SilentlyContinue).OwningProcess"],
    capture_output=True, text=True, check=False,
)
with open(STAGE / "logs" / "fake.out.log", "ab") as log:
    subprocess.Popen(
        [str(PY), str(SCRIPT), "18081", str(STAGE / "fake"), str(STAGE / "workspace")],
        cwd=str(SCRIPT.parent),
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        close_fds=True,
    )
print("fake inference started detached on 18081")

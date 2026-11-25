"""Start the release build detached and return immediately."""
import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
subprocess.Popen(
    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "build-release.ps1")],
    cwd=str(HERE),
    creationflags=0x00000008 | 0x00000200,
    close_fds=True,
)
print("release build started detached")

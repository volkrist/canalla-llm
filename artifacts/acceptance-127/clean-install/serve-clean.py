"""Host-side helper for the disposable clean-install VM.

The guest reaches the host through VirtualBox's NAT gateway at 10.0.2.2, so no Guest Additions
and no shared folder are needed:

* ``GET /run.ps1``  - the in-guest acceptance script;
* ``GET /setup.exe`` - the exact installer under test (served from this checkout);
* ``POST /log``      - the guest uploads the finished log here.

Nothing here touches production; it only serves files from this repository and writes one log.
"""

from __future__ import annotations

import json
import pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
INSTALLER = REPO / "apps" / "desktop" / "src-tauri" / "target" / "release" / "bundle" / "nsis" / (
    "Canalla LLM_1.2.7_x64-setup.exe"
)
RUN_PS1 = HERE / "run.ps1"
LOG = HERE / "clean-accept.log"
PORT = 8765


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        if self.path == "/run.ps1":
            self._send(200, RUN_PS1.read_bytes(), "text/plain; charset=utf-8")
        elif self.path == "/clean2.ps1":
            self._send(200, (HERE / "clean2.ps1").read_bytes(), "text/plain; charset=utf-8")
        elif self.path == "/clean6.ps1":
            self._send(200, (HERE / "clean6.ps1").read_bytes(), "text/plain; charset=utf-8")
        elif self.path == "/setup.exe":
            self._send(200, INSTALLER.read_bytes(), "application/octet-stream")
        elif self.path.startswith("/file/"):
            name = self.path[len("/file/") :]
            target = (HERE / name).resolve()
            if target.is_file() and HERE in target.parents:
                self._send(200, target.read_bytes(), "text/plain; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")
        elif self.path == "/ping":
            self._send(200, b"pong", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if self.path == "/log":
            LOG.write_bytes(body)
            summary = {"bytes": len(body), "saved": str(LOG)}
            self._send(200, json.dumps(summary).encode(), "application/json")
        elif self.path == "/recheck-log":
            (HERE / "recheck.log").write_bytes(body)
            self._send(200, b"ok", "text/plain")
        elif self.path == "/clean2-log":
            (HERE / "clean2.log").write_bytes(body)
            self._send(200, b"ok", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, fmt: str, *args) -> None:
        print(fmt % args, flush=True)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"serving on http://127.0.0.1:{PORT} as 10.0.2.2:{PORT} inside the VM", flush=True)
    server.serve_forever()

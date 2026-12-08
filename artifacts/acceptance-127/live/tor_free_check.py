"""Free, real Tor proof: managed bundled daemon -> verified SOCKS5h -> a real page.

No GPU, no model and no installed-app session are involved. The service and the transport are the
product's own modules; only the data directory and the SOCKS port are isolated, and the managed
daemon is stopped at the end.

    apps/backend/.venv/Scripts/python.exe artifacts/acceptance-127/live/tor_free_check.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "apps" / "backend"))

OUT = Path(__file__).resolve().parent / "tor-free-check.json"
RUNTIME = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Canalla LLM" / "runtime" / "tor"
)
PORT = 19050


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


async def main() -> int:
    data = Path(tempfile.mkdtemp(prefix="canalla-tor-free-"))
    os.environ["ALEX_LLM_DATA_DIR"] = str(data)
    os.environ.setdefault("JWT_SECRET", "tor-free-check-0123456789abcdef0123456789")
    os.environ.setdefault("LLM_API_KEY", "tor-free-check-llm-key-0123456789abcdef")

    from app.config import Settings
    from app.tools.tor.service import TorService
    from app.tools.tor.socks import TorTransport

    settings = Settings(
        alex_tor_runtime_dir=str(RUNTIME) if RUNTIME.is_dir() else "",
        tor_socks_port=PORT,
        tor_managed_enabled=True,
        tor_startup_timeout_seconds=180,
        tor_check_url="https://check.torproject.org/api/ip",
    )
    result: dict = {
        "started_at": now(),
        "runtime": str(RUNTIME),
        "isolated_data_dir": str(data),
        "port": PORT,
        "checks": {},
    }
    service = TorService(settings, proof_path=data / "runtime" / "tor.json")
    # Force the managed path: the operator's own SOCKS on 9050 must not be adopted by this proof.
    service.candidate_ports = lambda: [PORT]  # type: ignore[method-assign]
    try:
        snapshot = await service.ensure(reason="free-check")
        result["snapshot"] = snapshot
        result["checks"]["managed_daemon_started"] = bool(snapshot.get("managed"))
        result["checks"]["state_ready"] = snapshot.get("state") == "ready"
        result["checks"]["circuit_verified"] = snapshot.get("verified_chain") is True
        result["checks"]["socks5h"] = snapshot.get("method") == "socks5h"
        host, port = service.active()
        result["active_endpoint"] = {"host": host, "port": port}

        transport = TorTransport(host=host, port=port)
        check_page = await transport.fetch("https://check.torproject.org/api/ip", timeout=60)
        result["checks"]["torproject_status"] = check_page.get("status")
        result["checks"]["socks_handshake"] = check_page.get("socks")
        body = (check_page.get("text") or "").strip()
        try:
            payload = json.loads(body)
        except ValueError:
            payload = {}
        result["torproject"] = payload
        # check.torproject.org answers {"IsTor": true, "IP": "..."} for a Tor exit. The exit
        # address itself is not stored: it is machine/route identity, not product evidence.
        result["checks"]["exit_is_tor"] = payload.get("IsTor") is True

        # A fresh circuit can refuse the first CONNECT while it extends; one bounded retry is the
        # honest way to distinguish a cold circuit from a broken transport.
        page = None
        attempts = []
        for target in ("https://example.com/", "https://example.org/", "http://example.com/"):
            for attempt in range(3):
                try:
                    page = await transport.fetch(target, timeout=60)
                    attempts.append({"url": target, "attempt": attempt + 1, "status": page.get("status")})
                    break
                except Exception as error:  # noqa: BLE001 - recorded, then retried
                    attempts.append(
                        {
                            "url": target,
                            "attempt": attempt + 1,
                            "error": f"{error.__class__.__name__}: {error}",
                            "cause": repr(error.__cause__) if error.__cause__ else "",
                        }
                    )
                    await asyncio.sleep(3)
            if page is not None:
                break
        result["control_page_attempts"] = attempts
        if page is not None:
            text = page.get("text") or ""
            result["checks"]["control_page_status"] = page.get("status") == 200
            result["checks"]["control_page_content"] = "Example Domain" in text
            result["checks"]["destination_is_a_name"] = (page.get("socks") or {}).get("atyp") == 3
            result["checks"]["no_local_dns"] = (page.get("socks") or {}).get("local_dns") is False
            result["control_page"] = {
                "url": page.get("url"),
                "status": page.get("status"),
                "bytes": len(text),
                "socks": page.get("socks"),
            }
        else:
            result["checks"]["control_page_status"] = False
            result["checks"]["control_page_content"] = False
            result["checks"]["destination_is_a_name"] = False
            result["checks"]["no_local_dns"] = False

        # A06: the search goes through the product's own provider and the same verified route.
        from app.tools.tor.provider import TorSearchArgs, TorSearchProvider
        from app.tools.tor.service import set_active_service

        set_active_service(service)
        try:
            search = await TorSearchProvider().execute(
                TorSearchArgs(query="tor project"), None
            )
            onion_sources = [
                source for source in search.sources if ".onion" in (source.get("url") or "")
            ]
            result["search"] = {
                "sources": search.sources[:5],
                "errors": search.errors,
                "metadata": search.metadata,
            }
            result["checks"]["search_used_tor"] = (search.metadata or {}).get(
                "transport"
            ) == "tor-socks5h"
            result["checks"]["search_returned_onion_sources"] = bool(onion_sources)
        except Exception as error:  # noqa: BLE001 - the failure is the evidence
            result["search"] = {"error": f"{error.__class__.__name__}: {error}"}
            result["checks"]["search_used_tor"] = False
            result["checks"]["search_returned_onion_sources"] = False
        finally:
            set_active_service(None)
    except Exception as error:  # noqa: BLE001 - the evidence is the failure itself
        result["error"] = f"{error.__class__.__name__}: {error}"
    finally:
        await service.stop()
        result["finished_at"] = now()
        result["ok"] = all(result["checks"].values()) and "error" not in result
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 4


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

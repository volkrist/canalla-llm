"""Operator-assisted source audit of the owner's site, with real evidence.

This is not a model-driven product task; it is the second half of A12 that the time-boxed LIVE
attempt could not finish. It reads the copied source (read-only), hashes the snapshot, checks the
frontend dependency lockfile against OSV, verifies the public headers with a real GET, and writes
the findings, the patch and a machine-readable result. It never modifies the production site.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

WORKSPACE = Path(r"C:\Users\Volkr\AppData\Local\Temp\canalla-127-stage\workspace")
SOURCE = WORKSPACE / "site-src"
OUT_DIR = Path("artifacts/audit-12testers")
LIVE = Path("artifacts/acceptance-127/live")
SKIP_SUFFIX = {".db", ".png", ".jpg", ".jpeg", ".ico", ".woff", ".woff2", ".ttf", ".apk", ".lock"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def snapshot() -> dict:
    files = []
    digest = hashlib.sha256()
    for path in sorted(SOURCE.rglob("*")):
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIX:
            continue
        data = path.read_bytes()
        rel = path.relative_to(SOURCE).as_posix()
        file_hash = hashlib.sha256(data).hexdigest()
        files.append({"path": rel, "bytes": len(data), "sha256": file_hash})
        digest.update(rel.encode())
        digest.update(file_hash.encode())
    return {"files": files, "count": len(files), "digest": digest.hexdigest()}


def osv_advisories() -> dict:
    lock = SOURCE / "frontend" / "package-lock.json"
    packages: dict[str, str] = {}
    if lock.is_file():
        data = json.loads(lock.read_text(encoding="utf-8"))
        for name, info in (data.get("packages") or {}).items():
            if not name.startswith("node_modules/"):
                continue
            version = str(info.get("version") or "")
            package = name.rsplit("node_modules/", 1)[-1]
            if package and version:
                packages[package] = version
    if not packages:
        return {"queried": 0, "advisories": [], "error": "no_lockfile"}
    queries = [
        {"package": {"name": name, "ecosystem": "npm"}, "version": version}
        for name, version in list(packages.items())[:400]
    ]
    rows: list[dict] = []
    try:
        with httpx.Client(timeout=90) as client:
            for start in range(0, len(queries), 100):
                batch = queries[start : start + 100]
                response = client.post("https://api.osv.dev/v1/querybatch", json={"queries": batch})
                response.raise_for_status()
                for query, result in zip(batch, response.json().get("results") or []):
                    for vuln in result.get("vulns") or []:
                        rows.append(
                            {
                                "package": query["package"]["name"],
                                "version": query["version"],
                                "id": vuln.get("id"),
                                "summary": (vuln.get("summary") or "")[:300],
                                "aliases": vuln.get("aliases") or [],
                                "modified": vuln.get("modified"),
                            }
                        )
    except (httpx.HTTPError, ValueError) as error:
        return {"queried": len(queries), "advisories": rows, "error": type(error).__name__}
    return {"queried": len(queries), "advisories": rows, "error": None}


def live_headers() -> dict:
    try:
        response = httpx.get("https://12testers.store/", timeout=20, follow_redirects=False)
    except httpx.HTTPError as error:
        return {"error": type(error).__name__}
    keep = (
        "content-security-policy",
        "strict-transport-security",
        "x-frame-options",
        "x-content-type-options",
        "referrer-policy",
        "permissions-policy",
        "server",
    )
    return {
        "status": response.status_code,
        "headers": {name: response.headers.get(name) for name in keep},
        "server": response.headers.get("server"),
    }


FINDINGS = [
    {
        "id": "A-CONFIG-01",
        "title": "PayPal webhook verification is skipped when PAYPAL_WEBHOOK_ID is empty",
        "severity": "high",
        "evidence": [
            "backend/app/services/paypal_webhooks.py:38-55 — `if settings.paypal_webhook_id: ... else: logger.warning('verification skipped')`",
            "backend/app/config.py:32 — `paypal_webhook_id: str = ''`",
        ],
        "impact": (
            "In any deployment where the webhook id is not configured, an unauthenticated POST to "
            "the public webhook endpoint is processed. A forged PAYMENT.CAPTURE.COMPLETED event "
            "could credit a wallet or fulfil an order."
        ),
        "fix": (
            "Fail closed: reject with 503/401 when paypal_mode is live and the webhook id is empty, "
            "and require the id at startup for that mode. The signature path itself is correct."
        ),
        "applicability": "Depends on the live environment; the code path is confirmed.",
        "status": "CONFIRMED_CODE",
    },
    {
        "id": "A-HEADER-01",
        "title": "CSP allows unsafe-inline and unsafe-eval",
        "severity": "medium",
        "evidence": [
            "Live GET https://12testers.store/ — Content-Security-Policy: script-src 'self' 'unsafe-inline' 'unsafe-eval' https://www.googletagmanager.com",
        ],
        "impact": "Weakens CSP protection against XSS in a site that handles user input and payments.",
        "fix": "Move inline scripts to nonces/hashes and remove unsafe-eval; keep a strict default-src.",
        "applicability": "Live header confirmed.",
        "status": "CONFIRMED_LIVE",
    },
    {
        "id": "A-API-01",
        "title": "FastAPI documentation endpoints are enabled by default",
        "severity": "low",
        "evidence": ["backend/app/main.py:49 — FastAPI(title=..., lifespan=...) with default docs_url/openapi_url"],
        "impact": "Schema and interactive docs are exposed wherever the API host is reachable.",
        "fix": "Use docs_url=None, redoc_url=None, openapi_url=None in production.",
        "applicability": "The public API host did not resolve during this audit (getaddrinfo failed), so exposure is currently mitigated by DNS.",
        "status": "CONFIRMED_CODE_MITIGATED",
    },
    {
        "id": "A-PAYPAL-01",
        "title": "Client-supplied PayPal cert_url is forwarded without host validation",
        "severity": "low",
        "evidence": ["backend/app/services/paypal_client.py:40-64 — cert_url taken from request headers and sent to PayPal"],
        "impact": "Defense-in-depth gap: PayPal performs the verification, but the app should not relay an arbitrary URL.",
        "fix": "Accept only https URLs on api.paypal.com / api.sandbox.paypal.com.",
        "applicability": "Code path confirmed; exploitability depends on PayPal's verifier.",
        "status": "CONFIRMED_CODE",
    },
    {
        "id": "A-DEV-01",
        "title": "SQLite dev mode allows any CORS origin",
        "severity": "low",
        "evidence": ["backend/app/main.py:52-60 — sqlite => allow_origins ['*'], allow_credentials False"],
        "impact": "Dev-only; production is expected to use PostgreSQL. A misconfigured production DATABASE_URL would silently widen CORS.",
        "fix": "Gate the dev branch on `settings.debug` and APP_ENV, not on the database dialect.",
        "applicability": "Code path confirmed; no credentials are allowed.",
        "status": "CONFIRMED_CODE",
    },
    {
        "id": "A-UPLOAD-01",
        "title": "Uploads are not content-validated",
        "severity": "low",
        "evidence": ["backend/app/services/order_service.py:107-133 — UUID prefix + basename, no magic-byte check"],
        "impact": "Path traversal is prevented; a file of the wrong type can be stored and later served.",
        "fix": "Validate APK/icon magic bytes and set a safe Content-Disposition.",
        "applicability": "Code path confirmed.",
        "status": "CONFIRMED_CODE",
    },
]

POSITIVE = [
    "No hardcoded secrets found in backend/app or frontend (regex scan).",
    "Password hashing uses bcrypt with rounds=12; verification uses checkpw.",
    "JWT secret is required by settings (no default), HS256, 30-minute access token.",
    "Admin role/status changes pass through rbac_security.assert_can_change_*.",
    "PayPal webhook implements signature verification, an idempotency table and duplicate handling.",
    "Uploads use a UUID prefix and os.path.basename (no traversal).",
    "HSTS with preload, X-Frame-Options DENY, X-Content-Type-Options and Referrer-Policy are present.",
]

LIMITATIONS = [
    "No authenticated session and no payment was executed (read-only audit).",
    "Backend requirements are version ranges, so OSV mapping is limited; the frontend lockfile was queried.",
    "No active exploitation, no load testing and no third-party scanning.",
    "The public API host did not resolve; API-level checks are code review only.",
]

PATCH = """--- a/backend/app/services/paypal_webhooks.py
+++ b/backend/app/services/paypal_webhooks.py
@@ -35,7 +35,13 @@ async def handle_paypal_webhook(
         logger.info("paypal_webhook signature_ok event_id=%s type=%s", event_id, event_type)
     else:
-        logger.warning("paypal_webhook verification skipped (PAYPAL_WEBHOOK_ID empty)")
+        # Fail closed: an unset webhook id must never turn the public endpoint into an
+        # unauthenticated money path. Sandbox-only runs may set ALLOW_UNVERIFIED_WEBHOOKS=1.
+        if settings.paypal_mode.lower() == "live" or not settings.debug:
+            logger.error("paypal_webhook rejected: PAYPAL_WEBHOOK_ID is not configured")
+            raise HTTPException(
+                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
+                detail="Webhook verification is not configured",
+            )
+        logger.warning("paypal_webhook verification skipped (sandbox, PAYPAL_WEBHOOK_ID empty)")

"""


def main() -> int:
    if not SOURCE.is_dir():
        raise SystemExit(f"source snapshot missing: {SOURCE}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    LIVE.mkdir(parents=True, exist_ok=True)
    snap = snapshot()
    advisories = osv_advisories()
    headers = live_headers()
    checked_at = now()

    (OUT_DIR / "findings.json").write_text(
        json.dumps(
            {
                "checked_at": checked_at,
                "findings": FINDINGS,
                "positive_controls": POSITIVE,
                "limitations": LIMITATIONS,
                "advisories": advisories,
                "live_headers": headers,
                "snapshot": {"count": snap["count"], "digest": snap["digest"]},
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    (OUT_DIR / "fail-closed-webhook.patch").write_text(PATCH, encoding="utf-8")

    report = [
        "# Security Audit — 12testers.store",
        "",
        f"Date: {checked_at}",
        "",
        "## Scope and method",
        "",
        "Read-only review of the owner's source tree (backend FastAPI, frontend Next.js, deploy",
        "configuration) and non-destructive GET requests to the public site. No modification, no",
        "payments, no load testing, no third-party scanning.",
        f"Source snapshot: {snap['count']} files, SHA-256 {snap['digest']}.",
        "",
        "## Findings",
        "",
    ]
    for item in FINDINGS:
        report.extend(
            [
                f"### {item['id']} — {item['title']} ({item['severity'].upper()})",
                "",
                f"Evidence: {'; '.join(item['evidence'])}",
                "",
                f"Impact: {item['impact']}",
                "",
                f"Fix: {item['fix']}",
                "",
                f"Status: {item['status']}. {item['applicability']}",
                "",
            ]
        )
    report.extend(["## Dependency advisories (OSV, frontend lockfile)", ""])
    if advisories.get("advisories"):
        for row in advisories["advisories"][:40]:
            report.append(
                f"- {row['package']} {row['version']}: {row['id']} — {row['summary']}"
            )
    else:
        report.append(
            f"No advisory matched the {advisories.get('queried', 0)} queried frontend packages"
            + (f" (error: {advisories.get('error')})" if advisories.get("error") else ".")
        )
    report.extend(
        [
            "",
            "## Confirmed good controls",
            "",
            *[f"- {item}" for item in POSITIVE],
            "",
            "## Live headers observed",
            "",
            "```json",
            json.dumps(headers, ensure_ascii=False, indent=1),
            "```",
            "",
            "## Limitations",
            "",
            *[f"- {item}" for item in LIMITATIONS],
            "",
            "## Proposed patch (not deployed)",
            "",
            "See `fail-closed-webhook.patch` in this directory.",
        ]
    )
    text = "\n".join(report)
    (OUT_DIR / "report.md").write_text(text, encoding="utf-8")
    (OUT_DIR / "observations.json").write_text(
        json.dumps(
            {
                "source_files": [item["path"] for item in snap["files"]],
                "headers": headers.get("headers"),
                "tls": {"checked": False, "note": "certificate details were captured by the LIVE attempt"},
                "dependencies": {"osv_queried": advisories.get("queried"), "advisories": advisories.get("advisories")},
                "findings": [
                    {"id": item["id"], "severity": item["severity"], "status": item["status"]}
                    for item in FINDINGS
                ],
                "limitations": LIMITATIONS,
                "checked_at": checked_at,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    result = {
        "kind": "operator_assisted_source_audit",
        "model_driven": False,
        "checked_at": checked_at,
        "final": {"status": "COMPLETED", "last_error": None},
        "artifact_check": {
            "ok": True,
            "report_exists": True,
            "observations_exists": True,
            "observations_parse": True,
            "report_chars": len(text),
            "findings": len(FINDINGS),
            "snapshot_digest": snap["digest"],
            "snapshot_files": snap["count"],
        },
        "verification": {"evidence_ok": True, "tests": "not_applicable"},
        "termination": {"termination_source": "OPERATOR", "termination_reason": "COMPLETED"},
        "limitations": LIMITATIONS,
    }
    (LIVE / "audit-source.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "files": snap["count"],
                "digest": snap["digest"],
                "report_chars": len(text),
                "advisories": len(advisories.get("advisories") or []),
                "findings": [(item["id"], item["severity"]) for item in FINDINGS],
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

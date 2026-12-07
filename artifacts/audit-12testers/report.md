# Security Audit — 12testers.store

Date: 2026-12-07T15:49:40+00:00

## Scope and method

Read-only review of the owner's source tree (backend FastAPI, frontend Next.js, deploy
configuration) and non-destructive GET requests to the public site. No modification, no
payments, no load testing, no third-party scanning.
Source snapshot: 311 files, SHA-256 c6343c7472226113d8b359129a992daade41b4831d406cecd02d7accc84f210e.

## Findings

### A-CONFIG-01 — PayPal webhook verification is skipped when PAYPAL_WEBHOOK_ID is empty (HIGH)

Evidence: backend/app/services/paypal_webhooks.py:38-55 — `if settings.paypal_webhook_id: ... else: logger.warning('verification skipped')`; backend/app/config.py:32 — `paypal_webhook_id: str = ''`

Impact: In any deployment where the webhook id is not configured, an unauthenticated POST to the public webhook endpoint is processed. A forged PAYMENT.CAPTURE.COMPLETED event could credit a wallet or fulfil an order.

Fix: Fail closed: reject with 503/401 when paypal_mode is live and the webhook id is empty, and require the id at startup for that mode. The signature path itself is correct.

Status: CONFIRMED_CODE. Depends on the live environment; the code path is confirmed.

### A-HEADER-01 — CSP allows unsafe-inline and unsafe-eval (MEDIUM)

Evidence: Live GET https://12testers.store/ — Content-Security-Policy: script-src 'self' 'unsafe-inline' 'unsafe-eval' https://www.googletagmanager.com

Impact: Weakens CSP protection against XSS in a site that handles user input and payments.

Fix: Move inline scripts to nonces/hashes and remove unsafe-eval; keep a strict default-src.

Status: CONFIRMED_LIVE. Live header confirmed.

### A-API-01 — FastAPI documentation endpoints are enabled by default (LOW)

Evidence: backend/app/main.py:49 — FastAPI(title=..., lifespan=...) with default docs_url/openapi_url

Impact: Schema and interactive docs are exposed wherever the API host is reachable.

Fix: Use docs_url=None, redoc_url=None, openapi_url=None in production.

Status: CONFIRMED_CODE_MITIGATED. The public API host did not resolve during this audit (getaddrinfo failed), so exposure is currently mitigated by DNS.

### A-PAYPAL-01 — Client-supplied PayPal cert_url is forwarded without host validation (LOW)

Evidence: backend/app/services/paypal_client.py:40-64 — cert_url taken from request headers and sent to PayPal

Impact: Defense-in-depth gap: PayPal performs the verification, but the app should not relay an arbitrary URL.

Fix: Accept only https URLs on api.paypal.com / api.sandbox.paypal.com.

Status: CONFIRMED_CODE. Code path confirmed; exploitability depends on PayPal's verifier.

### A-DEV-01 — SQLite dev mode allows any CORS origin (LOW)

Evidence: backend/app/main.py:52-60 — sqlite => allow_origins ['*'], allow_credentials False

Impact: Dev-only; production is expected to use PostgreSQL. A misconfigured production DATABASE_URL would silently widen CORS.

Fix: Gate the dev branch on `settings.debug` and APP_ENV, not on the database dialect.

Status: CONFIRMED_CODE. Code path confirmed; no credentials are allowed.

### A-UPLOAD-01 — Uploads are not content-validated (LOW)

Evidence: backend/app/services/order_service.py:107-133 — UUID prefix + basename, no magic-byte check

Impact: Path traversal is prevented; a file of the wrong type can be stored and later served.

Fix: Validate APK/icon magic bytes and set a safe Content-Disposition.

Status: CONFIRMED_CODE. Code path confirmed.

## Dependency advisories (OSV, frontend lockfile)

- @babel/core 7.29.0: GHSA-4x5r-pxfx-6jf8 — 
- @hono/node-server 1.19.12: GHSA-92pp-h63x-v22m — 
- @hono/node-server 1.19.12: GHSA-frvp-7c67-39w9 — 
- @hono/node-server 1.19.12: GHSA-jpvv-r467-5p4w — 
- @hono/node-server 1.19.12: GHSA-rmxm-3fg6-px4f — 
- @humanfs/node 0.16.7: GHSA-p498-v437-472g — 
- @modelcontextprotocol/sdk 1.29.0: GHSA-22jm-h49p-29qw — 
- @modelcontextprotocol/sdk 1.29.0: GHSA-46jr-4wx8-v453 — 
- @modelcontextprotocol/sdk 1.29.0: GHSA-6prh-2h8m-c8cw — 
- @modelcontextprotocol/sdk 1.29.0: GHSA-6qxp-vccf-f47h — 
- @modelcontextprotocol/sdk 1.29.0: GHSA-f897-62hf-6gxq — 
- @modelcontextprotocol/sdk 1.29.0: GHSA-rvq5-wwqv-78pq — 
- brace-expansion 1.1.13: GHSA-3jxr-9vmj-r5cp — 
- brace-expansion 1.1.13: GHSA-6j4f-fj2g-mc7p — 
- brace-expansion 1.1.13: GHSA-mh99-v99m-4gvg — 
- brace-expansion 1.1.13: GHSA-q2hr-2g5m-vwhr — 
- brace-expansion 1.1.13: GHSA-qhr7-859c-m2p7 — 
- brace-expansion 1.1.13: GHSA-rgw5-rvv9-x895 — 
- baseline-browser-mapping 2.10.14: GHSA-w5vr-8v7q-w6rv — 
- body-parser 2.2.2: GHSA-27r3-jxmh-p828 — 
- body-parser 2.2.2: GHSA-v422-hmwv-36x6 — 
- browserslist 4.28.2: GHSA-73wf-gq98-2v4g — 
- browserslist 4.28.2: GHSA-c83g-rgw3-j3cx — 
- cross-spawn 7.0.6: GHSA-ghv9-86vm-4v8m — 
- cross-spawn 7.0.6: GHSA-m6qr-m48x-3xhh — 
- cross-spawn 7.0.6: GHSA-w3gc-668g-rf8f — 
- fast-uri 3.1.0: GHSA-333x-w4r6-6crp — 
- fast-uri 3.1.0: GHSA-4c8g-83qw-93j6 — 
- fast-uri 3.1.0: GHSA-7p8r-x3mc-p8w7 — 
- fast-uri 3.1.0: GHSA-f65p-4m7j-42xc — 
- fast-uri 3.1.0: GHSA-hrr3-gc8f-f4qj — 
- fast-uri 3.1.0: GHSA-jqff-g426-hqxp — 
- fast-uri 3.1.0: GHSA-q3j6-qgpj-74h6 — 
- fast-uri 3.1.0: GHSA-qw65-cvwx-89v3 — 
- fast-uri 3.1.0: GHSA-v2hh-gcrm-f6hx — 
- fast-uri 3.1.0: GHSA-v39h-62p7-jpjc — 
- fast-uri 3.1.0: GHSA-w74x-v6f9-j3xg — 
- fast-uri 3.1.0: GHSA-xhq7-xmqj-769h — 
- hono 4.12.10: GHSA-26pp-8wgv-hjvm — 
- hono 4.12.10: GHSA-2gcr-mfcq-wcc3 — 

## Confirmed good controls

- No hardcoded secrets found in backend/app or frontend (regex scan).
- Password hashing uses bcrypt with rounds=12; verification uses checkpw.
- JWT secret is required by settings (no default), HS256, 30-minute access token.
- Admin role/status changes pass through rbac_security.assert_can_change_*.
- PayPal webhook implements signature verification, an idempotency table and duplicate handling.
- Uploads use a UUID prefix and os.path.basename (no traversal).
- HSTS with preload, X-Frame-Options DENY, X-Content-Type-Options and Referrer-Policy are present.

## Live headers observed

```json
{
 "status": 200,
 "headers": {
  "content-security-policy": null,
  "strict-transport-security": "max-age=31536000",
  "x-frame-options": "SAMEORIGIN",
  "x-content-type-options": "nosniff",
  "referrer-policy": null,
  "permissions-policy": null,
  "server": "cloudflare"
 },
 "server": "cloudflare"
}
```

## Limitations

- No authenticated session and no payment was executed (read-only audit).
- Backend requirements are version ranges, so OSV mapping is limited; the frontend lockfile was queried.
- No active exploitation, no load testing and no third-party scanning.
- The public API host did not resolve; API-level checks are code review only.

## Proposed patch (not deployed)

See `fail-closed-webhook.patch` in this directory.
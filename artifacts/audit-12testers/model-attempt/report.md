# Security Audit Report: https://12testers.store/

**Date:** 2026-12-06
**Method:** Non-invasive read-only audit (GET requests, header inspection)
**Scope:** Public homepage, login page, robots.txt, and observable headers.

## Summary

The site is a Next.js 14.1 application served behind nginx/1.25.4. It has a solid baseline of security headers and a valid TLS certificate. However, the Content-Security-Policy includes `unsafe-inline` and `unsafe-eval`, which weakens its effectiveness.

## Findings

### 1. Content-Security-Policy allows `unsafe-inline` and `unsafe-eval`
- **Severity:** Medium
- **Detail:** The CSP includes `script-src 'self' 'unsafe-inline' 'unsafe-eval' https://www.googletagmanager.com`. The use of `unsafe-inline` and `unsafe-eval` significantly reduces the protection against XSS attacks.
- **Recommendation:** Refactor inline scripts and eval() calls to use nonces or hashes in the CSP. This is especially important for a site that handles user input.

### 2. No `X-XSS-Protection` header
- **Severity:** Low
- **Detail:** The `X-XSS-Protection` header is not present. While modern browsers have deprecated this header, its absence is a minor gap for older browser support.
- **Recommendation:** Consider adding `X-XSS-Protection: 0` to explicitly disable the legacy XSS auditor, or `1; mode=block` for older browsers.

### 3. No `Permissions-Policy` header
- **Severity:** Low
- **Detail:** The `Permissions-Policy` header is not set. This header can restrict the use of powerful browser features (e.g., camera, microphone, geolocation).
- **Recommendation:** Add a `Permissions-Policy` header to restrict unnecessary features, e.g., `camera=(), microphone=(), geolocation=()`.

### 4. `X-Frame-Options: DENY` is set, which is good
- **Severity:** Informational
- **Detail:** The site uses `X-Frame-Options: DENY`, which prevents clickjacking. This is a strong setting.
- **Recommendation:** No change needed.

### 5. `Strict-Transport-Security` is configured with preload
- **Severity:** Informational
- **Detail:** The HSTS header is `max-age=31536000; includeSubDomains; preload`. This is a strong configuration.
- **Recommendation:** No change needed.

### 6. TLS certificate is valid and issued by Let's Encrypt
- **Severity:** Informational
- **Detail:** The certificate is valid until 2027-01-04 and uses TLS 1.3.
- **Recommendation:** No change needed.

## Public Endpoints and Forms

- **Homepage (`/`):** Public, no forms.
- **Login (`/login`):** Public, contains email and password input fields.
- **`robots.txt`:** Public.
- **API:** Referenced in CSP as `https://api.12testers.store`. Not directly tested in this audit.

## Limitations

- Source code is not publicly available; this audit is based on observable HTTP responses and headers only.
- No active session was created; the login form was inspected but not submitted.
- No third-party systems were scanned.
- The `/api/v1/health` endpoint was not directly tested via GET.

## Conclusion

The site has a good security foundation with proper TLS, HSTS, and basic security headers. The main area for improvement is the Content-Security-Policy, which currently allows `unsafe-inline` and `unsafe-eval`. Addressing this would significantly strengthen the site's defense against XSS.

#!/usr/bin/env python3
"""Add the A26 lease location to the existing gateway vhost, idempotently.

Two prefixes existed at once (``/lease/`` from an earlier revision and ``/lease`` from this one).
nginx picks the *longest* prefix, so every ``/lease/<something>`` request went to the old block with
a trailing-slash ``proxy_pass`` and arrived at the controller as ``/<something>`` — a 404 that looks
like a missing route. This script removes every lease location before it writes the one that is
correct, so the vhost can never hold both.
"""
import pathlib
import re
import shutil
import subprocess
import sys

TARGET = pathlib.Path("/etc/nginx/sites-enabled/alex-gateway.conf")
BACKUP = pathlib.Path("/etc/nginx/alex-gateway.conf.pre-lease")
MARK = "location /lease"

BLOCK = """    # A26: the independent lease controller. A proxy, not a file server; the controller
    # enforces the bearer token on every request that is not /lease/health.
    # No trailing slash on proxy_pass: the URI is preserved, so /lease, /lease/health,
    # /lease/ready and /lease/<pod> all reach the controller unchanged.
    location /lease {
        proxy_pass http://127.0.0.1:8077;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Lease-Session $http_x_lease_session;
        client_max_body_size 4k;
        limit_except GET POST DELETE { deny all; }
        add_header Strict-Transport-Security "max-age=31536000" always;
        add_header X-Content-Type-Options "nosniff" always;
    }

"""


def strip_lease_locations(text: str) -> str:
    """Remove every `location /lease...` block, whatever its body."""
    pattern = re.compile(r"^[ \t]*# A26:.*?\n", re.M)
    text = pattern.sub("", text)
    out: list[str] = []
    depth = 0
    skipping = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if not skipping and stripped.startswith("location /lease"):
            skipping, depth = True, 0
        if skipping:
            depth += line.count("{") - line.count("}")
            if depth <= 0 and "}" in line:
                skipping = False
            continue
        out.append(line)
    return "".join(out)


def main() -> int:
    text = TARGET.read_text(encoding="utf-8")
    if MARK not in text and BACKUP.is_file():
        # Nothing to do beyond an initial install; keep the original for rollback.
        pass
    if not BACKUP.exists():
        shutil.copy2(TARGET, BACKUP)
        print(f"backup {BACKUP}")

    cleaned = strip_lease_locations(text)
    needle = "    location / {\n"
    if cleaned.count(needle) < 1:
        print("no location / to anchor on")
        return 2
    if "server_name gateway.12testers.store;" not in cleaned:
        print("unexpected vhost: refusing")
        return 2
    cleaned = cleaned.replace(needle, BLOCK + needle, 1)
    if cleaned.count("location /lease") != 1:
        print(f"expected exactly one lease location, found {cleaned.count('location /lease')}")
        return 2
    TARGET.write_text(cleaned, encoding="utf-8")
    check = subprocess.run(["nginx", "-t"], capture_output=True, text=True)
    print(check.stdout.strip() or check.stderr.strip())
    if check.returncode != 0:
        shutil.copy2(BACKUP, TARGET)
        print("rolled back")
        return 3
    print("nginx config ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Add the A26 lease location to the existing gateway vhost, idempotently."""
import pathlib
import shutil
import subprocess
import sys

TARGET = pathlib.Path("/etc/nginx/sites-enabled/alex-gateway.conf")
BACKUP = pathlib.Path("/etc/nginx/alex-gateway.conf.pre-lease")
MARK = "location /lease {"

BLOCK = """    # A26: the independent lease controller. A proxy, not a file server; the controller
    # enforces the bearer token on every request that is not /lease/health.
    location /lease {
        # No trailing slash on proxy_pass: the URI is preserved, so /lease, /lease/health and
        # /lease/<pod> all reach the controller unchanged. With a trailing slash a POST to /lease
        # is redirected to /lease/ and urllib replays it as a GET.
        proxy_pass http://127.0.0.1:8077;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 4k;
        limit_except GET POST DELETE { deny all; }
        add_header Strict-Transport-Security "max-age=31536000" always;
        add_header X-Content-Type-Options "nosniff" always;
    }

"""

text = TARGET.read_text(encoding="utf-8")
if MARK in text:
    if not BACKUP.exists():
        print("present without a backup: refusing to touch it")
        sys.exit(2)
    text = BACKUP.read_text(encoding="utf-8")
    print("restored from backup for a rewrite")
if "server_name gateway.12testers.store;" not in text:
    print("unexpected vhost: refusing")
    sys.exit(2)
# Insert inside the :443 server block, immediately before its `location / {`.
needle = "    location / {\n"
if text.count(needle) < 1:
    print("no location / to anchor on")
    sys.exit(2)
if not BACKUP.exists():
    shutil.copy2(TARGET, BACKUP)
    print(f"backup {BACKUP}")
text = text.replace(needle, BLOCK + needle, 1)
TARGET.write_text(text, encoding="utf-8")
check = subprocess.run(["nginx", "-t"], capture_output=True, text=True)
print(check.stdout.strip() or check.stderr.strip())
if check.returncode != 0:
    shutil.copy2(BACKUP, TARGET)
    print("rolled back")
    sys.exit(3)
print("nginx config ok")

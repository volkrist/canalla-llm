"""One canonical project state, generated from facts and validated for contradictions.

The file this replaces carried `installed_version = 1.2.8` next to `production.installed_version =
1.2.7`, a stale `head`, an old release SHA and a historical balance — and still said `RELEASED`.
A human could read the contradiction; a program could not.

This script has one authority per fact:

* repository head and product commit      -> git and the release manifest
* installed version and hashes            -> the installed files and the rollout result
* money                                   -> `artifacts/finance-state.json` with its `read_at`
* acceptance                              -> `artifacts/acceptance-127/live/gate-current.json`
* publication                             -> the publication artifact (or typed absence)

    python scripts/agent_state.py --write
    python scripts/agent_state.py --validate
    python scripts/agent_state.py --json

Exit 0 = written and self-consistent, 2 = a contradiction was found (nothing is written), 1 = the
builder could not read a required source.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
STATE = REPO / "artifacts" / "agent-state.json"
HISTORY = REPO / "artifacts" / "history"
FINANCE = REPO / "artifacts" / "finance-state.json"
MANIFEST = None  # resolved to the newest release manifest inside build_state()
GATE = REPO / "artifacts" / "acceptance-127" / "live" / "gate-current.json"


def newest(pattern: str, fallback: Path) -> Path:
    """The newest record matching a pattern, so the state tool never describes an old release.

    These paths were hardcoded to 1.2.9 by filename. After 1.2.10 was installed the derived state
    still reported 1.2.9 as the installed build, which is exactly the stale-status defect the state
    file exists to prevent. A version in a constant is fine for a release note, not for a reader.
    """
    candidates = sorted(REPO.glob(pattern), key=lambda path: path.stat().st_mtime)
    return candidates[-1] if candidates else fallback


ROLLOUT = newest(
    "artifacts/acceptance-127/rollout-apply-*.json",
    REPO / "artifacts" / "acceptance-127" / "rollout-apply-1.2.9.json",
)
BASELINE = REPO / "artifacts" / "acceptance-127" / "production-baseline.json"
UPDATER_PROBE = REPO / "artifacts" / "acceptance-127" / "live" / "updater-probe-1.2.11.json"

CRITERIA_REQUIRED_KEYS = {
    "current_repository_head",
    "current_product_commit",
    "installed_version",
    "installed_build_identity",
    "candidate_version",
    "candidate_build_identity",
    "build_identities",
    "historical_release",
    "current_acceptance_matrix",
    "current_finance",
    "production_status",
    "publication_status",
    "updater_status",
    "open_defects",
    "current_phase",
    "next_execution_step",
}

# The same inputs `scripts/backend-sidecar-stamp.py` hashes. Tests are excluded on purpose: a test
# change must not make a packaged sidecar look stale.
SOURCE_INPUTS = ("app", "alembic", "alembic.ini", "alex-backend.spec", "pyproject.toml")
SOURCE_SKIP_DIRS = {
    "__pycache__",
    ".venv",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    "tests",
}
SOURCE_SKIP_SUFFIXES = (".pyc", ".pyo", ".db", ".db-wal", ".db-shm")


# Defects that are true of the product itself, independent of any release artifact. They are stated
# here so the state never reports "nothing open" merely because no publication record exists.
KNOWN_DEFECTS = [
    {
        "id": "A26_ALLOCATION_GAP",
        "status": "FIXED_IN_SOURCE_DEPLOYMENT_PENDING",
        "reason": (
            "The client now registers a durable allocation intent before the provider create and "
            "refuses to create without an acknowledgement; the guard reconciles an expired intent "
            "by Pod name. The fix is unit- and self-test-proven and is not yet deployed to the "
            "Gateway controller, so the deployed build still has the old behaviour."
        ),
    },
    {
        "id": "A26_WINDOWS_INDEPENDENCE",
        "status": "PARTIAL",
        "reason": (
            "An independent controller on the Gateway terminates a Pod whose lease stops being "
            "renewed, and it was accepted live (02:49 UTC, terminate 204 / verify 404). The "
            "deployed build predates the allocation-intent and ownership hardening, so the full "
            "independence proof is pending that deployment."
        ),
    },
    {
        "id": "MULTI_STEP_COMPLETION",
        "status": "FIXED_IN_SOURCE_NOT_LIVE_PROVEN",
        "reason": (
            "The working set survives compaction, two no-new-input turns trigger one consolidated "
            "intervention carrying the recorded excerpts, and obligations are checked by content. "
            "The scripted regression passes; the 26-file task has not yet been completed by the "
            "real model on this build."
        ),
    },
    {
        "id": "MEMORY_PROJECT_SCOPE",
        "status": "FIXED_IN_SOURCE",
        "reason": (
            "Supersede, forget, dedupe and retrieval-side suppression are scoped by project. Unit "
            "tests cover two users, two projects and the global scope; a short LIVE regression is "
            "still to run in the next paid window."
        ),
    },
    {
        "id": "READ_CACHE_FRESHNESS",
        "status": "FIXED_IN_SOURCE",
        "reason": (
            "A cached read is reused only while the file still hashes to the digest the read "
            "recorded, so an editor, a script, a GUI save or a restored backup invalidates it."
        ),
    },
    {
        "id": "CAPACITY_BLOCKED",
        "status": "BLOCKED_EXTERNAL",
        "reason": (
            "Paid acceptance needs a compatible 48 GB+ GPU inside the authorised $2.19/hour "
            "ceiling. Availability changes minute to minute and is re-probed immediately before "
            "each window; the last probe must be read as a snapshot, not a standing fact."
        ),
    },
    {
        "id": "UPDATER_FEED_NOT_DEPLOYED",
        "status": "UNVERIFIED_THIS_SESSION",
        "reason": (
            "The endpoint answered 204 for latest and 404 for downloads in the previous session. "
            "The deployment access must be re-checked before this is treated as a standing "
            "external blocker."
        ),
    },
    {
        "id": "LIVE_MODEL_ACCEPTANCE_PENDING",
        "status": "NOT_TESTED",
        "reason": (
            "The real-model acceptance for the multi-step, memory, browser, Tor and LEVEL 7 rows "
            "has not run on the current source build; the deterministic proofs are recorded but "
            "are not a substitute for a live model."
        ),
    },
]


def publication_for(version: str) -> Path:
    """The publication record for *this* version, or an absent path.

    Taking the newest `publication-*.json` made a fresh candidate inherit the previous release's
    TAG_PUBLISHED and GITHUB_RELEASE_CREATED rows. A publication is a claim about a version, so the
    filename must name it; anything else is treated as not published.
    """
    return REPO / "artifacts" / "acceptance-127" / "live" / f"publication-{version}.json"


def current_source_digest() -> tuple[str, int]:
    """SHA-256 over the backend source inputs, independent of the build stamp.

    This is what separates SOURCE_HEAD from INSTALLED_BUILD. A gate result produced on the source
    tree may not be attributed to an installed binary whose digest differs.
    """
    backend = REPO / "apps" / "backend"
    digest = hashlib.sha256()
    files: list[Path] = []
    for name in SOURCE_INPUTS:
        target = backend / name
        if target.is_dir():
            for path in sorted(target.rglob("*")):
                if not path.is_file():
                    continue
                if any(part in SOURCE_SKIP_DIRS for part in path.relative_to(backend).parts):
                    continue
                if path.suffix in SOURCE_SKIP_SUFFIXES:
                    continue
                files.append(path)
        elif target.is_file():
            files.append(target)
    for path in sorted(files, key=lambda item: item.relative_to(backend).as_posix()):
        content = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.relative_to(backend).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest(), len(files)


def sha256_file(path: Path) -> str:
    if not path.is_file():
        return ""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def git(*args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    return completed.stdout.strip()


def load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def installed_paths() -> tuple[Path, Path]:
    product = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Canalla LLM"
    return product / "alex-llm.exe", product / "sidecar" / "alex-backend" / "alex-backend.exe"


NON_PACKAGED_PREFIXES = ("artifacts/", "docs/", "scripts/", ".github/", ".zed/", "apps/gateway/")
NON_PACKAGED_PARTS = frozenset(
    {"tests", "test", "__tests__", "e2e", "target", "node_modules", "dist", "build", "__pycache__"}
)


def is_product_change(path: str) -> bool:
    normalised = path.replace("\\", "/")
    if normalised.startswith(NON_PACKAGED_PREFIXES) or not normalised.startswith("apps/"):
        return False
    return not any(part in NON_PACKAGED_PARTS for part in normalised.split("/")[:-1])


def pending_source_changes(
    product_commit: str, source_digest: str = "", installed_digest: str = ""
) -> dict[str, Any]:
    """Packaged code that HEAD carries and the installed binary does not.

    A green test suite on a source tree is not a shipped product. The authoritative comparison is
    the source digest against the digest the installed build reports, not a version string: the
    same version can be rebuilt, and a later version string does not prove a later binary.
    """
    if not product_commit:
        return {"source_ahead_of_installed": None, "files": []}
    completed = subprocess.run(
        ["git", "diff", "--name-only", f"{product_commit}..HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    files = [line for line in completed.stdout.splitlines() if line.strip() and is_product_change(line)]
    ahead = (
        source_digest != installed_digest
        if source_digest and installed_digest
        else bool(files)
    )
    return {
        "source_ahead_of_installed": ahead,
        "files": files,
        "source_digest": source_digest or None,
        "installed_source_digest": installed_digest or None,
        "shipping_version": None,
        "next_version": "a new patch release (requires an explicit version bump)" if ahead else None,
        "why": (
            "The source digest differs from the digest the installed build reports. A packaged "
            "change is not in the installed binary until the next patch is built, installed and "
            "re-verified; a commit or a test run does not ship it."
        )
        if ahead
        else None,
    }


def next_step(
    product_commit: str, gate: dict[str, Any], source_digest: str = "", installed_digest: str = ""
) -> str:
    pending = pending_source_changes(product_commit, source_digest, installed_digest)
    open_criteria = sorted(
        criterion_id
        for criterion_id, row in (gate.get("criteria") or {}).items()
        if (row or {}).get("status") != "PASS"
    )
    parts: list[str] = []
    if pending.get("files"):
        parts.append(
            "Build the next patch release from HEAD, sign it with the production key and install it, "
            "because the installed build does not contain: " + ", ".join(pending["files"]) + "."
        )
    if open_criteria:
        parts.append("Close or type the open criteria: " + ", ".join(open_criteria) + ".")
    if not parts:
        parts.append("Everything the matrix requires is PASS; re-verify the publication and stop.")
    return " ".join(parts)


def build_state() -> dict[str, Any]:
    finance = load(FINANCE)
    global MANIFEST
    MANIFEST = newest(
        "artifacts/acceptance-127/release-manifest-*.json",
        REPO / "artifacts" / "acceptance-127" / "release-manifest-1.2.10.json",
    )
    manifest = load(MANIFEST)
    gate = load(GATE)
    publication_path = publication_for(str(manifest.get("version") or ""))
    publication = load(publication_path)
    rollout = load(ROLLOUT)
    installed_exe, installed_sidecar = installed_paths()

    head = git("rev-parse", "HEAD")
    branch = git("branch", "--show-current")
    version = str(manifest.get("version") or "")
    product_commit = str(manifest.get("product_commit") or "")
    desktop = manifest.get("desktop") or {}
    sidecar = manifest.get("sidecar") or {}
    stages = {}
    for name, row in (gate.get("stages") or {}).items():
        # The gate writes `{reached: bool, open: [...]}`; the state file's contract is a verdict
        # string per stage, and the validator derives the highest contiguous stage from it.
        if isinstance(row, dict):
            stages[name] = (
                "PASS" if row.get("reached") else ("OPEN" if row.get("open") else "NOT_READY")
            )
        else:
            stages[name] = row
    criteria = {
        criterion_id: {
            "status": row.get("status"),
            "evidence": row.get("evidence"),
            "evidence_type": row.get("evidence_type"),
        }
        for criterion_id, row in (gate.get("criteria") or {}).items()
    }
    source_digest_now, source_files_now = current_source_digest()
    installed_health = rollout.get("health") or {}
    installed_digest = str(
        (installed_health.get("build") or {}).get("source_digest")
        or ((rollout.get("after") or {}).get("build") or {}).get("source_digest")
        or sidecar.get("source_digest")
        or manifest.get("source_digest")
        or ""
    )

    publication_steps = (publication or {}).get("steps") or {}
    publication_ok = bool(publication) and all(
        (publication_steps.get(step) or {}).get("ok") is True
        for step in (
            "SOURCE_PUSHED",
            "TAG_PUBLISHED",
            "GITHUB_RELEASE_CREATED",
            "INSTALLER_ASSET_PUBLISHED",
            "SIGNATURE_ASSET_PUBLISHED",
            "DOWNLOAD_VERIFIED",
        )
    )

    state = {
        "schema": 2,
        "project": "Canalla LLM Desktop",
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "branch": branch,
        "current_repository_head": head,
        "current_product_commit": product_commit,
        "installed_version": str((rollout.get("health") or {}).get("version") or ""),
        "installed_build_identity": {
            "version": str((rollout.get("health") or {}).get("version") or ""),
            "desktop_sha256": sha256_file(installed_exe),
            "sidecar_sha256": sha256_file(installed_sidecar),
            "source_digest": installed_digest,
            "rollout_verdict": rollout.get("verdict"),
            "verified_at": str(rollout.get("at") or ""),
        },
        "candidate_version": version,
        "candidate_build_identity": {
            "version": version,
            "product_commit": product_commit,
            "installer_sha256": str((manifest.get("installer") or {}).get("sha256") or ""),
            "installer_bytes": (manifest.get("installer") or {}).get("bytes"),
            "compiled_desktop_sha256": desktop.get("compiled_desktop_sha256") or desktop.get("sha256"),
            "expected_installed_desktop_sha256": desktop.get("expected_installed_desktop_sha256"),
            "packaged_sidecar_sha256": sidecar.get("packaged_sidecar_sha256") or sidecar.get("sha256"),
            "bundler_substitutions": desktop.get("bundler_substitutions") or [],
            "alembic_head": manifest.get("alembic_head"),
            "tag": f"v{version}",
        },
        "build_identities": {
            # The five scopes are deliberately separate. A scenario that ran on SOURCE_HEAD may not
            # be reported as a property of INSTALLED_BUILD, and a published release is not proved
            # by a local build.
            "INSTALLED_BUILD": {
                "version": str(installed_health.get("version") or ""),
                "desktop_sha256": sha256_file(installed_exe),
                "sidecar_sha256": sha256_file(installed_sidecar),
                "source_digest": installed_digest,
                "source": str(ROLLOUT.relative_to(REPO)) if ROLLOUT.is_file() else None,
                "verified_at": str(rollout.get("at") or ""),
            },
            "SOURCE_HEAD": {
                "commit": head,
                "source_digest": source_digest_now,
                "source_files": source_files_now,
                "packaged": False,
            },
            "STAGING_BUILD": None,
            "RELEASE_CANDIDATE": {
                "version": version,
                "product_commit": product_commit,
                "installer_sha256": str((manifest.get("installer") or {}).get("sha256") or ""),
                "tag": f"v{version}" if version else None,
            },
            "PUBLISHED_RELEASE": {
                "tag": f"v{version}" if version and git("tag", "--list", f"v{version}") else None,
                "assets_complete": publication_ok,
                "source": str(publication_path.relative_to(REPO)) if publication_path.is_file() else None,
            },
        },
        "historical_release": {
            "v1.2.7": {
                "tag": "v1.2.7",
                "status": "RELEASED",
                "note": "kept with its original evidence; never retagged",
            },
            "v1.2.8": {
                "tag": "v1.2.8",
                "product_commit": "a3c00aab7f772a85211036da84c4f4331119b349",
                "state": "PUBLISHED_WITH_VERIFIED_ASSETS",
                "note": "GitHub Release with installer and signature; the updater feed never carried it",
            },
            # Historical facts are literals. Deriving them from the *current* version made the
            # v1.2.9 row claim tag v1.2.10 and the current product commit, which is how a state
            # file starts disagreeing with its own release history.
            "v1.2.9": {
                "tag": "v1.2.9",
                "product_commit": "760c15720df536cc8e1e4caac5fd817f358c6ba3",
                "state": "PUBLISHED_WITH_VERIFIED_ASSETS",
                "note": "ships the evidence-ledger fix; installed with a fresh rollback point",
            },
            "v1.2.10": {
                "tag": "v1.2.10",
                "product_commit": "1f361fb8d52746939e7a5e2dfa2228d3394895c9",
                "state": "PUBLISHED_WITH_VERIFIED_ASSETS",
                "note": "stages the GGUF locally, parks a lease-less Pod; updater feed still 204",
            },
            "previous_balance_usd": "5.1816487123",
            "previous_balance_note": "historical measurement; never current money",
        },
        "current_acceptance_matrix": {
            "source": str(GATE.relative_to(REPO)) if GATE.is_file() else None,
            "highest_stage": gate.get("highest_stage"),
            "stages": stages,
            "criteria": criteria,
            "not_passed": sorted(
                criterion_id
                for criterion_id, row in criteria.items()
                if row.get("status") != "PASS"
            ),
        },
        "current_finance": {
            "source": str(FINANCE.relative_to(REPO)),
            "read_at": finance.get("read_at"),
            "balance_usd": finance.get("balance_usd"),
            "pods_active": finance.get("pods_active"),
            "volumes": finance.get("volumes") or [],
            "storage_per_hour_usd": (finance.get("storage") or {}).get("per_hour_usd"),
            "max_hourly_price_usd": finance.get("max_hourly_price_usd"),
            "authorization": finance.get("authorization"),
        },
        "production_status": {
            "installed_version": str((rollout.get("health") or {}).get("version") or ""),
            "health": rollout.get("health"),
            "data_preserved": rollout.get("data_preserved"),
            "alembic": (rollout.get("after") or {}).get("alembic"),
            "integrity": (rollout.get("after") or {}).get("integrity"),
            "foreign_key_violations": (rollout.get("after") or {}).get("foreign_key_violations"),
            "verdict": rollout.get("verdict"),
        },
        "publication_status": {
            "source": str(publication_path.relative_to(REPO)) if publication_path.is_file() else None,
            "steps": publication_steps,
            "assets_complete": publication_ok,
            "tag_exists": bool(git("tag", "--list", f"v{version}")) if version else False,
            "note": None
            if publication_path.is_file()
            else "no GitHub Release/asset verification artifact exists; a tag is not a publication",
        },
        "updater_status": {
            "feed": (
                (load(UPDATER_PROBE).get("feed") or {}).get("status_text")
                or (publication_steps.get("UPDATER_FEED_PUBLISHED") or {}).get("status")
                or "NOT_CHECKED"
            ),
            "probe": str(UPDATER_PROBE.relative_to(REPO)) if UPDATER_PROBE.is_file() else None,
            "key_id": "9B328EFF111D1FB2",
            "signature_required": True,
        },
        "open_defects": [
            {
                "id": defect["id"],
                "status": defect["status"],
                "reason": defect["reason"],
            }
            for defect in (
                list(KNOWN_DEFECTS)
                + list((publication.get("open_defects") if isinstance(publication, dict) else None) or [])
            )
        ],
        "current_phase": "FINAL_COMPLETION" if (gate.get("highest_stage") or "NONE") != "FULL_ACCEPTANCE_VERIFIED" else "RELEASED_VERIFIED",
        "pending_source_changes": pending_source_changes(
            product_commit, source_digest_now, installed_digest
        ),
        "next_execution_step": next_step(
            product_commit, gate, source_digest_now, installed_digest
        ),
    }
    # The state machine is derived, never asserted independently.
    reached = gate.get("highest_stage") or "NONE"
    state["state_machine"] = (
        "RELEASED_VERIFIED"
        if reached == "FULL_ACCEPTANCE_VERIFIED" and publication_ok
        else "NOT_RELEASED_VERIFIED"
    )
    return state


def validate(state: dict[str, Any], *, check_git: bool = True) -> list[str]:
    """Every contradiction the old file contained is a rule here."""
    errors: list[str] = []

    def fail(message: str) -> None:
        errors.append(message)

    missing = CRITERIA_REQUIRED_KEYS - set(state)
    if missing:
        fail(f"missing keys: {sorted(missing)}")
    if state.get("schema") != 2:
        fail(f"schema must be 2, got {state.get('schema')!r}")

    head = str(state.get("current_repository_head") or "")
    product_commit = str(state.get("current_product_commit") or "")
    for name, value in (("current_repository_head", head), ("current_product_commit", product_commit)):
        if len(value) != 40 or any(char not in "0123456789abcdef" for char in value.lower()):
            fail(f"{name} is not a full 40-hex commit: {value!r}")

    identities = state.get("build_identities") or {}
    for scope in (
        "INSTALLED_BUILD",
        "SOURCE_HEAD",
        "STAGING_BUILD",
        "RELEASE_CANDIDATE",
        "PUBLISHED_RELEASE",
    ):
        if scope not in identities:
            fail(f"build_identities is missing {scope}")
    installed = identities.get("INSTALLED_BUILD") or {}
    installed_row = state.get("installed_build_identity") or {}
    if str(installed.get("source_digest") or "") != str(installed_row.get("source_digest") or ""):
        fail("build_identities.INSTALLED_BUILD.source_digest disagrees with installed_build_identity")
    source = identities.get("SOURCE_HEAD") or {}
    if source.get("commit") != head:
        fail("build_identities.SOURCE_HEAD.commit disagrees with current_repository_head")
    if source.get("packaged") is not False:
        fail("build_identities.SOURCE_HEAD.packaged must be false: the source tree is not a package")
    pending = state.get("pending_source_changes") or {}
    if source.get("source_digest") and installed.get("source_digest"):
        expected_ahead = source["source_digest"] != installed["source_digest"]
        if bool(pending.get("source_ahead_of_installed")) != expected_ahead:
            fail(
                "pending_source_changes.source_ahead_of_installed disagrees with the source and "
                "installed digests"
            )
    if check_git and head:
        actual = git("rev-parse", "HEAD")
        if actual and actual != head:
            # A report/evidence commit made after the state was written moves HEAD without changing
            # the product. That is allowed; a head recorded *before* a packaged change is not.
            ancestor = subprocess.run(
                ["git", "merge-base", "--is-ancestor", head, actual],
                cwd=REPO,
                capture_output=True,
                check=False,
            )
            if ancestor.returncode != 0:
                fail(f"current_repository_head {head} is not an ancestor of HEAD {actual}")
            else:
                diff = subprocess.run(
                    ["git", "diff", "--name-only", f"{head}..{actual}"],
                    cwd=REPO,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                product = [
                    line
                    for line in diff.stdout.splitlines()
                    if line.strip() and is_product_change(line)
                ]
                if product:
                    fail(
                        "state head is stale across packaged changes: "
                        + ", ".join(product[:10])
                    )
        if product_commit:
            ancestor = subprocess.run(
                ["git", "merge-base", "--is-ancestor", product_commit, head],
                cwd=REPO,
                capture_output=True,
                check=False,
            )
            if ancestor.returncode != 0:
                fail(f"current_product_commit {product_commit} is not an ancestor of HEAD {head}")

    installed_version = str(state.get("installed_version") or "")
    identity = state.get("installed_build_identity") or {}
    if str(identity.get("version") or "") != installed_version:
        fail(
            "installed_build_identity.version "
            f"{identity.get('version')!r} != installed_version {installed_version!r}"
        )
    production = state.get("production_status") or {}
    if str(production.get("installed_version") or "") != installed_version:
        fail(
            "production_status.installed_version "
            f"{production.get('installed_version')!r} != installed_version {installed_version!r}"
        )
    if not str(identity.get("desktop_sha256") or ""):
        fail("installed_build_identity.desktop_sha256 is empty")
    if len(str(identity.get("desktop_sha256") or "")) != 64:
        fail("installed_build_identity.desktop_sha256 is not a sha256")
    if len(str(identity.get("sidecar_sha256") or "")) != 64:
        fail("installed_build_identity.sidecar_sha256 is not a sha256")

    finance = state.get("current_finance") or {}
    balance = str(finance.get("balance_usd") or "")
    try:
        Decimal(balance)
    except (InvalidOperation, ValueError):
        fail(f"current_finance.balance_usd is not a decimal: {balance!r}")
    if not finance.get("read_at"):
        fail("current_finance.read_at is required: a balance without a measurement time is not money")
    historical = state.get("historical_release") or {}
    if historical.get("balance_usd"):
        fail("historical balance must live under historical_release.previous_balance_usd, not balance_usd")
    source_finance = load(FINANCE)
    if source_finance and str(source_finance.get("balance_usd")) != balance:
        fail(
            "current_finance.balance_usd disagrees with finance-state.json: "
            f"{balance!r} != {source_finance.get('balance_usd')!r}"
        )
    if source_finance and str(source_finance.get("read_at")) != str(finance.get("read_at")):
        fail("current_finance.read_at disagrees with finance-state.json")
    pods = finance.get("pods_active")
    if pods not in (0, None) and not isinstance(pods, int):
        fail(f"pods_active must be an integer: {pods!r}")

    matrix = state.get("current_acceptance_matrix") or {}
    criteria = matrix.get("criteria") or {}
    stages = matrix.get("stages") or {}
    if not criteria:
        fail("current_acceptance_matrix.criteria is empty")
    highest = str(matrix.get("highest_stage") or "NONE")
    if highest != "NONE":
        computed = "NONE"
        order = [
            "ENGINEERING_READY",
            "NATIVE_READY",
            "LIVE_READY",
            "PRE_ROLLOUT_READY",
            "PRODUCTION_VERIFIED",
            "PUBLICATION_VERIFIED",
            "FULL_ACCEPTANCE_VERIFIED",
        ]
        for stage in order:
            if stages.get(stage) == "PASS":
                computed = stage
            else:
                break
        if computed != highest:
            fail(f"highest_stage {highest} != contiguous first failure {computed}")
    if str(state.get("state_machine")) == "RELEASED_VERIFIED":
        not_passed = [cid for cid, row in criteria.items() if (row or {}).get("status") != "PASS"]
        if not_passed:
            fail(f"RELEASED_VERIFIED with non-PASS criteria: {not_passed}")
        publication = state.get("publication_status") or {}
        if not publication.get("assets_complete"):
            fail("RELEASED_VERIFIED without a complete, verified publication")

    publication_status = state.get("publication_status") or {}
    steps = publication_status.get("steps") or {}
    complete = bool(publication_status.get("assets_complete"))
    installer_ok = (steps.get("INSTALLER_ASSET_PUBLISHED") or {}).get("ok") is True
    signature_ok = (steps.get("SIGNATURE_ASSET_PUBLISHED") or {}).get("ok") is True
    if complete and not (installer_ok and signature_ok):
        fail("assets_complete is true while the installer or signature asset is not published")
    if publication_status.get("tag_exists") and not steps:
        # A tag alone is never a publication; it is allowed, but it must not be called one.
        if complete:
            fail("tag_exists with assets_complete=true and no publication evidence")

    if not (state.get("next_execution_step") or "").strip():
        fail("next_execution_step is empty")
    for defect in state.get("open_defects") or []:
        if not {"id", "status", "reason"} <= set(defect):
            fail(f"open defect without id/status/reason: {defect!r}")
    return errors


def write_state(state: dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    if STATE.is_file():
        HISTORY.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        (HISTORY / f"agent-state-{stamp}.json").write_text(
            STATE.read_text(encoding="utf-8"), encoding="utf-8"
        )
    temporary = STATE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, STATE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-git", action="store_true")
    args = parser.parse_args(argv)

    if args.validate:
        state = load(STATE)
        errors = validate(state, check_git=not args.no_git)
        print(json.dumps({"ok": not errors, "errors": errors}, ensure_ascii=False, indent=1))
        return 0 if not errors else 2

    state = build_state()
    errors = validate(state, check_git=not args.no_git)
    if args.json:
        print(json.dumps({"state": state, "errors": errors}, ensure_ascii=False, indent=1))
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False, indent=1), file=sys.stderr)
        return 2
    if args.write:
        write_state(state)
        print(json.dumps({"ok": True, "written": str(STATE)}, ensure_ascii=False))
    if not (args.write or args.validate or args.json):
        print(json.dumps(state, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

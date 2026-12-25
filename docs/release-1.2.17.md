# Canalla LLM 1.2.17 — release note (final candidate)

Status: **RELEASE_CANDIDATE** — built from a clean product commit, updater-signed with the
production key, release gate 8/8 PASS with `--expect-commit`, installed over 1.2.16 with user data
intact, always-ready PASS, cross-version rollback PASS, updater manifest and corrupted-signature
refusal verified, packaged local browser verified free. Publication is **not authorised** in this
session.

This release closes the 1.2.16 live finding: a controlled backend restart parked the active task
as `INTERRUPTED` instead of continuing it. The 1.2.16 artifact remains as an intermediate
candidate (`dfba7e9…`).

## What changed since 1.2.16

1. **Restart continuation (found live in 1.2.16).** Startup `reconcile_tools()` called
   `recover_interrupted()` *before* `recover_orphaned_tasks()`. The generic sweep marked the active
   task `INTERRUPTED`; the orphan recovery scans active phases only, so it found nothing and the
   queue monitor never continued the same task. Now:
   - `reconcile_tools()` runs `recover_orphaned_tasks()` **first** (wrapped so recovery can never
     abort startup), then sweeps non-preserved tool runs, then the generic `recover_interrupted()`;
   - `recover_interrupted()` skips a task that is already `READY` with `auto_continue` (the
     recovered task keeps its workspace lock and its automatic continuation);
   - `interrupted` is a terminal status for a tool run, so the sweep no longer overwrites
     `interrupted/backend_restart` from recovery with `failed/backend_interrupted`;
   - the duplicate recovery block in the `main.py` lifespan was removed; `reconcile_tools()` is the
     single startup path.
   Regression: `tests/test_127_restart_recovery.py::test_the_real_startup_reconcile_keeps_a_recovered_task_ready_for_continuation`
   (calls `reconcile_tools()` twice on an `INSPECTING` task with a `running` tool run) and updated
   expectations in `test_127_recovery_matrix.py` and `test_autonomous_tasks.py`.
2. Version bumped to **1.2.17** in all eight hand-written places
   (`product.py`, `pyproject.toml`, `package.json`, `package-lock.json`, `Cargo.toml`, `Cargo.lock`,
   `tauri.conf.json`); `tests/test_version_consistency.py` 9 passed.

All 1.2.16 product changes carry over unchanged (see `docs/release-1.2.16.md`): truthful host tool
outcomes and the `gui` obligation (false COMPLETED), Goal Contract provenance/overflow/revision,
click policy by assignment, `submit_status`, the directive budget verdict and keeper, the host
20 000-character output clamp, the frozen-sidecar Playwright path, discovery fields and rotation.

## Build and gate (observed 14 Dec 2026)

| | |
|---|---|
| Product commit (build HEAD) | `4fe857eac764ad3c5af15ad2d1dbc8028ad17209` (clean packaged tree) |
| Installer | `Canalla LLM_1.2.17_x64-setup.exe`, 95 786 590 bytes, SHA256 `72cf6ee82fca2bfce11a1753ec4622f2a103f22d95b52aefd010f66a6eeffbba` |
| Updater signature | key id `9B328EFF111D1FB2`, Ed25519 over BLAKE2b-512, `artifact.signature_verifies` PASS |
| `release-gate verify-artifact --expect-commit 4fe857e…` | **8 steps · 0 FAIL · 0 BLOCKED · 0 SKIP → PASS** (`artifacts/acceptance-127/live/release-gate-1.2.17.log`) |
| Sidecar (built and installed) | `alex-backend.exe` 24 395 265 bytes, SHA256 `d21a1f797e9eb97e9b60934aeba44331f490506b59b4095cba206e6005b8c8aa`, 181 source files, source digest `e6454097e0968c650c53fd3009506751c1691cbba46a9704b4de112a5ce4e4f7` |
| Built desktop exe | `f7c926600080ec823ef2a4f0eba923af92ccb35de96491dea9685512ac69a5a0` (6 076 416 B) |
| Installed desktop exe | `d9c0aa2861b2a26d4ebb8d3af2bfbf6ef942407491add2856305515f4afa27ef` (6 076 416 B; Tauri patches bundle metadata) |
| Host `alex-host-loop.exe` | `70f2435bd22acd12830005efbdedd871f2c5e1b6ec08abd2b1a73f910251f163` (2 260 480 B) |
| NSIS install over 1.2.16 | `/S` exit 0; installed sidecar byte-identical to the built one; build stamp version 1.2.17 |
| User data preserved | before = after: 2 users, 56 chats, 135 messages, 1 project, 31 tasks, 506 tool runs, alembic `0019`, `integrity_check` ok |
| Always-ready gate (`apps/desktop/e2e/always-ready.mjs`) | **ALWAYS READY PASS** (`always-ready-1.2.17.log`) |
| Rollback A28 1.2.16 ↔ 1.2.17 | **PASS**, 12/12 checks (`a28-cross-version-rollback-1.2.16-1.2.17.json`) |
| Updater manifest 1.2.17 | **13 checks, 0 FAIL** (`updater-manifest-validation-1.2.17.txt`) |
| Corrupted updater signature | refused, `artifact.signature_verifies` FAIL, exit 1 (`updater-corrupt-signature-1.2.17.json`) |
| Packaged local browser (free) | installed 1.2.17 sidecar opened `https://www.iana.org/domains/reserved` and snapshotted it, `READY` (`packaged-browser-check-1.2.17.json`) |
| `basedpyright app` | **0 errors, 0 warnings** |
| Targeted regressions | 53 passed (restart recovery, recovery matrix, lock reclaim, confirmation, autonomous restart, host revive, permissions); 66 passed (host claim, 091/093 reliability) |

## Paid acceptance (14 Dec 2026, all Pods terminated, 0 active)

| Pod | GPU / rate | Window | GPU cost (provider) | Result |
|---|---|---|---|---|
| `p50uvhrnkmyufa` | A100-SXM4-80GB $2.19 | 8 s | $0.004791 | stopped by the keeper on a stale task (bug fixed) |
| `83ktj9xc9fwe2z` | A100 80GB PCIe $2.09 | 17.1 min | $0.596754 | **1.2.14** GUI DxDiag task `49bde01e`: model launched dxdiag, drove UIA, saved `dxdiag-report.txt` (157 717 B, SHA256 `398c1154…`) through the app's Save dialog, `verify_result` 2/2; then a redundant `read_file` hit the 20 000-char host limit (fixed in 1.2.15); stopped |
| `ni19vpu0twhs6c` | A100-SXM4-80GB $2.19 | 11.6 min | $0.421598 | **1.2.15** IANA browser task `d20c7406`: `local_browser_failed` every call (frozen Playwright path, fixed in 1.2.16); stopped |
| `wcmi120zhf1g5s` | A100 80GB PCIe $2.09 | 15.0 min | ≈$0.524 (billing pending at close) | **1.2.16** task `218f42d8` parked on a stale workspace lock (released); comprehensive task `74ec893e` explored the 12Testers copy (17 tool calls), controlled backend restart at 13:34:30Z, same row survived as `INTERRUPTED`; stopped at the directive budget |

Cumulative directive GPU spend (provider billing, 14:15Z): **$3.409602** across ten Pods
(`7cbrtwo4jn1ops`, `pmo58vrg6w0ad5`, `bi7lknrraiu9sp`, `gawnihnhktkdt3`, `5dlyeg0prs1qqe`,
`1xjh1f65zmoxlz`, `p50uvhrnkmyufa`, `83ktj9xc9fwe2z`, `ni19vpu0twhs6c` billed; `wcmi120zhf1g5s`
pending ≈ $0.524) → estimated **≈ $3.9336 of the $4.00 cap**; remaining ≤ $0.07 →
`SESSION_BUDGET_EXHAUSTED`: no further paid window is opened in this directive. Balance
$6.6543779207 at 14:15Z (protected floor $5.00). Both Network Volumes kept: `uwgeaie5b0`,
`y92bt25ru8`.

## Honest limits

* The live automatic continuation after a controlled restart is **not re-run live** (no budget):
  the 1.2.16 live run proved state survival and exposed the ordering bug; the fix is covered by
  the unit/integration regression above, not by a paid model run.
* The comprehensive 12Testers task `74ec893e` reached exploration only (17 tool calls: 8
  `list_directory`, 8 `read_file`, 1 `git_status`); no edits, tests, report or `git diff` —
  `NOT_COMPLETED`, `SESSION_BUDGET_EXHAUSTED`.
* New IANA browser task was not completed model-side on 1.2.16/1.2.17; the packaged browser fix is
  proven functionally free (open + snapshot), while model-driven browser work comes from earlier
  sessions (1.2.12 DemoQA/httpbin).
* Windows Computer Use (DxDiag, 1.2.14) was not repeated on 1.2.17 because of the budget; the GUI
  host code is unchanged since 1.2.14.
* Tool Discovery (`find_tools`) and Deep Research are proven by earlier live evidence and unit
  regressions; not re-run live on 1.2.17.
* Model comparison: NOT_TESTED (budget).
* Publication is not authorised in this session; Authenticode remains waived by the owner.

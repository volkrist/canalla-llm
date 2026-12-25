# Canalla LLM — engineering state (durable, survives compaction)

Updated: 2026-12-14 (session on `feature/canalla-1.2.7-overnight`).

This file is the compact continuation point. It is not a report; the full evidence lives in
`artifacts/` and the final report. Read this first after a restart, then continue from «Next step».

## Current stage

Final candidate **1.2.16** built from the clean commit
`dfba7e965aded770ba7fbed5a7b56a3c3020baac`, updater-signed with production key
`9B328EFF111D1FB2`, `release-gate verify-artifact` **8/8 PASS** at that commit, installed over
1.2.15 with user data intact, always-ready **PASS**, A28 rollback 1.2.15↔1.2.16 **12/12 PASS**,
updater manifest 13 checks **0 FAIL**, corrupted signature refused, packaged local browser
verified free (IANA page open + snapshot). Publication is **not authorised** in this session; the
artifact is a RELEASE_CANDIDATE.

Full backend suite on the final commit is in progress at the time of writing
(`artifacts/private/pytest-1214-full.log`, exit file `pytest-1214-full.exit`). The earlier suite on
`39195cf` was 1866 passed, 4 skipped, 1 failed (stale sidecar stamp, fixed by the build).

## What changed (commits of 14 Dec 2026)

1. **`39195cf` Make tool outcomes, budgets and recovery truthful**
   - Host GUI envelope `ok:false` is a typed `ToolError`; `WINDOW_OBSERVED`/`WINDOW_ACTED` facts;
     `gui` obligation for an explicit open/launch request; installed-program launch allowed outside
     the workspace; recovery guidance in the desktop prompt.
   - Browser click authorisation by the user's assignment, not a button name; link navigation is a
     normal change; destructive/financial targets stay sensitive; `submit_status` 4xx/5xx is a
     refused submission.
   - Goal Contract: verification-requirement provenance, user custom deliverables kept on
     `replace`, overflow counted across all lists, full original request kept, revision history.
   - Finance: `assess_directive()` replaces the never-triggering `projected_spend` check;
     `spend_ledger.py` sums every directive Pod from provider billing; keeper stops the Pod on
     budget/idle/rejected lease; `product_task.py` survives a backend restart while polling.
   - Startup recovery `recover_orphaned_tasks()` for active-phase tasks (same task_id, in-flight
     tools marked interrupted, resume note).
   - Discovery catalog gains permission/limits/expected-result fields; 12-slot rotation.
   - 14 new regressions in `tests/test_127_tool_outcome_and_budget.py`; `tests/test_127_restart_recovery.py`.
2. **`dcf37ba` Prepare the final acceptance harness for 1.2.14** (A28 map, prompt-suite, polling).
3. **`1a17450` Cap host tool output to the backend result limit** — found live: `fs_read` sent
   20 072 chars vs the 20 000-char `HostResult` limit → HTTP 422 → host retried forever and the
   tool timed out after 300 s. Every host outcome is clamped; `fs_read` budgets its body; Rust
   regression added. Keeper idle check now ignores tasks older than the Pod.
4. **`dfba7e9` Use the user Playwright cache in a frozen sidecar** — found live in 1.2.15:
   Playwright forces `PLAYWRIGHT_BROWSERS_PATH=0` when `sys.frozen`, so the installed sidecar
   looked inside `_internal` and every local browser call failed with `local_browser_failed`.
   `local_playwright_browsers()` points it at `%LOCALAPPDATA%\ms-playwright`; regression in
   `tests/test_127_packaged_browser_path.py`.

## Live runs (14 Dec 2026) — real model, final candidates

| Pod | GPU / rate | window | task / result |
|---|---|---|---|
| `p50uvhrnkmyufa` | A100 $2.19 | 8 s | stopped by keeper idle check on a stale task from an earlier session; defect fixed ($0.004791) |
| `83ktj9xc9fwe2z` | A100 PCIe $2.09 | 17.1 min | task `49bde01e` (1.2.14) DxDiag GUI: opened dxdiag, UIA inspect/invoke, `save_dialog` → `dxdiag-report.txt` 157 717 B sha256 `398c1154…`, `verify_result` 2/2; then `read_file` 422 loop (fixed in 1.2.15); task stopped; $0.596754 |
| `ni19vpu0twhs6c` | A100 $2.19 | 11.6 min | task `d20c7406` (1.2.15) IANA browser: `local_browser_failed` every call (fixed in 1.2.16); stopped; ≈ $0.4216 pending |
| `wcmi120zhf1g5s` | A100 PCIe $2.09 | 15.0 min | task `218f42d8` parked on stale workspace lock; task `74ec893e` (1.2.16) comprehensive 12testers: 17 exploration calls, controlled backend restart, status INTERRUPTED; stopped at budget; ≈ $0.524 pending |

Provider-billed directive spend at close: $2.988004 + pending ≈ $0.9456 → ≈ **$3.9336 / $4.00**.
Balance `$6.8217004763` at 13:38 UTC (protected floor $5.00). 0 Pods. Volumes kept:
`uwgeaie5b0` (US-TX-3), `y92bt25ru8` (US-MO-1), 50 GB each.

## Installed build (final candidate, 1.2.16)

| | |
|---|---|
| Installer | `Canalla LLM_1.2.16_x64-setup.exe`, 95 809 206 B, SHA256 `c921fe113315a48426e5a608d07412d659cbc27b1cbde67016f49510022f0385` |
| Signature | updater key `9B328EFF111D1FB2`, gate 8/8 PASS, 0 SKIP, `--expect-commit dfba7e9…` |
| Sidecar | `alex-backend.exe` SHA256 `48a274735c044bd17204b99fdda04f7615b40bb77b294c1d42c1aacaf4dcccde`, source digest `b743481e…`, 181 files |
| Installed desktop exe | SHA256 `e81a8da9f28441bcf3acb335289abcf8bc2964d5917aa67a7672feaf907a92fb` |
| Data | preserved: 2 users, 56 chats, 135 messages, 1 project, 31 tasks, 506 tool runs, alembic 0019 |
| Always-ready | PASS |
| Rollback 1.2.15↔1.2.16 | A28 PASS 12/12 |
| Packaged browser (free) | open + snapshot of IANA page, READY |
| `basedpyright app` | 0 errors, 0 warnings |

## Next step (in order)

1. Read `artifacts/private/pytest-1214-full.exit` and log; record the final suite number.
2. Re-run `finance_now.py` to pick up the delayed billing for `ni19vpu0twhs6c` and
   `wcmi120zhf1g5s`; confirm the total stays under $4.00 and balance above $5.00.
3. Commit docs/evidence/report, push the branch and verify `git ls-remote` == HEAD.
4. Only with a separate owner authorisation: publish the 1.2.16 installer.

## Known open items

* Comprehensive 12testers task `74ec893e`: exploration only; no edits/tests — `SESSION_BUDGET_EXHAUSTED`.
* Restart continuation live proof: same task_id/state survived the controlled restart, but
  automatic continuation was not exercised live because the row ended `INTERRUPTED` (the recovery
  path covers active phases); covered by `tests/test_127_restart_recovery.py`.
* New IANA browser task not completed model-side on 1.2.16 (packaged browser fixed and verified
  functionally free; model browser evidence remains 1.2.12 DemoQA/httpbin).
* Windows GUI proof is on 1.2.14 (`49bde01e`); final 1.2.16 not re-run (budget).
* Tool Discovery / Deep Research not re-run live on 1.2.16 (earlier live evidence + tests).
* Model comparison NOT_TESTED (budget).
* Publication not authorised in this session. Historical VM cleanup is out of scope (VM INTERACTIONS = 0).

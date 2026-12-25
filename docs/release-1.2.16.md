# Canalla LLM 1.2.16 — release note (working, superseded)

> **Superseded by 1.2.17** (`docs/release-1.2.17.md`): the 1.2.16 live restart exposed an ordering
> bug in `reconcile_tools()` that parked the recovered task as INTERRUPTED. 1.2.16 remains an
> intermediate candidate (`dfba7e9…`); the final build is 1.2.17 (`4fe857e…`).

Status: **BUILD_READY → INSTALL_VERIFIED → MECHANIC_VERIFIED** only after the steps below are
recorded. This file never claims `MODEL_VERIFIED` or `READY_FOR_PUBLICATION` on its own; the final
report carries the observed states.

## What changed

1. **Tool outcome semantics (false COMPLETED).** A host UIA envelope with `ok:false`
   (`window_act` → `window_not_found`) was a successful tool call; a `write_file` could then mark a
   task COMPLETED although the requested application had never opened. Local GUI results are now
   parsed and a failed action raises the typed `ToolError`; a window observation is a fact; an
   explicit «open <app>» is a `gui` obligation that a file write cannot satisfy; launching an
   installed Windows program outside the workspace is not a scope violation; the controller tells
   the model how to recover from `window_not_found`.
2. **Goal Contract.** `verification_requirements` keep their `source`; `replace` preserves a user's
   custom deliverables; overflow is counted across deliverables, constraints, outcomes,
   verification requirements and subtasks; the full original request is stored next to the short
   goal; revisions append a compact history.
3. **Safe browser clicks.** A click is not authorised by `submit`/`send`/`save` in its selector.
   Plain link navigation is a normal change; a click whose target names a destructive or financial
   action is always sensitive; a submit click is authorised only by the user's assignment.
   `submit_status` records the HTTP status of a submitted request and a 4xx/5xx is a refused
   submission, not completion.
4. **Financial controller.** The old `min(cap, estimated) > cap` could never trigger. The directive
   budget is now a pure function over the provider balance, cumulative GPU spend from the
   provider's own billing ledger (all ten Pods of the directive), the window cost and the protected
   floor. The keeper terminates the Pod itself on budget, idle or rejected lease and only treats
   tasks touched since the Pod was created as this window's work.
5. **Restart recovery.** On startup a task left in PLANNING/EXECUTING/INSPECTING/VERIFYING/
   RESEARCHING/RETRYING is recovered with the same `task_id`: its in-flight tool runs are marked
   `interrupted` (unknown outcome), the task is queued for automatic continuation and the resumed
   prompt says to inspect the actual state before repeating an external action.
6. **Host output limit (found live in 1.2.14).** `read_file` of a 157 KB DxDiag report sent 72 + 20 000
   characters while the backend accepts 20 000 → HTTP 422; the host retried the rejected delivery
   forever and the tool waited for its 300 s timeout. Every host outcome is now clamped to the wire
   limit and `fs_read` budgets its body inside it.
7. **Packaged browser (found live in 1.2.15).** Playwright's transport forces
   `PLAYWRIGHT_BROWSERS_PATH=0` when `sys.frozen`, so the installed sidecar looked for Chromium
   inside its own `_internal` folder and every local browser call failed with `local_browser_failed`.
   The sidecar now points the driver at `%LOCALAPPDATA%\ms-playwright` before it starts.
8. **Tool discovery catalog** now returns permission, limits and expected-result fields, and
   `find_tools` rotates new tools when the 12-slot surface is full.

## Build and gate (observed 14 Dec 2026)

| | |
|---|---|
| Build commit | `dfba7e965aded770ba7fbed5a7b56a3c3020baac` (clean tree at build time) |
| Installer | `Canalla LLM_1.2.16_x64-setup.exe`, 95 809 206 bytes, SHA256 `c921fe113315a48426e5a608d07412d659cbc27b1cbde67016f49510022f0385` |
| Updater signature | key id `9B328EFF111D1FB2`, Ed25519 over BLAKE2b-512, `artifact.signature_verifies` PASS |
| `release-gate verify-artifact --expect-commit dfba7e9…` | **8 steps · 0 FAIL · 0 BLOCKED · 0 SKIP → PASS** |
| Sidecar | `alex-backend.exe` SHA256 `48a274735c044bd17204b99fdda04f7615b40bb77b294c1d42c1aacaf4dcccde`, 181 source files, source digest `b743481e9526ea5bf923e82f09fcf3899db4b5ff68dd01eda2b37e69d6a221db` |
| Installed desktop exe | SHA256 `e81a8da9f28441bcf3acb335289abcf8bc2964d5917aa67a7672feaf907a92fb` |
| Installed host | `alex-host-loop.exe` SHA256 `8f69453bb2203bbd2ae131479da604153e84ae1bd45e48ea8c6746f9c6acd9df` |
| NSIS install over 1.2.15 | exit 0; installed sidecar byte-identical to the built one; stamp version 1.2.16 |
| User data preserved | 2 users, 56 chats, 135 messages, 1 project, 31 tasks, 506 tool runs, alembic `0019`, `integrity_check` ok |
| Always-ready gate (`apps/desktop/e2e/always-ready.mjs`) | **ALWAYS READY PASS** |
| Rollback A28 1.2.15 ↔ 1.2.16 | **PASS**, 12/12 checks |
| Updater manifest 1.2.16 | **13 checks, 0 FAIL**; tampered signature refused (`signature_verifies` FAIL, exit 1) |
| Packaged local browser (free check) | installed sidecar opened `https://www.iana.org/domains/reserved` and snapshotted it, `READY` |
| `basedpyright app` | **0 errors, 0 warnings** |

## Paid acceptance (observed 14 Dec 2026)

| Pod | GPU / rate | Window | GPU cost | Result |
|---|---|---|---|---|
| `p50uvhrnkmyufa` | A100-SXM4-80GB $2.19 | 8 s | $0.004791 | stopped immediately by a keeper defect (stale task from an earlier session matched the idle check); fixed |
| `83ktj9xc9fwe2z` | A100 80GB PCIe $2.09 | 17.1 min | $0.596754 | GUI DxDiag task `49bde01e`: model launched dxdiag, drove UIA, saved the 157 717-byte report through the app's Save dialog, `verify_result` 2/2; a redundant `read_file` then hit the 422 host-limit defect (fixed in 1.2.15); task stopped |
| `ni19vpu0twhs6c` | A100-SXM4-80GB $2.19 | 11.6 min | $0.4216 (billing pending at close) | IANA browser task `d20c7406`: `local_browser_failed` (packaged Playwright path; fixed in 1.2.16); stopped |
| `wcmi120zhf1g5s` | A100 80GB PCIe $2.09 | 15.0 min | $0.524 (billing pending at close) | IANA browser task `218f42d8` parked on a stale workspace lock (previous task still waiting); lock released; comprehensive task `74ec893e` explored 12testers (17 tool calls), controlled backend restart at 13:34, state survived; stopped at the directive budget |

Cumulative directive GPU spend at close: $2.988004 provider-billed plus pending charges for the
last two Pods (≈ $0.9456) → ≈ **$3.9336 of the $4.00 cap**; no Pods active; both Volumes kept.

## Honest limits

* The comprehensive 12testers task did not reach edits/tests inside the remaining budget; its
  evidence is exploration + restart state survival only.
* The new IANA browser task was not completed model-side on 1.2.16; the packaged browser fix is
  proven functionally free (open + snapshot), while model-driven browser work comes from earlier
  sessions (DemoQA/httpbin on 1.2.12).
* Tool Discovery (`find_tools`) and Deep Research are proven by earlier live evidence and unit
  regressions; they were not re-run on 1.2.16.
* Windows Computer Use is model-proven on the identical host/GUI code in 1.2.14 (DxDiag task
  `49bde01e`); it was not repeated on 1.2.16 because the remaining budget was reserved for the
  comprehensive task.
* Model comparison: NOT_TESTED (budget).
* Publication is not authorised in this session. Authenticode remains waived by the owner.

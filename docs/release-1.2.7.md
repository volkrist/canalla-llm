# Canalla LLM 1.2.7 — release notes and checklist

1.2.7 is the release after 1.2.6. It removes the fixed task budgets that stopped autonomous work
early, makes permissions and file access usable in normal development, keeps a long task alive
across context compaction and restarts, and hardens the browser/verification paths found in LIVE
use. Authenticode remains **waived by the owner**; the Tauri updater signature is still required.

- Branch: `feature/canalla-1.2.7-overnight`
- Product commit: `9a4575fa863af7f55b91ece1c3564df681b03068`
- Installer: `Canalla LLM_1.2.7_x64-setup.exe`, **94 903 040 bytes**
  `sha256:12efb3763bdf4be483a3197bec0229c422f90baa528cf88d60bc4030c8e4c701`
- Desktop `alex-llm.exe`: 6 054 912 bytes
  `sha256:d91c0cac6d8e70c401c5846e8fe92e641d20bb301944792fe39d240140620b37`
- Backend sidecar `alex-backend.exe`: 23 661 460 bytes
  `sha256:d9ecea20e9cf38eb0f828015b54c910f88d7fd2a82d00afb711bc42ee0da380f`
- Sidecar source digest: `800473df09cc39baf9754cecc7b6647d65499a1fedad81f3e5ce95f53df7e356`
  (171 source files)
- Updater signature: production key `9B328EFF111D1FB2` (minisign, `.sig`)
- Authenticode: **WAIVED_BY_OWNER — NOT A RELEASE BLOCKER**
- Migrations: head **0019**
- Runtime protocol and Gateway protocol: both `1`
- **VM interactions in this release session: 0.** All acceptance ran on the native Windows host
  and real RunPod compute. VirtualBox/VMware/Hyper-V/WSL2/Sandbox/QEMU were not started, opened,
  queried or used.

## 1. What changed for a user

**No fixed task budget.** A task is no longer killed at 40 tool calls, 20 files or 30 minutes. The
four limits are the owner's own settings (tools, files, duration, plan revisions); each has a
"No fixed limit" mode, which is what the task executor uses when the value is `null`. The old
`40/40`, `20`, `30 min` denominators are not shown when no limit exists. Physical limits (model
context, disk, provider, money policy) still apply.

**Long tasks continue.** Checkpoints, plan preservation, tool-result preservation, restart
recovery, automatic context compaction before the physical window is exhausted, and pause/stop/
resume are in the task executor. Compaction keeps the original request, the owner's constraints,
the plan, completed steps, essential results, changed files, errors and remaining actions; the
same task id continues and completed tool calls are not replayed.

**File access and permissions.** `ask`, `remember`, trusted workspace and category-wide autonomy
are real; a category approval covers the whole scope instead of one dialog per file. Absolute,
relative, Unicode, spaced and cross-directory paths are handled; a refusal carries the real path,
tool, rule and reason instead of one generic sentence. The "all files the user can read" mode is an
explicit owner choice and is never widened silently.

**Tool self-provisioning (P3).** DISCOVER → SELECT → VERIFY SOURCE → INSTALL → VERIFY → EXECUTE →
CONTINUE. `which`/PATH discovery, project-local Python venv + pip, npm and winget are used; the
installed tool is positively verified before use. No unknown executable, no disabled Defender/
Firewall/UAC/TLS, no global production dependency change.

**Real web research and Tor.** Search, fetch and browser are separate. A single `web_fetch` is not
reported as research; multiple sources, dates, deduplication, retry/backoff and a report with links
are required. Tor is split into connection, SOCKS5h proof, fetch and search; the search provider is
Ahmia (clearnet and onion). A Tor choice never silently falls back to clearnet.

**Browser evidence.** `browser_gui` now re-roots a screenshot directory that points outside the
workspace into `<workspace>/gui` instead of discarding the whole session; GUI evidence is kept.

**No-progress detection.** An identical failing `verify_result` is no longer marked as progress; a
repeat is blocked and the controller replans instead of looping. A coding request parked by a
compute price change resumes as a **task with tools**, not as a text-only chat, and cannot close as
`COMPLETED` with zero work.

**The whole task history is returned.** The detail endpoint used to truncate at 80 events; it now
returns the complete history (1068 events verified in the real window), with the panel's own
bounded scroll area, wheel/keyboard scrolling, a "return to newest" button and no overlap with the
composer.

## 2. Install and upgrade

Run `Canalla LLM_1.2.7_x64-setup.exe` over the installed Canalla LLM. The installer is per user,
installs into `%LOCALAPPDATA%\Programs\Canalla LLM\`, and never touches the data root
(`%LOCALAPPDATA%\Alex LLM\`), Windows Credential Manager, the Gateway enrollment or the saved
Compute Preferences.

The controlled rollout in this release performed:

1. a verified local rollback point (1.2.6 program + online SQLite snapshot, data root only);
2. a product-verified pre-upgrade backup (label `pre-1.2.6-install`, schema 0016);
3. the 1.2.6 → 1.2.7 upgrade with `0016 → 0019` and a pre-upgrade backup inside the data root;
4. after the three LIVE-discovered fixes, a same-version re-install of the final artifact over
   1.2.7 with a second verified backup and no data loss.

Production data before and after the final install: **2 users, 56 chats, 135 messages, 31 tasks,
2 memories**, integrity `ok`, foreign-key violations `0`, Alembic `0019`.

## 3. Signing policy (owner decision, 15 Nov 2026)

1. Authenticode is **not** a release blocker: `WAIVED_BY_OWNER`.
2. No certificate and no signing service is purchased.
3. An **unsigned** (Authenticode) EXE installer may be released.
4. Every integrity, security and operability check of the installer is kept.
5. This decision is not revisited.

| Check | Status |
|---|---|
| Authenticode publisher signature | **not required** (waived); SmartScreen may warn |
| Tauri **updater** signature (`.sig`, minisign) | **required and present** — production key `9B328EFF111D1FB2` |
| Installer SHA-256 recorded | `12efb376…` |
| Sidecar stamp matches the source tree | `800473df…`, 171 files |
| `ALEX_GATEWAY_URL` baked into the client | `https://gateway.12testers.store` |
| Packaged backend runs without Python | yes (packaged onedir sidecar) |

## 4. Acceptance performed on this build

| Gate | Result | Evidence |
|---|---|---|
| `release-gate.py candidate` (one run, 22 steps) | **PASS — 0 FAIL, 0 BLOCKED** | `artifacts/release-gate-1.2.7-9a4575f.txt` |
| Backend pytest | **1328 passed, 4 skipped** | this session |
| Gateway pytest | PASS | gate |
| Rust `cargo check` + `test` | PASS | gate |
| Vitest / TypeScript / Prettier / Vite | PASS | gate |
| Playwright | PASS | gate |
| Ruff (check + format) | PASS | gate |
| `artifact.sha256` / key id / Ed25519 / signed name | PASS | gate |
| Gateway URL in the packaged exe | PASS | gate (`artifact.gateway_url`) |
| **UNIT** — unlimited task policy, verify-loop guard, parked-coding classification, 1000-event detail, screenshot re-rooting | PASS | `tests/test_093_reliability.py`, `tests/test_autonomous_tasks.py`, `tests/test_on_demand_ai.py`, `tests/test_127_compaction*.py` |
| **OFFLINE E2E** — 47 tool calls / 45 files, `tools_max:null`, `files_max:null` | PASS | `artifacts/acceptance-127/live/long-task-e2e.json` |
| **OFFLINE E2E** — category permission: one dialog, later tasks zero dialogs, revocation asks again | PASS | `permissions-task-e2e.json` |
| **NATIVE HOST** — allow-once, unscoped remember refusal, cancel writes nothing | PASS | `permissions-e2e-host.json` |
| **NATIVE HOST** — 1068-event history: wheel, keyboard, jump button, manual position, composer clear | PASS | `scroll-1000.json` |
| **REAL NETWORK** — `web_search` (5 sources), `web_fetch`, `tor_fetch` over a verified SOCKS5h chain | PASS | `network-tools-check.json` |
| **REAL NETWORK** — Tor Search (Ahmia) | PASS on build `406c55d9`; **EXTERNAL_PROVIDER_BLOCKED** on the final build: Ahmia redirects its GET search to the homepage (`tor_search_failed` twice, `tor_fetch` still 200) | `network-tools-check.json` (both attempts) |
| **MODEL-DRIVEN LIVE** — LEVEL 7: real window, real Qwen, kill, restart, same Pod, same task, Resume, new model responses/tool ids, pytest, evidence, exactly one COMPLETED | **PASS** (task `c3b01382…`, Pod adopted) | `level7-live.json` |
| **MODEL-DRIVEN LIVE** — capabilities: research (3 real sources, 4060 chars), repair (3 tests), security (SQL parameterised, secret from env, 1748-char report), computer (3 screenshots, `Example Domain`), memory (codename survives a backend kill) | **PASS ×5** | `capabilities-live.json` |
| **MODEL-DRIVEN LIVE** — one task with >50 tool calls | PASS — research task, 51 calls | `capabilities-live.json` |
| **MODEL-DRIVEN LIVE** — P3 install/verify/use in a project venv (`requests 2.34.2`) | PASS | `toolchain_check.py` output |
| **MODEL-DRIVEN LIVE** — non-destructive audit of `https://12testers.store/` (CSP, HSTS, X-Frame-Options, TLS, HTTPS observed; 3279-char report) | PASS | `audit-live.json` |
| **PRODUCTION** — 1.2.6 → 1.2.7 upgrade, migration `0016 → 0019`, data preserved | PASS | `rollout-check.json` (`UPGRADED`) |
| **PRODUCTION** — final artifact re-install over 1.2.7, data preserved | PASS | `rollout-check.json` (`UPGRADED`) |
| **PRODUCTION** — restart: close → port free → relaunch → 1.2.7, window `Canalla LLM`, Tor 100%, device heartbeat 200 | PASS | `post-release-restart.ps1`, `tor.log`, `backend.log` |
| **PRODUCTION** — Desktop/Start Menu shortcuts target the new install | PASS | `post-release-check.ps1` |

### Honest limits of this acceptance

- **A single model-driven task longer than 30 minutes was not produced.** The executor has no
  fixed time limit (`seconds_max:null`); the deterministic long task completed 45 files in 40 s and
  the LIVE batch ran much longer in total. The duration criterion is therefore **NOT_PROVEN** as a
  single >30-minute LIVE task — the wall clock was not altered to fake it.
- **Tor Search on the final build is externally blocked.** The Tor transport is verified
  (`socks5h`, `local_dns:false`, `verified_chain:true`), `tor_fetch` of the Ahmia onion returns a
  real page, but Ahmia redirects `/search/?q=…` to its homepage; two bounded attempts produced
  `tor_search_failed`. A real Tor Search PASS exists on build `406c55d9`; a lawful alternate
  provider has not been shipped yet.
- **The >50-action criterion** is met by one LIVE research task (51 calls); the separate 45-file
  task is deterministic by design.
- The **12testers.store** audit is black-box: the source repository was not available to the
  staging workspace, and the report says so. No production data was changed and no third-party
  system was scanned.
- WM-07 (TinyFish Browser live lifecycle) and CD-08 (stale-SHA coverage) remain open.
- Web chips report `configured`, not `ready`, because TinyFish has no health probe. Tor is `ready`
  only with a persisted SOCKS5h proof; Computer is `ready` on a live heartbeat.

## 5. Release checklist

- [x] Version `1.2.7` in backend, Tauri, npm and locks
- [x] Sidecar rebuilt from this tree; stamp current (`800473df…`, 171 files)
- [x] Desktop and NSIS installer rebuilt from the final commit
- [x] Updater signature present and verified (`9B328EFF111D1FB2`)
- [x] Installer SHA-256 recorded in `artifacts/release-1.2.7/SHA256SUMS-1.2.7.txt`
- [x] Gateway URL baked and verified
- [x] Full release gate: 22 steps, 0 FAIL, 0 BLOCKED
- [x] LEVEL 7 LIVE and the five capability scenarios on the final binary
- [x] 1000-event history in the real window on the final binary
- [x] Rollback point + verified backups before both installs
- [x] Controlled upgrade and re-install with data preservation
- [x] Post-release restart, Tor, Computer, shortcuts and data
- [x] Authenticode — **WAIVED_BY_OWNER**
- [x] VM interactions — **0**
- [ ] Tor Search provider on the final build — external Ahmia block
- [ ] A single >30-minute model-driven task — not produced

## 6. Documentation map

- [CHANGELOG.md](../CHANGELOG.md)
- [release-gate.md](release-gate.md)
- [AI-HANDOFF.md](AI-HANDOFF.md)
- [compute-preferences.md](compute-preferences.md)
- [tor.md](tor.md), [local-computer.md](local-computer.md)
- [installer-data-layout.md](installer-data-layout.md)

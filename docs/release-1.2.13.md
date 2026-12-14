# Canalla LLM 1.2.13 — release note (working)

Status: **BUILD_READY → INSTALL_VERIFIED → MECHANIC_VERIFIED** only after the steps below are
recorded. This file never claims `MODEL_VERIFIED` or `READY_FOR_PUBLICATION` on its own; the final
report carries the observed states.

## What changed

1. **Task-scoped tool surface.** A non-coding computer/file task no longer receives the coding
   catalog. Measured on the live Notepad task (task `58e3a656-…`, 24 model turns):
   29 tools / 23 424 chars of schema per turn → **18 tools / 15 296 chars** (−35 %); a plain file
   task receives 16 tools / 11 060 chars (−50 %). GUI schemas are sent only when the request names
   a window/application. Coding tasks keep the full coding surface.
2. **`find_tools`** — the model asks for a capability in plain language, gets the real tool
   definitions and can call them from the next planning iteration. The enabled names persist in the
   task facts, so a resumed task keeps them. It grants no authorisation.
3. **Repeated identical observations are collapsed.** A read-only call whose exact arguments and
   result are unchanged returns a compact "state did not change" note instead of re-sending a
   ~5 500-char UIA tree.
4. **Plan correctness.** «Создай в папке проекта файл notes.txt» is a file task, not a greenfield
   project: no scaffold/test/README plan, no `tests_not_verified` on a task that never had tests.
   `context.coding_task` and the plan now use the same classifier, and `final_review` honours
   `verification.tests == "not_applicable"`.
5. **One schema for contract checks and `verify_result`.** `check`/`verification` are both accepted,
   field spellings are normalised (`path`/`target`, `text`/`contains`/`expected`,
   `sha256`/`digest`), and `file_contains` without a needle is `CHECK_INVALID`, never a false PASS.
6. **Version** `1.2.13` in every hand-written place (`app/product.py`, `pyproject.toml`,
   `package.json`, `package-lock.json`, `tauri.conf.json`, `Cargo.toml`, `Cargo.lock`).

## Build and gate (observed 14 Dec 2026)

| | |
|---|---|
| Product commit | `64ca6b7312d4551eca6b4487c8d7c69d80e31f4a` (clean tree at build time) |
| Installer | `Canalla LLM_1.2.13_x64-setup.exe`, 95 727 876 bytes, SHA256 `da3c67af361beef83eba7c20fce2cf5b5b29b84571079ac2f90b5f6644466547` |
| Updater signature | Ed25519 over BLAKE2b-512, key id `9B328EFF111D1FB2`, `artifact.signature_verifies` PASS |
| `release-gate verify-artifact --expect-commit 64ca6b7…` | **8 steps · 0 FAIL · 0 BLOCKED · 0 SKIP → PASS** |
| Sidecar (built and installed) | `alex-backend.exe` SHA256 `d92a39533ece9981ca7975c3959d0407e2162947ca7f7a7d45aa05dc0fe56ac4`, 181 source files, source digest `0cc5e8757440384359fd91f8b16c2d9d8136ef9e4bfdb44d637c471e896b0a7d` |
| Installed desktop exe | SHA256 `927f8615dcc88ae7169e86bbfd83a6e8b00dff47e71b69bb8650eb4952574604` (differs from the build output because Tauri patches bundle metadata before NSIS) |
| NSIS install over 1.2.12 | exit 0; installed sidecar byte-identical to the built one; installed stamp carries the same source digest |
| User data preserved | 2 users, 56 chats, 135 messages, 31 tasks, 506 tool runs, alembic `0019` — unchanged before/after |
| Always-ready gate (`apps/desktop/e2e/always-ready.mjs`) | **ALWAYS READY PASS** — Computer and Tor green on launch, after relaunch and after a real sidecar crash, one device, same id |
| Real task through the installed build | task `196edae9-fd2a-46b3-b6a4-57e850778013` — **COMPLETED in 118.4 s**; the model opened Notepad, typed the line with `window_act`, inspected the window, wrote and read back `notes.txt` (24 bytes, sha256 `2d4b7992…`, exact content) |
| Paid runtime at close | provider reports **0 Pods**; balance `$8.3486159763` |

Evidence: `artifacts/acceptance-127/live/installed-build-evidence-1.2.13.json`, `final-task.json`,
`installed-final-task.json`, `ws/final-1.2.13/notes.txt`.

### Defects the installed-build acceptance found (all fixed and released in this build)

1. The deterministic route wrote «совпадает» into `notes.txt` because it read a comparison sentence
   as a file body. Fixed in `intent._exact_content`; the model now supplies the content.
2. `verify_result` refused a workspace-relative `notes.txt` because it resolved it against the
   sidecar's cwd. Fixed in `agent_tools._workspace_relative`; absolute paths outside the roots are
   still refused.

Authenticode is **waived by the owner** (15 Nov 2026). The minisign updater signature is required
and verified.

## Honest limits

* The model comparison (`Qwen3-Coder-30B-A3B`) is **NOT_TESTED**; the reason and the measured cost
  are in `docs/model-comparison-1.2.12.md` §6.
* A long task across a controlled backend restart is still **NOT_TESTED** end to end.
* `basedpyright` reports 11 pre-existing errors outside the code changed here (inspected by hand).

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

## Build and gate (to be filled from observed output)

| | |
|---|---|
| Product commit | _to be recorded_ |
| Sidecar SHA256 | _to be recorded_ |
| Sidecar source digest | _to be recorded_ |
| Installer | `Canalla LLM_1.2.13_x64-setup.exe` |
| Installer SHA256 | _to be recorded_ |
| Updater signature | Ed25519 over BLAKE2b-512, key id `9B328EFF111D1FB2` |
| `release-gate verify-artifact --expect-commit <commit>` | _to be recorded (no SKIP)_ |
| NSIS install over 1.2.12 | _to be recorded_ |
| Installed sidecar == built sidecar | _to be recorded_ |
| User data preserved | _to be recorded_ |
| Always-ready gate | _to be recorded_ |
| One real model task through the installed build | _to be recorded_ |

Authenticode is **waived by the owner** (15 Nov 2026). The minisign updater signature is required.

## Honest limits

* The model comparison (`Qwen3-Coder-30B-A3B`) is **NOT_TESTED**; the reason and the measured cost
  are in `docs/model-comparison-1.2.12.md` §6.
* A long task across a controlled backend restart is still **NOT_TESTED** end to end.
* `basedpyright` reports 11 pre-existing errors outside the code changed here (inspected by hand).

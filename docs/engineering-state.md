# Canalla LLM — engineering state (durable, survives compaction)

Updated: 2026-12-14 (session on `feature/canalla-1.2.7-overnight`).

This file is the compact continuation point. It is not a report; the full evidence lives in
`artifacts/` and the final report. Read this first after a restart, then continue from «Next step».

## Current stage

The 1.2.12 installer is built, updater-signed and installed. Work on **1.2.13** is in the working
tree: the measured P0 inference costs are cut (repeated tool results, task-scoped tool surface,
real tool discovery), the live Windows-task defects are fixed, and the goal-contract/verifier
schemas now agree. The full backend suite is running on this tree; the release build, NSIS install
and one real model run through the installed build are the remaining gates.

`live-evidence-1.2.13.json` holds the three paid windows of this session (all real model, real
tools). `docs/AI-HANDOFF.md` remains the runtime/packaging reference.

## What was done in this session (1.2.13)

1. **A Notepad task was planned as a code scaffold.** `GREENFIELD_HINT` matched «Создай в папке
   *проекта* файл notes.txt»: the word «проект» names the folder, not the thing being built. The
   task received the 8-step greenfield plan («Write the tests», «Write the README») and was then
   blocked forever by `tests_not_verified` while its own `verification.tests` said
   `not_applicable`. Fix: the verb→noun window is cut at the first file/folder noun; `context.
   coding_task` now uses `is_coding_request` (the same authority the plan uses); `final_review`
   honours `tests == "not_applicable"` instead of re-deriving "coding" from the prompt text.
2. **The tool surface is scoped to the task.** Measured on the live Notepad run: 29 tools /
   23 424 chars of JSON schema on **every** turn, of which the model used seven (the registry holds
   85 tools / ~56 000 chars). A non-coding computer/file task now gets its own 16–18 tool core
   (**notepad 29→18 tools, 23 424→15 296 chars, −35 %; plain file task 11 060 chars, −50 %**);
   GUI schemas are only sent when the request mentions windows/apps; a coding task keeps the full
   coding surface; research/queue/security tools appear only when the task can use them.
3. **Real tool discovery (`find_tools`).** The rest of the registry is one call away: the model
   names what it needs, gets compact definitions with their real parameter schema, and the tools
   become callable from the next planning iteration (no restart). The enabled names persist in the
   task facts (`discovered_tools`), so a resumed task keeps them. It grants no authorisation —
   execution still goes through the risk policy.
4. **Identical observations are no longer re-sent.** `window_inspect` was called five times and
   each result (~5 500 chars) was repeated in the prompt. A read-only call
   (`window_inspect`, `list_directory`, `search_files`, `process_status`) whose exact arguments and
   result are unchanged now returns a compact "state did not change; act" note. The full result
   stays in the tool run and the facts.
5. **Contract and verifier now share one vocabulary.** The live contract stored its checks under
   `verification:` with the verifier's field names (`target`, `contains`); the controller only read
   `check:` with the contract's names (`path`, `text`), so it saw no check at all and reported the
   requirement as unverified. `_check()` now accepts both spellings, normalises to canonical
   fields, accepts `sha256`/`expected`/`digest`, and `check_of()` reads `check` or `verification`.
   `find_tools`, `declare_goal_contract` and `verify_result` descriptions state the real shapes.
6. **`file_contains` with only `contains` used to be a false PASS.** The needle fell back to an
   empty string, which is in every file. It is now evaluated from `expected`/`contains`/`text`, and
   a missing needle is `CHECK_INVALID`, never a pass. `file_sha256` accepts `sha256`/`digest`.
   Descriptive fields a model adds out of habit (`description`, `label`, `id`, `reason`, `purpose`)
   are ignored instead of turning a correct intention into CHECK_INVALID; genuinely unknown names
   still produce a typed hint.

### Already in the tree before this session (from `cd85498`, `6843d15`, `05e3fd9`)

`_context_parts` telemetry (system/user/tool/tools_schema), real llama.cpp timings (`prompt_n`,
`cache_n`, prefill/completion tokens/s, `cache_reuse_ratio`), per-tool `TOOL_MESSAGE_BUDGET`,
`source: user|model` provenance on every contract entry, `tests_unchanged` (baseline test digests),
a `verify_result` cache keyed on the facts and target mtimes, `_repeated_failure_note`, and
`git status/diff` scoped with `-- .` so the Canalla checkout no longer leaks into the diff.

## Live runs (13–14 Dec 2026) — real model, real tools

| window | GPU / pod | task | result |
|---|---|---|---|
| 1 | L40S $1.09 `7cbrtwo4jn1ops` | ledger repair | found and fixed the real `round`/`split` defect, 6/6 tests; blocked by its own unverifiable `constraint` (fixed: model notes no longer block) |
| 2 | A100 $2.19 `pmo58vrg6w0ad5` | ledger repair | **COMPLETED in 325 s**, 15 model turns, independent `6 passed` |
| 3 | L40S $1.09 `bi7lknrraiu9sp` | Notepad + notes.txt | the model wrote the file (verified on disk) but the run exposed the plan/`tests_not_verified` defect, `window_inspect`×5 and CHECK_INVALID — all fixed above |

Money: `$10.7568458706 → $9.9440959317` (provider GraphQL at 04:43Z on 14 Dec; $0.73 GPU in three
windows plus storage). 0 Pods, 0 active Pods now. Both Volumes kept (`uwgeaie5b0` US-TX-3,
`y92bt25ru8` US-MO-1, 50 GB). Storage ≈ $0.30/day.

Budget for this directive: ≤ **$4.00** new GPU, protected balance ≥ **$5.00**, first stage ≤
**$1.00**, tariff ≤ **$2.19/h**. `live_session.py` enforces `--max-spend` / `--balance-floor`.

## Installed build (previous, 1.2.12)

| | |
|---|---|
| Installer | `Canalla LLM_1.2.12_x64-setup.exe`, 95 726 174 bytes, SHA256 `8136d9af92164c2ba2c60519e059681b3b8d4147d7da4e65852cb0e1112926e5` |
| Sidecar | `alex-backend.exe` SHA256 `a09a8a16494dc7d09a3beffe818c347e7a52167a7a58057c449954c9b7ddec6c` |
| Signature | updater key `9B328EFF111D1FB2` |
| Release gate | 8/8 PASS, 0 SKIP with `--expect-commit 05e3fd9…` |
| Data | 2 users, 56 chats, 135 messages, 31 tasks, 506 tool runs, alembic 0019 |

## Tests

`apps/backend/.venv/Scripts/python.exe -m pytest -q` — the run on this tree is recorded in the final
report. New free tests: `tests/test_127_notepad_plan_and_check_schema.py` (9),
`tests/test_127_tool_surface.py` (7).

## Next step (in order)

1. Full suite green on this tree; bump the version to **1.2.13** in every hand-written place.
2. Commit the product changes; clean tree; build the installer from that commit; updater-sign.
3. `release-gate verify-artifact --expect-commit <commit>` — no SKIP.
4. NSIS install over 1.2.12; installed sidecar == built sidecar; data preserved; always-ready gate.
5. One real model run **through the installed build** on the Notepad task (≤ $0.35) to confirm the
   fixed plan, the scoped surface and a real `COMPLETED`.
6. Model comparison (§17): free compatibility research is done; a paid A/B needs a second ~18–20 GB
   model in a Volume whose free space the provider does not report — record the blocker if it does
   not fit the remaining budget.
7. Final report (RU, MD+HTML, Desktop + `artifacts/reports/`), commit+push, verify remote HEAD.

## Known open items

* Model comparison NOT_TESTED (budget + unverifiable Volume capacity).
* Model-driven complex long task with a controlled backend restart: the ledger window (2) is the
  closest evidence; a restart-across-work run remains to be recorded.
* `basedpyright apps/backend/app` reports 11 pre-existing errors outside the code changed here;
  each was inspected by hand and none affects the paths changed in this session.
* Historical VM entries in the owner's global configuration are out of scope (VM INTERACTIONS = 0).

# Canalla LLM — engineering state (durable, survives compaction)

Updated: 2026-12-14 (session on `feature/canalla-1.2.7-overnight`).

This file is the compact continuation point. It is not a report; the full evidence lives in
`artifacts/` and the final report. Read this first after a restart, then continue from «Next step».

## Current stage

The 1.2.13 artifact is built from the clean commit `64ca6b7`, updater-signed, release-gated 8/8
with `--expect-commit`, installed over 1.2.12 with the user data intact, and the always-ready gate
passes. A real model task (task `196edae9-…`) **completed in 118.4 s through the installed build**.
The final backend suite on that commit is **1845 passed, 4 skipped, 0 failed** (19 min 20 s). Two
defects found by the installed-build acceptance are fixed in this build (see 7 and 8 below).
Publication is **not authorised** in this session; the artifact is a RELEASE_CANDIDATE.

`live-evidence-1.2.13.json` holds the first three paid windows of this session and
`installed-build-evidence-1.2.13.json` the two installed-build windows (all real model, real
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

7. **The deterministic route pre-wrote the task's file (found by the installed-build run).**
   `EXACT_CONTENT` matched «подтверди, что содержимое совпадает» and wrote «совпадает» into
   `notes.txt` before the model acted. A verification sentence is not a content specification:
   `_exact_content` now refuses a comparison prefix and a bare comparison predicate
   (`tests/test_093_reliability.py`).
8. **A workspace-relative check was refused (found by the installed-build run).** The contract
   tells the model to use relative paths, but `verify_result` resolved them against the sidecar's
   own cwd and returned CHECK_REFUSED for a correct `notes.txt` (two wasted turns). Relative
   `PATH_KINDS` targets and a relative `command` cwd now resolve inside the primary workspace root;
   absolute paths outside the roots are still refused (`test_127_notepad_plan_and_check_schema`).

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

| 4 | A100 $2.19 `5dlyeg0prs1qqe` | installed-build Notepad | **COMPLETED in 270.7 s**; found the pre-written «совпадает» and the relative-path CHECK_REFUSED |
| 5 | A100 $2.19 `1xjh1f65zmoxlz` | installed-build Notepad, final build | **COMPLETED in 118.4 s**; `window_act` typed into Notepad, file correct (24 bytes, `2d4b7992…`) |

Money: `$10.7568458706 → $8.3486159763` (provider GraphQL at 08:04Z on 14 Dec; **$2.301** GPU in
five windows plus ≈ $0.107 storage). 0 Pods now. Both Volumes kept (`uwgeaie5b0` US-TX-3,
`y92bt25ru8` US-MO-1, 50 GB). Storage ≈ $0.30/day.

Budget for this directive: ≤ **$4.00** new GPU, protected balance ≥ **$5.00**, first stage ≤
**$1.00**, tariff ≤ **$2.19/h**. `live_session.py` enforces `--max-spend` / `--balance-floor`.

## Installed build (final, 1.2.13)

| | |
|---|---|
| Installer | `Canalla LLM_1.2.13_x64-setup.exe`, 95 727 876 bytes, SHA256 `da3c67af361beef83eba7c20fce2cf5b5b29b84571079ac2f90b5f6644466547` |
| Signature | updater key `9B328EFF111D1FB2`, gate 8/8 PASS, 0 SKIP, `--expect-commit 64ca6b7…` |
| Sidecar | `alex-backend.exe` SHA256 `d92a39533ece9981ca7975c3959d0407e2162947ca7f7a7d45aa05dc0fe56ac4`, source digest `0cc5e875…`, 181 files |
| Installed backend | byte-identical to the built sidecar; installed stamp carries the same digest |
| Data | preserved: 2 users, 56 chats, 135 messages, 31 tasks, 506 tool runs, alembic 0019 |
| Always-ready | PASS (launch, Computer, Tor, relaunch, sidecar crash) |
| Product commit | `64ca6b7312d4551eca6b4487c8d7c69d80e31f4a` (clean tree at build time) |

## Tests

`apps/backend/.venv/Scripts/python.exe -m pytest -q` on `64ca6b7`:
**1845 passed, 4 skipped, 0 failed** in 1160.10 s (19:20), log
`artifacts/private/suite-release-1.2.13.log`. New free tests:
`tests/test_127_notepad_plan_and_check_schema.py` (11) and `tests/test_127_tool_surface.py` (7).

## Next step (in order)

1. Push the branch and verify `git ls-remote` equals the local HEAD.
2. Write the final report (RU, MD+HTML, Desktop + `artifacts/reports/`) and commit it with the
   evidence.
3. Only with a separate owner authorisation: publish the installer. The artifact is a
   RELEASE_CANDIDATE, not published.
4. Optional next session: model comparison, browser SPA task on this build, and a controlled
   backend restart in the middle of a long task.

## Known open items

* Model comparison NOT_TESTED (budget + unverifiable Volume capacity).
* Browser SPA task on this build: PARTIAL (previous sessions; not re-run here).
* Long task across a controlled backend restart: PARTIAL (a WAITING_DEVICE resume completed;
  a restart in the middle of real work was not run on this build).
* `basedpyright apps/backend/app` was **not run in this session**; the 11 errors in the previous
  report were outside the code changed here and were inspected by hand then.
* Publication is not authorised in this session.
* Historical VM entries in the owner's global configuration are out of scope (VM INTERACTIONS = 0).

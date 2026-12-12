# Canalla LLM — engineering state (durable, survives compaction)

Updated: 2026-12-12T13:35Z (session on `feature/canalla-1.2.7-overnight`).

This file is the compact continuation point. It is not a report; the full evidence lives in
`artifacts/` and the final report. Read this first after a restart, then continue from «Next step».

## Current stage

Stages 0–2 and 5 are implemented in code; stage 9 (build/install/publish) is not started yet.
Model comparison (stage 3) is **NOT_TESTED** by an explicit budget decision; the plan and the
official model-card facts are in `docs/model-comparison-1.2.12.md`.
Windows UI Automation is **MECHANIC_VERIFIED** on this host (free run), not yet model-proven.

## What was done in this session

1. **Inference hang root cause** — `LocalTaskController.context_prompt()` was appended to the
   system message on every turn, changing the first tokens of each request and destroying
   llama.cpp's prefix cache. The stable policy is now first; the live state is appended to the
   newest message for one request only (`ToolOrchestrator._state_tail` / `_state_scope`) and
   stripped from saved transcripts. Goal contract + observations moved there.
2. **Typed inference telemetry** — `_provenance.telemetry` on every planner call
   (`prompt_tokens`, `completion_tokens`, `finish_reason`, `truncated`, `tool_calls`,
   `request_chars`, `estimated_prompt_tokens`, `context_window`, `elapsed_ms`), and an
   `LLM_DIAGNOSTIC` journal event with a phase
   (`request_too_large` / `no_first_token` / `prefill_too_large` / `mid_stream_stall` /
   `stream_closed_early` / `tool_schema_refused` / `adapter_parse_failed` / transport).
3. **Universal Goal Contract** — `app/tools/local/goal_contract.py`. The live product model
   proposes `{goal, constraints, deliverables, required_outcomes, verification,
   subtasks}` through the `declare_goal_contract` tool once per task; it is stored in
   `facts["goal_contract"]` (survives compaction) and checked by the controller against the real
   workspace and live browser state. No live model has run it yet.
4. **Completion control** — `conclude` no longer completes any non-coding turn blindly: only a
   truly trivial turn (no tools, no facts, no contract/obligations) may skip review. Controller
   gaps are turned into concrete per-gap instructions. Exhausted nudges park a non-coding task as
   `WAITING_USER` (resumable) instead of `FAILED`; coding tasks still fail with the real reason.
5. **Browser execution** — deterministic submit evidence from the page (`submit` event, POST with
   form data, navigation) recorded in `BROWSER_ACTION`; live field values recorded from snapshots
   as `BROWSER_STATE`; `type`/snapshot now verify the *current* value; `press` alone is not a
   submit; field names match only as tokens (`my-text` ≠ `my-textarea`); values compare
   case-sensitively; required clicks are independent of submit; a submit before the last field is
   named `browser_submit_before_fields`; no result page → `browser_result_*` gaps. The local
   Chromium now has the same route/WebSocket guard as the cloud browser. An owner-provided
   authorised session can be loaded through `ALEX_BROWSER_STORAGE_STATE` (Playwright storage
   state; never read by the model, never logged).
6. **Windows Computer Use** — the Tauri host now declares `ui` and `screenshot` in its pairing
   capabilities (the UI Automation surface already existed in `uia.ps1`). The default
   `PairRequest` capabilities match. Free native check passed: Notepad opened, text written via
   UIA, saved, reopened, read back (`artifacts/acceptance-127/live/native-gui.json`).
7. **Costs** — `artifacts/finance-state.json` refreshed from the provider: **$4.7004764066**,
   0 Pods, 2 volumes (13:27 UTC).
8. **VM** — the project-wide ban is in `AGENTS.md`; the historical VM artifacts were deleted
   earlier (24.53 GiB freed) and are recorded in
   `artifacts/acceptance-127/live/vm-cleanup-20261212.json`. No hypervisor was started.

## Tests

`apps/backend/.venv/Scripts/python.exe -m pytest -q`:
**1792 passed, 4 skipped, 1 failed** before the final browser/policy fixes; after the rebuild the
sidecar stamp passed, and the focused suites are green. Re-run the full suite after the last
policy/controller changes; the expected state is 0 failed. New tests: `tests/test_goal_contract.py`
and the added cases in `tests/test_127_browser_goal.py` and `tests/test_providers.py`.

## Live browser run (12 Dec 2026, stage 5/7)

One bounded A100 window ($2.19/h) ran a new SPA task (`https://demoqa.com/text-box`, four fields
and a submit) with the real model. The model **did build a model-sourced Goal Contract** (6
deliverables), but did not finish:

* it looped between `web_browser open/read/snapshot` and the competing `browser_gui` agent;
* `web_browser type` was SENSITIVE and every field write waited for a confirmation that the
  harness did not answer, so the task ended `FAILED(timeout)` / `INTERRUPTED(timeout)`;
* zero `BROWSER_ACTION` facts and all four field values stayed empty.

Fixes implemented after the run (free tests green, **not re-tested live** — the next allocation
reported no compatible GPU):

* browser field writes are `NORMAL_CHANGE` and an explicit browser task in trusted mode is the
  authorization (password/token fields are still refused by the adapter);
* `browser_gui` is hidden for an explicit browser task; the typed controller is the only path;
* after two no-write rounds the controller sends the exact selector+value derived from the model's
  own contract and the live snapshot (`BROWSER_NO_PROGRESS`), and `completion_intervention`
  includes the same call;
* `WAITING_CONFIRMATION` is swept when no live confirmation exists, and `resume` accepts `FAILED`.

Evidence: `artifacts/acceptance-127/live/browser-demoqa-1.2.12.json` plus the two raw streams
`browser-demoqa-resume-1.2.12.json` / `browser-demoqa-resume2-1.2.12.json`.

## Money

* RunPod balance after the live window: **$2.8987604484**, 0 Pods, volumes `uwgeaie5b0` /
  `y92bt25ru8` (50 GB each).
* GPU ceiling: $2.19/h; preferred L40S $1.09/h. Do not top up automatically.
* The second live attempt was refused by the provider (`no compatible GPU`); the 60-second rule
  was followed, no Pod was created and no retry loop was started.

## Next step (in order)

1. Rebuild the backend sidecar/installer after the last policy/controller changes (the current
   installed 1.2.12 was built before them): `powershell -File scripts/build-desktop.ps1`.
2. Run `scripts/release-gate.py verify-artifact` for the installer and updater signature.
3. Native install with isolated user data; launch; verify Computer + Tor readiness from the
   installed product; run one short real assignment from the installed product.
4. Only if a compatible GPU appears and the owner authorises it: one economical live run to prove
   the fixed browser path (no `browser_gui`, exact next-call hint, no confirmation); keep it
   bounded (one Pod, ≤60 s capacity wait). The previous attempt is BLOCKED by capacity.
5. Write the single final report (RU, MD+HTML) on the Desktop and in `artifacts/reports/`,
   commit and push, verify the remote branch contains the changes.

## Known open items

* `test_sidecar_stamp` (rebuild).
* The model comparison is not run; the adapter is configuration-only (`LLM_MODEL`).
* Live proof that the real model completes a multi-step browser task and a UIA task is still
  missing; the deterministic mechanics are verified.
* Historical VM entry in the global VirtualBox config remains (deleting it requires
  `VBoxManage`, which is banned). It is a non-project artifact; do not touch it.

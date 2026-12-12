# Canalla LLM — engineering state (durable, survives compaction)

Updated: 2026-12-12T13:35Z (session on `feature/canalla-1.2.7-overnight`).

This file is the compact continuation point. It is not a report; the full evidence lives in
`artifacts/` and the final report. Read this first after a restart, then continue from «Next step».

## Current stage

Stages 0–2 and 5 are implemented in code; the final installer is built, signed, installed and
passes the always-ready gate. Code commit **`f34d2b0`**, report commit **`8befcb0`**; the remote
branch is at `8befcb0`.
Model comparison (stage 3) is **NOT_TESTED** by an explicit budget decision; the plan and the
official model-card facts are in `docs/model-comparison-1.2.12.md`.
Windows UI Automation is **MECHANIC_VERIFIED** on this host (free run); the model-driven UIA task
is **NOT_TESTED**. The live browser model task **did not complete**; see below.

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

`apps/backend/.venv/Scripts/python.exe -m pytest -q`: **1799 passed, 4 skipped, 1 failed** — the
only failure was `test_sidecar_stamp` (`BACKEND_SIDECAR_STALE`) before the final rebuild. After the
final sidecar build the stamp test is **11 passed**, so the staged sidecar matches the source.
Focused suites after the last type-only edits: `test_goal_contract.py`,
`test_127_browser_goal.py`, `test_127_autonomous_e2e.py` — 46 passed.
New tests: `tests/test_goal_contract.py` and the added cases in `tests/test_127_browser_goal.py`
and `tests/test_providers.py`.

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

* RunPod balance: **$2.8862604484** at 16:12 UTC (after the live window it was
  $2.8987604484; the difference is storage), 0 Pods, volumes `uwgeaie5b0` / `y92bt25ru8`
  (50 GB each).
* GPU ceiling: $2.19/h; preferred L40S $1.09/h. Do not top up automatically.
* The second live attempt was refused by the provider (`no compatible GPU`); the 60-second rule
  was followed, no Pod was created and no retry loop was started.

## Installed build (final)

| | |
|---|---|
| Installer | `Canalla LLM_1.2.12_x64-setup.exe`, 95 712 204 bytes, SHA256 `f3e39e0934b51c620e726fa8270ba3e7340dd200abdf5041cbb5f95cf87958c9` |
| Signature | key id `9B328EFF111D1FB2`, SHA256 `d02999bb390409649aaa7ba6cc207dcc2192176313f1fad5d3ba450c4a85d051` |
| Sidecar | `alex-backend.exe`, 24 339 921 bytes, SHA256 `e5d574fb6f4f57f4f33c5f3a5fa97b769b313558b8a1172ccf4f6afcdfd4ed08` |
| Release gate | 8/8 PASS |
| Installation | NSIS `/S`, installed sidecar byte-identical |
| Always-ready | PASS on the final build (launch, Computer, Tor, relaunch, sidecar crash) |

## Next step (in order)

1. When a compatible GPU is available and the owner authorises it: **one** short live run of the
   fixed browser path on a new SPA form (no `browser_gui`, exact next-call hint, browser writes
   allowed in trusted mode). Bound it (one Pod, ≤60 s capacity wait, ≤600 s task).
2. If that run passes, one compact complex assignment with a controlled backend interruption.
3. Publish 1.2.12 only after the owner's release authorisation and the live evidence above.
4. Keep `docs/model-comparison-1.2.12.md` as the comparison plan; do not claim it was run.

## Known open items

* `test_sidecar_stamp` (rebuild).
* The model comparison is not run; the adapter is configuration-only (`LLM_MODEL`).
* Live proof that the real model completes a multi-step browser task and a UIA task is still
  missing; the deterministic mechanics are verified.
* Historical VM entry in the global VirtualBox config remains (deleting it requires
  `VBoxManage`, which is banned). It is a non-project artifact; do not touch it.

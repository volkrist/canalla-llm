# Canalla LLM — engineering state (durable, survives compaction)

Updated: 2026-12-13T16:20Z (session on `feature/canalla-1.2.7-overnight`).

This file is the compact continuation point. It is not a report; the full evidence lives in
`artifacts/` and the final report. Read this first after a restart, then continue from «Next step».

## Current stage

The 1.2.12 installer is rebuilt from the current source, signed with the production updater key,
installed over the previous 1.2.12 and passes the always-ready gate. Two **real live model runs**
(13 Dec 2026) did the actual work on an unfamiliar project; both were stopped by controller defects
that are now fixed. The second run proved the contract-repair fix live, then exposed a false `stalled`
interrupt during a long prefill, which is fixed and unit-tested.

Model comparison (stage 3) is **NOT_TESTED**: the only offer was an A100 at $2.09/h and the balance
does not cover a second full window *and* the comparison. Windows UIA mechanics are
**MECHANIC_VERIFIED**; the model-driven UIA task is **NOT_TESTED**. Publication is
**READY_FOR_PUBLICATION** (no release authorisation in this session).

## What was done in this session

1. **Typed browser path proven end-to-end, free** — `tests/test_127_browser_exec_loop.py`: a
   scripted planner that *refuses* to write until the controller names the exact call, a real local
   Chromium, a real SPA form, a real `submit` event, live-snapshot verification, `COMPLETED`.
2. **P0: browser evidence was structurally lost.** `compact_tool_output` and the orchestrator's
   model-facing metadata allowlist both dropped `submit_event`, `clicked_*`, `elements`,
   `form_method`, `url_before`, `navigated`. Consequence: `browser_submit` and
   `browser_fill` could not be verified even when the page really submitted — likely a contributor
   to the earlier “submitted=0” live result. Both allowlists now keep the evidence, with a
   regression test (`test_browser_evidence_survives_compaction_and_reaches_facts`).
3. **P0: the browser reminder budget could not converge.** The controller spent its hints on
   “snapshot again to find the submit control” before any snapshot existed, then had none left for
   the real field write and the loop spun to the call limit. `browser_next_action` now returns only
   an actionable call; the budget is per *advance* (`browser_progress`), and a browser goal with no
   progress after four precise instructions ends `browser_no_progress` instead of burning the budget.
4. **P0: an unverifiable model contract entry was a dead end.** Live evidence: the model declared
   `code-fix` / `no-test-edit` as `custom` requirements with no usable check, fixed the real bug and
   passed the real tests, then had no legal move. Fixes:
   * `declare_goal_contract` is now a real tool, available in every mode, so the model can correct
     its own entries mid-task (merge by default, `replace` only for its own entries; the user's goal
     sentence and the seeded obligations survive — `tests/test_127_contract_revision.py`);
   * contract checks are normalised to the six kinds the controller implements
     (`file_exists`, `file_contains`, `file_sha256`, `browser_value`, `tests_passed`,
     `answer_contains`); an unimplementable check becomes a *missing* check, never a fake one;
   * new `file_sha256` check proves a file the task must leave untouched (integrity, not existence);
   * every contract gap now has a concrete instruction in `_gap_actions`.
5. **`WAITING_USER` is reserved for the owner.** `park_incomplete` now distinguishes an objective
   owner action (scope, host offline, login, confirmation) from the agent's own unfinished work; the
   latter ends `FAILED` with the named gaps and keeps the task resumable.
6. **A closed client no longer destroys the work.** When the tool phase is still running and the
   client has disconnected, the turn is detached (the same path the loop already had) instead of
   being cancelled and marked `INTERRUPTED`.
7. **Tool visibility is not a keyword list.** `web_browser` is selected for a URL plus a page
   interaction and for a parsed browser goal, not only for the literal word “browser”.
8. **Inference telemetry** gained an observed `completion_tokens_per_second` (derived only when the
   provider reported real counts), included in `LLM_DIAGNOSTIC`.
9. **A live turn is no longer killed by the stall sweep.** The second run was interrupted at 361 s of
   silence while the planner was prefilling a full-window prompt (prefill ≈10.5 ms/token → ~6 min for
   32k). `stall_threshold()` now allows `window × 15 ms/token + 180 s` (671 s at 32768) and every turn
   writes an `LLM_TURN_STARTED` heartbeat.

## Live runs (13 Dec 2026) — real model, real project

**Window 1** — Pod `bn6615anupn3bp`, A100 80GB PCIe, $2.09/h, US-MO-1 on `y92bt25ru8`.
Task `10afe906-…`: the model found the real cause (case-sensitive category lookup), patched
`inventory.py`, ran the tests (`4 passed`), reviewed `git_diff` and passed its own `verify_result`.
It could not conclude because its contract carried entries with no usable check and no tool existed
to repair them.

**Window 2** — Pod `cza5aad7qp7hn1`, same GPU/volume. Task `8d92a5b0-…`: the model fixed the code
again, passed `verify_result`, then called the new `declare_goal_contract` **twice**
(`CONTRACT_REVISED`, merge then replace) — the exact path that did not exist before. The task was
then interrupted by `sweep_stalled` at 361 s of journal silence during a long prefill.

Money: $2.6112604484 → **$0.8693458706** (≈ $1.66 over two windows, 47 minutes of A100). Both Pods
terminated and confirmed `pods: []`. A third attempt was **BLOCKED_BY_BALANCE**: the harness refuses
to create a Pod below $1.00; an L40S at $1.09 was available at that moment.

Evidence: `artifacts/acceptance-127/live/live-evidence-1.2.13.json`.

## Tests

`apps/backend/.venv/Scripts/python.exe -m pytest -q` — see the final report for the recorded run.
New free tests: `tests/test_127_browser_exec_loop.py` (real Chromium + controller steering),
`tests/test_127_contract_revision.py` (contract repair, seeded obligations preserved), plus the
browser-visibility case in `tests/test_tinyfish_routing.py`.

## Money

* RunPod balance: **$0.8693458706** (13 Dec 2026, provider GraphQL), 0 Pods, both volumes kept
  (`uwgeaie5b0` US-TX-3, `y92bt25ru8` US-MO-1, 50 GB each).
* Storage burn ≈ $0.30/day → ≈ 2.9 days at storage only; GPU ceiling $2.19/h.
* No top-up, no certificate, no new storage.

## Installed build

| | |
|---|---|
| Installer | `Canalla LLM_1.2.12_x64-setup.exe`, 95 721 004 bytes, SHA256 `c4aa163218d7ffcbe88fdb6d1ece569e717400aacc13222baf9000d660500197` |
| Signature | key id `9B328EFF111D1FB2`, Ed25519 over BLAKE2b-512, gate 8/8 PASS |
| Sidecar | `alex-backend.exe`, SHA256 `654b37bae9bed7bc679dd44bf25ad6d6905be8690f227af063837ea13b25fb0f` |
| Source digest | `60a7b460ab67ed889c891ebc1de1d1f00d4b1475516025d1e6595d68d3bacf45` (180 files) |
| Installed backend | byte-identical to the built sidecar |
| Data | preserved: 2 users, 56 chats, 135 messages, 31 tasks, 506 tool runs, alembic 0019 |
| Always-ready | PASS (launch, Computer, Tor, relaunch, sidecar crash) |

## Next step (in order)

1. Run the fixed live path once more on the *same* inventory-style project with a tightened budget,
   and confirm the model now reaches `COMPLETED` (or ends with a precise, non-contract gap).
2. Then one model-driven Windows UIA task and one browser SPA task on the fixed evidence path.
3. Publish only with the owner's release authorisation; the artifact is READY_FOR_PUBLICATION.
4. Keep `docs/model-comparison-1.2.12.md` as a plan; do not claim it was run.

## Known open items

* Model comparison NOT_TESTED (budget; the only offer was $2.09/h).
* Model-driven Windows UIA task and browser SPA task still NOT_TESTED.
* `basedpyright apps/backend/app` reports 11 pre-existing errors outside the code changed here.
* Historical VM entry in the global VirtualBox config remains; touching it requires the banned
  tools, so it stays.

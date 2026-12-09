## Canalla LLM 1.2.11 — release candidate

This is a **pre-release**. It is built, signed with the production updater key and installed, but the
paid real-model acceptance for two P0 scenarios has **not** run on this build. Nothing in this note
upgrades an unproven result.

### What 1.2.11 changes

- **Host loss is a state, not a tool result.** When the host heartbeat is lost, the task controller
  parks the task in `WAITING_DEVICE` from every working state, the orchestrator stops the loop, and
  a fresh device heartbeat revives the **same** task. Owner Stop and Pause still win over a
  reconnect. Covered by `test_127_host_offline.py` and `test_127_host_revive.py`.
- **Compaction measures the whole request.** System prompt, tool schema and generation reserve are
  included; `force` no longer depends on the local estimate; a summary that does not shrink is
  refused instead of applied. Covered by `test_127_compaction_force.py`.
- **Verification explains a rejected check.** An unknown field, a missing kind or target produces a
  structured diagnostic with the supported kinds and an example; scratch files are not re-verified.
  Covered by `test_127_verify_diagnosis.py` and `test_127_evidence_ledger.py`.
- **Evidence belongs to its run.** Task lookup is bound to the chat and the run start, with a
  regression for naive SQLite timestamps.
- **Model staging proves identity.** A local GGUF copy is reused only when a manifest next to it
  matches head/middle/tail digests; the full sha256 is computed during the single sequential pass.
  An intentional mmap fallback prints `ALEX_LLM_FALLBACK` and reports the distinct
  `starting_llm_slow` phase.
- **The GPU watchdog is bound to an exact Pod** (id/name/volume/creation time) and confirms the model
  process really stopped.

### Verified for this artifact

- Backend suite: **1529 passed, 4 skipped**; gateway: **262 passed**; ruff clean.
- Lifecycle self-tests: **28/28** and **16/16**, no GPU and no network.
- Release gate: **8/8 PASS** — name, sha256, production key `9B328EFF111D1FB2`, Ed25519 verification,
  signed name, baked Gateway URL, commit.
- Installed product reports **1.2.11**; installed Desktop and sidecar hashes equal the predicted
  values; device id and user rows preserved across the upgrade; alembic stays at **0019**.
- Pre-upgrade backup `20261209T102435Z-manual` created through the product's own service and verified.

### Not verified on this build

- Real Qwen host-loss and eight-file compaction scenarios: **NOT TESTED**. A paid window opened once;
  one Pod (A100, $2.09/h) ran, the host-loss scenario was invalidated by a harness defect (the host
  binary spawns a worker that outlived the launcher), and capacity closed before a corrected run.
- A26 independence from Windows: **OPEN**. The RunPod REST API has no terminate-after/TTL field and
  this machine has no off-Windows controller.
- Updater feed: **externally blocked**. `GET /updates/latest` answers 204 and `/downloads/` 403.

### Install

`Canalla LLM_1.2.11_x64-setup.exe` — sha256
`8d7514750adc553f43860406ad2f0420dbdee79d2c1794927b6808c09083afcc`.

Authenticode is waived by the owner; the signature that matters is the Tauri updater minisign
signature (`Canalla LLM_1.2.11_x64-setup.exe.sig`), which verifies against the production key.

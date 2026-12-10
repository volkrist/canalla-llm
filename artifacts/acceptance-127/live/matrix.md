# Acceptance matrix

Generated 2026-12-10T06:56:16+00:00 from `artifacts/execution-queue.json`.
Source head `27f4e1f136bd261252602ed263ccd63e697a5970`; installed 1.2.11, candidate 1.2.12, published v1.2.11.

| | count |
|---|---|
| total | 33 |
| pass | 16 |
| partial | 10 |
| blocked | 7 |
| not_verified | 0 |
| unknown | 0 |

Highest stage: **ENGINEERING_READY**

| ID | status | evidence | note |
|---|---|---|---|
| A01 | PASS | UNIT |  |
| A02 | BLOCKED |  | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A03 | PASS | MODEL_DRIVEN |  |
| A04 | PASS | REAL_NETWORK |  |
| A05 | PASS | REAL_NETWORK |  |
| A06 | PARTIAL | REAL_NETWORK |  |
| A07 | PASS | REAL_NETWORK |  |
| A08 | BLOCKED | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A09 | PARTIAL | NATIVE_HOST |  |
| A10 | BLOCKED | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A11 | BLOCKED | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A12 | PARTIAL | OPERATOR |  |
| A13 | PASS | MODEL_DRIVEN |  |
| A14 | PASS |  |  |
| A15 | PARTIAL | SCRIPTED |  |
| A16 | PARTIAL | SCRIPTED |  |
| A17 | PARTIAL | SCRIPTED |  |
| A18 | PASS | UNIT |  |
| A19 | PARTIAL | NATIVE_HOST |  |
| A20 | PARTIAL |  |  |
| A21 | BLOCKED |  | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A22 | PASS | NATIVE_HOST |  |
| A23 | PASS |  |  |
| A24 | PARTIAL | NATIVE_HOST |  |
| A25 | BLOCKED | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A26 | PASS | REAL_NETWORK |  |
| A27 | PASS | UNIT |  |
| A28 | PARTIAL | NATIVE_HOST |  |
| A29 | PASS | NATIVE_HOST |  |
| A30 | PASS | PRODUCTION |  |
| A31 | BLOCKED | PUBLICATION | Publication is deliberately held until PRE_ROLLOUT_READY. The 1.2.12 updater manifest is built and validated b |
| A32 | PASS | REAL_NETWORK |  |
| A33 | PASS | ATTESTATION |  |

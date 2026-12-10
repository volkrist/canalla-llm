# Acceptance matrix

Generated 2026-12-10T12:33:28+00:00 from `artifacts/execution-queue.json`.
Source head `b6c1c244d5ed39550aa3c8e1fa122fc6c81e4cbf`; installed 1.2.12, candidate 1.2.12, published v1.2.11.

| | count |
|---|---|
| total | 33 |
| pass | 20 |
| partial | 10 |
| blocked | 3 |
| not_verified | 0 |
| unknown | 0 |

Highest stage: **ENGINEERING_READY**

| ID | status | evidence | note |
|---|---|---|---|
| A01 | PASS | UNIT |  |
| A02 | PASS | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A03 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on b6c1c244d5ed |
| A04 | PASS | REAL_NETWORK |  |
| A05 | PASS | REAL_NETWORK |  |
| A06 | PARTIAL | REAL_NETWORK |  |
| A07 | PASS | REAL_NETWORK |  |
| A08 | BLOCKED | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A09 | PASS | MODEL_DRIVEN |  |
| A10 | PASS | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A11 | PASS | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A12 | PARTIAL | OPERATOR |  |
| A13 | PASS | MODEL_DRIVEN |  |
| A14 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on b6c1c244d5ed |
| A15 | PARTIAL | SCRIPTED |  |
| A16 | PARTIAL | SCRIPTED |  |
| A17 | PARTIAL | SCRIPTED |  |
| A18 | PASS | UNIT |  |
| A19 | PARTIAL | NATIVE_HOST |  |
| A20 | PASS | NATIVE_HOST |  |
| A21 | PASS | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A22 | PASS | NATIVE_HOST |  |
| A23 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on b6c1c244d5ed |
| A24 | PASS | MODEL_DRIVEN |  |
| A25 | BLOCKED | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A26 | PARTIAL | REAL_NETWORK | The allocation-intent, ownership and keeper fixes are proven by the deterministic controller and client tests; |
| A27 | PASS | UNIT |  |
| A28 | PASS | NATIVE_HOST |  |
| A29 | PASS | NATIVE_HOST |  |
| A30 | PASS | PRODUCTION |  |
| A31 | BLOCKED | PUBLICATION | Publication is deliberately held until PRE_ROLLOUT_READY. The 1.2.12 updater manifest is built and validated b |
| A32 | PASS | REAL_NETWORK |  |
| A33 | PASS | ATTESTATION |  |

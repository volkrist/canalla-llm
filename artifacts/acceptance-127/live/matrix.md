# Acceptance matrix

Generated 2026-12-10T15:55:48+00:00 from `artifacts/execution-queue.json`.
Source head `96a4c43fae0ddb86d7dc4996af5cfbdee2d64a18`; installed 1.2.12, candidate 1.2.12, published v1.2.11.

| | count |
|---|---|
| total | 33 |
| pass | 23 |
| partial | 8 |
| blocked | 2 |
| not_verified | 0 |
| unknown | 0 |

Highest stage: **NATIVE_READY**

| ID | status | evidence | note |
|---|---|---|---|
| A01 | PASS | UNIT |  |
| A02 | PASS | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A03 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on 96a4c43fae0d |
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
| A14 | PASS | MODEL_DRIVEN |  |
| A15 | PARTIAL | SCRIPTED | The 26-file task completed in 407 s and the generalisation in 181 s; the owner's criterion is more than 30 min |
| A16 | PARTIAL | SCRIPTED | The two completed tasks used 21 and 20 necessary tool calls; the criterion asks for more than 50, and the call |
| A17 | PARTIAL | SCRIPTED | evidence is SCRIPTED, this criterion needs MODEL_DRIVEN |
| A18 | PASS | UNIT |  |
| A19 | PASS | NATIVE_HOST |  |
| A20 | PASS | NATIVE_HOST |  |
| A21 | PASS | MODEL_DRIVEN | Not yet executed in this build: the GPU window has not been run under the new, fail-closed lease guard. The ha |
| A22 | PASS | NATIVE_HOST |  |
| A23 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on 96a4c43fae0d |
| A24 | PASS | MODEL_DRIVEN |  |
| A25 | PARTIAL | MODEL_DRIVEN | Restart and resume work: the same task id continued with new model responses and tool calls and the checkpoint |
| A26 | PASS | REAL_NETWORK |  |
| A27 | PASS | UNIT |  |
| A28 | PASS | NATIVE_HOST |  |
| A29 | PASS | NATIVE_HOST |  |
| A30 | PASS | PRODUCTION |  |
| A31 | BLOCKED | PUBLICATION | The Gateway feed and SSH deployment are reachable and the manifest validates, but the production updater key 9 |
| A32 | PASS | REAL_NETWORK |  |
| A33 | PASS | ATTESTATION |  |

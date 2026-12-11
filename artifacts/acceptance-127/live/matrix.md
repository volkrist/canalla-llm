# Acceptance matrix

Generated 2026-12-11T12:09:49+00:00 from `artifacts/execution-queue.json`.
Source head `f7ad030eee4de1a9cc2b11cf1fe2ec35c65dc646`; installed 1.2.12, candidate 1.2.12, published v1.2.11.

| | count |
|---|---|
| total | 33 |
| pass | 21 |
| partial | 11 |
| blocked | 1 |
| not_verified | 0 |
| unknown | 0 |

Highest stage: **NATIVE_READY**

| ID | status | evidence | note |
|---|---|---|---|
| A01 | PASS | UNIT |  |
| A02 | PASS | MODEL_DRIVEN |  |
| A03 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on f7ad030eee4d |
| A04 | PASS | REAL_NETWORK |  |
| A05 | PASS | REAL_NETWORK |  |
| A06 | PARTIAL | REAL_NETWORK |  |
| A07 | PASS | REAL_NETWORK |  |
| A08 | BLOCKED | MODEL_DRIVEN | No model-driven Browser Computer Use scenario has been executed on this source. The browser runtime is present |
| A09 | PASS | MODEL_DRIVEN |  |
| A10 | PASS | MODEL_DRIVEN |  |
| A11 | PASS | MODEL_DRIVEN |  |
| A12 | PARTIAL | OPERATOR |  |
| A13 | PASS | MODEL_DRIVEN |  |
| A14 | PASS | MODEL_DRIVEN |  |
| A15 | PARTIAL | SCRIPTED | The 26-file task completed in 407 s and the generalisation in 181 s; the owner's criterion is more than 30 min |
| A16 | PARTIAL | SCRIPTED | The two completed tasks used 21 and 20 necessary tool calls; the criterion asks for more than 50, and the call |
| A17 | PARTIAL | MODEL_DRIVEN | The live run processed 26 files and was model-driven, but its source digest (dcd27530) predates the last oblig |
| A18 | PASS | UNIT |  |
| A19 | PASS | NATIVE_HOST |  |
| A20 | PASS | NATIVE_HOST |  |
| A21 | PASS | MODEL_DRIVEN |  |
| A22 | PASS | NATIVE_HOST |  |
| A23 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on f7ad030eee4d |
| A24 | PASS | MODEL_DRIVEN |  |
| A25 | PARTIAL | MODEL_DRIVEN | Restart and resume work: the same task id continued with new model responses and tool calls and the checkpoint |
| A26 | PARTIAL | REAL_NETWORK | The allocation intent, ownership checks and independent stop are proven, and the late-Pod reconciliation plus  |
| A27 | PASS | UNIT |  |
| A28 | PASS | NATIVE_HOST |  |
| A29 | PASS | NATIVE_HOST |  |
| A30 | PARTIAL | PRODUCTION | The installed 1.2.12 build (source digest 8ee102b4) was verified, but the current candidate (96a4c43) is not i |
| A31 | PARTIAL | PUBLICATION | Production signing is recovered and the signed installer passes the artifact gate (key 9B328EFF111D1FB2, 8/8 s |
| A32 | PASS | REAL_NETWORK |  |
| A33 | PASS | ATTESTATION |  |

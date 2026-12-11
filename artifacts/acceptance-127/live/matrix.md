# Acceptance matrix

Generated 2026-12-11T13:34:25+00:00 from `artifacts/execution-queue.json`.
Source head `8f495c088cfcf015075ae28b2a8129604300cdde`; installed 1.2.12, candidate 1.2.12, published v1.2.11.

| | count |
|---|---|
| total | 33 |
| pass | 20 |
| partial | 12 |
| blocked | 1 |
| not_verified | 0 |
| unknown | 0 |

Highest stage: **ENGINEERING_READY**

| ID | status | evidence | note |
|---|---|---|---|
| A01 | PASS | UNIT |  |
| A02 | PASS | MODEL_DRIVEN |  |
| A03 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on 8f495c088cfc |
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
| A15 | PARTIAL | SCRIPTED | The longest real run in the 11 Dec window was 36 minutes of Pod time, but most of it was model startup, retrie |
| A16 | PARTIAL | SCRIPTED | The longest single task in the 11 Dec window used 48 necessary tool calls; the criterion asks for more than 50 |
| A17 | PARTIAL | MODEL_DRIVEN | The live run processed 26 files and was model-driven, but its source digest (dcd27530) predates the last oblig |
| A18 | PASS | UNIT |  |
| A19 | PASS | NATIVE_HOST |  |
| A20 | PASS | NATIVE_HOST |  |
| A21 | PASS | MODEL_DRIVEN |  |
| A22 | PASS | NATIVE_HOST |  |
| A23 | PARTIAL | MODEL_DRIVEN | evidence was measured on f216d89d5817, not on 8f495c088cfc |
| A24 | PASS | MODEL_DRIVEN |  |
| A25 | PARTIAL | MODEL_DRIVEN | Restart and resume are real: the same task id continued with new model responses and tool calls after the back |
| A26 | PARTIAL | REAL_NETWORK | The allocation intent and ownership were exercised live again (intent 12:13:45, Pod 12:13:47, lease 12:13:48,  |
| A27 | PASS | UNIT |  |
| A28 | PARTIAL | NATIVE_HOST | Real 1.2.11 and 1.2.12 payloads were swapped, backed up and restored, and the data survived. The Windows insta |
| A29 | PASS | NATIVE_HOST |  |
| A30 | PARTIAL | PRODUCTION | The installed 1.2.12 build (source digest 8ee102b4) was verified, but the signed candidate (8f495c0) is not in |
| A31 | PARTIAL | PUBLICATION | Production signing is recovered, the installer passes the artifact gate (8/8, key 9B328EFF111D1FB2) and the st |
| A32 | PASS | REAL_NETWORK |  |
| A33 | PASS | ATTESTATION |  |

# Canalla LLM 1.2.9

Desktop release of Canalla LLM (project **Alex LLM**). Windows x64, Tauri desktop with the packaged
Python sidecar.

This is a **patch** release that ships the independent-evidence fix: the evidence ledger now records
a repaired check even when its `expected`/`observed` strings repeat the earlier observation, and it
no longer collides two different commands that share a label.

## Artifact

| | |
|---|---|
| Installer | `Canalla LLM_1.2.9_x64-setup.exe` |
| Size | 94 938 659 bytes |
| SHA-256 | `47d7e3db15dd93e6cf465df67ae1ebc365e06650e6d8816dcf12e77a48f40492` |
| Product commit | `760c15720df536cc8e1e4caac5fd817f358c6ba3` |
| Source digest | `6e265adf89f3cbd4face105e672e2a7f78500236376fee491fb9bc1c09b39ff1` |
| Compiled desktop | `8a5cb8757b80d5622925d5ed58de34b6555c922979fdfdcf0be5b7b9f698aaa8` |
| Installed desktop | `1db9e6177874ed320ac4a6ed74451acfb72e2746ddb864bf6c701078bd80a3e9` |
| Sidecar | `d6e2896e38825a1d331d5466652542fbc81484de6dfde5d3d96a2755287ec55d` |
| Updater signature | minisign, key id `9B328EFF111D1FB2` (`…setup.exe.sig`) |
| Alembic head | `0019` |

The installed desktop differs from the compiled image by exactly three bytes at offsets
5537730–5537732 in `.rdata`: Tauri rewrites the bundle-type constant
`__TAURI_BUNDLE_TYPE_VAR_UNK` to `__TAURI_BUNDLE_TYPE_VAR_NSS`. Every other byte and every other PE
section is identical.

## Verification

```
sha256sum -c SHA256SUMS
```

The release gate verifies the installer's name, SHA-256, key identity, Ed25519-over-BLAKE2b
signature and the trusted comment binding. The production upgrade was performed with a fresh
WAL-consistent backup and rollback point; `/health` reports 1.2.9 and user data content digests were
unchanged.

## Installation note

The Windows installer is **unsigned by Authenticode by owner decision (waived 15 Nov 2026)**;
SmartScreen may warn. The updater artifact is signed with the project's minisign production key and
the `.sig` file is attached.

## Acceptance scope

The full A01–A33 matrix is published in the repository at
`artifacts/acceptance-127/live/gate-current.json`. Criteria that need a model-driven LIVE run are
reported as PARTIAL/NOT_TESTED there, not as passed.

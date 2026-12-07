# Canalla LLM 1.2.8

Desktop release of Canalla LLM (project **Alex LLM**). Windows x64, Tauri desktop with the packaged
Python sidecar.

## Artifact

| | |
|---|---|
| Installer | `Canalla LLM_1.2.8_x64-setup.exe` |
| Size | 94 925 347 bytes |
| SHA-256 | `60bd31f7785b93c048a145baade2658c92497415dae7226e4478dee543100ea9` |
| Product commit | `a3c00aab7f772a85211036da84c4f4331119b349` |
| Source digest | `81a95f184b1d39b5987287d6dc7f0331e32108f059af23a2572513a7c120c596` |
| Compiled desktop | `1fce3b2670b098924ad2752aaf62215ca9914ba39616cb089beb0f92f30b27c3` |
| Installed desktop | `38cb9348ece702e22b4a6c0328264c52fabfef1cc519679744600c2897d81e51` |
| Sidecar | `e1ca935cafe8e366f49b8698d914e09bd86b9e559d898e87f015b84eb9abd115` |
| Updater signature | minisign, key id `9B328EFF111D1FB2` (`…setup.exe.sig`) |
| Alembic head | `0019` |

The installed desktop differs from the compiled image by exactly three bytes at offsets
5537722–5537724 in `.rdata`: Tauri rewrites the bundle-type constant
`__TAURI_BUNDLE_TYPE_VAR_UNK` to `__TAURI_BUNDLE_TYPE_VAR_NSS`. Every other byte, and every other
PE section, is identical. The proof is in `artifacts/acceptance-127/live/exe-identity-1.2.8.json`.

## Signature

The Windows installer is **unsigned by Authenticode by owner decision (waived 15 Nov 2026)**;
SmartScreen may warn. The updater artifact is signed with the project's minisign production key and
the `.sig` file is attached. Verify with the public key committed in
`apps/desktop/src-tauri/tauri.conf.json`.

## Verification

```
sha256sum -c SHA256SUMS
```

The release gate (`scripts/release-gate.py verify-artifact`) reports **PASS** for this exact
installer: name, SHA-256, key identity, Ed25519-over-BLAKE2b signature and the trusted comment
binding `file:Canalla LLM_1.2.8_x64-setup.exe`.

## Acceptance scope

This release was built and certified on the product commit above. The full staged acceptance
matrix (A01–A33) and the exact criteria that remain open are published with the evidence in the
repository under `artifacts/acceptance-127/live/gate-current.json`; no open criterion is presented
as passed.

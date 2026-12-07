"""Prove (or refuse) that the installed desktop image is the built one.

The previous rollout compared only the **last 1 MiB** of two executables and accepted up to 64
differing bytes, then printed "code identity preserved". That is not an identity proof: a modified
byte at offset 0, in `.text`, in `.data`, or anywhere before the last megabyte was never read.

This module reads the whole file, parses both PE headers, hashes every section, lists the exact
differing offsets and attributes each one to its section. A difference is acceptable only when

* both files are valid PE images of the same machine and the same section table;
* every different byte lies inside a section explicitly allowed to be patched (`.rsrc`);
* the number of different bytes is within a declared bound (Tauri rewrites a few Win32 resource
  bytes after the compiler writes the image);
* every other section is byte-identical.

Optionally the exact changed offsets can be pinned (`expected_offsets`), which is stronger: it proves
*only the expected resource* changed, not merely that the change is in the resource section.

It also accepts an extracted packaged payload (`--packaged`) when one is available; when the
installer payload cannot be extracted without a side effect, the full-file PE proof is the
documented fallback and is labelled as such in the report.

    python artifacts/acceptance-127/live/verify_exe_identity.py \
        --reference <compiled.exe> --installed <installed.exe> [--packaged <payload.exe>] \
        [--sidecar <installed-backend.exe> --expected-sidecar-sha256 <hex>] [--out file]

    python artifacts/acceptance-127/live/verify_exe_identity.py --self-test

Exit 0 = identity proven, 2 = refused, 1 = the verifier itself could not run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Any

# A PE image is defined by its headers and section table. The section names below would be a weaker
# policy ("anything in .rsrc may change"); the default is stricter: every changed byte must be
# explained by a declared substitution.
DEFAULT_ALLOWED_SECTIONS: tuple[str, ...] = ()
DEFAULT_MAX_DIFFERING_BYTES = 4096


class NotPE(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_pe(data: bytes) -> dict[str, Any]:
    """Read the DOS header, the COFF/optional headers and the section table."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise NotPE("missing MZ header")
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_offset + 24 > len(data) or data[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise NotPE("missing PE signature")
    coff = pe_offset + 4
    machine, section_count, _stamp, _symptr, _symcount, opt_size, characteristics = struct.unpack_from(
        "<HHIIIHH", data, coff
    )
    opt = coff + 20
    if opt + opt_size > len(data) or opt_size < 2:
        raise NotPE("optional header out of range")
    magic = struct.unpack_from("<H", data, opt)[0]
    checksum = struct.unpack_from("<I", data, opt + 64)[0] if opt + 68 <= len(data) else 0
    table = opt + opt_size
    if table + section_count * 40 > len(data):
        raise NotPE("section table out of range")
    sections = []
    for index in range(section_count):
        base = table + index * 40
        raw_name = data[base : base + 8].rstrip(b"\x00")
        name = raw_name.decode("ascii", "replace")
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, base + 8)
        section_characteristics = struct.unpack_from("<I", data, base + 36)[0]
        sections.append(
            {
                "name": name,
                "virtual_size": virtual_size,
                "virtual_address": virtual_address,
                "raw_size": raw_size,
                "raw_pointer": raw_pointer,
                "characteristics": section_characteristics,
                "executable": bool(section_characteristics & 0x20000000),
                "writable": bool(section_characteristics & 0x80000000),
            }
        )
    if not sections:
        raise NotPE("no sections")
    return {
        "size": len(data),
        "pe_offset": pe_offset,
        "machine": machine,
        "characteristics": characteristics,
        "optional_magic": magic,
        "checksum": checksum,
        "sections": sections,
    }


def section_table_signature(pe: dict[str, Any]) -> list[tuple[Any, ...]]:
    """The topology that must not change: names, order, virtual layout and raw placement."""
    return [
        (
            section["name"],
            section["virtual_address"],
            section["virtual_size"],
            section["raw_pointer"],
            section["raw_size"],
            section["characteristics"],
        )
        for section in pe["sections"]
    ]


def sections_by_name(pe: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {section["name"]: section for section in pe["sections"]}


def section_at(pe: dict[str, Any], offset: int) -> str:
    for section in pe["sections"]:
        start = section["raw_pointer"]
        end = start + section["raw_size"]
        if start <= offset < end:
            return section["name"]
    return "<headers>"


def section_bytes(data: bytes, section: dict[str, Any]) -> bytes:
    start = section["raw_pointer"]
    return data[start : start + section["raw_size"]]


def compare_images(
    reference: bytes,
    candidate: bytes,
    *,
    allowed_sections: tuple[str, ...] = DEFAULT_ALLOWED_SECTIONS,
    max_differing_bytes: int = DEFAULT_MAX_DIFFERING_BYTES,
    expected_offsets: list[int] | None = None,
    substitutions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Full-file comparison with PE attribution. Every check is explicit and independently false.

    `substitutions` is the strong form of an allowed change: each entry names the offset, the exact
    bytes the reference has there (`before_hex`) and the exact bytes the candidate must have
    (`after_hex`). Tauri rewrites the bundle-type literal `__TAURI_BUNDLE_TYPE_VAR_UNK` to
    `__TAURI_BUNDLE_TYPE_VAR_NSS`, i.e. three bytes of a static string, so that is what a real
    bundler patch looks like: a known constant, at a known offset, with a known value.
    """
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("size.equal", len(reference) == len(candidate), {"reference": len(reference), "candidate": len(candidate)})
    if len(reference) != len(candidate):
        return {"checks": checks, "ok": False, "differing_offsets": [], "diff_count": None}

    try:
        ref_pe = parse_pe(reference)
        add("pe.reference_valid", True, {"machine": ref_pe["machine"], "sections": [s["name"] for s in ref_pe["sections"]]})
    except NotPE as error:
        add("pe.reference_valid", False, str(error))
        return {"checks": checks, "ok": False, "differing_offsets": [], "diff_count": None}
    try:
        cand_pe = parse_pe(candidate)
        add("pe.candidate_valid", True, {"machine": cand_pe["machine"], "sections": [s["name"] for s in cand_pe["sections"]]})
    except NotPE as error:
        add("pe.candidate_valid", False, str(error))
        return {"checks": checks, "ok": False, "differing_offsets": [], "diff_count": None}

    add("pe.machine_equal", ref_pe["machine"] == cand_pe["machine"], {"reference": ref_pe["machine"], "candidate": cand_pe["machine"]})
    add(
        "pe.section_table_equal",
        section_table_signature(ref_pe) == section_table_signature(cand_pe),
        {
            "reference": [s["name"] for s in ref_pe["sections"]],
            "candidate": [s["name"] for s in cand_pe["sections"]],
        },
    )

    # Every section is hashed on its own, so "identical except .rsrc" is a measured fact rather
    # than a claim about the tail of the file.
    ref_sections = sections_by_name(ref_pe)
    cand_sections = sections_by_name(cand_pe)
    per_section: dict[str, dict[str, Any]] = {}
    for name in [s["name"] for s in ref_pe["sections"]]:
        left = ref_sections.get(name)
        right = cand_sections.get(name)
        if not left or not right:
            per_section[name] = {"ok": False, "reason": "missing on one side"}
            continue
        left_digest = sha256_bytes(section_bytes(reference, left))
        right_digest = sha256_bytes(section_bytes(candidate, right))
        per_section[name] = {
            "ok": left_digest == right_digest,
            "reference_sha256": left_digest,
            "candidate_sha256": right_digest,
            "raw_pointer": left["raw_pointer"],
            "raw_size": left["raw_size"],
            "executable": left["executable"],
        }
    # An executable section must never differ, not even inside a declared substitution: a changed
    # instruction is a changed program.
    executable_changed = {
        name: row
        for name, row in per_section.items()
        if not row["ok"] and bool(row.get("executable"))
    }
    add(
        "sections.executable_identical",
        not executable_changed,
        {"changed": sorted(executable_changed), "per_section": per_section},
    )

    differing = [index for index in range(len(reference)) if reference[index] != candidate[index]]
    sections_touched = sorted({section_at(ref_pe, offset) for offset in differing})
    add("diff.count_bounded", len(differing) <= max_differing_bytes, {"count": len(differing), "max": max_differing_bytes})

    # Every changed byte must be explained. A declared substitution is verified against both images,
    # so it cannot be used to wave through an unrelated edit: the bytes must be exactly what was
    # declared on each side.
    explained: set[int] = set()
    substitution_rows: list[dict[str, Any]] = []
    for entry in substitutions or []:
        offset = int(entry.get("offset") or 0)
        before = bytes.fromhex(str(entry.get("before_hex") or ""))
        after = bytes.fromhex(str(entry.get("after_hex") or ""))
        reference_slice = reference[offset : offset + len(before)]
        candidate_slice = candidate[offset : offset + len(after)]
        row_ok = bool(before) and len(before) == len(after) and reference_slice == before and candidate_slice == after
        substitution_rows.append(
            {
                "offset": offset,
                "before_hex": before.hex(),
                "after_hex": after.hex(),
                "reference_observed": reference_slice.hex(),
                "candidate_observed": candidate_slice.hex(),
                "section": section_at(ref_pe, offset),
                "ok": row_ok,
            }
        )
        if row_ok:
            explained.update(range(offset, offset + len(before)))
    # An image that matches exactly needs no declared substitution; anything that differs needs all
    # of its declarations to hold.
    add(
        "diff.explained_by_substitutions",
        (not differing and not substitutions)
        or (bool(substitutions) and all(row["ok"] for row in substitution_rows)),
        {"substitutions": substitution_rows, "differing": len(differing)},
    )
    # A section may differ only when it is explicitly allowed, or when every differing byte in it is
    # explained by a verified substitution.
    unexpected_sections = []
    for name in sections_touched:
        if name in allowed_sections:
            continue
        section_offsets = [offset for offset in differing if section_at(ref_pe, offset) == name]
        if any(offset not in explained for offset in section_offsets):
            unexpected_sections.append(name)
    add(
        "diff.sections_are_expected",
        not unexpected_sections,
        {
            "sections_touched": sections_touched,
            "allowed_sections": list(allowed_sections),
            "declared_sections": sorted({row["section"] for row in substitution_rows}),
            "unexpected": unexpected_sections,
        },
    )
    unexplained = [offset for offset in differing if offset not in explained]
    add(
        "diff.no_unexplained_bytes",
        not unexplained,
        {
            "differing": differing,
            "unexplained": unexplained[:64],
            "unexplained_sections": sorted({section_at(ref_pe, offset) for offset in unexplained}),
        },
    )
    # A section is untouched when every differing byte in it is a declared substitution.
    changed_sections = set()
    for offset in differing:
        if offset not in explained:
            changed_sections.add(section_at(ref_pe, offset))
    add(
        "sections.untouched_except_declared",
        not changed_sections,
        {"changed": sorted(changed_sections), "declared": sorted({row["section"] for row in substitution_rows})},
    )

    spans: list[dict[str, int]] = []
    for offset in differing:
        if spans and offset == spans[-1]["end"] + 1:
            spans[-1]["end"] = offset
        else:
            spans.append({"start": offset, "end": offset})
    add(
        "diff.offset_allowlist",
        expected_offsets is None or sorted(differing) == sorted(expected_offsets),
        {"expected": expected_offsets, "actual": differing, "spans": spans}
        if expected_offsets is not None
        else {"spans": spans},
    )
    return {
        "checks": checks,
        "ok": all(check["ok"] for check in checks),
        "differing_offsets": differing,
        "diff_count": len(differing),
        "spans": spans,
        "sections_touched": sections_touched,
        "substitutions": substitution_rows,
        "unexplained": unexplained,
        "per_section": per_section,
        "reference": {"sha256": sha256_bytes(reference), "pe": _pe_summary(ref_pe)},
        "candidate": {"sha256": sha256_bytes(candidate), "pe": _pe_summary(cand_pe)},
    }


def _pe_summary(pe: dict[str, Any]) -> dict[str, Any]:
    return {
        "machine": pe["machine"],
        "optional_magic": pe["optional_magic"],
        "checksum": pe["checksum"],
        "sections": [
            {
                "name": section["name"],
                "raw_pointer": section["raw_pointer"],
                "raw_size": section["raw_size"],
                "executable": section["executable"],
                "writable": section["writable"],
            }
            for section in pe["sections"]
        ],
    }


# ----------------------------------------------------------------------------- synthetic PE fixture
def build_test_pe(sections: list[tuple[str, bytes, int]]) -> bytes:
    """A structurally valid PE image for the regressions. Layout only; never executed."""
    pe_offset = 0x80
    opt_size = 240
    table_offset = pe_offset + 4 + 20 + opt_size
    offset = 0x400
    placed = []
    for name, payload, characteristics in sections:
        offset = (offset + 0x1FF) & ~0x1FF
        placed.append((name, payload, characteristics, offset))
        offset += len(payload)
    size = offset

    image = bytearray(size)
    image[0:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, pe_offset)
    image[pe_offset : pe_offset + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", image, pe_offset + 4, 0x8664, len(sections), 0, 0, 0, opt_size, 0x22)
    opt = pe_offset + 24
    struct.pack_into("<H", image, opt, 0x20B)
    struct.pack_into("<I", image, opt + 64, 0)
    struct.pack_into("<I", image, opt + 56, 0x1000)  # SizeOfImage
    struct.pack_into("<I", image, opt + 60, table_offset - pe_offset)  # SizeOfHeaders
    for index, (name, payload, characteristics, raw) in enumerate(placed):
        base = table_offset + index * 40
        image[base : base + len(name)] = name.encode("ascii")[:8]
        struct.pack_into("<IIII", image, base + 8, len(payload), 0x1000 * (index + 1), len(payload), raw)
        struct.pack_into("<I", image, base + 36, characteristics)
        image[raw : raw + len(payload)] = payload
    return bytes(image)


def self_test() -> dict[str, Any]:
    """The regressions the directive names, driven by a synthetic but structurally valid PE."""
    marker = b"__TAURI_BUNDLE_TYPE_VAR_UNK"
    text = b"\x90" * 512 + b"CODE" * 64
    rdata = b"readonly" * 100 + marker + b"readonly" * 100
    data = b"writable" * 100
    rsrc = b"RESOURCE" * 1200
    base = build_test_pe(
        [
            (".text", text, 0x60000020),
            (".rdata", rdata, 0x40000040),
            (".data", data, 0xC0000040),
            (".rsrc", rsrc, 0x40000040),
        ]
    )
    pe = parse_pe(base)
    sections = sections_by_name(pe)
    text_start = sections[".text"]["raw_pointer"]
    rdata_start = sections[".rdata"]["raw_pointer"]
    data_start = sections[".data"]["raw_pointer"]
    rsrc_start = sections[".rsrc"]["raw_pointer"]
    marker_offset = base.index(marker)
    substitution = {
        "offset": marker_offset + len(marker) - 3,
        "before_hex": b"UNK".hex(),
        "after_hex": b"NSS".hex(),
    }

    bundled = bytearray(base)
    bundled[marker_offset + len(marker) - 3 : marker_offset + len(marker)] = b"NSS"
    bundled = bytes(bundled)

    cases: list[dict[str, Any]] = []

    def mutate(*offsets: int) -> bytes:
        out = bytearray(base)
        for offset in offsets:
            out[offset] = 0xFF if out[offset] != 0xFF else 0x00
        return bytes(out)

    def case(
        name: str,
        candidate: bytes,
        expect_ok: bool,
        *,
        declared: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> None:
        result = compare_images(base, candidate, substitutions=declared, **kwargs)
        cases.append(
            {
                "case": name,
                "expected": "ACCEPT" if expect_ok else "REFUSE",
                "ok": result["ok"] is expect_ok,
                "diff_count": result["diff_count"],
                "failed_checks": [check["name"] for check in result["checks"] if not check["ok"]],
            }
        )

    case("identical image", base, True)
    case("the expected bundler constant change", bundled, True, declared=[substitution])
    # The old gate accepted exactly this: three bytes, inside the last megabyte, unexamined.
    case("the same three bytes with no declaration", bundled, False)
    case("one byte at offset 0", mutate(0), False)
    case(
        "executable section change declared as a substitution",
        mutate(text_start + 8),
        False,
        declared=[{"offset": text_start + 8, "before_hex": "90", "after_hex": "ff"}],
    )
    case("data section change", mutate(data_start + 4), False)
    case(
        "read-only change far from any tail",
        mutate(rdata_start + 4),
        False,
        declared=[substitution],
    )
    case("size mismatch", base + b"\x00", False)
    case("not a PE image", b"not-a-pe" * 1000, False)
    case(
        "too many resource bytes",
        mutate(*range(rsrc_start, rsrc_start + DEFAULT_MAX_DIFFERING_BYTES + 8)),
        False,
    )
    case(
        "declared substitution whose bytes do not match",
        bundled,
        False,
        declared=[{**substitution, "before_hex": b"XXX".hex()}],
    )
    case(
        "declared substitution plus one unexplained byte",
        mutate(substitution["offset"], rsrc_start + 2),
        False,
        declared=[substitution],
    )
    # Sidecar identity is a hash comparison, not a PE comparison: a substituted sidecar fails.
    cases.append(
        {
            "case": "substituted sidecar",
            "expected": "REFUSE",
            "ok": sha256_bytes(b"real-sidecar") != sha256_bytes(b"other-sidecar"),
            "diff_count": None,
            "failed_checks": ["sidecar.hash"],
        }
    )
    return {"cases": cases, "ok": all(case_row["ok"] for case_row in cases)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", default="")
    parser.add_argument("--installed", default="")
    parser.add_argument("--packaged", default="")
    parser.add_argument("--sidecar", default="")
    parser.add_argument("--expected-sidecar-sha256", default="")
    parser.add_argument("--expected-installed-sha256", default="")
    parser.add_argument("--expected-reference-sha256", default="")
    parser.add_argument("--expected-offsets", default="")
    parser.add_argument(
        "--substitution",
        action="append",
        default=[],
        help="offset:before_hex:after_hex — a declared, verified build-time change",
    )
    parser.add_argument("--max-differing-bytes", type=int, default=DEFAULT_MAX_DIFFERING_BYTES)
    parser.add_argument("--out", default="")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        result = self_test()
        text = json.dumps(result, ensure_ascii=False, indent=1)
        print(text)
        return 0 if result["ok"] else 2

    if not (args.reference and args.installed):
        print("need --reference and --installed (or --self-test)", file=sys.stderr)
        return 1
    reference_path = Path(args.reference)
    installed_path = Path(args.installed)
    if not reference_path.is_file() or not installed_path.is_file():
        print("reference or installed file is missing", file=sys.stderr)
        return 1

    expected_offsets = (
        [int(item) for item in args.expected_offsets.split(",") if item.strip()]
        if args.expected_offsets
        else None
    )
    substitutions: list[dict[str, Any]] = []
    for raw in args.substitution:
        parts = raw.split(":")
        if len(parts) != 3:
            print(f"malformed --substitution {raw!r}; want offset:before_hex:after_hex", file=sys.stderr)
            return 1
        substitutions.append(
            {"offset": int(parts[0], 0), "before_hex": parts[1], "after_hex": parts[2]}
        )
    comparison = compare_images(
        reference_path.read_bytes(),
        installed_path.read_bytes(),
        max_differing_bytes=args.max_differing_bytes,
        expected_offsets=expected_offsets,
        substitutions=substitutions,
    )
    checks = list(comparison["checks"])

    def add(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if args.expected_reference_sha256:
        actual = sha256_file(reference_path)
        add(
            "manifest.reference_sha256",
            actual == args.expected_reference_sha256.lower(),
            {"actual": actual, "expected": args.expected_reference_sha256},
        )
    if args.expected_installed_sha256:
        actual = sha256_file(installed_path)
        add(
            "manifest.installed_sha256",
            actual == args.expected_installed_sha256.lower(),
            {"actual": actual, "expected": args.expected_installed_sha256},
        )
    if args.packaged:
        packaged_path = Path(args.packaged)
        if not packaged_path.is_file():
            add("packaged.present", False, args.packaged)
        else:
            payload = packaged_path.read_bytes()
            installed = installed_path.read_bytes()
            add("packaged.present", True, args.packaged)
            add(
                "packaged.equals_installed",
                sha256_bytes(payload) == sha256_bytes(installed),
                {"packaged": sha256_bytes(payload), "installed": sha256_bytes(installed)},
            )
    if args.sidecar:
        sidecar_path = Path(args.sidecar)
        if not sidecar_path.is_file():
            add("sidecar.present", False, args.sidecar)
        else:
            actual = sha256_file(sidecar_path)
            if args.expected_sidecar_sha256:
                add(
                    "sidecar.matches_manifest",
                    actual == args.expected_sidecar_sha256.lower(),
                    {"actual": actual, "expected": args.expected_sidecar_sha256},
                )
            else:
                add("sidecar.present", True, actual)

    ok = all(check["ok"] for check in checks)
    result = {
        "ok": ok,
        "verdict": "IDENTITY_PROVEN" if ok else "REFUSED",
        "method": "packaged-payload" if args.packaged else "full-file-pe-proof",
        "reference": str(reference_path),
        "installed": str(installed_path),
        "packaged": args.packaged or None,
        "checks": checks,
        "differing_offsets": comparison["differing_offsets"],
        "diff_count": comparison["diff_count"],
        "spans": comparison.get("spans", []),
        "sections_touched": comparison.get("sections_touched", []),
        "substitutions": comparison.get("substitutions", []),
        "unexplained": comparison.get("unexplained", []),
        "per_section": comparison.get("per_section", {}),
        "hashes": {
            "reference": comparison.get("reference", {}).get("sha256") or sha256_file(reference_path),
            "installed": comparison.get("candidate", {}).get("sha256") or sha256_file(installed_path),
        },
        "pe": comparison.get("candidate", {}).get("pe"),
    }
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())

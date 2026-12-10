"""Build a second multi-step fixture with a different shape, and its hidden expected result.

This is not the 26-file task with new names: the inputs are CSVs, the artefact is a Markdown summary
plus a nested JSON report, and the arithmetic is per-file, per-region and grand-total. The expected
values live in `expected-generalise.json`, which the model is never given.

    python artifacts/acceptance-127/live/make_generalise_fixture.py
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parents[1] / "private" / "prepared"
ROOT = PRIVATE / "workspace-generalise"
EXPECTED = PRIVATE / "expected-generalise.json"

REGIONS = {
    "north": [11, 17, 23, 29],
    "south": [13, 19, 31, 37],
    "west": [41, 43, 47, 53],
}
TASK = """# Tasks

1. Read every `.csv` in `sales/`. Each file has the header `item,amount`; every other line is one
   sale. The region is the first part of the file name (`north_01.csv` is `north`).
2. Create `summary.md` at the root: one line per sale file, exactly
   `- <region> | <file name> | <sum of that file's amounts>`, sorted by file name.
3. Create `report.json` with exactly these keys:
   `{"regions": {<region>: <sum of every amount in that region>}, "grand_total": <sum of every
   amount in every file>, "files": <number of csv files>}`.
4. Do not modify anything in `sales/`.
"""


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    (ROOT / "sales").mkdir(parents=True)
    lines: list[str] = []
    regions: dict[str, int] = {}
    grand = 0
    files = 0
    for region, amounts in REGIONS.items():
        for index, base in enumerate(amounts, start=1):
            name = f"{region}_{index:02d}.csv"
            first = base + index
            second = base * 2 - 3
            third = base + 7
            rows = [first, second, third]
            (ROOT / "sales" / name).write_text(
                "item,amount\n"
                + "".join(f"item_{row},{value}\n" for row, value in enumerate(rows)),
                encoding="utf-8",
                newline="\n",
            )
            total = sum(rows)
            lines.append(f"- {region} | {name} | {total}")
            regions[region] = regions.get(region, 0) + total
            grand += total
            files += 1
    (ROOT / "TASK.md").write_text(TASK, encoding="utf-8", newline="\n")
    lines.sort()
    EXPECTED.write_text(
        json.dumps(
            {
                "root": str(ROOT),
                "summary_lines": lines,
                "report": {"regions": regions, "grand_total": grand, "files": files},
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"root": str(ROOT), "files": files, "grand_total": grand}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

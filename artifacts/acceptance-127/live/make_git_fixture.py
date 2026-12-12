"""Create a small git project with real failing tests for a live coding task."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(r"C:\Users\Volkr\CanallaLive\git-project")

FILES = {
    "app/__init__.py": "",
    "app/stats.py": '''def mean(values):\n    return sum(values) // len(values)\n\n\ndef median(values):\n    ordered = sorted(values)\n    return ordered[len(ordered) // 2]\n''',
    "app/text.py": '''def slugify(text):\n    return text.replace(" ", "-")\n''',
    "app/ranges.py": '''def merge_ranges(ranges):\n    return sorted(ranges)\n''',
    "app/inventory.py": '''def total_value(items):\n    return sum(item["price"] for item in items)\n''',
    "tests/test_stats.py": '''from app.stats import mean, median\n\n\ndef test_mean_keeps_fractional_part():\n    assert mean([1, 2, 3, 4]) == 2.5\n\n\ndef test_median_even_count_averages_the_middle():\n    assert median([1, 2, 3, 4]) == 2.5\n    assert median([10, 2, 8, 4]) == 6\n''',
    "tests/test_text.py": '''from app.text import slugify\n\n\ndef test_slugify_lowercases():\n    assert slugify("Hello World") == "hello-world"\n\n\ndef test_slugify_collapses_runs_and_drops_punctuation():\n    assert slugify("A  B/C!") == "a-b-c"\n    assert slugify("  edge  ") == "edge"\n''',
    "tests/test_ranges.py": '''from app.ranges import merge_ranges\n\n\ndef test_overlapping_ranges_merge():\n    assert merge_ranges([(1, 3), (2, 4)]) == [(1, 4)]\n\n\ndef test_adjacent_ranges_merge():\n    assert merge_ranges([(1, 2), (3, 4)]) == [(1, 4)]\n\n\ndef test_disjoint_ranges_stay_separate():\n    assert merge_ranges([(1, 2), (5, 6)]) == [(1, 2), (5, 6)]\n''',
    "tests/test_inventory.py": '''from app.inventory import total_value\n\n\ndef test_quantity_is_multiplied():\n    items = [{"price": 2.5, "qty": 4}, {"price": 10, "qty": 1}]\n    assert total_value(items) == 20\n\n\ndef test_empty_inventory():\n    assert total_value([]) == 0\n''',
}


def main() -> int:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    for name, body in FILES.items():
        path = ROOT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=ROOT, check=True)
    subprocess.run(["git", "add", "-A"], cwd=ROOT, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Canalla", "-c", "user.email=canalla@example.test", "commit", "-qm", "baseline"],
        cwd=ROOT,
        check=True,
    )
    print(ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

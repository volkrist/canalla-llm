"""Copy the owner's site source into the isolated staging workspace for a read-only audit."""

from __future__ import annotations

import shutil
from pathlib import Path

SOURCE = Path(r"C:\Users\Volkr\Desktop\12testers смежные фаилы\12testers")
STAGE = Path(r"C:\Users\Volkr\AppData\Local\Temp\canalla-127-stage\workspace\site-src")
SKIP = {"node_modules", ".git", ".next", "dist", "build", "__pycache__", ".venv", "venv"}
INCLUDE = (
    "backend",
    "frontend",
    "deploy",
    "ecosystem.config.js",
    "package.json",
    "package-lock.json",
    "README_DEPLOY.md",
    "AGENTS.md",
    "deploy.sh",
    "predeploy.sh",
    "run.sh",
    "run-backend.sh",
    "run-frontend.sh",
)


def main() -> int:
    if not SOURCE.is_dir():
        raise SystemExit(f"source missing: {SOURCE}")
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    copied = 0
    for name in INCLUDE:
        source = SOURCE / name
        if not source.exists():
            continue
        target = STAGE / name
        if source.is_dir():
            shutil.copytree(
                source,
                target,
                ignore=shutil.ignore_patterns(*SKIP),
                dirs_exist_ok=True,
            )
        else:
            shutil.copy2(source, target)
        copied += 1
    files = sum(1 for path in STAGE.rglob("*") if path.is_file())
    print(f"copied={copied} files={files} into {STAGE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

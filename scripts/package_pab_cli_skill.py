#!/usr/bin/env python3
"""Build a publishable pab-cli Skill bundle with a pinned package manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_SOURCE = PROJECT_ROOT / "skills" / "pab-cli-install"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def infer_version(wheel: Path) -> str:
    match = re.match(r"pab_cli-(?P<version>[^-]+)-", wheel.name)
    if not match:
        raise SystemExit(f"cannot infer version from wheel name: {wheel.name}")
    return match.group("version")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--package-url", required=True)
    parser.add_argument("--version")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "dist")
    args = parser.parse_args()
    wheel = args.wheel.expanduser().resolve()
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise SystemExit(f"wheel not found: {wheel}")
    version = args.version or infer_version(wheel)
    digest = file_sha256(wheel)
    output_dir = args.output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"pab-cli-install-skill-{version}.zip"
    with tempfile.TemporaryDirectory(prefix="pab-cli-skill-") as temporary:
        staged = Path(temporary) / "pab-cli-install"
        shutil.copytree(
            SKILL_SOURCE,
            staged,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
        )
        manifest_path = staged / "references" / "release.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.update(
            {
                "version": version,
                "package_url": args.package_url,
                "sha256": digest,
            }
        )
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(staged.rglob("*")):
                if path.is_file():
                    bundle.write(path, Path("pab-cli-install") / path.relative_to(staged))
    print(
        json.dumps(
            {
                "ok": True,
                "skill_bundle": str(archive),
                "package_url": args.package_url,
                "package_sha256": digest,
                "version": version,
                "upload_order": ["wheel", "skill_bundle"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Download, verify, install, and smoke-test a published pab-cli wheel."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import venv
from pathlib import Path


def fail(code: str, message: str, **details: object) -> None:
    print(
        json.dumps(
            {"ok": False, "error": {"code": code, "message": message, "details": details}},
            ensure_ascii=False,
        )
    )
    raise SystemExit(1)


def choose_python() -> str:
    candidates = []
    configured = os.environ.get("PAB_CLI_PYTHON")
    if configured:
        candidates.append(configured)
    candidates.extend(["python3.12", "python3"])
    for candidate in candidates:
        path = shutil.which(candidate) or candidate
        try:
            result = subprocess.run(
                [
                    path,
                    "-c",
                    "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
        except (OSError, subprocess.CalledProcessError):
            continue
        if result.stdout.strip() == "3.12":
            return path
    fail("PYTHON_VERSION_UNSUPPORTED", "需要 Python 3.12；可通过 PAB_CLI_PYTHON 指定解释器")


def load_release(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(
            "RELEASE_MANIFEST_INVALID", "无法读取 release manifest", path=str(path), reason=str(exc)
        )
    required = ("version", "package_url", "sha256")
    missing = [
        key for key in required if not data.get(key) or str(data[key]).startswith("REPLACE_")
    ]
    if missing:
        fail("RELEASE_MANIFEST_INCOMPLETE", "release manifest 仍包含占位符", fields=missing)
    if len(str(data["sha256"])) != 64:
        fail("RELEASE_MANIFEST_INVALID", "sha256 必须是 64 位十六进制字符串")
    return data


def download(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "pab-cli-installer/1"})
    try:
        with (
            urllib.request.urlopen(request, timeout=60) as response,
            destination.open("wb") as output,
        ):
            shutil.copyfileobj(response, output)
    except Exception as exc:
        fail("PACKAGE_DOWNLOAD_FAILED", "无法下载安装包", url=url, reason=str(exc))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run_health(executable: Path, db_path: Path) -> dict:
    result = subprocess.run(
        [str(executable), "--db", str(db_path), "health"],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        fail(
            "CLI_SMOKE_TEST_FAILED",
            "pab-cli 没有返回有效 JSON",
            stdout=result.stdout,
            stderr=result.stderr,
        )
    if result.returncode != 0:
        fail("CLI_SMOKE_TEST_FAILED", "pab-cli health 失败", response=payload)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Install pab-cli from a verified wheel")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--release-file", type=Path)
    source.add_argument("--package-path", type=Path)
    parser.add_argument("--package-url")
    parser.add_argument("--sha256")
    parser.add_argument("--install-dir", type=Path, default=Path.home() / ".local/share/pab-cli")
    parser.add_argument("--db-path", type=Path)
    parser.add_argument("--mcp-config-out", type=Path)
    args = parser.parse_args()

    release = load_release(args.release_file) if args.release_file else {}
    package_url = args.package_url or release.get("package_url")
    expected_hash = (args.sha256 or release.get("sha256") or "").lower()
    if not args.package_path and (not package_url or len(expected_hash) != 64):
        fail("RELEASE_ARGUMENTS_INCOMPLETE", "URL 安装需要 package_url 和 64 位 sha256")
    python = choose_python()
    install_dir = args.install_dir.expanduser().resolve()
    install_dir.mkdir(parents=True, exist_ok=True)
    package_path = args.package_path.expanduser().resolve() if args.package_path else None
    with tempfile.TemporaryDirectory(prefix="pab-cli-install-") as temporary:
        downloaded = (
            Path(temporary) / f"pab_cli-{release.get('version', 'download')}-py3-none-any.whl"
        )
        if package_path is None:
            download(str(package_url), downloaded)
            package_path = downloaded
        if not package_path.is_file():
            fail("PACKAGE_NOT_FOUND", "找不到 wheel 文件", path=str(package_path))
        actual_hash = sha256(package_path)
        if expected_hash and actual_hash != expected_hash:
            fail(
                "PACKAGE_HASH_MISMATCH",
                "安装包 SHA-256 校验失败",
                expected=expected_hash,
                actual=actual_hash,
            )
        venv_dir = install_dir / "venv"
        venv.EnvBuilder(with_pip=True, clear=False).create(venv_dir)
        executable = venv_dir / ("Scripts/pab-cli.exe" if os.name == "nt" else "bin/pab-cli")
        pip = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        result = subprocess.run(
            [
                str(pip),
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--upgrade",
                str(package_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            fail("PACKAGE_INSTALL_FAILED", "wheel 安装失败", stderr=result.stderr[-4000:])
    db_path = (args.db_path or install_dir / "data/pab-cli.sqlite3").expanduser().resolve()
    config_path = (args.mcp_config_out or install_dir / "mcp-config.json").expanduser().resolve()
    health = run_health(executable, db_path)
    if not health.get("ok"):
        fail("CLI_SMOKE_TEST_FAILED", "安装后 health 未通过", response=health)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config = {"command": str(executable), "args": ["--db", str(db_path), "mcp", "serve"]}
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "ok": True,
                "version": release.get("version"),
                "package_sha256": actual_hash,
                "python": python,
                "executable": str(executable),
                "database": str(db_path),
                "mcp_config": str(config_path),
                "health": health,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

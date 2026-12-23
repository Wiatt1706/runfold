"""Sync release version metadata for the selected track (desktop / mobile / all)."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _replace(path: str, pattern: str, replacement: str, *, count: int = 0) -> None:
    target = ROOT / path
    if not target.is_file():
        raise SystemExit(f"Missing version file: {path}")
    raw = target.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    updated, hits = re.subn(pattern, replacement, text, count=count, flags=re.MULTILINE)
    if hits == 0:
        raise SystemExit(f"Version pattern not found in {path}: {pattern}")
    if updated == text and not target.name.endswith(".iss"):
        return
    encoded = updated.encode("utf-8")
    if bom or target.suffix == ".iss":
        encoded = b"\xef\xbb\xbf" + encoded.lstrip(b"\xef\xbb\xbf")
    target.write_bytes(encoded)
    print(f"  Updated version in {path}")


def sync(version: str, target: str) -> None:
    comma = version.replace(".", ",") + ",0"
    if target in ("desktop", "all"):
        _replace("backend/app/config.py", r'^(APP_VERSION\s*=\s*)"[^"]+"', rf'\1"{version}"')
        _replace("frontend/src/constants/release.ts", r"^(export const APP_VERSION\s*=\s*)'[^']+'", rf"\1'{version}'")
        _replace("frontend/package.json", r'("version"\s*:\s*)"[^"]+"', rf'\1"{version}"', count=1)
        _replace("packaging/AutoForgeSetup.iss", r'(#define MyAppVersion\s*)"[^"]+"', rf'\1"{version}"')
        _replace("packaging/version_info.txt", r"filevers=\([^)]+\)", f"filevers=({comma})")
        _replace("packaging/version_info.txt", r"prodvers=\([^)]+\)", f"prodvers=({comma})")
        _replace("packaging/version_info.txt", r"(StringStruct\('FileVersion',\s*)'[^']+'", rf"\1'{version}.0'")
        _replace("packaging/version_info.txt", r"(StringStruct\('ProductVersion',\s*)'[^']+'", rf"\1'{version}'")
    if target in ("mobile", "all"):
        _replace("mobile-app/package.json", r'("version"\s*:\s*)"[^"]+"', rf'\1"{version}"', count=1)
        _replace("frontend/src/constants/release.ts", r"^(export const MOBILE_APP_VERSION\s*=\s*)'[^']+'", rf"\1'{version}'")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=("desktop", "mobile", "all"), required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    version = args.version.strip().lstrip("vV")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"Invalid version: {args.version}")
    sync(version, args.target)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Refresh the uv pin in install.sh (`just bump-uv`), or check that the pin still holds (`--check`).

The pin is a uv version and the SHA-256 of astral's installer for that version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[1] / "install.sh"
PYPI = "https://pypi.org/pypi/uv/json"
INSTALLER = "https://astral.sh/uv/{version}/install.sh"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "curl/8.0 hage-bump-uv"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def installer_sha256(version: str) -> str:
    return hashlib.sha256(fetch(INSTALLER.format(version=version))).hexdigest()


def pin(text: str) -> tuple[str, str]:
    version = re.search(r'^UV_VERSION="([^"]+)"$', text, flags=re.M)
    digest = re.search(r'^UV_INSTALLER_SHA256="([0-9a-f]{64})"$', text, flags=re.M)
    if version is None or digest is None:
        raise SystemExit(f"{INSTALL}: no UV_VERSION or UV_INSTALLER_SHA256 line")
    return version.group(1), digest.group(1)


def set_constant(text: str, name: str, value: str) -> str:
    text, count = re.subn(rf'^{name}=".*"$', f'{name}="{value}"', text, flags=re.M)
    if count != 1:
        raise SystemExit(f"{INSTALL}: expected one {name} line, found {count}")
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", help="the uv version to pin (default: the newest on PyPI)")
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail unless the pinned installer still has the pinned SHA-256",
    )
    args = parser.parse_args(argv)

    text = INSTALL.read_text()
    if args.check:
        version, digest = pin(text)
        served = installer_sha256(version)
        if served != digest:
            print(f"uv {version} installer serves SHA-256 {served}, not {digest}", file=sys.stderr)
            return 1
        print(f"uv {version} installer SHA-256 matches")
        return 0

    version = args.version or json.loads(fetch(PYPI))["info"]["version"]
    digest = installer_sha256(version)
    text = set_constant(text, "UV_VERSION", version)
    text = set_constant(text, "UV_INSTALLER_SHA256", digest)
    INSTALL.write_text(text)
    print(f"pinned uv {version} (installer SHA-256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

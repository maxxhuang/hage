"""The install channel of this copy of hage: release, source, or unmanaged.

A release comes from PyPI; a source is a git checkout installed with `--editable`; any other
copy is unmanaged. uv writes the receipt of a `uv tool install` into the tool's environment.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Literal

GIT_TIMEOUT = 5.0
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0"}


@dataclass(frozen=True)
class InstallChannel:
    channel: Literal["release", "source", "unmanaged"]
    version: str
    checkout: Path | None = None
    branch: str | None = None
    commit: str | None = None
    dirty: bool = False

    def label(self) -> str:
        if self.channel != "source":
            return self.channel
        parts = ["source"]
        if self.commit:
            parts.append(f"{self.branch or 'detached'}@{self.commit}")
        if self.dirty:
            parts.append("dirty")
        return ", ".join(parts)

    def describe(self, version: str) -> str:
        return f"{version} ({self.label()})"


def install_channel() -> InstallChannel:
    dist = metadata.distribution("hage")
    return classify(Path(sys.prefix), dist.version, _direct_url(dist))


def classify(prefix: Path, version: str, direct_url: dict[str, Any] | None) -> InstallChannel:
    receipt = read_receipt(prefix)
    if receipt is None:
        return InstallChannel("unmanaged", version)
    if direct_url is None:
        return InstallChannel("release", version)
    checkout = _editable_path(receipt)
    if checkout is None or not direct_url.get("dir_info", {}).get("editable"):
        return InstallChannel("unmanaged", version)
    return _source(checkout, version)


def read_receipt(prefix: Path | None = None) -> dict[str, Any] | None:
    """The uv receipt in the tool's environment, `sys.prefix` by default; None when there is none."""
    try:
        with ((prefix or Path(sys.prefix)) / "uv-receipt.toml").open("rb") as receipt:
            return tomllib.load(receipt)
    except OSError, tomllib.TOMLDecodeError:
        return None


def _editable_path(receipt: dict[str, Any]) -> Path | None:
    for requirement in receipt.get("tool", {}).get("requirements", []):
        if requirement.get("name") == "hage" and isinstance(requirement.get("editable"), str):
            return Path(requirement["editable"])
    return None


def _direct_url(dist: metadata.Distribution) -> dict[str, Any] | None:
    text = dist.read_text("direct_url.json")
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return {}


def _source(checkout: Path, version: str) -> InstallChannel:
    commit = git_out(checkout, "rev-parse", "--short", "HEAD")
    if commit is None:
        return InstallChannel("source", version, checkout=checkout)
    branch = git_out(checkout, "rev-parse", "--abbrev-ref", "HEAD")
    dirty = bool(git_out(checkout, "status", "--porcelain", "--untracked-files=no"))
    return InstallChannel(
        "source",
        version,
        checkout=checkout,
        branch=None if branch in (None, "HEAD") else branch,
        commit=commit,
        dirty=dirty,
    )


def pull_skip(channel: InstallChannel) -> str | None:
    """Why `hage update` does not pull this checkout, or None when it can pull it."""
    if channel.channel != "source":
        return None
    if channel.branch != "main":
        return f"the checkout is on {channel.branch or 'no branch'}, not main"
    if channel.dirty:
        return "the checkout has tracked changes"
    return None


def git(
    checkout: Path | str, *args: str, timeout: float = GIT_TIMEOUT
) -> subprocess.CompletedProcess[str] | None:
    """`git -C checkout args`, with no prompt and no input. None when git cannot run or ends
    in time."""
    try:
        return subprocess.run(
            ["git", "-C", str(checkout), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={**os.environ, **GIT_ENV},
            timeout=timeout,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None


def git_out(checkout: Path | str, *args: str) -> str | None:
    """The output of a git command that succeeds, stripped; None when it fails."""
    done = git(checkout, *args)
    return done.stdout.strip() if done is not None and done.returncode == 0 else None

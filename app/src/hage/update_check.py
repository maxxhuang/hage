"""The update notice: whether a newer hage is out for this install channel (#692).

The daemon checks at start and then once a day, and writes the result to `update-check.json` in
the hage home. The CLI, hage web and `hage doctor` read that file and make no network call.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from . import install, version_check
from .jsonfile import read_object, write_atomic
from .paths import Paths

ENV = "HAGE_NO_UPDATE_CHECK"
SETTING = "updateCheck"
PYPI_URL = "https://pypi.org/pypi/hage/json"
RELEASE_NOTES = "https://github.com/maxxhuang/hage/releases/tag/v{}"
HOUR = 3600.0
DAY = 24 * HOUR
PYPI_LIMIT = 10.0
GIT_LIMIT = 120.0


def off_reason(paths: Paths) -> str | None:
    """Why the check does not run, or None while it is on."""
    if os.environ.get(ENV) == "1":
        return f"{ENV}=1 is set"
    if not setting_on(paths):
        return "the update check is off in Settings"
    return None


def setting_on(paths: Paths) -> bool:
    return read_object(paths.settings).get(SETTING) is not False


def load(paths: Paths) -> dict[str, Any] | None:
    try:
        stored = json.loads(paths.update_check.read_text())
    except OSError, ValueError:
        return None
    return stored if isinstance(stored, dict) else None


def _save(paths: Paths, record: dict[str, Any]) -> None:
    write_atomic(paths.update_check, record)


def _newer(version: str, than: str) -> bool:
    mine, theirs = version_check.exact_numbers(version), version_check.exact_numbers(than)
    return mine is not None and theirs is not None and mine > theirs


def _source_text(record: dict[str, Any]) -> str:
    behind = record["behind"]
    label = f"{record.get('branch') or 'detached'}@{record.get('commit')}"
    if record.get("dirty"):
        label += ", dirty"
    unit = "commit" if behind == 1 else "commits"
    says = f"origin/main is {behind} {unit} ahead of your checkout ({label})."
    why = []
    if record.get("branch") != "main":
        why.append("the checkout is not on main")
    if record.get("dirty"):
        why.append("the tree has tracked changes")
    if why:
        return f"{says} hage update will not pull: {' and '.join(why)}."
    return f"{says} Run: hage update"


def what_is_new(record: dict[str, Any] | None, installed: str) -> dict[str, str] | None:
    """What a successful check of this install says is new, or None when nothing is."""
    if not record or record.get("error"):
        return None
    if record.get("channel") == "release":
        latest = record.get("latest")
        if not latest or not _newer(latest, installed):
            return None
        return {
            "text": f"hage {latest} is available (installed {installed}). Run: hage update",
            "fingerprint": latest,
            "url": RELEASE_NOTES.format(latest),
        }
    if record.get("channel") == "source" and record.get("behind"):
        return {
            "text": _source_text(record),
            "fingerprint": record.get("latestCommit") or str(record["behind"]),
        }
    return None


def notice(paths: Paths) -> dict[str, str] | None:
    """The update notice the CLI and hage web show: `text`, the `fingerprint` a dismissal holds,
    and a `url` for a release. None when the check is off, or a version mismatch is shown."""
    if off_reason(paths) or version_check.mismatch(version_check.RUNNING, version_check.LOADED_AT):
        return None
    return what_is_new(load(paths), version_check.installed())


def cli_line(
    paths: Paths, found: dict[str, str], *, tty: bool, as_json: bool, in_session: bool
) -> str | None:
    """The one stderr line for a person at a terminal, at most once in a day; else None."""
    if not tty or as_json or in_session:
        return None
    last = (load(paths) or {}).get("notifiedAt")
    if last is not None and time.time() - last < DAY:
        return None
    return found["text"]


def mark_cli_shown(paths: Paths) -> None:
    _save(paths, {**(load(paths) or {}), "notifiedAt": time.time()})


def latest_release(fetch: Callable[[str], bytes] | None = None) -> str | None:
    """The newest release on PyPI: no pre-release and no version whose every file is yanked."""
    body = (fetch or _fetch)(PYPI_URL)
    releases = json.loads(body).get("releases") or {}
    best: tuple[tuple[int, ...], str] | None = None
    for version, files in releases.items():
        numbers = version_check.exact_numbers(version)
        if numbers is None or not files or all(f.get("yanked") for f in files):
            continue
        if best is None or numbers > best[0]:
            best = (numbers, version)
    return best[1] if best else None


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": f"hage/{version_check.installed()}"},
    )
    with urllib.request.urlopen(request, timeout=PYPI_LIMIT) as response:
        return response.read()


async def _git(checkout: str, *args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-C",
        checkout,
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, **install.GIT_ENV},
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), GIT_LIMIT)
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        lines = err.decode(errors="replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"git {args[0]} failed")
    return out.decode().strip()


async def _check(paths: Paths) -> dict[str, Any]:
    channel = await asyncio.to_thread(install.install_channel)
    record: dict[str, Any] = {
        "checkedAt": time.time(),
        "channel": channel.channel,
        "installed": version_check.installed(),
    }
    if channel.channel == "release":
        record["latest"] = await asyncio.to_thread(latest_release)
    elif channel.channel == "source" and channel.checkout is not None:
        checkout = str(channel.checkout)
        await _git(checkout, "fetch", "--quiet", "origin", "main")
        record |= {
            "branch": channel.branch,
            "commit": channel.commit,
            "dirty": channel.dirty,
            "behind": int(await _git(checkout, "rev-list", "--count", "HEAD..origin/main")),
            "latestCommit": await _git(checkout, "rev-parse", "--short", "origin/main"),
        }
    return record


async def run_check(paths: Paths) -> dict[str, Any]:
    """One check, saved. A failed one is saved as its error and shows no notice. The time the
    CLI last showed the notice stays, so a restart of the daemon does not show it again."""
    try:
        record = await _check(paths)
    except Exception as exc:  # noqa: BLE001 - recorded, never raised into the daemon
        record = {
            "checkedAt": time.time(),
            "installed": version_check.installed(),
            "error": str(exc) or type(exc).__name__,
        }
    if (notified := (load(paths) or {}).get("notifiedAt")) is not None:
        record["notifiedAt"] = notified
    _save(paths, record)
    return record


async def watch(paths: Paths) -> None:
    """Checks at the daemon's start, then once a day, while the check is on."""
    first = True
    while True:
        if off_reason(paths) is None and (first or _due(paths)):
            first = False
            await run_check(paths)
        await asyncio.sleep(HOUR)


def _due(paths: Paths) -> bool:
    checked = (load(paths) or {}).get("checkedAt")
    return checked is None or time.time() - checked >= DAY

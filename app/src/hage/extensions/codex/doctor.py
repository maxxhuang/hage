"""codex's format probes for `hage doctor` (#965, `docs/research/agent-format-markers.md`).

Measured on codex-cli 0.172.0, 2026-12-19. None of these stops a reader: a mismatch is a
warning, and hage reads on.
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

from hage.agent_api import PROBE_TIMEOUT, Found, format_marker

from . import hook as codex_hook
from .session import pages

# The rollout's `session_meta.payload.history_mode` (codex rewrites old rollouts to it).
HISTORY_MODE = "paginated"
# The last line of `session_index.jsonl`: these keys are read, the third is what codex writes.
INDEX_KEYS = ("id", "thread_name")
INDEX_TESTED = "id, thread_name, updated_at"


def rollout_found(home: str) -> Found:
    newest = max(
        glob.glob(os.path.join(glob.escape(home), "sessions", "*", "*", "*", "rollout-*.jsonl")),
        default=None,
    )
    if newest is None:
        return Found("ok", os.path.join(home, "sessions"), "no file yet")
    meta = _first_record(newest)
    payload = meta.get("payload") if meta.get("type") == "session_meta" else None
    payload = payload if isinstance(payload, dict) else {}
    mode = payload.get("history_mode")
    found = format_marker(
        f"history_mode in {newest}",
        mode if isinstance(mode, str) else None,
        HISTORY_MODE,
        mode == HISTORY_MODE,
    )
    version = payload.get("cli_version")
    if found.state == "ok" or not isinstance(version, str):
        return found
    return replace(found, reason=f"{found.reason}; its cli_version is {version}")


def index_found(path: str) -> Found:
    if not os.path.isfile(path):
        return Found("missing", path)
    entry = _last_entry(path)
    keys = sorted(entry) if isinstance(entry, dict) else None
    matches = keys is not None and all(k in keys for k in INDEX_KEYS)
    shown = None if keys is None else ", ".join(keys)
    return format_marker(path, shown, INDEX_TESTED, matches)


def hook_found(home: Path, command: list[str]) -> Found:
    state = codex_hook.state(home)
    looked_for = f"hage's entry in {state['settings']}"
    installed = f"installed in {state['settings']}"
    if not state["installed"]:
        return Found("missing", looked_for, f"no hage entry in {state['settings']}")
    if not state["shimPresent"]:
        return Found(
            "broken", looked_for, installed, reason=f"the hook file {state['shim']} is missing"
        )
    if state["unreadable"]:
        return Found("broken", looked_for, installed, reason=state["unreadable"])
    answer, why = _codex_trust(command)
    if answer is None:
        if state["problem"]:
            reason = f"{state['problem']} (codex did not answer hooks/list: {why})"
            return Found("unknown", looked_for, installed, reason=reason)
        return Found("ok", looked_for, installed)
    bad = [
        f"{event} ({answer.get(key, 'not listed')})"
        for event, key in codex_hook.entry_keys(home).items()
        if answer.get(key) != "trusted"
    ]
    if not bad:
        return Found("ok", looked_for, installed)
    return Found(
        "unknown",
        looked_for,
        installed,
        reason=f"codex does not trust hage's {', '.join(bad)} entry;"
        " run `hage hook install --agent codex` again",
    )


def _codex_trust(command: list[str]) -> tuple[dict[str, str] | None, str]:
    """codex's `trustStatus` by trust key, from `hooks/list` on a short app-server. None, with
    why, when codex is not on PATH or does not answer in PROBE_TIMEOUT."""
    if shutil.which(command[0]) is None:
        return None, f"{command[0]} is not on PATH"
    cwd = os.path.expanduser("~")
    try:
        entries = asyncio.run(
            asyncio.wait_for(
                pages([*command, "app-server"], cwd, "hooks/list", {"cwds": [cwd]}),
                PROBE_TIMEOUT,
            )
        )
    except TimeoutError:
        return None, f"no answer in {PROBE_TIMEOUT:g} s"
    except Exception as exc:
        return None, str(exc) or type(exc).__name__
    return {
        hook["key"]: hook.get("trustStatus")
        for entry in entries
        for hook in entry.get("hooks") or []
        if isinstance(hook, dict) and isinstance(hook.get("key"), str)
    }, ""


def _first_record(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            record = json.loads(fh.readline())
    except OSError, ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def _last_entry(path: str) -> Any:
    """The last non-empty line of a JSONL file, read from its end."""
    try:
        with open(path, "rb") as fh:
            end = fh.seek(0, os.SEEK_END)
            size = 1 << 16
            while True:
                start = max(0, end - size)
                fh.seek(start)
                lines = [line for line in fh.read(end - start).splitlines() if line.strip()]
                if start == 0 or len(lines) > 1:
                    break
                size *= 2
    except OSError:
        return None
    if not lines:
        return None
    try:
        return json.loads(lines[-1])
    except ValueError:
        return None

"""Card G's + chips that need the daemon, pushed as row fields `ext.session-node.*`.

- **files** `{count, last}`: the files the session wrote, from the message feed (each `tool`
  message with the `write` effect). The paths are kept in `hage.state` under `files:<id>`.
- **pr** `{number, state, draft, ci, url}`: the pull request of the branch checked out in the
  session's folder, from `gh pr view`. Only while the `pr` setting is on, only for live and
  recent sessions, and cached for minutes: each call goes to GitHub and takes 0.5-2 s.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel

from hage.extension_api import Batch, Finds, Found, Hage, SessionForgotten

FILES_KEEP = 200
PR_TICK = 30.0
PR_TTL = 180.0
# CI that still runs changes soon.
PR_RUN_TTL = 60.0
RECENT = 24 * 3600.0
GH_PER_TICK = 6
GH_TIMEOUT = 15.0
GH_ENV = "HAGE_GH"
PR_JSON = "number,state,isDraft,url,statusCheckRollup"

_FAIL = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
_RUN = {"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}

Run = Callable[[list[str], str], "tuple[int, str] | None"]


class FilesTouched(BaseModel):
    count: int
    last: str


class PullRequest(BaseModel):
    number: int
    state: Literal["open", "merged", "closed"]
    draft: bool
    ci: Literal["pass", "fail", "run"] | None
    url: str


# -- files touched ------------------------------------------------------------------------


class Files:
    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self._lock = threading.Lock()

    def extract(self, batch: Batch, _store: Finds) -> None:
        written = [
            p for m in batch.messages if m.get("effect") == "write" for p in m.get("paths") or []
        ]
        if not written:
            return
        key = f"files:{batch.session_id}"
        with self._lock:
            kept = self.hage.state.get(key) or {"paths": [], "count": 0}
            paths, count = list(kept["paths"]), kept["count"]
            for p in written:
                if p in paths:
                    paths.remove(p)
                else:
                    count += 1
                paths.append(p)
            kept = {"paths": paths[-FILES_KEEP:], "count": count}
            self.hage.state.put(key, kept)
            self._push(batch.session_id, kept)

    def swept(self, _event: Any) -> None:
        """Row fields are memory only: push each kept list again after a start."""
        with self._lock:
            for key, kept in self.hage.state.items("files:"):
                self._push(key.removeprefix("files:"), kept)

    def forgotten(self, event: SessionForgotten) -> None:
        with self._lock:
            self.hage.state.delete(f"files:{event.sessionId}")

    def _push(self, sid: str, kept: dict[str, Any]) -> None:
        last = os.path.basename(kept["paths"][-1]) if kept["paths"] else None
        self.hage.session.set(
            sid, "files", {"count": kept["count"], "last": last} if last else None
        )


# -- PR / CI ------------------------------------------------------------------------------


def ci_of(rollup: list[dict[str, Any]] | None) -> str | None:
    """One CI state for all checks: any failed, else any still running, else pass."""
    states = [
        (c.get("conclusion") or c.get("status") or "") if "status" in c else c.get("state") or ""
        for c in rollup or []
    ]
    if not states:
        return None
    if any(s in _FAIL for s in states):
        return "fail"
    if any(s in _RUN for s in states):
        return "run"
    return "pass"


def pr_of(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": raw["number"],
        "state": str(raw.get("state", "OPEN")).lower(),
        "draft": bool(raw.get("isDraft")),
        "ci": ci_of(raw.get("statusCheckRollup")),
        "url": raw.get("url") or "",
    }


def gh_argv(branch: str) -> list[str]:
    return [os.environ.get(GH_ENV) or "gh", "pr", "view", branch, "--json", PR_JSON]


def run(argv: list[str], cwd: str) -> tuple[int, str] | None:
    """`(exit, stdout)`, or None when the command cannot start or takes too long."""
    try:
        done = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"},
        )
    except OSError, subprocess.SubprocessError:
        return None
    return done.returncode, done.stdout


def gh_off(hage: Hage) -> str | None:
    return None if hage.settings.get("pr") is True else "the + PR / CI setting is off"


def _gh_found() -> Found:
    name = os.environ.get(GH_ENV) or "gh"
    path = shutil.which(name)
    return Found("ok", f"{name} on PATH", path) if path else Found("missing", f"{name} on PATH")


class Prs:
    def __init__(self, hage: Hage, *, run: Run = run, clock: Callable[[], float] = time.time):
        self.hage, self._run, self._clock = hage, run, clock
        self._cache: dict[tuple[str, str], tuple[float, dict[str, Any] | None]] = {}
        self._pushed: dict[str, dict[str, Any] | None] = {}

    def tick(self) -> None:
        if gh_off(self.hage) is not None:
            for sid in [s for s, v in self._pushed.items() if v is not None]:
                self._push(sid, None)
            return
        now = self._clock()
        shown = [
            f
            for f in self.hage.sessions.brief(now - RECENT)
            if f.get("cwd")
            and not f.get("archived")
            and (f.get("live") or now - (f.get("lastActivityAt") or 0) < RECENT)
        ]
        shown.sort(key=lambda f: (not f.get("live"), -(f.get("lastActivityAt") or 0)))
        branches: dict[str, str | None] = {}
        keys: dict[str, tuple[str, str]] = {}
        for f in shown:
            cwd = f["cwd"]
            if cwd not in branches:
                branches[cwd] = self._branch(cwd)
            if branches[cwd]:
                keys[f["id"]] = (cwd, branches[cwd])
        asked = 0
        for key in dict.fromkeys(keys.values()):
            if asked == GH_PER_TICK:
                break
            if self._due(key, now):
                self._cache[key] = (now, self._pr(*key))
                asked += 1
        for sid in set(self._pushed) | set(keys):
            got = self._cache.get(keys[sid]) if sid in keys else None
            self._push(sid, got[1] if got else None)

    def forgotten(self, event: SessionForgotten) -> None:
        self._pushed.pop(event.sessionId, None)

    def _due(self, key: tuple[str, str], now: float) -> bool:
        got = self._cache.get(key)
        if got is None:
            return True
        at, pr = got
        return now - at >= (PR_RUN_TTL if pr and pr["ci"] == "run" else PR_TTL)

    def _branch(self, cwd: str) -> str | None:
        # The checked-out branch, not the row's `branch`: only claude and codex record one, and
        # codex only at its start, while `gh pr view` needs the branch of the folder now.
        out = self._run(["git", "symbolic-ref", "--short", "-q", "HEAD"], cwd)
        return out[1].strip() or None if out and out[0] == 0 else None

    def _pr(self, cwd: str, branch: str) -> dict[str, Any] | None:
        out = self._run(gh_argv(branch), cwd)
        if not out or out[0] != 0:
            return None
        try:
            return pr_of(json.loads(out[1]))
        except ValueError, KeyError, TypeError:
            return None

    def _push(self, sid: str, pr: dict[str, Any] | None) -> None:
        if sid in self._pushed and self._pushed[sid] == pr:
            return
        self._pushed[sid] = pr
        self.hage.session.set(sid, "pr", pr)


def register(hage: Hage) -> None:
    files, prs = Files(hage), Prs(hage)
    hage.session.field("files", FilesTouched)
    hage.session.field("pr", PullRequest)
    hage.messages.extractor("files", files.extract)
    hage.on("sweep.done", files.swept)
    hage.on("session.forgotten", files.forgotten)
    hage.on("session.forgotten", prs.forgotten)
    hage.every(PR_TICK, prs.tick)
    hage.doctor.check(
        "gh",
        _gh_found,
        kind="binary",
        fix="install the GitHub CLI (https://cli.github.com) and run `gh auth login`",
        feature=hage.doctor.Feature(
            "Session node: + PR / CI",
            "the + PR / CI chip on a session node is not shown",
        ),
        off=lambda: gh_off(hage),
    )

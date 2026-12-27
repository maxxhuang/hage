"""The Assistant's OS notifications.

The daemon decides and sends them, as a page that is closed cannot. `Policy` is pure, with an
injected clock; `Notes` feeds it the queue's changes and shows each due banner on its own thread.

An osascript banner has no button and its click opens Script Editor, so a banner opens hage web
only through a sender that takes a click URL (`terminal-notifier`); else it is text only.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from hage.extension_api import Found, Hage

from .workers import Workers

log = logging.getLogger("hage.ext.assistant")

# `off` shows no banner (each test sets it).
OFF_ENV = "HAGE_NOTIFY"
DIAGNOSE_TIMEOUT = 5.0
DENIED_EXIT = 3

ALONE_DELAY = 15.0
GROUPED = frozenset({"action", "offer", "result"})
GROUP_SETTLE = 120.0
GROUP_EVERY = 600.0
ACT_QUIET = frozenset({"waiting", "capped", "done"})


@dataclass(frozen=True)
class Banner:
    # An item kind, `group` (actions, offers and results to review) or `late` (a restart's summary).
    kind: str
    itemIds: tuple[str, ...]
    sessionId: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    # `stop` for a pending act.
    actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Note:
    title: str
    subtitle: str
    body: str
    # Opened by a click on the banner, where the sender can.
    url: str | None = None


class Policy:
    """Which banners are due, with an injected clock. Not thread-safe: the caller locks."""

    def __init__(self, now: Callable[[], float]) -> None:
        self.now = now
        self._alone: dict[str, tuple[float, dict[str, Any]]] = {}
        self._group: dict[str, dict[str, Any]] = {}
        self._group_due: float | None = None
        self._group_fired = float("-inf")
        self._late: set[str] = set()
        self._summaries: list[Banner] = []

    def came(self, item: dict[str, Any]) -> None:
        if item.get("late"):
            self._late.add(item["id"])
        elif item["kind"] in GROUPED:
            if not self._group:
                self._group_due = max(self.now() + GROUP_SETTLE, self._group_fired + GROUP_EVERY)
            self._group[item["id"]] = item
        else:
            delay = 0.0 if item["kind"] == "ask" else ALONE_DELAY
            self._alone[item["id"]] = (self.now() + delay, item)

    def late(self, item_ids: list[str]) -> None:
        """The Assistant's summary of the turns found late: one banner for those still unseen."""
        still = tuple(i for i in item_ids if i in self._late)
        self._late.difference_update(item_ids)
        if still:
            self._summaries.append(Banner("late", still))

    def gone(self, item_id: str) -> None:
        """The item was seen or left the queue: no banner for it."""
        self._alone.pop(item_id, None)
        self._group.pop(item_id, None)
        self._late.discard(item_id)

    def due(self) -> list[Banner]:
        now = self.now()
        out, self._summaries = self._summaries, []
        for item_id, (at, item) in list(self._alone.items()):
            if at <= now:
                del self._alone[item_id]
                out.append(Banner(item["kind"], (item_id,), item["sessionId"]))
        if self._group and self._group_due is not None and self._group_due <= now:
            items = list(self._group.values())
            sessions = {i["sessionId"] for i in items}
            out.append(
                Banner(
                    "group",
                    tuple(i["id"] for i in items),
                    sessions.pop() if len(sessions) == 1 else None,
                    dict(Counter(i["kind"] for i in items)),
                )
            )
            self._group.clear()
            self._group_fired = now
        return out


LABELS = {
    "decision": "Decision",
    "approval": "Approval",
    "error": "Error",
    "interrupted": "Interrupted",
}
# The group's kinds, in the order the banner names them.
PLURALS = {"offer": "offers", "action": "actions", "result": "results"}


def session_title(session: dict[str, Any]) -> str | None:
    """The session's line as its node shows it, else the last two parts of its folder.
    The name is a handle, not the title."""
    if line := " ".join((session.get("line") or "").split()):
        return line
    if cwd := session.get("cwd"):
        return "/".join(cwd.rstrip("/").split("/")[-2:])
    return None


def words(
    banner: Banner, items: list[dict[str, Any]], title: str | None, clickable: bool = False
) -> tuple[str, str, str]:
    """The banner's title, subtitle and body. `items` are the queue items it names, `title` is
    the session's title (the subtitle); `clickable` when a click on the banner opens hage web."""
    subtitle = title or "Assistant"
    if banner.kind == "late":
        n = len(banner.itemIds)
        return "hage", subtitle, f"{n} thing{'s' * (n != 1)} waited while hage was down"
    if banner.kind == "group":
        parts = [
            f"{n} {kind if n == 1 else PLURALS[kind]}"
            for kind in PLURALS
            if (n := banner.counts.get(kind, 0))
        ]
        return "hage", subtitle, " · ".join(parts) + " waiting"
    item = items[0] if items else {}
    if banner.kind == "acting":
        act, match = item.get("act") or {}, item.get("acting") or {}
        left = max(0, round((act.get("due") or 0) - time.time()))
        said = match.get("answer") or ", ".join(_labels(match.get("answers")))
        stop = ""
        if "stop" in banner.actions:
            stop = " · Click to stop it" if clickable else " · Stop it in hage web"
        return "hage", subtitle, f"Acting as you in {left} s: {said}{stop}"
    if banner.kind == "capped":
        n = (item.get("act") or {}).get("count", 0)
        return (
            "hage",
            subtitle,
            f"Stopped by the cap after {n} acts in a row: the next turn is yours",
        )
    if banner.kind == "ask":
        title = ((item.get("ask") or {}).get("toolCall") or {}).get("title")
        return "hage", subtitle, f"Asks you: {title}" if title else "Asks you"
    quote = next(
        (p.get("quote") for p in item.get("items", []) if p.get("kind") == banner.kind), ""
    )
    label = LABELS.get(banner.kind, banner.kind)
    return "hage", subtitle, f"{label}: {quote}" if quote else label


def _labels(answers: Any) -> list[str]:
    out: list[str] = []
    for pick in (answers or {}).values():
        out.extend(pick if isinstance(pick, list) else [pick])
    return out


class Notes:
    """Feeds `Policy` from the Assistant's queue changes and shows the due banners."""

    def __init__(self, hage: Hage, queue: Any) -> None:
        self.hage = hage
        self.queue = queue
        self.policy = Policy(time.time)
        self.lock = threading.Lock()
        self.send: Callable[[Note], None] = show
        self.clicker: Callable[[], str | None] = clicker
        self.workers = Workers(hage, "assistant-notify")

    def changes(self, changes: list[dict[str, Any]]) -> None:
        with self.lock:
            for c in changes:
                if c["change"] == "came":
                    if (item := self.queue.get(c["itemId"])) is not None:
                        self.policy.came(item)
                elif c["change"] == "act":
                    # An act that waits, stops at the cap or is done has its own banner.
                    if c["why"] in ACT_QUIET:
                        self.policy.gone(c["itemId"])
                elif c["change"] != "matched":
                    self.policy.gone(c["itemId"])
        self.tick()

    def late(self, summary: dict[str, Any]) -> None:
        with self.lock:
            self.policy.late(summary["items"])
        self.tick()

    def tick(self) -> None:
        with self.lock:
            due = self.policy.due()
        for banner in due:
            self.show(banner)

    def show(self, banner: Banner) -> None:
        """Show a banner now, past the policy."""
        if self.hage.settings.get("notifications"):
            self.workers.put("a notification", lambda: self.send(self.note(banner)))

    def note(self, banner: Banner) -> Note:
        items = [i for i in map(self.queue.get, banner.itemIds) if i is not None]
        session = self.hage.sessions.get(banner.sessionId) if banner.sessionId else None
        title = session_title(session) if session else None
        if self.clicker() is None:
            return Note(*words(banner, items, title))
        one = banner.itemIds[0] if len(banner.itemIds) == 1 else ""
        url = (
            f"http://127.0.0.1:{self.hage.settings.get('webPort')}/?assistant={quote(one, safe='')}"
        )
        return Note(*words(banner, items, title, clickable=True), url=url)


def clicker() -> str | None:
    """A banner sender that opens a URL on a click."""
    return shutil.which("terminal-notifier")


def show(note: Note) -> None:
    """A real OS banner: macOS only; elsewhere none."""
    if os.environ.get(OFF_ENV) == "off" or sys.platform != "darwin":
        return
    sender = clicker() if note.url else None
    if sender is not None:
        argv = [sender, "-title", note.title, "-subtitle", note.subtitle, "-message", note.body]
        argv += ["-open", note.url or "", "-group", "hage-assistant"]
    else:
        script = (
            "display notification (item 3 of argv) with title (item 1 of argv)"
            " subtitle (item 2 of argv)"
        )
        argv = ["osascript", "-e", f"on run argv\n{script}\nend run"]
        argv += [note.title, note.subtitle, note.body]
    try:
        done = subprocess.run(
            argv, capture_output=True, text=True, errors="replace", timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("a notification did not post: %s: %s", argv[0], exc)
    else:
        if done.returncode != 0:
            log.warning(
                "a notification did not post: %s exited %s: %s",
                argv[0],
                done.returncode,
                done.stderr.strip(),
            )


def declare(hage: Hage) -> None:
    hage.doctor.feature(
        "notifications",
        "Assistant: OS notifications",
        impact="the Assistant shows no banner when a session waits on you; hage web still lists it",
        needs=("osascript",),
    )

    def off() -> str | None:
        return None if hage.settings.get("notifications") else "notifications are off"

    hage.doctor.check(
        "terminal-notifier",
        _clicker_found,
        kind="binary",
        fix="install terminal-notifier",
        commands=("brew install terminal-notifier",),
        feature=hage.doctor.Feature(
            "Assistant: a banner click opens hage web at its item (Stop for a pending act)",
            "a banner cannot open the item and its Stop in hage web; open hage web yourself",
        ),
        off=off,
    )
    hage.doctor.check(
        "terminal-notifier-allowed",
        _allowed_found,
        kind="other",
        fix=(
            "reset terminal-notifier's notification permission, then allow it in System"
            " Settings > Notifications"
        ),
        commands=("tccutil reset UserNotification fr.julienxx.oss.terminal-notifier",),
        feature=hage.doctor.Feature(
            "Assistant: banners sent through terminal-notifier reach the screen",
            "while terminal-notifier is on the PATH, macOS drops each banner;"
            " hage web still lists each item",
        ),
        off=off,
    )


def _clicker_found() -> Found:
    looked_for = "terminal-notifier on PATH"
    if sys.platform != "darwin":
        return Found("not applicable", looked_for, "", reason="banners are macOS only")
    path = clicker()
    return Found("ok", looked_for, path) if path else Found("missing", looked_for)


def _allowed_found() -> Found:
    looked_for = "terminal-notifier allowed to post"
    if sys.platform != "darwin":
        return Found("not applicable", looked_for, "", reason="banners are macOS only")
    path = clicker()
    if path is None:
        return Found("not applicable", looked_for, reason="terminal-notifier is not on the PATH")
    # `-diagnose` posts no banner, per terminal-notifier's README.
    try:
        done = subprocess.run(
            [path, "-diagnose"],
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=DIAGNOSE_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        reason = f"-diagnose did not answer in {DIAGNOSE_TIMEOUT:g} s"
        return Found("unknown", looked_for, path, reason=reason)
    except OSError as exc:
        return Found("unknown", looked_for, path, reason=f"could not run -diagnose: {exc}")
    if done.returncode == 0:
        return Found("ok", looked_for, path)
    if done.returncode == DENIED_EXIT:
        return Found(
            "broken",
            looked_for,
            path,
            reason="macOS does not allow terminal-notifier to post notifications",
        )
    return Found("unknown", looked_for, path, reason=f"-diagnose exited {done.returncode}")

"""The open trace (#742): a timing record for each Toad view open in hage web's Conversation tab.

Off unless `HAGE_TRACE_OPENS=1` is set for `hage web`. Then each open gets an open id, and the
browser, hage web, the Toad patch and `hage acp-proxy` each mark the steps they see, in epoch
seconds. The Toad app learns its open id from a claim file that hage web writes as the view's
socket connects, and hands it to its proxy in the environment. The app and the proxy append their
marks to `trace/marks/<open id>.jsonl` from a thread; when the browser posts its own marks, hage web
joins all of them into one line of `trace/opens.jsonl`. Kept views add samples to
`trace/views.jsonl`: the memory of each view's processes and its input-to-paint latency.

`python -m hage.open_trace [opens.jsonl]` prints p50 and max of each step.

The page's marks are wall-clock seconds, so a sleep does not move them. hage web moves them onto its
own clock with the offset its POST and the reply measure, and each record says so (`clock`).
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import queue
import re
import secrets
import statistics
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENV = "HAGE_TRACE_OPENS"
DIR_ENV = "HAGE_TRACE_DIR"
OPEN_ENV = "HAGE_TRACE_OPEN"
CLAIM_ENV = "HAGE_TRACE_CLAIM"

# Each step of an open in the order it usually happens, with who marks it.
MARKS = (
    "click",  # browser: the session was picked
    "fleet",  # browser: the first list that holds the picked session came (a pick made before it only)
    "post",  # browser: POST /api/conversation sent
    "webPost",  # hage web: the POST arrived
    "attach",  # hage web: session.attach answered
    "spawn",  # hage web: `toad --serve` started (only for a new server)
    "listens",  # hage web: the server answers on its port (only for a new server)
    "reply",  # hage web: the reply goes out
    "replied",  # browser: the reply came
    "recentShown",  # browser: the recent text is on show (none for an empty session)
    "iframe",  # browser: the frame was added
    "iframeLoad",  # browser: the frame's load event (textual-serve page, xterm.js)
    "socketOpen",  # browser: the WebSocket opened
    "webSocket",  # hage web: the socket came, the claim is written
    "bound",  # app: a spare Toad took its session (#745)
    "appStart",  # app: the Toad app's Python started
    "appImports",  # app: Toad's conversation module is imported
    "firstData",  # browser: the first screen bytes came
    "appPaint",  # app: Toad's first paint of its conversation
    "proxyStart",  # proxy: hage acp-proxy runs
    "proxyAttach",  # proxy: session.attach answered
    "marksReady",  # proxy: the assistant's marks are ready (_marks_ready)
    "replayRequest",  # proxy: the replay (session.watch) was asked
    "replayReply",  # proxy: the replay is sent on to Toad
    "firstPainted",  # app: the first replayed update is painted
    "lastPainted",  # app: the live mark is painted, the replay's tail is drawn
    "fillDone",  # app: the older history of a latest-first replay is all in (#746)
    "told",  # app: `#hage:ready` sent to the page
    "ready",  # browser: `#hage:ready` came
    "askPending",  # proxy: ask.pending answered
    "firstKey",  # browser: the page sent the first keystroke to Toad
    "keyTaken",  # app: Toad's prompt took the first key
)
NEW_SERVER = frozenset({"spawn", "listens"})
# The marks of a new Toad app and its proxy: a reattached view starts neither (#743).
NEW_VIEW = frozenset(
    {
        "appStart",
        "appImports",
        "appPaint",
        "proxyStart",
        "proxyAttach",
        "marksReady",
        "askPending",
        "replayRequest",
        "replayReply",
        "firstPainted",
        "lastPainted",
        "told",
    }
)
# The marks the browser makes: its clock is the page's, not hage web's.
PAGE_MARKS = frozenset(
    {
        "click",
        "fleet",
        "post",
        "replied",
        "recentShown",
        "iframe",
        "iframeLoad",
        "socketOpen",
        "firstData",
        "ready",
        "firstKey",
    }
)
OPTIONAL = frozenset({"recentShown", "firstKey", "keyTaken", "fillDone", "bound", "fleet"})
# A spare's app starts before its open: these marks come from its start, not from the open.
SPARE_BEFORE_BIND = frozenset({"appStart", "appImports"})

# (step, from mark, to mark): the durations a record gives, in ms.
STEPS = (
    ("boot", "click", "fleet"),
    ("listToPost", "fleet", "post"),
    ("toWeb", "post", "webPost"),
    ("attach", "webPost", "attach"),
    ("serverListen", "spawn", "listens"),
    ("reply", "attach", "reply"),
    ("request", "post", "replied"),
    ("recent", "click", "recentShown"),
    ("iframeLoad", "iframe", "iframeLoad"),
    ("socketOpen", "iframeLoad", "socketOpen"),
    ("appStart", "webSocket", "appStart"),
    ("appImports", "appStart", "appImports"),
    ("appPaint", "appImports", "appPaint"),
    ("proxyStart", "appPaint", "proxyStart"),
    ("proxyAttach", "proxyStart", "proxyAttach"),
    ("marksWait", "proxyAttach", "marksReady"),
    ("replay", "replayStart", "replayReply"),
    ("firstPaint", "replayReply", "firstPainted"),
    ("paint", "firstPainted", "told"),
    ("fill", "told", "fillDone"),
    ("toReady", "told", "ready"),
    ("total", "click", "ready"),
    ("toKey", "ready", "firstKey"),
    ("keyTake", "firstKey", "keyTaken"),
)
# A cold open's cost that each open pays, and the cost that grows with the history.
FIXED = ("click", "appPaint")
SIZED = ("replayRequest", "lastPainted")

REASONS = frozenset(
    {
        "never-opened",
        "new-tab",
        "reload",
        "evicted-count",
        "evicted-pressure",
        "evicted-expiry",
        "recycled",
        "ended",
        "restart",
        "failed",
        "full-history",
        "refilled",
    }
)
OUTCOMES = frozenset({"ready", "failed", "dropped"})
KEPT_OPENS = 256
# The page can post its marks before Toad's paint after `#hage:ready` reaches the marks file.
SETTLE = 2.0
# A latest-first fill ends after the page's first key: its mark comes up to this long later (#746).
FILL_WAIT = 10.0
# The clock of a record's marks: hage web's, with the page's marks moved onto it (#796).
CLOCK = "hage-web"
OPEN_ID = re.compile(r"[0-9a-f]{12}")
SAFE_NAME = re.compile(r"[A-Za-z0-9_.-]{1,200}")


def valid_open_id(value: Any) -> bool:
    return isinstance(value, str) and OPEN_ID.fullmatch(value) is not None


class Marks:
    """The proxy's marks for one open, appended to its marks file from a thread: a mark on the
    event loop costs a queue put. A mark is kept the first time only. The Toad app's twin is
    `_Trace` in `web/toad_patch/sitecustomize.py`, which cannot import hage."""

    def __init__(self, directory: str | Path, open_id: str, by: str) -> None:
        if not valid_open_id(open_id):
            raise ValueError(f"not an open id: {open_id!r}")
        self.path = Path(directory) / "marks" / f"{open_id}.jsonl"
        self.by = by
        self._seen: set[str] = set()
        self._lines: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None

    @classmethod
    def from_env(cls, by: str, environ: Mapping[str, str] = os.environ) -> Marks | None:
        directory, open_id = environ.get(DIR_ENV), environ.get(OPEN_ENV)
        if not directory or not valid_open_id(open_id):
            return None
        return cls(directory, open_id, by)

    def mark(self, name: str, at: float | None = None, **extra: Any) -> None:
        if name in self._seen:
            return
        self._seen.add(name)
        stamp = time.time() if at is None else at
        self._lines.put(json.dumps({"mark": name, "at": stamp, "by": self.by, **extra}))
        if self._thread is None:
            self._thread = threading.Thread(target=self._write, name="hage-trace", daemon=True)
            self._thread.start()

    def _write(self) -> None:
        while True:
            line = self._lines.get()
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a") as f:
                    f.write(line + "\n")
            except OSError:
                pass


@dataclass
class Open:
    open_id: str
    session_id: str
    full_history: bool
    marks: dict[str, float] = field(default_factory=dict)
    server: str = "reused"
    # "new": a Toad app starts for this open; "reattached": a parked app is handed back (#743).
    view: str = "new"
    # A view of the session was kept when the open came: a `new-tab` or `reload` is only real with one (#796).
    kept: bool = False
    # A failed open stays for one ready record: its view may still take input (#1186).
    failed: bool = False
    cause: dict[str, Any] | None = None

    def mark(self, name: str, at: float | None = None) -> None:
        self.marks.setdefault(name, time.time() if at is None else at)


class OpenTrace:
    """hage web's side: the opens in flight, and the files under `directory`. Every method that
    touches a file is called off the event loop."""

    def __init__(self, directory: Path, settle: float = SETTLE) -> None:
        self.directory = directory
        self.settle = settle
        self.opens: OrderedDict[str, Open] = OrderedDict()
        # This hage web run: a page that saw another one had its views ended by a restart.
        self.boot = secrets.token_hex(4)

    def begin(self, session_id: str, full_history: bool) -> Open:
        opened = Open(secrets.token_hex(6), session_id, full_history)
        opened.mark("webPost")
        self.opens[opened.open_id] = opened
        while len(self.opens) > KEPT_OPENS:
            self.opens.popitem(last=False)
        return opened

    def get(self, open_id: str | None) -> Open | None:
        return self.opens.get(open_id) if valid_open_id(open_id) else None

    def claim_path(self, session_id: str) -> Path:
        name = session_id if SAFE_NAME.fullmatch(session_id) else "session"
        return self.directory / "claims" / name

    def env(self, session_id: str) -> dict[str, str]:
        return {DIR_ENV: str(self.directory), CLAIM_ENV: str(self.claim_path(session_id))}

    def leave_claim(self, opened: Open) -> None:
        path = self.claim_path(opened.session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{opened.open_id}")
        temp.write_text(opened.open_id)
        os.replace(temp, path)

    def finish(
        self,
        open_id: str,
        browser: Mapping[str, float],
        reason: str | None = None,
        outcome: str | None = None,
        boot: str | None = None,
        cause: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        opened = self.get(open_id)
        if opened is None or (opened.failed and outcome != "ready"):
            return None
        if outcome == "failed":
            opened.failed = True
        else:
            self.opens.pop(open_id)
        marks = dict(opened.marks)
        extra: dict[str, Any] = {}
        path = self.directory / "marks" / f"{open_id}.jsonl"
        with contextlib.suppress(OSError):
            for line in path.read_text().splitlines():
                with contextlib.suppress(ValueError, TypeError, KeyError):
                    entry = json.loads(line)
                    marks.setdefault(entry["mark"], float(entry["at"]))
                    if outcome == "failed":
                        opened.mark(entry["mark"], float(entry["at"]))
                    if entry["mark"] == "replayReply":
                        extra["replay"] = {
                            k: v for k, v in entry.items() if k not in ("mark", "at", "by")
                        }
            path.unlink()
        offset = page_offset(opened, browser)
        for name, at in browser.items():
            if offset is not None and name in MARKS and isinstance(at, (int, float)):
                marks.setdefault(name, float(at) + offset)
        if reason in ("new-tab", "reload") and not opened.kept:
            reason = "never-opened"
        elif reason == "ended" and boot and boot != self.boot:
            reason = "restart"
        record = assemble(opened, marks, reason, outcome)
        record.update(extra)
        if cause is not None:
            opened.cause = cause
        if opened.cause is not None:
            record["recycled"] = opened.cause
        self._append("opens.jsonl", record)
        return record

    def marked(self, open_id: str, name: str) -> bool:
        opened = self.get(open_id)
        if opened is not None and name in opened.marks:
            return True
        path = self.directory / "marks" / f"{open_id}.jsonl"
        with contextlib.suppress(OSError):
            return any(f'"mark": "{name}"' in line for line in path.read_text().splitlines())
        return False

    def sample(self, lines: list[dict[str, Any]]) -> None:
        for line in lines:
            self._append("views.jsonl", line)

    def _append(self, name: str, record: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / name).open("a") as f:
            f.write(json.dumps(record) + "\n")


def page_offset(opened: Open, page: Mapping[str, float]) -> float | None:
    """The seconds to add to the page's marks to put them on hage web's clock, or None when the
    page's POST and reply are not both there. Each side stamps the POST and the reply; the mean of
    the two differences cancels the trip each way (#796)."""
    estimates = []
    if "post" in page and "webPost" in opened.marks:
        estimates.append(opened.marks["webPost"] - float(page["post"]))
    if "replied" in page and "reply" in opened.marks:
        estimates.append(opened.marks["reply"] - float(page["replied"]))
    return statistics.fmean(estimates) if estimates else None


def _after_bind(opened: Open, name: str) -> bool:
    return opened.view == "spare" and name not in SPARE_BEFORE_BIND


def assemble(
    opened: Open, marks: dict[str, float], reason: str | None, outcome: str | None
) -> dict[str, Any]:
    start = marks.get("click", min(marks.values(), default=time.time()))
    required = [
        m
        for m in MARKS
        if m not in OPTIONAL
        and (opened.server == "new" or m not in NEW_SERVER)
        and (opened.view == "new" or m not in NEW_VIEW or _after_bind(opened, m))
    ]
    ordered = {m: round((marks[m] - start) * 1000, 1) for m in MARKS if m in marks}
    return {
        "clock": CLOCK,
        "openId": opened.open_id,
        "sessionId": opened.session_id,
        "at": datetime.datetime.fromtimestamp(start, datetime.UTC).isoformat(),
        "reason": reason if reason in REASONS else None,
        "outcome": outcome if outcome in OUTCOMES else None,
        "server": opened.server,
        "view": opened.view,
        "fullHistory": opened.full_history,
        "marks": ordered,
        "steps": steps(ordered),
        "missing": [m for m in required if m not in marks],
    }


def _replay_start(marks: Mapping[str, float]) -> Mapping[str, float]:
    """The replay's start: its request, or the attach when that came later. A proxy sends the
    request with the attach (#810), so the request can come first."""
    if "replayRequest" not in marks:
        return marks
    start = marks["replayRequest"]
    if "proxyAttach" in marks:
        start = max(start, marks["proxyAttach"])
    return {**marks, "replayStart": start}


def steps(marks: Mapping[str, float], clock: str | None = CLOCK) -> dict[str, float]:
    """The durations of `marks` in ms. Without hage web's clock (#796), a step is kept only when
    both of its marks are the page's or both are not."""
    out = {}
    marks = _replay_start(marks)
    for name, a, b in (*STEPS, ("fixed", *FIXED), ("sized", *SIZED)):
        if a not in marks or b not in marks:
            continue
        if clock != CLOCK and (a in PAGE_MARKS) != (b in PAGE_MARKS):
            continue
        out[name] = round(marks[b] - marks[a], 1)
    return out


def from_env(directory: Path, environ: Mapping[str, str] = os.environ) -> OpenTrace | None:
    return OpenTrace(directory) if environ.get(ENV, "") not in ("", "0") else None


def summarize(records: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """p50 and max of each step over `records`, in ms."""
    found: dict[str, list[float]] = {}
    for record in records:
        for name, ms in steps(record.get("marks", {}), record.get("clock")).items():
            found.setdefault(name, []).append(ms)
    names = [n for n, _, _ in STEPS] + ["fixed", "sized"]
    return {
        n: {"n": len(found[n]), "p50": statistics.median(found[n]), "max": max(found[n])}
        for n in names
        if n in found
    }


def main(argv: list[str]) -> int:
    path = Path(argv[0]) if argv else Path.home() / ".hage" / "trace" / "opens.jsonl"
    try:
        records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    except OSError as exc:
        print(f"no trace: {exc}", file=sys.stderr)
        return 1
    print(f"{len(records)} opens in {path}")
    older = sum(1 for r in records if r.get("clock") != CLOCK)
    if older:
        print(f"{older} opens without a clock (#796): only steps whose marks share a clock count")
    print(f"{'step':<14}{'n':>4}{'p50 ms':>10}{'max ms':>10}")
    for name, s in summarize(records).items():
        print(f"{name:<14}{s['n']:>4}{s['p50']:>10.1f}{s['max']:>10.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

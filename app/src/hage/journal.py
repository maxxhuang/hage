"""What hage saw of each session it drives, one append-only NDJSON file per session.

The first line is a header; every other line is a `session.update` notification's params plus a
monotonic `seq`, so a view replays from the cursor it holds.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FORMAT = "hage.session.journal.v1"
PARSED_KEPT = 8
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


@dataclass(frozen=True)
class Replay:
    entries: list[dict[str, Any]]
    # How much of the transcript came before the journal: replay it first. None: unknown.
    transcript_size: int | None
    # The cursor the entries follow: the `since` asked for, or the latest turn's.
    cursor: int


class Journal:
    def __init__(self, root: Path, limit_bytes: Callable[[], int] = lambda: 0) -> None:
        self.root = root
        # 0: no limit. Read at each turn end, so a changed setting applies at the next one.
        self.limit_bytes = limit_bytes
        self._last_seq: dict[str, int] = {}
        self._open: dict[str, list[str]] = {}
        self._parsed: dict[str, tuple[tuple[int, int, int], list[dict[str, Any]]]] = {}

    def _file(self, session_id: str) -> Path:
        if not _SAFE.fullmatch(session_id):
            raise ValueError(f"{session_id!r} cannot name a journal file")
        return self.root / f"{session_id}.ndjson"

    def exists(self, session_id: str) -> bool:
        return self._file(session_id).exists()

    def begin(self, session_id: str, *, transcript_size: int | None) -> None:
        """Start a journal, unless it has one: a resume continues the same journal."""
        path = self._file(session_id)
        if path.exists():
            return
        self.root.mkdir(parents=True, exist_ok=True)
        header = {"journal": FORMAT, "sessionId": session_id, "transcriptSize": transcript_size}
        path.write_text(json.dumps(header) + "\n")

    def append(
        self, session_id: str, params: dict[str, Any], *, transcript_size: int | None = None
    ) -> dict[str, Any] | None:
        """The entry as written, or None for the end of a turn that has ended already.

        A turn start carries the transcript's position then (its size, or a store's offset): when
        older turns are dropped, the transcript up to it replays what they held."""
        update = params.get("update") or {}
        kind, request_id = update.get("sessionUpdate"), update.get("requestId")
        open_turns = self._open_turns(session_id)
        if kind == "turn_ended" and request_id not in open_turns:
            return None
        seq = self._seq(session_id) + 1
        entry = {**params, "seq": seq, "at": time.time()}
        if kind == "turn_started":
            entry["transcriptSize"] = transcript_size
        with self._file(session_id).open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
        self._last_seq[session_id] = seq
        if kind == "turn_started":
            open_turns.append(request_id)
        elif kind == "turn_ended":
            open_turns.remove(request_id)
            self._settle(session_id, request_id)
        return entry

    def end_open_turns(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """The daemon or the agent stopped during a turn: nobody knows how it ended. With no
        session, every journal (at the daemon's start)."""
        if session_id is None:
            ids = [p.stem for p in self.root.glob("*.ndjson")] if self.root.is_dir() else []
        else:
            ids = [session_id] if self.exists(session_id) else []
        written: list[dict[str, Any]] = []
        for sid in ids:
            for request_id in list(self._open_turns(sid)):
                entry = self.append(
                    sid,
                    {
                        "sessionId": sid,
                        "update": {
                            "sessionUpdate": "turn_ended",
                            "requestId": request_id,
                            "outcome": "unknown",
                        },
                    },
                )
                if entry is not None:
                    written.append(entry)
        return written

    def forget(self, session_id: str) -> None:
        self._file(session_id).unlink(missing_ok=True)
        self._last_seq.pop(session_id, None)
        self._open.pop(session_id, None)
        self._parsed.pop(session_id, None)

    def entries(self, session_id: str) -> list[dict[str, Any]]:
        """The entries as the file stands. Parsed again only when the file changed; the list is
        shared, so a caller must not change it. The stat is taken before the read (#890)."""
        try:
            st = self._file(session_id).stat()
        except OSError:
            return []
        key = (st.st_ino, st.st_size, st.st_mtime_ns)
        held = self._parsed.get(session_id)
        if held is not None and held[0] == key:
            return held[1]
        _, found = self._load(session_id)
        if len(self._parsed) >= PARSED_KEPT:
            self._parsed.clear()
        self._parsed[session_id] = (key, found)
        return found

    def read(self, session_id: str, since: int = 0) -> Replay:
        return self.replay(session_id, since)

    def replay(self, session_id: str, since: int = 0, latest_turn: bool = False) -> Replay:
        """The entries after `since`; with `latest_turn`, from the start of the latest turn."""
        header, entries = self._load(session_id)
        if latest_turn:
            since = _latest_turn_cursor(entries)
        return Replay(
            [e for e in entries if e["seq"] > since],
            header.get("transcriptSize") if since == 0 else None,
            since,
        )

    def _settle(self, session_id: str, request_id: str) -> None:
        header, entries = self._load(session_id)
        start = next(
            (i for i, e in enumerate(entries) if _is_turn(e, "turn_started", request_id)), None
        )
        if start is None:
            return
        settled = entries[: start + 1] + _merged(entries[start + 1 :])
        limit = self.limit_bytes()
        if limit > 0:
            header, settled = _within(limit, header, settled)
        if len(settled) != len(entries):
            self._rewrite(session_id, header, settled)

    def _rewrite(
        self, session_id: str, header: dict[str, Any], entries: list[dict[str, Any]]
    ) -> None:
        path = self._file(session_id)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text("".join(json.dumps(r) + "\n" for r in [header, *entries]))
        os.replace(temp, path)

    def _seq(self, session_id: str) -> int:
        if session_id not in self._last_seq:
            _, entries = self._load(session_id)
            self._last_seq[session_id] = entries[-1]["seq"] if entries else 0
        return self._last_seq[session_id]

    def open_turns(self, session_id: str) -> list[str]:
        """Safe off the daemon loop: `append` fills the cache before it writes, so a load that
        it races never replaces the cache."""
        return list(self._open_turns(session_id))

    def _open_turns(self, session_id: str) -> list[str]:
        found = self._open.get(session_id)
        if found is None:
            _, entries = self._load(session_id)
            found = self._open.setdefault(session_id, _open_in(entries))
        return found

    def _load(self, session_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        try:
            lines = self._file(session_id).read_text().splitlines()
        except OSError:
            return {}, []
        header: dict[str, Any] = {}
        entries: list[dict[str, Any]] = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                # A line cut by a crash mid-write.
                continue
            if not isinstance(record, dict):
                continue
            if "journal" in record:
                header = record
            elif isinstance(record.get("seq"), int):
                entries.append(record)
        return header, entries


def _latest_turn_cursor(entries: list[dict[str, Any]]) -> int:
    starts = [
        e["seq"] for e in entries if (e.get("update") or {}).get("sessionUpdate") == "turn_started"
    ]
    return starts[-1] - 1 if starts else (entries[-1]["seq"] if entries else 0)


def _open_in(entries: list[dict[str, Any]]) -> list[str]:
    open_turns: list[str] = []
    for e in entries:
        update = e.get("update") or {}
        if update.get("sessionUpdate") == "turn_started":
            open_turns.append(update.get("requestId"))
        elif update.get("sessionUpdate") == "turn_ended" and update.get("requestId") in open_turns:
            open_turns.remove(update.get("requestId"))
    return open_turns


MERGED_KINDS = frozenset({"agent_message_chunk", "agent_thought_chunk", "user_message_chunk"})


def _is_turn(entry: dict[str, Any], kind: str, request_id: str) -> bool:
    update = entry.get("update") or {}
    return update.get("sessionUpdate") == kind and update.get("requestId") == request_id


def _text_chunk(entry: dict[str, Any]) -> tuple[str, Any, Any] | None:
    update = entry.get("update") or {}
    content = update.get("content") or {}
    if update.get("sessionUpdate") in MERGED_KINDS and content.get("type") == "text":
        return update["sessionUpdate"], update.get("provenance"), update.get("messageId")
    return None


def _tool_call_id(entry: dict[str, Any]) -> Any:
    update = entry.get("update") or {}
    if update.get("sessionUpdate") in ("tool_call", "tool_call_update"):
        return update.get("toolCallId")
    return None


def _merged(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One update for each run of text chunks of one kind; it keeps the run's last `seq`, so a
    cursor inside the run sees the whole text again rather than none of it."""
    out: list[dict[str, Any]] = []
    for entry in entries:
        kind = _text_chunk(entry)
        if kind and out and _text_chunk(out[-1]) == kind:
            previous = out[-1]["update"]["content"]["text"]
            text = previous + entry["update"]["content"]["text"]
            out[-1] = {
                **entry,
                "update": {
                    **entry["update"],
                    "content": {**entry["update"]["content"], "text": text},
                },
            }
        else:
            out.append(entry)
    return out


# A client keeps only the last of these; agents send a 100 KB command list as often as each turn.
REPLACED = ("usage_update", "available_commands_update")


def folded(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The fewest updates that show what the entries show, for a replay: text runs as one
    chunk, a tool call's next updates merged into it, and only the last usage and command list
    (each replaces the one before). A loop run has no turn, so its chunks are never merged at a
    turn's end (#298)."""
    stale: set[int] = set()
    for kind in REPLACED:
        found = [
            i for i, e in enumerate(entries) if (e.get("update") or {}).get("sessionUpdate") == kind
        ]
        stale.update(found[:-1])
    kept = [e for i, e in enumerate(entries) if i not in stale]
    out: list[dict[str, Any]] = []
    for entry in _merged(kept):
        update = entry.get("update") or {}
        call_id = update.get("toolCallId")
        if (
            update.get("sessionUpdate") == "tool_call_update"
            and call_id is not None
            and out
            and _tool_call_id(out[-1]) == call_id
        ):
            previous = out[-1]["update"]
            out[-1] = {
                **entry,
                "update": {
                    **_tool_call_merged(previous, update),
                    "sessionUpdate": previous["sessionUpdate"],
                },
            }
        else:
            out.append(entry)
    return out


def _tool_call_merged(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """ACP replaces a field an update sends; `_meta` is not ACP's, and hage reads its parts."""
    out = {**old, **new}
    if isinstance(old.get("_meta"), dict) and isinstance(new.get("_meta"), dict):
        out["_meta"] = _merged_dict(old["_meta"], new["_meta"])
    return out


def _merged_dict(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    out = dict(old)
    for key, value in new.items():
        out[key] = (
            _merged_dict(out[key], value)
            if isinstance(value, dict) and isinstance(out.get(key), dict)
            else value
        )
    return out


def _size(records: list[dict[str, Any]]) -> int:
    return sum(len(json.dumps(r)) + 1 for r in records)


def _within(
    limit: int, header: dict[str, Any], entries: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Drop the oldest whole turns until the file fits; the newest turn always stays. What came
    before the first turn goes with it."""
    turns: list[list[dict[str, Any]]] = []
    for entry in entries:
        if not turns or (entry.get("update") or {}).get("sessionUpdate") == "turn_started":
            turns.append([])
        turns[-1].append(entry)
    total = _size([header]) + _size(entries)
    dropped = 0
    while len(turns) - dropped > 1 and total > limit:
        total -= _size(turns[dropped])
        dropped += 1
    if not dropped:
        return header, entries
    first = turns[dropped][0]
    return (
        {**header, "transcriptSize": first.get("transcriptSize")},
        [e for turn in turns[dropped:] for e in turn],
    )

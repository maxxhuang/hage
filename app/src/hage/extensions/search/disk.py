"""The sessions On disk in search. Their labels come from the last inventory scan; the index set
holds the sessions the person picked, whose messages are read from their transcripts without
adopting them. Their picks are in the extension's state in `hage.db`; their text is in `search.db`.

- Labels: every session of the last snapshot that hage does not hold has a row (place `disk`).
  Search never starts a scan; a rescan is asked for, and it runs on its own thread.
- Index set: each pick keeps its agent, binding, path, and the file's `[mtime, size]` at its last
  read. A pick is read again when that changes, on each rescan and each picker open.
- Resume: a disk hit is adopted by its binding (a fresh scan of the agent's roots), then resumed.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from hage.agent_api import OperationUnavailable
from hage.extension_api import Caller, CommandCall, change_key, store_file

from .model import Doc, binding_of, card_title, labelled, message_docs

log = logging.getLogger(__name__)


class TargetsParams(BaseModel):
    """A session key (`agent/agentSessionId`), a transcript's path, or a folder of them."""

    targets: list[str] = Field(min_length=1)


class KeyParams(BaseModel):
    key: str


class ResumeParams(BaseModel):
    key: str
    model: str | None = None
    effort: str | None = None


def caller_of(call: Any) -> Caller | None:
    """The agent session that ran the command, when the call is a command's (`CommandCall`)."""
    return call.caller if isinstance(call, CommandCall) else None


PLACE = "disk"
PICK = "pick:"
PAGE = 200
READ_BUDGET = 1024 * 1024
SCAN_WAIT = 600.0
RESUME_WAIT = 20.0
# A transcript written this recently means a process writes it now: a Resume is refused.
QUIET_SECONDS = 60.0
UNKNOWN_WRITER = "hage cannot tell whether a process writes the conversation"
TEMP_ROOTS = ("/tmp/", "/private/tmp/")
ENTRY = ("agent", "agentSessionId", "cwd", "path", "lastActivityAt", "agentTitle", "firstPrompt")


def label_doc(entry: dict[str, Any]) -> Doc:
    agent, sid = entry["agent"], entry["agentSessionId"]
    binding = binding_of(agent, sid)
    facts = {"sessionId": None, "agent": agent, **_facts(entry)}
    labels = labelled(
        [
            ("Agent title", facts["agentTitle"]),
            ("First message", facts["firstMessage"]),
            ("Folder", facts["cwd"]),
            ("Agent", agent),
        ]
    )
    title, title_from = card_title(facts)
    return Doc(
        kind="sessions",
        key=binding,
        session_id=None,
        task_id=None,
        title=title or sid,
        text="\n".join(text for _, text in labels),
        place=PLACE,
        binding=binding,
        last_activity=entry.get("lastActivityAt") or 0.0,
        extra={
            "path": entry.get("path"),
            "agent": agent,
            "cwd": entry.get("cwd"),
            "facts": {**facts, "titleFrom": title_from},
            "labels": labels,
        },
    )


def _mtime_and_size(st: os.stat_result, _wal: os.stat_result | None) -> list[float]:
    return [st.st_mtime, st.st_size]


def stat_of(path: str | None, activity_at: float | None = None) -> list[float] | None:
    return change_key(path, activity_at, _mtime_and_size) if path else None


def _check(name: str, ok: bool, reason: str, next_step: str) -> dict[str, Any]:
    return {
        "name": name,
        "ok": ok,
        "reason": None if ok else reason,
        "next": None if ok else next_step,
    }


def _facts(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "agentTitle": entry.get("agentTitle"),
        "firstMessage": entry.get("firstPrompt"),
        "cwd": entry.get("cwd"),
    }


def _title(entry: dict[str, Any]) -> str:
    return card_title(_facts(entry))[0] or entry["agentSessionId"]


def temporary(cwd: str | None) -> bool:
    return bool(cwd) and cwd.startswith(TEMP_ROOTS)


def matches(target: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries a target names: a transcript or a folder (an absolute, `~` or `./` path), or
    a session by its key `agent/agentSessionId`."""
    if target.startswith(("/", "~", ".")):
        path = os.path.normpath(os.path.expanduser(target))
        folder = path.rstrip(os.sep) + os.sep
        return [
            e
            for e in entries
            if e.get("path")
            and (
                os.path.normpath(e["path"]) == path
                or os.path.normpath(e["path"]).startswith(folder)
            )
        ]
    agent, _, sid = target.partition("/")
    return [e for e in entries if e["agent"] == agent and e["agentSessionId"] == sid]


class _Resume:
    """One resume, run in a worker thread. The worker and the caller meet under `lock`."""

    def __init__(self, work: Callable[[Callable[..., None]], None]) -> None:
        self.lock = threading.Lock()
        self.state: dict[str, Any] = {"sessionId": None, "adopted": False, "resumed": False}
        self.failure: BaseException | None = None
        self.thread = threading.Thread(
            target=self._run, args=(work,), name="search-resume", daemon=True
        )

    def _run(self, work: Callable[[Callable[..., None]], None]) -> None:
        try:
            work(self._update)
        except Exception as exc:  # noqa: BLE001 - the caller gets the words
            with self.lock:
                self.failure = exc

    def _update(self, **changes: Any) -> None:
        with self.lock:
            self.state.update(changes)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return dict(self.state)


class OnDisk:
    """One per daemon. `index()` gives the open `Index`; `held()` the bindings hage holds, each
    with its place;
    `upsert(session_id)` writes a session's own row (after an adoption)."""

    def __init__(
        self,
        hage: Any,
        index: Callable[[], Any],
        held: Callable[[], dict[str, str]],
        upsert: Callable[[str], None],
    ) -> None:
        self.hage = hage
        self.open_index = index
        self.held = held
        self.upsert = upsert
        self.lock = threading.Lock()
        self.snapshot: dict[str, Any] | None = None
        self.first_pass = True
        self.busy: set[str] = set()
        self.removals: dict[str, int] = {}
        self.scanning = False
        self.dirty = False
        self.reader: threading.Thread | None = None
        self.resumes: dict[str, _Resume] = {}

    # -- the snapshot ----------------------------------------------------------------

    def listing(self) -> dict[str, Any] | None:
        """The last inventory snapshot with its items, docs and errors; None when there is none
        or it is still scanning. Read again only when its id changes."""
        try:
            head = self.hage.sessions.inventory(limit=1)
        except Exception:  # noqa: BLE001 - no scan has run yet: there are no labels
            return None
        if head["scanning"] or not head["inventoryId"]:
            return None
        with self.lock:
            cached = self.snapshot
        if cached is not None and cached["inventoryId"] == head["inventoryId"]:
            return cached
        inv, items, offset = head["inventoryId"], [], 0
        while True:
            page = self.hage.sessions.inventory(inventoryId=inv, offset=offset, limit=PAGE)
            if page["scanning"] or page["inventoryId"] != inv:
                return None
            items += page["items"]
            if page["nextOffset"] is None:
                break
            offset = page["nextOffset"]
        snap = {
            "inventoryId": inv,
            "items": items,
            "docs": [label_doc(i) for i in items],
            "errors": head["errors"],
            "at": head.get("scannedAt"),
        }
        with self.lock:
            self.snapshot = snap
        return snap

    def picks(self) -> dict[str, dict[str, Any]]:
        return {key[len(PICK) :]: entry for key, entry in self.hage.state.items(PICK)}

    # -- labels ----------------------------------------------------------------------

    def refresh(self) -> None:
        """Make the On disk labels match the last snapshot, plus the index set's own labels.
        With no snapshot, only the index set's labels are written; the others stay."""
        held = self.held()
        snap = self.listing()
        picked = [
            label_doc(entry) for binding, entry in self.picks().items() if binding not in held
        ]
        if snap is None:
            self.open_index().sync_disk(picked, keep_others=True, held=held)
            return
        docs: dict[str, Doc] = {}
        for doc in snap["docs"]:
            if doc.key not in held:
                docs[doc.key] = doc
        for doc in picked:
            docs.setdefault(doc.key, doc)
        self.open_index().sync_disk(list(docs.values()), keep_others=False, held=held)

    # -- upkeep: the index set's messages ----------------------------------------------

    def forget_reads(self) -> None:
        """A new `search.db` holds no messages of the index set: each pick is read again."""
        for binding in self.picks():
            with self.lock:
                entry = self.hage.state.get(PICK + binding)
                if entry is not None and entry.get("stat") is not None:
                    self.hage.state.put(PICK + binding, {**entry, "stat": None})

    def upkeep(self) -> None:
        """Read again every pick whose file changed. One thread at a time; a request that
        comes while it runs is kept, and the thread runs once more."""
        with self.lock:
            self.dirty = True
            if self.reader is not None:
                return
            self.reader = threading.Thread(
                target=self._read_pending, name="search-disk", daemon=True
            )
            self.reader.start()

    def _read_pending(self) -> None:
        while True:
            with self.lock:
                if not self.dirty:
                    self.reader = None
                    return
                self.dirty = False
            try:
                self._pass()
            except Exception:  # noqa: BLE001 - the next request tries again
                log.exception("search: reading the index set")

    def _pass(self) -> None:
        if self.first_pass:
            if self.open_index().created:
                self.forget_reads()
            self.first_pass = False
        snap = self.listing()
        if snap is None:
            return
        by_binding = {binding_of(i["agent"], i["agentSessionId"]): i for i in snap["items"]}
        held = self.held()
        for binding, entry in self.picks().items():
            item = by_binding.get(binding)
            if item is None or binding in held:
                continue
            stat = stat_of(item.get("path"), item.get("lastActivityAt"))
            if stat is None or stat == entry.get("stat"):
                continue
            with self.lock:
                self.busy.add(binding)
            try:
                self._read_all(binding, item, stat)
            finally:
                with self.lock:
                    self.busy.discard(binding)

    def _unindexed_since(self, binding: str, removals: int) -> bool:
        """Caller holds the lock. A pick unindexed since its read began has lost the pages read."""
        return self.removals.get(binding, 0) != removals

    def _read_all(self, binding: str, item: dict[str, Any], stat: list[float]) -> None:
        cursor: dict[str, Any] | None = None
        first = True
        with self.lock:
            removals = self.removals.get(binding, 0)
        while True:
            read = self.hage.transcripts.disk(
                item["agent"], item["agentSessionId"], cursor, READ_BUDGET
            )
            docs = message_docs(read["messages"], binding)
            with self.lock:
                if self.hage.state.get(PICK + binding) is None or self._unindexed_since(
                    binding, removals
                ):
                    return
                if first:
                    self.open_index().replace_messages(binding, docs)
                    first = False
                else:
                    self.open_index().add_messages(binding, None, docs)
            cursor = read["cursor"]
            if not read["truncated"]:
                break
        with self.lock:
            entry = self.hage.state.get(PICK + binding)
            if entry is not None and not self._unindexed_since(binding, removals):
                self.hage.state.put(
                    PICK + binding, {**entry, "stat": stat, "indexedAt": time.time()}
                )

    # -- the picker ------------------------------------------------------------------

    def view(self, _p: None = None, _call: Any = None) -> dict[str, Any]:
        self.upkeep()
        snap = self.listing()
        held = self.held()
        picks = self.picks()
        with self.lock:
            busy = set(self.busy)
            scanning = self.scanning
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        in_snapshot: set[str] = set()
        for item in snap["items"] if snap else ():
            binding = binding_of(item["agent"], item["agentSessionId"])
            in_snapshot.add(binding)
            cwd = item.get("cwd") or ""
            is_temp = temporary(cwd)
            group = groups.setdefault(
                (item["agent"], "" if is_temp else cwd),
                {
                    "agent": item["agent"],
                    "cwd": None if is_temp else cwd,
                    "temporary": is_temp,
                    "sessions": [],
                },
            )
            group["sessions"].append(
                {
                    "key": binding,
                    "agent": item["agent"],
                    "agentSessionId": item["agentSessionId"],
                    "title": _title(item),
                    "agentTitle": item.get("agentTitle"),
                    "firstPrompt": item.get("firstPrompt"),
                    "cwd": cwd,
                    "path": item.get("path"),
                    "lastActivityAt": item.get("lastActivityAt"),
                    "state": self._state(binding, picks, busy, held),
                    "place": held.get(binding),
                }
            )
        rows = []
        for group in groups.values():
            sessions = sorted(group["sessions"], key=lambda s: -(s["lastActivityAt"] or 0))
            rows.append(
                {
                    **group,
                    "sessions": sessions,
                    "count": len(sessions),
                    "indexed": sum(s["state"] in ("indexed", "reading") for s in sessions),
                    "inHage": sum(s["state"] == "held" for s in sessions),
                    "lastActivityAt": max((s["lastActivityAt"] or 0 for s in sessions), default=0),
                }
            )
        rows.sort(key=lambda g: (g["agent"], -g["lastActivityAt"]))
        agents = {
            a: {"agent": a, "count": 0, "indexed": 0, "inHage": 0}
            for a in sorted({g["agent"] for g in rows} | set(self.hage.agents.list()))
        }
        for group in rows:
            agents[group["agent"]]["count"] += group["count"]
            agents[group["agent"]]["indexed"] += group["indexed"]
            agents[group["agent"]]["inHage"] += group["inHage"]
        return {
            "snapshot": {
                "inventoryId": snap["inventoryId"] if snap else None,
                "at": snap["at"] if snap else None,
                "scanning": scanning,
            },
            "errors": snap["errors"] if snap else [],
            "agents": list(agents.values()),
            "groups": rows,
            "indexSet": [
                {
                    "key": binding,
                    "agent": entry["agent"],
                    "agentSessionId": entry["agentSessionId"],
                    "title": _title(entry),
                    "path": entry.get("path"),
                    "cwd": entry.get("cwd"),
                    "lastActivityAt": entry.get("lastActivityAt"),
                    "indexedAt": entry.get("indexedAt"),
                    "inSnapshot": binding in in_snapshot,
                    "state": "ok"
                    if stat_of(entry.get("path"), entry.get("lastActivityAt"))
                    else "gone",
                }
                for binding, entry in sorted(picks.items())
            ],
        }

    @staticmethod
    def _state(binding: str, picks: dict[str, Any], busy: set[str], held: dict[str, str]) -> str:
        if binding in held:
            return "held"
        if binding in busy:
            return "reading"
        return "indexed" if binding in picks else "none"

    def rescan(self, _p: None = None, _call: Any = None) -> dict[str, Any]:
        with self.lock:
            if self.scanning:
                return {"scanning": True, "started": False}
            self.scanning = True
        threading.Thread(target=self._scan, name="search-scan", daemon=True).start()
        return {"scanning": True, "started": True}

    def _scan(self) -> None:
        try:
            page = self.hage.sessions.inventory(scan=True, limit=1)
            deadline = time.monotonic() + SCAN_WAIT
            while page["scanning"] and time.monotonic() < deadline:
                time.sleep(0.5)
                page = self.hage.sessions.inventory(inventoryId=page["inventoryId"], limit=1)
            if page["scanning"]:
                log.warning("search: the On disk scan runs past %s s", SCAN_WAIT)
                return
            self.refresh()
            self.upkeep()
        except Exception:  # noqa: BLE001 - the scan's failure is in the log; labels stay
            log.exception("search: the On disk scan")
        finally:
            with self.lock:
                self.scanning = False

    # -- the index set ----------------------------------------------------------------

    def index(self, p: TargetsParams, _call: Any = None) -> dict[str, Any]:
        targets = p.targets
        snap = self.listing()
        if snap is None:
            raise ValueError("no On disk scan yet: run the rescan first")
        held = self.held()
        picked: list[str] = []
        skipped: list[dict[str, str]] = []
        for target in targets:
            found = matches(target, snap["items"])
            if not found:
                skipped.append({"target": target, "reason": "not in the last scan"})
            for item in found:
                binding = binding_of(item["agent"], item["agentSessionId"])
                if binding in held:
                    skipped.append({"target": target, "reason": "hage holds it: searched already"})
                elif self.hage.state.get(PICK + binding) is None:
                    entry = {field: item.get(field) for field in ENTRY}
                    self.hage.state.put(PICK + binding, {**entry, "stat": None, "indexedAt": None})
                    picked.append(binding)
        self.refresh()
        self.upkeep()
        return {"picked": picked, "skipped": skipped}

    def unindex(self, p: TargetsParams, _call: Any = None) -> dict[str, Any]:
        targets = p.targets
        entries = list(self.picks().values())
        removed: list[str] = []
        unknown: list[str] = []
        for target in targets:
            found = matches(target, entries)
            if not found:
                unknown.append(target)
            for entry in found:
                binding = binding_of(entry["agent"], entry["agentSessionId"])
                if binding not in removed:
                    with self.lock:
                        self.hage.state.delete(PICK + binding)
                        self.open_index().drop_messages(binding)
                        self.removals[binding] = self.removals.get(binding, 0) + 1
                    removed.append(binding)
        self.refresh()
        return {"removed": removed, "unknown": unknown}

    # -- resume ----------------------------------------------------------------------

    def _entry(self, key: str) -> dict[str, Any] | None:
        """The entry of a binding: its index-set pick, else its row of the last scan."""
        entry = self.hage.state.get(PICK + key)
        if entry is not None:
            return entry
        snap = self.listing()
        return next(
            (
                i
                for i in (snap["items"] if snap else ())
                if binding_of(i["agent"], i["agentSessionId"]) == key
            ),
            None,
        )

    def check(self, p: KeyParams, _call: Any = None) -> dict[str, Any]:
        return self.check_entry(p.key)

    def check_entry(
        self, key: str, entry: dict[str, Any] | None = None, *, transcript: bool = True
    ) -> dict[str, Any]:
        """What a Resume needs, one check each: the working folder, the transcript, and no
        process writing it. `ok` when every check passes. `entry` is the session's folder and
        transcript when it is not On disk; a forgotten session has no transcript to check."""
        if entry is None:
            entry = self._entry(key)
        if entry is None:
            raise ValueError(f"{key} is not in the last On disk scan: run the rescan first")
        checks = []
        cwd = entry.get("cwd")
        if cwd:
            folder = os.path.isdir(cwd)
            checks.append(
                _check(
                    "folder",
                    folder,
                    f"the working folder {cwd} is gone",
                    "Check again once it is back",
                )
            )
        if transcript:
            path = entry.get("path")
            file = store_file(path) if path else None
            present = bool(file) and os.path.isfile(file)
            checks.append(
                _check(
                    "transcript", present, "the conversation is not on disk any more", "Check again"
                )
            )
            if present:
                try:
                    written = self.hage.transcripts.written(entry["agent"], path)
                except OperationUnavailable, sqlite3.Error:
                    checks.append(_check("writer", False, UNKNOWN_WRITER, "Check again"))
                else:
                    quiet = not written["busy"] and (
                        written["writtenAt"] is None
                        or time.time() - written["writtenAt"] >= QUIET_SECONDS
                    )
                    checks.append(
                        _check(
                            "writer",
                            quiet,
                            "a process writes the conversation now",
                            "Check again when it stops",
                        )
                    )
        return {"key": key, "ok": all(c["ok"] for c in checks), "checks": checks}

    def resume(self, p: ResumeParams, _call: Any = None) -> dict[str, Any]:
        """Adopt a session on disk by its binding, then resume it. A check that fails refuses
        before anything is adopted; an attempt already running is waited for, not started again."""
        key, model, effort, caller = p.key, p.model, p.effort, caller_of(_call)
        if key not in self.resumes:
            agent, _, sid = key.partition("/")
            if binding_of(agent, sid) in self.held():
                raise ValueError(f"{key} is in hage already: resume it from its own row")
            if self._entry(key) is None:
                raise ValueError(f"{key} is not in the last On disk scan: run the rescan first")
            failed = [c["reason"] for c in self.check_entry(key)["checks"] if not c["ok"]]
            if failed:
                raise ValueError("; ".join(failed))

            def work(update: Callable[..., None]) -> None:
                adopted = self.hage.sessions.adoptBinding(agent, sid)
                update(sessionId=adopted["sessionId"], adopted=adopted["adopted"])
                self.upsert(adopted["sessionId"])
                resumed = self.hage.sessions.resume(
                    adopted["sessionId"], model, effort, caller=caller
                )
                update(resumed=True, warning=resumed.get("warning"))

            return self._attempt(key, work)
        return self._attempt(key, None)

    def resume_held(
        self,
        session_id: str,
        key: str,
        model: str | None,
        effort: str | None,
        caller: Caller | None,
    ) -> dict[str, Any]:
        """Resume a session hage holds (its exit is seen): the same conversation, no adoption."""

        def work(update: Callable[..., None]) -> None:
            resumed = self.hage.sessions.resume(session_id, model, effort, caller=caller)
            update(sessionId=session_id, resumed=True, warning=resumed.get("warning"))

        return self._attempt(key, work)

    def _attempt(
        self, key: str, work: Callable[[Callable[..., None]], None] | None
    ) -> dict[str, Any]:
        attempt = self.resumes.get(key)
        if attempt is None:
            assert work is not None
            attempt = _Resume(work)
            self.resumes[key] = attempt
            attempt.thread.start()
        attempt.thread.join(RESUME_WAIT)
        if attempt.thread.is_alive():
            return {**attempt.snapshot(), "pending": True}
        del self.resumes[key]
        if attempt.failure is not None:
            raise attempt.failure
        return {**attempt.snapshot(), "pending": False}

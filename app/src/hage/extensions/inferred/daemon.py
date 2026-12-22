"""Inferred (Activity and Subject): a model's line per session, off the poll, kept across restarts.

Pushed to the row as `ext.inferred.{subject, activity, activityAt}`. The cache is the only
thing that keeps a row's name stable — the model cannot be made deterministic — so it lives
in `hage.state`, under `<session>:activity` and `<session>:subject`.

- **Activity** is keyed on the file's inode and size.
- **Subject** is keyed on the prefix it read: the whole cursor plus a hash of the 4 KB
  before its end, because the cursor's own head hash covers at most 4,352 bytes. It
  recomputes only when that prefix renders to under 75% of the file now, or when its task
  changed (a hash of the task's id and description).

A suggested session name (`suggestName`, #406) reads only the short sources core's name
advice reads, never the transcript, and is folded and checked as that advice is. No cache.

Either kind runs at most once per `MIN_INTERVAL` for a session. A failed try waits longer
before the next: the wait doubles with each failure, up to `BACKOFF_CAP`. A success, a changed
task or a restart of the daemon starts the wait again. A line reports what the
conversation says; it does not check the work. What it may not do is imply time the
transcript cannot show, so a guard after the model drops such a line rather than editing it,
and the row falls back to its verbatim prose.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Iterable
from typing import Any, NamedTuple

from pydantic import BaseModel, RootModel

from hage.extension_api import Hage, ModelUnavailable, change_key, store_file

MIN_INTERVAL = 60.0
BACKOFF_CAP = 3600.0
WORKERS = 2
TAIL_BUDGET = 256 * 1024
SUBJECT_BUDGET = 400 * 1024
WHOLE_FILE = 1 << 40
SUBJECT_RATIO = 0.75
PREFIX_TAIL = 4096
ACTIVITY_RECORDS = 12
MIN_ACTIVITY_RECORDS = 4
MIN_SUBJECT_BYTES = 1024
KINDS = ("activity", "subject")
SOURCE_CHARS = 300
TASK_CHARS = 400

ACTIVITY_SYSTEM = """You are given the LAST few records of one AI coding-agent session's
transcript, oldest first. You are NOT given the beginning of the session.

Say what these records show the agent doing, as one verb phrase of under 16 words with
no tense, for example "editing the cache key in prose.py". Rules:
- Never start with "is", "are", "currently" or "now": the process may have stopped.
- Name the concrete thing (a file, a command, a symbol) when the records show one.
- A claim the records make, state as the agent's claim: "agent reports the tests pass".
- If the records do not show what the agent is doing, write exactly: unclear from the tail

Reply with JSON only: {"line": "<the verb phrase>"}"""

# #48: the noun-phrase shape cut rewording 6x with no loss of subject agreement.
SUBJECT_SYSTEM = """You are given the transcript of one AI coding-agent session, oldest first,
already condensed to one line per record. A long one is cut: its head and newest lines are kept,
with a "[... N lines left out ...]" line between. When the session has a task, the
first line is "Task: ...", the human's description of it.

Name what this session HAS BEEN FOR across its whole span, as a NOUN PHRASE of 2 to 5
words. Rules:
- A noun phrase only: no verb, no "-ing" word, no sentence.
- Lead with the most specific named thing the session works on (a repo, file, system,
  ticket or question), exactly as the transcript spells it.
- With a task: every session in it shares the task, so name what this session does inside
  it. Do not repeat the task's own words unless they are the only subject the transcript shows.
- Do not describe progress, state, or completion.
- If the transcript does not show a subject, write exactly: no subject in the transcript

Reply with JSON only: {"title": "<the noun phrase>"}"""

NAME_SYSTEM = """You name one AI coding-agent session. You are given its short sources, one
per line, most trusted first: Description (the human's), Subject, Reported title, First
message, Directory. Any of them can be missing.

Give a short name that a human can type to address the session. Rules:
- 1 to 4 words, lowercase, joined by "-", at most 64 characters: "refresh-api-docs".
- Name what the session is for, from the sources; prefer the Description.
- Letters, digits, "-" and "_" only. No filler words, no dates, no agent name.

Reply with JSON only: {"name": "<the name>"}"""

SOURCE_LABELS = {
    "description": "Description",
    "subject": "Subject",
    "reportedTitle": "Reported title",
    "firstMessage": "First message",
    "directory": "Directory",
}

_JSON = re.compile(r"\{.*\}", re.S)
_LIVE_TENSE = re.compile(r"^\s*(is|are|currently|now)\b", re.I)
_PROGRESS = re.compile(
    r"\b(ongoing|in[ -]progress|continu\w*|under ?way|still|currently|wip)\b", re.I
)


class Text(RootModel[str]):
    pass


class At(RootModel[float]):
    pass


class Status(BaseModel):
    queued: int
    running: int


class SuggestFor(BaseModel):
    sessionId: str


class Suggested(BaseModel):
    sessionId: str
    name: str | None
    source: str
    error: str | None


class CanSuggest(BaseModel):
    ok: bool


def _parse(text: str) -> dict[str, Any]:
    match = _JSON.search(text or "")
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def activity_line(model: Any, updates: list[dict[str, Any]]) -> str | None:
    selected = updates[-ACTIVITY_RECORDS:]
    if len(selected) < MIN_ACTIVITY_RECORDS:
        return None
    line = _parse(model.complete(ACTIVITY_SYSTEM, model.render(selected), kind="activity")).get(
        "line"
    )
    if not isinstance(line, str) or line.strip().lower() == "unclear from the tail":
        return None
    if _LIVE_TENSE.search(line):
        return None
    return line.strip() or None


def subject_title(model: Any, updates: list[dict[str, Any]], task: str | None = None) -> str | None:
    body = model.render(updates)
    if len(body.encode()) < MIN_SUBJECT_BYTES:
        return None
    if task:
        body = f"Task: {task}\n\n{body}"
    body = _within(body, SUBJECT_BUDGET)
    title = _parse(model.complete(SUBJECT_SYSTEM, body, kind="subject")).get("title")
    if not isinstance(title, str):
        return None
    title = title.strip()
    if title.lower() == "no subject in the transcript" or _PROGRESS.search(title):
        return None
    return title or None


def _within(text: str, budget: int) -> str:
    """Over `budget` bytes: the first lines and the newest lines, with one marker between."""
    if len(text.encode()) <= budget:
        return text
    lines = text.split("\n")
    room = budget - len(_left_out(len(lines)).encode())
    head = _fit(lines, room // 2)
    tail = _fit(reversed(lines[len(head) :]), room - _size(head))
    tail.reverse()
    return "\n".join([*head, _left_out(len(lines) - len(head) - len(tail)), *tail])


def _left_out(count: int) -> str:
    return f"[... {count} lines left out ...]"


def _line_size(line: str) -> int:
    return len(line.encode()) + 1


def _size(lines: list[str]) -> int:
    return sum(_line_size(line) for line in lines)


def _fit(lines: Iterable[str], room: int) -> list[str]:
    kept: list[str] = []
    used = 0
    for line in lines:
        used += _line_size(line)
        if used > room:
            break
        kept.append(line)
    return kept


def name_prompt(sources: list[dict[str, str]]) -> str:
    return "\n".join(
        f"{SOURCE_LABELS.get(s['source'], s['source'])}: {' '.join(s['text'].split())[:SOURCE_CHARS]}"
        for s in sources
    )


def suggest_name(hage: Hage, params: Any, call: Any) -> dict[str, Any]:
    """Saves nothing; `error` says why there is no name."""
    out = {"sessionId": params.sessionId, "name": None, "source": "model", "error": None}
    try:
        session_id = hage.sessions.resolve(params.sessionId)["id"]
    except LookupError as no:
        return {**out, "error": str(no)}
    out["sessionId"] = session_id
    model = hage.model
    if model is None:
        return {**out, "error": "no model: model summaries are off"}
    sources = hage.sessions.nameSources(session_id)
    try:
        reply = _parse(model.complete(NAME_SYSTEM, name_prompt(sources))).get("name")
    except ModelUnavailable as exc:
        return {**out, "error": f"model unavailable: {exc}"}
    name = hage.sessions.foldName(reply, session_id) if isinstance(reply, str) else None
    return {**out, "name": name, "error": None if name else "the model gave no name"}


def _task_of(
    hage: Hage, session: dict[str, Any], known: dict[str, dict[str, Any]]
) -> tuple[str | None, str | None]:
    """The key the Subject is kept under (a hash of the task id and its description), and the
    description its prompt gets. `known` holds each task read in one pass."""
    task_id = session.get("taskId")
    if not task_id:
        return None, None
    if task_id not in known:
        known[task_id] = hage.tasks.get(task_id) or {}
    description = known[task_id].get("description") or ""
    key = hashlib.sha256(json.dumps([task_id, description]).encode()).hexdigest()[:32]
    return key, " ".join(description.split())[:TASK_CHARS] or None


class _Failure(NamedTuple):
    task: str | None
    at: float
    count: int


class _Queued(NamedTuple):
    order: tuple[Any, ...]
    session: dict[str, Any]
    task: str | None


def _backoff(count: int) -> float:
    """The wait after `count` failed tries: MIN_INTERVAL, doubled per failure, capped."""
    # Capping the exponent keeps a long run of failures from overflowing the float.
    return min(MIN_INTERVAL * 2 ** min(count - 1, 16), BACKOFF_CAP)


def _tail_hash(path: str, offset: int) -> str:
    with open(path, "rb") as fh:
        fh.seek(max(0, offset - PREFIX_TAIL))
        return hashlib.sha256(fh.read(min(offset, PREFIX_TAIL))).hexdigest()[:32]


def _plain(st: os.stat_result, wal: os.stat_result | None) -> list[float]:
    key = [st.st_ino, st.st_size]
    return key if wal is None else [*key, wal.st_size, wal.st_mtime_ns]


def _seen(path: str, activity_at: float | None) -> list[float]:
    key = change_key(path, activity_at, _plain)
    if key is None:
        raise FileNotFoundError(path)
    return key


class Inferred:
    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self._lock = threading.RLock()
        self._state: dict[tuple[str, str], dict[str, Any]] | None = None
        self._failed: dict[tuple[str, str], _Failure] = {}
        self._queue: dict[tuple[str, str], _Queued] = {}
        self._running: set[tuple[str, str]] = set()
        self._workers = 0
        self._pushed = False
        self._gone: set[str] = set()
        self._generations: dict[str, int] = {}

    # -- the triggers ------------------------------------------------------------

    def found(self, event: Any) -> None:
        session = self.hage.sessions.get(event.sessionId)
        if session is not None:
            with self._lock:
                self._gone.discard(event.sessionId)
        self._consider([session])

    def swept(self, event: Any) -> None:
        sessions = self.hage.sessions.list()
        if not self._pushed:
            self._pushed = True
            for s in sessions:
                for kind in KINDS:
                    self._push(s["id"], kind)
        self._consider(sessions)

    def forgotten(self, event: Any) -> None:
        with self._lock:
            self._gone.add(event.sessionId)
            self._generations[event.sessionId] = self._generations.get(event.sessionId, 0) + 1
            for kind in KINDS:
                self._loaded().pop((event.sessionId, kind), None)
                self._failed.pop((event.sessionId, kind), None)
                self._queue.pop((event.sessionId, kind), None)
        for kind in KINDS:
            self.hage.state.delete(f"{event.sessionId}:{kind}")

    def status(self, params: Any, call: Any) -> dict[str, int]:
        with self._lock:
            return {"queued": len(self._queue), "running": len(self._running)}

    # -- scheduling --------------------------------------------------------------

    def _loaded(self) -> dict[tuple[str, str], dict[str, Any]]:
        if self._state is None:
            self._state = {}
            for key, value in self.hage.state.items():
                session_id, _, kind = key.rpartition(":")
                self._state[(session_id, kind)] = value
        return self._state

    def _consider(self, sessions: list[dict[str, Any] | None]) -> None:
        if self.hage.model is None:
            return
        now = time.time()
        known: dict[str, dict[str, Any]] = {}
        tasks = []
        for s in sessions:
            if not s or s["archived"] or not s["transcript"]:
                continue
            try:
                tasks.append((s, _task_of(self.hage, s, known)[0]))
            except Exception as exc:  # noqa: BLE001
                self.hage.log.debug("%s: its task is not read: %s", s["id"], exc)
        with self._lock:
            for s, task in tasks:
                if s["id"] in self._gone:
                    continue
                try:
                    seen = _seen(s["transcript"], s["lastActivityAt"])
                except OSError:
                    continue
                for kind in KINDS:
                    key = (s["id"], kind)
                    kind_task = task if kind == "subject" else None
                    if self._stale(key, seen, now, kind_task):
                        self._queue[key] = _Queued(
                            (not s["live"], -(s["lastActivityAt"] or 0)), s, kind_task
                        )
            while self._queue and self._workers < WORKERS:
                self._workers += 1
                threading.Thread(target=self._work, name="inferred", daemon=True).start()

    def _stale(self, key: tuple[str, str], seen: list[int], now: float, task: str | None) -> bool:
        if key in self._running or key in self._queue:
            return False
        state = self._loaded().get(key)
        if state and state.get("seen") == seen and state.get("task") == task:
            return False
        failure = self._failed.get(key)
        if failure is not None and failure.task == task:
            return now - failure.at >= _backoff(failure.count)
        return state is None or now - state.get("ran_at", 0.0) >= MIN_INTERVAL

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._workers -= 1
                    return
                key = min(self._queue, key=lambda k: self._queue[k].order)
                queued = self._queue.pop(key)
                session, task = queued.session, queued.task
                self._running.add(key)
                before = self._loaded().get(key)
                generation = self._generations.get(key[0], 0)
            model = self.hage.model
            if model is None:
                # Model summaries are off, or this copy was reloaded or switched off.
                with self._lock:
                    self._queue.clear()
                    self._running.discard(key)
                continue
            try:
                job = self._activity if key[1] == "activity" else self._subject
                state = job(model, session, before)
                with self._lock:
                    if key[0] in self._gone or generation != self._generations.get(key[0], 0):
                        continue
                    self._loaded()[key] = state
                    self._failed.pop(key, None)
                    self.hage.state.put(f"{key[0]}:{key[1]}", state)
                    self._push(key[0], key[1])
            except ModelUnavailable as exc:
                if self._fail(key, generation, task):
                    self.hage.log.warning("%s for %s: model unavailable: %s", key[1], key[0], exc)
            except FileNotFoundError:
                self._fail(key, generation, task)
            except Exception as exc:  # noqa: BLE001
                # One unreadable transcript must not stop the fleet's other lines.
                if self._fail(key, generation, task):
                    self.hage.log.warning(
                        "%s for %s: %s: %s", key[1], key[0], type(exc).__name__, exc
                    )
            finally:
                with self._lock:
                    self._running.discard(key)
                    restored = key[0] not in self._gone and generation != self._generations.get(
                        key[0], 0
                    )
                if restored:
                    self._consider([self.hage.sessions.get(key[0])])

    def _fail(self, key: tuple[str, str], generation: int, task: str | None) -> bool:
        """Records a failed try. True when its back-off step is new, so the caller logs it."""
        with self._lock:
            if generation != self._generations.get(key[0], 0):
                return False
            previous = self._failed.get(key)
            count = previous.count + 1 if previous is not None and previous.task == task else 1
            self._failed[key] = _Failure(task, time.time(), count)
            return (
                count == 1
                or _backoff(count) != _backoff(count - 1)
                or _backoff(count) == BACKOFF_CAP
            )

    def _push(self, session_id: str, kind: str) -> None:
        """Under the lock, so that two workers cannot push an older value last."""
        with self._lock:
            state = self._loaded().get((session_id, kind)) or {}
            if kind == "subject":
                self.hage.session.set(session_id, "subject", state.get("text"))
            else:
                self.hage.session.set(session_id, "activity", state.get("text"))
                self.hage.session.set(session_id, "activityAt", state.get("at"))

    # -- the jobs, on a worker thread -------------------------------------------

    def _activity(
        self, model: Any, s: dict[str, Any], state: dict[str, Any] | None
    ) -> dict[str, Any]:
        seen = _seen(s["transcript"], s["lastActivityAt"])
        updates = self.hage.transcripts.tail(s["id"], TAIL_BUDGET)["updates"]
        line = activity_line(model, updates)
        at = next(
            (
                u["_meta"]["timestamp"]
                for u in reversed(updates)
                if (u.get("_meta") or {}).get("timestamp")
            ),
            None,
        )
        return {
            "seen": seen,
            "text": line,
            "at": at if line else None,
            "ran_at": time.time(),
        }

    def _subject(
        self, model: Any, s: dict[str, Any], state: dict[str, Any] | None
    ) -> dict[str, Any]:
        path = store_file(s["transcript"])
        st = os.stat(path)
        seen = _seen(s["transcript"], s["lastActivityAt"])
        task, description = _task_of(self.hage, s, {})
        if state and state.get("task") == task and _prefix_holds(path, st, state):
            delta = self.hage.transcripts.read(s["id"], state["seen_cursor"], WHOLE_FILE)
            if not delta["reset"]:
                now = state["rendered_now"] + _rendered(model, delta["updates"])
                base = state["rendered_n"]
                grown = base < SUBJECT_RATIO * now
                gated_open = base < MIN_SUBJECT_BYTES <= now
                if not (grown or gated_open):
                    return {
                        **state,
                        "seen": seen,
                        "seen_cursor": delta["cursor"],
                        "rendered_now": now,
                        "ran_at": time.time(),
                    }

        whole = self.hage.transcripts.read(s["id"], None, WHOLE_FILE)
        title = subject_title(model, whole["updates"], description)
        size = _rendered(model, whole["updates"])
        n = {"inode": st.st_ino, "offset": whole["offset"]}
        return {
            "text": title,
            "task": task,
            "n": n,
            "n_tail": _tail_hash(path, n["offset"]),
            "rendered_n": size,
            "rendered_now": size,
            "seen_cursor": whole["cursor"],
            "seen": seen,
            "calculated_at": time.time(),
            "ran_at": time.time(),
        }


def _rendered(model: Any, updates: list[dict[str, Any]]) -> int:
    return len(model.render(updates).encode())


def _prefix_holds(path: str, st: os.stat_result, state: dict[str, Any]) -> bool:
    """The bytes the Subject read are still the bytes before its end. The read from
    `seen_cursor` checks the head; this checks the 4 KB before the end."""
    n = state["n"]
    return (
        st.st_ino == n["inode"]
        and st.st_size >= n["offset"]
        and _tail_hash(path, n["offset"]) == state["n_tail"]
    )


def register(hage: Hage) -> None:
    inferred = Inferred(hage)
    for key, model in (("subject", Text), ("activity", Text), ("activityAt", At)):
        hage.session.field(key, model)
    hage.on("session.found", inferred.found)
    hage.on("turn.ended", inferred.found)
    hage.on("sweep.done", inferred.swept)
    hage.on("session.forgotten", inferred.forgotten)
    hage.rpc("status", inferred.status, result=Status)
    hage.rpc(
        "suggestName",
        lambda params, call: suggest_name(hage, params, call),
        params=SuggestFor,
        result=Suggested,
        web=True,
    )
    hage.rpc(
        "canSuggest",
        lambda params, call: {"ok": hage.model is not None},
        result=CanSuggest,
        web=True,
    )
    hage.doctor.feature(
        "lines",
        "Subject and Activity",
        impact="hage writes no Subject or Activity line on a session",
        needs=("model",),
        group="inference",
    )
    hage.doctor.feature(
        "names",
        "Suggested session name",
        impact="hage name --suggest and the naming dialog's Suggest with a model are not there",
        needs=("model",),
        group="inference",
    )

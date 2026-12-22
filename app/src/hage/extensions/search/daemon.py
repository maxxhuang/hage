"""Search over sessions, tasks, messages and artifacts, in `search.db`: a derived index in the hage home.

- The index holds the labels a session or task shows, and a session's Session ask. An artifact
  holds its labels and, for a text file, the file's first 512 KB. It is made again from those
  when the file is deleted or its format changes.
- A session keys on its binding (`agent/agentSessionId`), or `session/<id>` until it has one.
  Its place is `live`, `archived`, or `forgotten` (a Forget that kept its tombstone). A Forget
  that keeps nothing removes its rows; a Restore brings the same original id back.
- Messages: each feed `text` message of a session (no tool input, no tool results, no injected
  user text), keyed on the binding and its position. A message takes its session's place, task
  and title from the session's labels, and keeps its text when the transcript is gone.
- Backfill: a session that was there before the messages extractor was on is read again from its
  start, one session at a time, newest first. Its progress shows in the search result and in
  `hage doctor`.
- On disk: the labels of the last inventory scan (place `disk`), and the index set's messages, read
  from the transcripts without adopting (`disk.py`). A binding that hage holds is not a disk row.
- Text match: `contains` (a substring, any case) and BM25 over FTS5 `trigram` (the words of three
  or more characters, all of them). A query under three characters is `contains` only.
- Meaning match (the `search` extra, the setting `meaning`, and the model switch): the vectors of
  `meaning.py`. A meaning hit (no word match) must reach the cut, the setting `meaningCut`
  (50 % by default); a query with fewer than three text hits in all gets the gate instead. A
  search loads the model; when meaning search does not run, the result's `meaning` says why.
- Order of a kind (`sort`): Best match puts the Exact words hits first (they contain the whole
  query; BM25, then newest), then the Related hits: the other text hits and the meaning hits,
  by the similarity of their best chunk. Without a query vector, Related keeps the word order.
  Most recent puts all of them newest first. Each kind answers one page of its whole list
  (`offset`, `limitPerKind`), with its `count`, and `exactTotal` and `relatedTotal` for Best
  match. Each hit says its `level` (exact, words or meaning) and its similarity (`score`).
- Upkeep: a session found or archived event marks only its own session's rows; a sweep, a task
  or a forget event marks everything. The next search brings the index up to date, so an event
  never builds session forms on its own.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, RootModel

from hage.extension_api import (
    Batch,
    CommandCall,
    CommandResult,
    Finds,
    Found,
    Hage,
    LookedBack,
    store_file,
)

from . import artifacts
from .cli import command
from .disk import KeyParams, OnDisk, ResumeParams, TargetsParams, caller_of
from .meaning import (
    BATCH,
    CHUNK,
    GATE_BELOW,
    MIN_QUERY,
    MODEL,
    MODEL_DIR,
    NO_VECTORS,
    SHORT_QUERY,
    VECTOR_CUT,
    VECTOR_SCHEMA,
    VECTORS,
    Candidate,
    Meaning,
    NoMeaning,
    chunks,
    drop_doc,
    meta,
    model_present,
    pending,
    pick,
    stats,
)
from .model import ORDINALS, Doc, binding_of, card_title, labelled, message_docs
from .worker import MeaningWorker

FORMAT = 3
DB = "search.db"
KINDS = ("sessions", "tasks", "messages", "artifacts")
PLACES = ("live", "exited", "archived", "forgotten", "disk")
CLOSED = ("archived", "forgotten", "disk")
ARTIFACT_STATUSES = ("found", "kept", "dismissed", "hidden")
SHOWN_ARTIFACT_STATUSES = ("kept", "found")
SNIPPET = 120
STATE_CHUNK = 500
MATCH_LINES = 40
EXTRACTOR = "messages"
LOOK_BACK_TIMEOUT = 600.0
BACKFILL_EVERY = 30.0
TICK_SECONDS = 60
EXTRA = "the hage[search] extra (meaning search)"

TEXT_SCHEMA = """
CREATE TABLE doc (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    session_id TEXT,
    task_id TEXT,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    place TEXT NOT NULL,
    binding TEXT,
    seq INTEGER,
    last_activity REAL NOT NULL,
    extra TEXT NOT NULL,
    sig TEXT NOT NULL,
    UNIQUE (kind, key)
);
CREATE INDEX doc_binding ON doc (kind, binding);
CREATE INDEX doc_seq ON doc (kind, binding, seq);
CREATE VIRTUAL TABLE doc_fts USING fts5(text, tokenize = 'trigram');
CREATE TABLE backfilled (binding TEXT PRIMARY KEY);
"""
SCHEMA = TEXT_SCHEMA + VECTOR_SCHEMA + f"PRAGMA user_version = {FORMAT};\n"


def fts5_probe() -> Found:
    try:
        probe = sqlite3.connect(":memory:")
        probe.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize = 'trigram')")
        probe.close()
    except sqlite3.Error as exc:
        return Found("broken", "SQLite FTS5 trigram", reason=str(exc))
    return Found("ok", "SQLite FTS5 trigram", found=sqlite3.sqlite_version)


def switch_off(home: str, env: Mapping[str, str], setting_on: bool) -> str | None:
    """Why meaning search is off, else None. Mirrors the model switch (`HAGE_INFERENCE`, and
    the default home): the daemon's `hage.model` is None in the same cases."""
    if not setting_on:
        return "Meaning search is off in Settings"
    value = env.get("HAGE_INFERENCE", "").lower()
    if value in ("off", "0", "no"):
        return "HAGE_INFERENCE=off"
    if value in ("on", "1", "yes"):
        return None
    default = (Path.home() / ".hage").resolve()
    if Path(home).expanduser().resolve() != default:
        return "off outside the default home; HAGE_INFERENCE=on turns it on"
    return None


def embedder_probe() -> Found:
    if importlib.util.find_spec("model2vec") is None:
        return Found("missing", EXTRA, reason="model2vec is not installed")
    try:
        version = importlib.metadata.version("model2vec")
    except importlib.metadata.PackageNotFoundError:
        version = None
    return Found("ok", EXTRA, found=version)


def model_probe(directory: Path) -> Found:
    looked_for = f"the model {MODEL}"
    if model_present(directory):
        return Found("ok", looked_for, found=str(directory))
    return Found(
        "missing", looked_for, reason="not fetched yet; the first meaning search fetches it"
    )


def index_probe(path: Path) -> Found:
    looked_for = "the meaning index"
    if not path.exists():
        return Found("ok", looked_for, found="no index yet")
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            docs, embedded, chunk_rows = stats(db)
        finally:
            db.close()
    except sqlite3.Error as exc:
        return Found("broken", looked_for, reason=str(exc))
    size = sum(p.stat().st_size for p in (path, path.with_name(VECTORS)) if p.exists())
    shown = f"{embedded} of {docs} docs embedded, {chunk_rows} chunks, {size / 1e6:.1f} MB"
    return Found("ok", looked_for, found=shown)


class Index:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.created = False
        self._db = self._open()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        try:
            current = db.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.DatabaseError:
            current = None
        if current != FORMAT:
            db.close()
            self.path.unlink(missing_ok=True)
            db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
            db.executescript(SCHEMA)
            self.created = True
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def _write(self) -> Iterator[None]:
        with self._lock:
            self._db.execute("BEGIN")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def sync(self, kind: str, docs: Iterable[Doc], held: Collection[str] = ()) -> None:
        """`held`: bindings hage holds; their messages stay while the label row is missing."""
        wanted: dict[str, Doc] = {}
        for doc in docs:
            wanted.setdefault(doc.key, doc)
        with self._write():
            for row in self._db.execute(
                "SELECT id, key FROM doc WHERE kind = ? AND NOT (kind = 'sessions' AND place = 'disk')",
                (kind,),
            ).fetchall():
                if row["key"] not in wanted:
                    self._drop(row["id"])
            for doc in wanted.values():
                self._put(doc)
            if kind == "sessions":
                self._collect_messages(held)

    def sync_exited(self, exited: set[str]) -> None:
        """Mark each live session's row `exited` while the session is not running and its end was
        seen, and `live` again otherwise. Called at each search, from the sessions themselves."""
        ids = json.dumps(sorted(exited))
        with self._write():
            self._db.execute(
                "UPDATE doc SET place = 'exited' WHERE kind = 'sessions' AND place = 'live'"
                " AND session_id IN (SELECT value FROM json_each(?))",
                (ids,),
            )
            self._db.execute(
                "UPDATE doc SET place = 'live' WHERE kind = 'sessions' AND place = 'exited'"
                " AND session_id NOT IN (SELECT value FROM json_each(?))",
                (ids,),
            )

    def sync_disk(self, docs: list[Doc], *, keep_others: bool, held: Collection[str] = ()) -> None:
        """The On disk labels: `docs` are the wanted ones. With `keep_others`, the labels that
        are not in `docs` stay (no snapshot to say they are gone)."""
        wanted = {doc.key: doc for doc in docs}
        with self._write():
            if not keep_others:
                for row in self._db.execute(
                    "SELECT id, key FROM doc WHERE kind = 'sessions' AND place = 'disk'"
                ).fetchall():
                    if row["key"] not in wanted:
                        self._drop(row["id"])
            for doc in wanted.values():
                self._put(doc)
            self._collect_messages(held)

    def replace_messages(self, binding: str, messages: list[Doc]) -> bool:
        """Drop the messages of an On disk session and write `messages` in their place. False,
        and nothing written, when the session has no On disk label."""
        with self._write():
            owner = self._db.execute(
                "SELECT task_id, title FROM doc WHERE kind = 'sessions' AND binding = ?"
                " AND place = 'disk'",
                (binding,),
            ).fetchone()
            if owner is None:
                return False
            for row in self._db.execute(
                "SELECT id FROM doc WHERE kind = 'messages' AND binding = ?", (binding,)
            ).fetchall():
                self._drop(row["id"])
            for message in messages:
                self._add(replace(message, place="disk", binding=binding, title=owner["title"]))
            return True

    def drop_messages(self, binding: str) -> None:
        with self._write():
            for row in self._db.execute(
                "SELECT id FROM doc WHERE kind = 'messages' AND binding = ?", (binding,)
            ).fetchall():
                self._drop(row["id"])

    def disk_path(self, binding: str) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT json_extract(extra, '$.path') AS path FROM doc"
                " WHERE kind = 'sessions' AND binding = ?",
                (binding,),
            ).fetchone()
        return row["path"] if row is not None else None

    def upsert(self, doc: Doc) -> None:
        with self._write():
            if doc.session_id is not None:
                for row in self._db.execute(
                    "SELECT id FROM doc WHERE kind = ? AND session_id = ? AND key != ?",
                    (doc.kind, doc.session_id, doc.key),
                ).fetchall():
                    self._drop(row["id"])
            self._put(doc)

    def remove_session(self, session_id: str) -> None:
        with self._write():
            for row in self._db.execute(
                "SELECT id FROM doc WHERE kind = 'sessions' AND session_id = ?", (session_id,)
            ).fetchall():
                self._drop(row["id"])

    def add_messages(self, binding: str, session_id: str, messages: list[Doc]) -> int:
        """Add the messages not yet indexed; each takes its session's labels now, and its
        session's later label changes reach it through `_push`. How many were added."""
        with self._write():
            owner = self._db.execute(
                "SELECT place, task_id, title FROM doc WHERE kind = 'sessions' AND binding = ?",
                (binding,),
            ).fetchone()
            place, task_id, title = (
                (owner["place"], owner["task_id"], owner["title"])
                if owner is not None
                else ("live", None, session_id)
            )
            added = 0
            for message in messages:
                exists = self._db.execute(
                    "SELECT 1 FROM doc WHERE kind = 'messages' AND key = ?", (message.key,)
                ).fetchone()
                if exists is None:
                    self._add(
                        replace(
                            message,
                            session_id=session_id,
                            task_id=task_id,
                            title=title,
                            place=place,
                            binding=binding,
                        )
                    )
                    added += 1
            return added

    def mark_backfilled(self, binding: str) -> None:
        with self._write():
            self._db.execute("INSERT OR IGNORE INTO backfilled (binding) VALUES (?)", (binding,))

    def backfilled(self) -> set[str]:
        with self._lock:
            return {row[0] for row in self._db.execute("SELECT binding FROM backfilled")}

    def _put(self, doc: Doc) -> None:
        old = self._db.execute(
            "SELECT id, sig, last_activity FROM doc WHERE kind = ? AND key = ?",
            (doc.kind, doc.key),
        ).fetchone()
        if old is None:
            self._add(doc)
            self._push(doc)
        elif old["sig"] != doc.sig:
            self._drop(old["id"])
            self._add(doc)
            self._push(doc)
        elif old["last_activity"] != doc.last_activity:
            self._db.execute(
                "UPDATE doc SET last_activity = ? WHERE id = ?", (doc.last_activity, old["id"])
            )

    def _push(self, doc: Doc) -> None:
        """A session's place, task and title are its messages' too."""
        if doc.kind != "sessions" or doc.binding is None:
            return
        self._db.execute(
            "UPDATE doc SET place = ?, task_id = ?, title = ?, session_id = ?"
            " WHERE kind = 'messages' AND binding = ?",
            (doc.place, doc.task_id, doc.title, doc.session_id, doc.binding),
        )

    def _collect_messages(self, held: Collection[str]) -> None:
        """Drop the messages and backfill marks of a binding that has no label row now and
        that hage does not hold."""
        unlabelled = (
            "binding NOT IN (SELECT binding FROM doc"
            " WHERE kind = 'sessions' AND binding IS NOT NULL)"
            " AND binding NOT IN (SELECT value FROM json_each(?))"
        )
        params = (json.dumps(sorted(held)),)
        gone = self._db.execute(
            f"SELECT id FROM doc WHERE kind = 'messages' AND {unlabelled}", params
        ).fetchall()
        for row in gone:
            self._drop(row["id"])
        self._db.execute(f"DELETE FROM backfilled WHERE {unlabelled}", params)

    def _drop(self, rowid: int) -> None:
        drop_doc(self._db, rowid)
        self._db.execute("DELETE FROM doc_fts WHERE rowid = ?", (rowid,))
        self._db.execute("DELETE FROM doc WHERE id = ?", (rowid,))

    def _add(self, doc: Doc) -> None:
        cursor = self._db.execute(
            "INSERT INTO doc (kind, key, session_id, task_id, title, text, place, binding,"
            " seq, last_activity, extra, sig) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                doc.kind,
                doc.key,
                doc.session_id,
                doc.task_id,
                doc.title,
                doc.text,
                doc.place,
                doc.binding,
                doc.seq,
                doc.last_activity,
                json.dumps(doc.extra, sort_keys=True),
                doc.sig,
            ),
        )
        self._db.execute(
            "INSERT INTO doc_fts (rowid, text) VALUES (?, ?)", (cursor.lastrowid, doc.text)
        )

    def artifact_rows(self, session_id: str | None) -> dict[str, sqlite3.Row]:
        with self._lock:
            return {
                row["key"]: row
                for row in self._db.execute(
                    "SELECT id, key, session_id, task_id, place, last_activity, extra FROM doc"
                    " WHERE kind = 'artifacts' AND (? IS NULL OR session_id = ?)",
                    (session_id, session_id),
                ).fetchall()
            }

    def artifact_text(self, rowid: int) -> str:
        with self._lock:
            return self._db.execute("SELECT text FROM doc WHERE id = ?", (rowid,)).fetchone()[0]

    def sync_artifacts(
        self,
        session_id: str | None,
        keep: set[str],
        docs: list[Doc],
        touch: dict[int, float],
    ) -> None:
        with self._write():
            for row in self._db.execute(
                "SELECT id, key FROM doc WHERE kind = 'artifacts' AND (? IS NULL OR session_id = ?)",
                (session_id, session_id),
            ).fetchall():
                if row["key"] not in keep:
                    self._drop(row["id"])
            for doc in docs:
                self._put(doc)
            for rowid, last in touch.items():
                self._db.execute("UPDATE doc SET last_activity = ? WHERE id = ?", (last, rowid))

    def started(self) -> bool:
        with self._lock:
            return meta(self._db, "model") is not None

    def backfill(self, meaning: Meaning, batch: int = BATCH) -> int:
        """Embed the next docs that have no vectors; the number of docs read, 0 when none."""
        with self._lock:
            if not meaning.wanted(self._db):
                return 0
        meaning.load()
        with self._write():
            meaning.ensure_model(self._db)
            todo = pending(self._db, batch)
        if not todo:
            return 0
        plan = [(doc_id, sig, chunks(text)) for doc_id, sig, text in todo]
        vectors = meaning.embed([c for _, _, cs in plan for c in cs])
        items, at = [], 0
        for doc_id, sig, cs in plan:
            items.append((doc_id, sig, vectors[at : at + len(cs)]))
            at += len(cs)
        with self._write():
            meaning.store(self._db, items)
        return len(todo)

    def search(
        self,
        query: str,
        *,
        kinds: Iterable[str],
        places: Iterable[str] | None = None,
        task_ids: Collection[str] | None = None,
        binding: str | None = None,
        since: float | None = None,
        statuses: Iterable[str] | None = None,
        limit: int = 20,
        offset: int = 0,
        sort: str = "best",
        cut: float = VECTOR_CUT,
        meaning: Meaning | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Each kind's page [offset, offset + limit) of its hits in `places` (by default the
        closed places for an empty query), in the order of `sort`. The state counts are over
        every place, whatever `places` is. With `meaning` and a query, the entry "meaning" says
        whether meaning search ran, and why not."""
        q = query.strip()
        kinds = list(kinds)
        if not kinds:
            return {}
        shown = tuple(places) if places is not None else (CLOSED if not q else PLACES)
        shown_statuses = tuple(statuses) if statuses is not None else SHOWN_ARTIFACT_STATUSES
        qvec, why_not = None, None
        if meaning is not None and q:
            if len(q) < MIN_QUERY:
                why_not = SHORT_QUERY
            else:
                try:
                    qvec = meaning.query_vector(q)
                except NoMeaning as exc:
                    why_not = str(exc)
        with self._lock:
            if qvec is not None and not meaning.indexed(self._db, int(qvec.shape[0])):
                qvec, why_not = None, NO_VECTORS
            matched = {
                k: self._matches(k, q, PLACES, task_ids, binding, since, shown_statuses)
                for k in kinds
            }
            ranked = {}
            if qvec is not None:
                ranked = meaning.rank(
                    self._db, qvec, kinds, PLACES, task_ids, binding, since, shown_statuses
                )
            facts = self._facts_of(
                [i for ids, _ in matched.values() for i in ids]
                + [doc_id for cands in ranked.values() for _, doc_id, _ in cands]
            )
            shown_total = sum(
                1 for ids, _ in matched.values() for i in ids if facts[i]["place"] in shown
            )
            all_total = sum(len(ids) for ids, _ in matched.values())
            gate_shown, gate_all = shown_total < GATE_BELOW, all_total < GATE_BELOW
            out: dict[str, dict[str, Any]] = {}
            for kind in kinds:
                every, contained = matched[kind]
                ids = [i for i in every if facts[i]["place"] in shown]
                meaning_hits: list[Candidate] = []
                whole_meaning: list[Candidate] = []
                if qvec is not None:
                    seen = set(every)
                    cands = [c for c in ranked.get(kind, []) if c[1] not in seen]
                    shown_cands = [c for c in cands if facts[c[1]]["place"] in shown]
                    meaning_hits = pick(kind, shown_cands, gate=gate_shown, cut=cut)
                    whole_meaning = pick(kind, cands, gate=gate_all, cut=cut)
                similar = {doc_id: score for score, doc_id, _ in ranked.get(kind, [])}
                chunk_of = {doc_id: n for _, doc_id, n in meaning_hits}
                whole, exact = ordered(
                    sort,
                    ids,
                    [doc_id for _, doc_id, _ in meaning_hits],
                    contained,
                    facts,
                    similar if qvec is not None else None,
                )
                page = whole[offset : offset + limit]
                rows = self._rows(page)
                titles = (
                    self._title_froms({r["binding"] for r in rows.values()})
                    if kind == "messages"
                    else {}
                )
                hits = []
                for doc_id in page:
                    row = rows[doc_id]
                    if doc_id in chunk_of:
                        n = chunk_of[doc_id]
                        snippet = row["text"][n * CHUNK : (n + 1) * CHUNK][:SNIPPET]
                        snippet = snippet.replace("\n", " ")
                        spans = meaning.highlights(qvec, snippet)
                        hit = self._hit(row, snippet, spans, "meaning", titles)
                        level = "meaning"
                    else:
                        snippet, spans = _snippet(row["text"], q)
                        hit = self._hit(row, snippet, spans, "text" if q else None, titles)
                        level = ("exact" if doc_id in contained else "words") if q else None
                    score = similar.get(doc_id)
                    hit.update(level=level, score=None if score is None else round(score, 3))
                    hits.append(hit)
                states = dict.fromkeys(PLACES, 0)
                for doc_id in [*every, *(d for _, d, _ in whole_meaning)]:
                    states[facts[doc_id]["place"]] += 1
                out[kind] = section(sort, offset, len(whole), exact, hits, states)
            if meaning is not None and q:
                out["meaning"] = {"on": qvec is not None, "reason": why_not}
            return out

    def _facts_of(self, ids: list[int]) -> dict[int, sqlite3.Row]:
        """The place, last activity and key of each doc."""
        found: dict[int, sqlite3.Row] = {}
        for at in range(0, len(ids), STATE_CHUNK):
            part = ids[at : at + STATE_CHUNK]
            marks = ",".join("?" * len(part))
            for row in self._db.execute(
                f"SELECT id, place, last_activity, key FROM doc WHERE id IN ({marks})", part
            ):
                found[row["id"]] = row
        return found

    def context(self, key: str, before: int, after: int) -> dict[str, Any] | None:
        """The messages of the hit's session around the message `key`, oldest first."""
        with self._lock:
            hit = self._db.execute(
                "SELECT * FROM doc WHERE kind = 'messages' AND key = ?", (key,)
            ).fetchone()
            if hit is None:
                return None
            earlier = self._db.execute(
                "SELECT * FROM doc WHERE kind = 'messages' AND binding = ? AND seq < ?"
                " ORDER BY seq DESC LIMIT ?",
                (hit["binding"], hit["seq"], before),
            ).fetchall()
            later = self._db.execute(
                "SELECT * FROM doc WHERE kind = 'messages' AND binding = ? AND seq > ?"
                " ORDER BY seq ASC LIMIT ?",
                (hit["binding"], hit["seq"], after),
            ).fetchall()
            position, total = self._db.execute(
                "SELECT SUM(seq <= ?), COUNT(*) FROM doc WHERE kind = 'messages' AND binding = ?",
                (hit["seq"], hit["binding"]),
            ).fetchone()
        return {
            "sessionId": hit["session_id"],
            "binding": hit["binding"],
            "messages": [_message(r, r["key"] == key) for r in [*reversed(earlier), hit, *later]],
            "position": position,
            "total": total,
        }

    def doc(self, kind: str, key: str) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(
                "SELECT * FROM doc WHERE kind = ? AND key = ?", (kind, key)
            ).fetchone()

    def session_by_binding(self, binding: str | None) -> sqlite3.Row | None:
        return self._session_where("binding", binding)

    def session_by_id(self, session_id: str | None) -> sqlite3.Row | None:
        return self._session_where("session_id", session_id)

    def _session_where(self, column: str, value: str | None) -> sqlite3.Row | None:
        if value is None:
            return None
        with self._lock:
            return self._db.execute(
                f"SELECT * FROM doc WHERE kind = 'sessions' AND {column} = ?", (value,)
            ).fetchone()

    def _matches(
        self,
        kind: str,
        q: str,
        places: tuple[str, ...],
        task_ids: Collection[str] | None,
        binding: str | None,
        since: float | None,
        statuses: tuple[str, ...],
    ) -> tuple[list[int], set[int]]:
        """The text hits in word order, and those that contain the whole query."""
        if kind == "messages" and not q:
            return [], set()
        where = ["d.kind = ?", f"d.place IN ({','.join('?' * len(places))})"]
        args: list[Any] = [kind, *places]
        if task_ids is not None:
            where.append(f"d.task_id IN ({','.join('?' * len(task_ids))})")
            args.extend(task_ids)
        if binding is not None:
            where.append("d.binding = ?")
            args.append(binding)
        if since is not None:
            where.append("d.last_activity >= ?")
            args.append(since)
        if kind == "artifacts":
            where.append(f"json_extract(d.extra, '$.status') IN ({','.join('?' * len(statuses))})")
            args.extend(statuses)
        if not q:
            sql = (
                "SELECT d.id FROM doc d WHERE "
                + " AND ".join(where)
                + " ORDER BY CASE d.place WHEN 'archived' THEN 0 WHEN 'forgotten' THEN 1"
                " ELSE 2 END, d.last_activity DESC, d.key"
            )
            return [row["id"] for row in self._db.execute(sql, args).fetchall()], set()
        terms = [w for w in q.split() if len(w) >= 3]
        scores: dict[int, float] = {}
        in_text = "0"
        match = " AND ".join('"' + w.replace('"', '""') + '"' for w in terms)
        if terms:
            scores = dict(
                self._db.execute(
                    "SELECT rowid, bm25(doc_fts) FROM doc_fts WHERE doc_fts MATCH ?", (match,)
                ).fetchall()
            )
            in_text = "d.id IN (SELECT rowid FROM doc_fts WHERE doc_fts MATCH ?)"
        sql = (
            "SELECT d.id, instr(lower(d.text), lower(?)) > 0 AS contained, d.last_activity, d.key"
            f" FROM doc d WHERE {' AND '.join(where)}"
            f" AND (instr(lower(d.text), lower(?)) > 0 OR {in_text})"
        )
        bind: list[Any] = [q, *args, q, *([match] if terms else [])]
        rows = self._db.execute(sql, bind).fetchall()
        rows.sort(
            key=lambda r: (
                0 if r["contained"] else 1,
                (1, scores[r["id"]]) if r["id"] in scores else (0, 0.0),
                -r["last_activity"],
                r["key"],
            )
        )
        return [row["id"] for row in rows], {row["id"] for row in rows if row["contained"]}

    def _rows(self, ids: list[int]) -> dict[int, sqlite3.Row]:
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        found = self._db.execute(f"SELECT * FROM doc WHERE id IN ({marks})", ids).fetchall()
        return {row["id"]: row for row in found}

    def _title_froms(self, bindings: Collection[str | None]) -> dict[str, str | None]:
        """Each binding's session titleFrom, in one query. Of two session rows on one binding,
        the newest."""
        marks = [b for b in bindings if b is not None]
        if not marks:
            return {}
        found = self._db.execute(
            "SELECT binding, extra FROM doc WHERE kind = 'sessions' AND binding IN"
            f" ({','.join('?' * len(marks))}) ORDER BY last_activity",
            marks,
        ).fetchall()
        return {row["binding"]: title_from(json.loads(row["extra"])) for row in found}

    def _hit(
        self,
        row: sqlite3.Row,
        snippet: str,
        spans: list[list[int]],
        match: str | None,
        titles: Mapping[str, str | None],
    ) -> dict:
        hit: dict[str, Any] = {
            "kind": row["kind"],
            "key": row["key"],
            "title": row["title"],
            "snippet": snippet,
            "highlights": spans,
            "match": match,
            "place": row["place"],
            "binding": row["binding"],
            "sessionId": row["session_id"],
            "lastActivityAt": row["last_activity"],
        }
        if row["kind"] == "sessions":
            extra = json.loads(row["extra"])
            hit.update(agent=extra.get("agent"), cwd=extra.get("cwd"), titleFrom=title_from(extra))
        if row["kind"] == "tasks":
            hit["taskId"] = row["task_id"]
            hit["sessionCount"] = json.loads(row["extra"]).get("sessionCount", 0)
        if row["kind"] == "messages":
            extra = json.loads(row["extra"])
            hit.update(
                offset=row["seq"] // ORDINALS,
                turn=extra["turn"],
                role=extra["role"],
                at=row["last_activity"] or None,
                titleFrom=titles.get(row["binding"]),
            )
        if row["kind"] == "artifacts":
            extra = json.loads(row["extra"])
            hit["artifactId"] = int(row["key"])
            hit["status"] = extra["status"]
            hit["missing"] = extra["missing"]
            hit["capped"] = extra["capped"]
            hit["ref"] = extra["ref"]
        return hit


def title_from(extra: Mapping[str, Any]) -> str | None:
    return extra.get("facts", {}).get("titleFrom")


def _message(row: sqlite3.Row, hit: bool) -> dict[str, Any]:
    extra = json.loads(row["extra"])
    return {
        "key": row["key"],
        "offset": row["seq"] // ORDINALS,
        "turn": extra["turn"],
        "role": extra["role"],
        "text": row["text"],
        "at": row["last_activity"] or None,
        "hit": hit,
    }


def needles_of(query: str) -> list[str]:
    """What a text match marks: the whole query, then each word of three or more characters."""
    q = query.strip()
    return [n.lower() for n in [q, *[w for w in q.split() if len(w) >= 3]] if n]


def spans_of(text: str, needles: list[str]) -> list[list[int]]:
    """Where the needles are in `text`, overlapping spans merged, in order."""
    low = text.lower()
    found: list[tuple[int, int]] = []
    for n in needles:
        start = low.find(n)
        while start >= 0:
            found.append((start, start + len(n)))
            start = low.find(n, start + len(n))
    merged: list[list[int]] = []
    for start, end in sorted(found):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def facts_of(row: sqlite3.Row) -> dict[str, Any]:
    """A session row's facts for the card G header: the saved facts, its title and its place."""
    extra = json.loads(row["extra"])
    return {
        **extra.get("facts", {}),
        "title": row["title"],
        "place": row["place"],
        "binding": row["binding"],
        "lastActivityAt": row["last_activity"] or None,
    }


def marked_labels(labels: list[list[str]], needles: list[str]) -> list[dict[str, Any]]:
    return [{"label": k, "text": v, "highlights": spans_of(v, needles)} for k, v in labels]


def line_windows(text: str, needles: list[str], before: int, after: int) -> dict[str, Any]:
    """The lines around the first MATCH_LINES matching lines, numbered from 1. Windows that touch
    are merged. `above` and `below` count the lines left out at each end."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    matched = [i for i, line in enumerate(lines) if spans_of(line, needles)]
    windows: list[list[int]] = []
    for i in matched[:MATCH_LINES]:
        a, b = max(0, i - before), min(len(lines) - 1, i + after)
        if windows and a <= windows[-1][1] + 1:
            windows[-1][1] = max(windows[-1][1], b)
        else:
            windows.append([a, b])
    shown = [
        {
            "n": i + 1,
            "text": lines[i],
            "hit": i in matched,
            "highlights": spans_of(lines[i], needles),
        }
        for a, b in windows
        for i in range(a, b + 1)
    ]
    return {
        "lines": shown,
        "total": len(lines),
        "matched": len(matched),
        "above": windows[0][0] if windows else 0,
        "below": len(lines) - 1 - windows[-1][1] if windows else 0,
    }


# Under any similarity: a Related hit without a vector comes after every hit with one.
NO_SIMILARITY = -2.0


def ordered(
    sort: str,
    ids: list[int],
    meaning_ids: list[int],
    contained: set[int],
    facts: Mapping[int, sqlite3.Row],
    similar: Mapping[int, float] | None,
) -> tuple[list[int], int]:
    """A kind's whole list in the order of `sort`, and how many of its hits are Exact words.
    Best match orders Related by `similar`; without it (no query vector), in word order."""
    every = [*ids, *meaning_ids]
    if sort == "recent":
        return sorted(every, key=lambda i: (-facts[i]["last_activity"], facts[i]["key"])), 0
    exact = [i for i in ids if i in contained]
    related = [i for i in every if i not in contained]
    if similar is not None:
        related.sort(key=lambda i: -similar.get(i, NO_SIMILARITY))
    return [*exact, *related], len(exact)


def section(
    sort: str,
    offset: int,
    count: int = 0,
    exact: int = 0,
    hits: list[dict[str, Any]] | None = None,
    states: dict[str, int] | None = None,
) -> dict[str, Any]:
    """A kind's answer: one page of hits, the whole list's count, the counts per state and, for
    Best match, the totals of its levels. With only `sort` and `offset`, a kind with no hits."""
    out: dict[str, Any] = {"count": count, "offset": offset}
    if sort == "best":
        out.update(exactTotal=exact, relatedTotal=count - exact)
    return {**out, "hits": hits or [], "states": states or dict.fromkeys(PLACES, 0)}


def _snippet(text: str, q: str) -> tuple[str, list[list[int]]]:
    needles = needles_of(q)
    low = text.lower()
    at = next((low.find(n) for n in needles if n in low), 0)
    begin = max(0, at - 40)
    snippet = text[begin : begin + SNIPPET].replace("\n", " ")
    return snippet, spans_of(snippet, needles)


def is_exited(form: Mapping[str, Any]) -> bool:
    """A session that is not running, and whose end hage saw (`exited-clean`, `exited-crashed`)."""
    return not form["live"] and str(form["liveness"]).startswith("exited")


def session_place(form: Mapping[str, Any]) -> str:
    if form["archived"]:
        return "archived"
    return "exited" if is_exited(form) else "live"


def _session_doc(s: dict[str, Any], task_name: str | None, sources: dict[str, str]) -> Doc:
    ask = (s.get("sessionAsk") or {}).get("text")
    retained = s.get("retained") or {}
    facts = {
        "sessionId": s["id"],
        "agent": s["agent"],
        "name": s["name"],
        "description": sources.get("description"),
        "subject": sources.get("subject") or retained.get("subject"),
        "agentTitle": sources.get("reportedTitle") or retained.get("agentTitle"),
        "firstMessage": sources.get("firstMessage"),
        "ask": ask,
        "task": task_name,
        "cwd": s["cwd"],
        "createdAt": s["createdAt"],
    }
    labels = labelled(
        [
            ("Name", s["name"]),
            ("Description", facts["description"]),
            ("≈ Subject", facts["subject"]),
            ("Agent title", facts["agentTitle"]),
            ("Agent title", s["agentTitle"]),
            ("First message", facts["firstMessage"]),
            ("Folder", s["cwd"]),
            ("Session ask", ask),
            ("Task", task_name),
        ]
    )
    binding = binding_of(s["agent"], s["agentSessionId"])
    title, title_from = card_title(facts)
    return Doc(
        kind="sessions",
        key=binding or f"session/{s['id']}",
        session_id=s["id"],
        task_id=s["taskId"],
        title=title,
        text="\n".join(text for _, text in labels),
        place="archived" if s["archived"] else "live",
        binding=binding,
        last_activity=s["lastActivityAt"] or 0.0,
        extra={
            "agent": s["agent"],
            "cwd": s["cwd"],
            "facts": {**facts, "titleFrom": title_from},
            "labels": labels,
        },
    )


def _indexed_tombstone(t: dict[str, Any]) -> bool:
    """A forgotten session the index keeps: not one a schedule ran per run."""
    return not ((t.get("metadata") or {}).get("session") or {}).get("unindexed")


def unindexed_ids(live: list[dict[str, Any]], forgotten: list[dict[str, Any]]) -> set[str]:
    """The sessions made unindexed, live or forgotten."""
    return {s["id"] for s in live if not s.get("indexed", True)} | {
        t["sessionId"] for t in forgotten if not _indexed_tombstone(t)
    }


def _forgotten_doc(t: dict[str, Any]) -> Doc:
    metadata = t.get("metadata") or {}
    ask = (metadata.get("sessionAsk") or {}).get("text")
    task = (t.get("task") or {}).get("name")
    facts = {
        "sessionId": t["sessionId"],
        "agent": t["agent"],
        "name": t["name"],
        "description": t["description"],
        "subject": t.get("subject"),
        "agentTitle": t.get("agentTitle"),
        "firstMessage": t.get("firstMessage"),
        "ask": ask,
        "task": task,
        "cwd": t["cwd"],
        "model": (t.get("config") or {}).get("model"),
        "createdAt": t.get("createdAt"),
    }
    labels = labelled(
        [
            ("Name", t["name"]),
            *[("Former name", n) for n in t["formerNames"]],
            ("Description", t["description"]),
            ("≈ Subject", facts["subject"]),
            ("Agent title", facts["agentTitle"]),
            ("Folder", t["cwd"]),
            ("Task", task),
            ("Session ask", ask),
        ]
    )
    binding = binding_of(t["agent"], t["agentSessionId"])
    title, title_from = card_title(facts)
    return Doc(
        kind="sessions",
        key=binding or f"session/{t['sessionId']}",
        session_id=t["sessionId"],
        task_id=t["taskId"],
        title=title,
        text="\n".join(text for _, text in labels),
        place="forgotten",
        binding=binding,
        last_activity=t["lastActivityAt"] or t["forgottenAt"] or 0.0,
        extra={
            "agent": t["agent"],
            "cwd": t["cwd"],
            "facts": {**facts, "titleFrom": title_from},
            "labels": labels,
        },
    )


def _task_doc(t: dict[str, Any], sessions: Counter) -> Doc:
    return Doc(
        kind="tasks",
        key=t["taskId"],
        session_id=None,
        task_id=t["taskId"],
        title=t["name"],
        text="\n".join(x for x in (t["name"], t["description"]) if x),
        place="archived" if t["archived"] else "live",
        binding=None,
        last_activity=t["createdAt"] or 0.0,
        extra={
            "sessionCount": sessions.get(t["taskId"], 0),
            "labels": labelled([("Name", t["name"]), ("Description", t["description"])]),
        },
    )


def _owner_of_form(form: dict[str, Any], task_name: str | None) -> dict[str, Any]:
    return {
        "place": "archived" if form["archived"] else "live",
        "taskId": form["taskId"],
        "name": form["name"],
        "task": task_name,
        "cwd": form["cwd"],
    }


def _owner_of_tombstone(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "place": "forgotten",
        "taskId": t["taskId"],
        "name": t["name"],
        "task": (t.get("task") or {}).get("name"),
        "cwd": t["cwd"],
    }


def store_batch(index: Index, form: Mapping[str, Any] | None, batch: Batch) -> None:
    """Write a batch's messages under the session's binding. The feed moves its cursor after
    a batch returns, so a session with no agent id yet raises: the batch is tried again."""
    if form is None or not form.get("indexed", True):
        return
    binding = binding_of(form["agent"], form["agentSessionId"])
    if binding is None:
        raise RuntimeError(f"session {batch.session_id} has no agent session id yet")
    docs = message_docs(batch.messages, binding)
    if docs:
        index.add_messages(binding, batch.session_id, docs)


class Filters(BaseModel):
    # One task name, or several: a hit in any of them.
    task: str | list[str] | None = None
    state: list[str] | None = None
    # The newest hit is at most this many seconds old, counted back from `asOf` (epoch seconds,
    # by default now). The pages of one search send the same `asOf`, so they share one border.
    lastActivity: float | None = None
    asOf: float | None = None
    kind: list[str] | None = None
    # An artifact's status; default kept and found.
    status: list[str] | None = None


class SearchResult(RootModel):
    root: dict[str, Any]


class SearchParams(BaseModel):
    query: str = ""
    scope: str = "all"
    kinds: list[str] | None = None
    filters: Filters = Filters()
    limitPerKind: int = Field(default=20, ge=1, le=200)
    # The first hit of each kind's page, 0-based.
    offset: int = Field(default=0, ge=0)
    sort: Literal["best", "recent"] = "best"


class HitRef(BaseModel):
    key: str
    kind: str = "messages"


class ContextParams(BaseModel):
    hit: HitRef
    query: str = ""
    before: int = Field(default=3, ge=0, le=500)
    after: int = Field(default=3, ge=0, le=500)


@dataclass
class _Stale:
    """What the index has not caught up with. `search` catches up before it reads."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    everything: bool = True
    sessions: set[str] = field(default_factory=set)
    artifacts: set[str] = field(default_factory=set)


class _Backfill:
    """Reads the sessions the messages extractor has not read from their start. One session
    at a time, newest first: the next starts when `messages.lookedBack` says the last is done.
    A session that does not answer in `LOOK_BACK_TIMEOUT` is counted as done."""

    def __init__(
        self,
        hage: Hage,
        index: Callable[[], Index],
        readable: Callable[[str], bool],
    ) -> None:
        self.hage = hage
        self.index = index
        self.readable = readable
        self.lock = threading.Lock()
        self.queue: list[tuple[str, str]] = []
        self.current: tuple[str, str, float] | None = None
        self.total = 0

    def plan(self) -> None:
        done = self.index().backfilled()
        listed = self.hage.sessions.list()
        indexed = {s["id"] for s in listed if s.get("indexed", True)}
        sessions = [
            (s["id"], binding_of(s["agent"], s["agentSessionId"]), s["lastActivityAt"] or 0.0)
            for s in listed
        ]
        sessions = [(sid, b, at) for sid, b, at in sessions if b is not None]
        sessions = [x for x in sessions if x[0] in indexed]
        sessions.sort(key=lambda x: x[2], reverse=True)
        with self.lock:
            busy = self.current[0] if self.current else None
            self.total = len(sessions)
            self.queue = [(sid, b) for sid, b, _ in sessions if b not in done and sid != busy]
        self.step()

    def progress(self) -> dict[str, int]:
        with self.lock:
            left = len(self.queue) + (1 if self.current else 0)
            return {"done": max(0, self.total - left), "total": self.total}

    def step(self) -> None:
        with self.lock:
            if self.current is not None:
                sid, binding, started = self.current
                if time.time() - started < LOOK_BACK_TIMEOUT:
                    return
                self.current = None
                self.index().mark_backfilled(binding)
            while self.queue:
                sid, binding = self.queue.pop(0)
                if not self.readable(sid):
                    self.index().mark_backfilled(binding)
                    continue
                try:
                    self.hage.messages.lookBack(sid, EXTRACTOR)
                except LookupError:
                    self.queue.insert(0, (sid, binding))
                    return
                self.current = (sid, binding, time.time())
                return

    def looked_back(self, event: LookedBack) -> None:
        if event.extractor != f"{self.hage.id}.{EXTRACTOR}":
            return
        with self.lock:
            if self.current is None or self.current[0] != event.sessionId:
                return
            self.index().mark_backfilled(self.current[1])
            self.current = None
        self.step()


class _Open:
    """The search index, opened on its first use."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.db: Index | None = None

    def __call__(self) -> Index:
        with self.lock:
            if self.db is None:
                self.db = Index(self.path)
            return self.db


class _Once:
    """`take()` is True once: for the first rebuild after the index is made new."""

    def __init__(self, value: Callable[[], bool]) -> None:
        self.value: Callable[[], bool] | None = value

    def take(self) -> bool:
        value, self.value = self.value, None
        return value is not None and value()


CLI_VERBS = ("search", "context", "index", "unindex", "resume")


def register(hage: Hage) -> None:
    index = _Open(Path(hage.home) / DB)
    stale = _Stale()
    meaning = Meaning(Path(hage.home))
    fresh = _Once(lambda: index().created)

    def enabled() -> bool:
        return hage.model is not None and bool(hage.settings.get("meaning"))

    worker = MeaningWorker(meaning, index, enabled, hage.log)

    def exited_now() -> set[str]:
        """The sessions that are not running and whose end hage saw: read at each search."""
        return {s["id"] for s in hage.sessions.brief() if is_exited(s)}

    def held_session(key: str) -> dict[str, Any] | None:
        """The form of the session hage holds under `key`: its binding, or `session/<id>`."""
        for s in hage.sessions.list():
            if key in (f"session/{s['id']}", binding_of(s["agent"], s["agentSessionId"])):
                return s
        return None

    def meaning_reason() -> str:
        """Why meaning search does not run: its switch, the home, or a model that is not loaded."""
        return meaning_off() or "its model is not loaded: install hage[search]"

    def meaning_off() -> str | None:
        return switch_off(hage.home, os.environ, bool(hage.settings.get("meaning")))

    def sources(sid: str) -> dict[str, str]:
        return {source["source"]: source["text"] for source in hage.sessions.nameSources(sid)}

    def live_doc(sid: str) -> Doc | None:
        form = hage.sessions.get(sid)
        if form is None or not form.get("indexed", True):
            return None
        task = hage.tasks.get(form["taskId"]) if form["taskId"] else None
        try:
            return _session_doc(form, task and task["name"], sources(sid))
        except LookupError:
            return None

    def upsert_session(sid: str) -> None:
        doc = live_doc(sid)
        if doc is None:
            index().remove_session(sid)
        else:
            index().upsert(doc)

    def places_of(live: list[dict[str, Any]], forgotten: list[dict[str, Any]]) -> dict[str, str]:
        """Each binding hage holds, with its place: live, exited, archived or forgotten."""
        places = {}
        for s in live:
            binding = binding_of(s["agent"], s["agentSessionId"])
            if binding is not None:
                places[binding] = session_place(s)
        for t in forgotten:
            binding = binding_of(t["agent"], t["agentSessionId"])
            if binding is not None:
                places.setdefault(binding, "forgotten")
        return places

    def held_places() -> dict[str, str]:
        return places_of(hage.sessions.list(), hage.sessions.forgotten())

    disk = OnDisk(hage, index, held_places, upsert_session)

    def sync_artifacts(
        session_id: str | None,
        owners: Callable[[str], dict[str, Any] | None],
        skip: Collection[str] = (),
    ) -> None:
        rows = hage.artifacts.list(session_id=session_id, status=None)
        artifacts.sync(index(), [a for a in rows if a["sessionId"] not in skip], session_id, owners)

    def unindexed(session_id: str) -> bool:
        """A session made unindexed, live or forgotten: its artifacts stay out too."""
        form = hage.sessions.get(session_id)
        if form is not None:
            return not form.get("indexed", True)
        return any(
            t["sessionId"] == session_id and not _indexed_tombstone(t)
            for t in hage.sessions.forgotten()
        )

    def rebuild() -> None:
        live = hage.sessions.list()
        live_ids = {s["id"] for s in live}
        tasks = hage.tasks.list()
        names = {t["taskId"]: t["name"] for t in tasks}
        counts = Counter(s["taskId"] for s in live if s["taskId"])
        docs = []
        forgotten = hage.sessions.forgotten()
        owners = {t["sessionId"]: _owner_of_tombstone(t) for t in forgotten}
        for s in live:
            owners[s["id"]] = _owner_of_form(s, names.get(s["taskId"]))
        for s in live:
            if not s.get("indexed", True):
                continue
            try:
                docs.append(_session_doc(s, names.get(s["taskId"]), sources(s["id"])))
            except LookupError:
                continue
        docs += [
            _forgotten_doc(t)
            for t in forgotten
            if t["sessionId"] not in live_ids and _indexed_tombstone(t)
        ]
        index().sync("sessions", docs, places_of(live, forgotten))
        index().sync("tasks", [_task_doc(t, counts) for t in tasks])
        sync_artifacts(None, owners.get, skip=unindexed_ids(live, forgotten))
        disk.refresh()
        if fresh.take():
            disk.forget_reads()
        disk.upkeep()

    def artifact_owner(session_id: str) -> dict[str, Any] | None:
        form = hage.sessions.get(session_id)
        if form is not None:
            task = hage.tasks.get(form["taskId"]) if form["taskId"] else None
            return _owner_of_form(form, task and task["name"])
        for t in hage.sessions.forgotten():
            if t["sessionId"] == session_id:
                return _owner_of_tombstone(t)
        return None

    def catch_up() -> None:
        with stale.lock:
            everything, sids, art_sids = stale.everything, stale.sessions, stale.artifacts
            stale.everything, stale.sessions, stale.artifacts = False, set(), set()
        try:
            if everything:
                rebuild()
            else:
                for sid in sids:
                    upsert_session(sid)
                for sid in art_sids:
                    sync_artifacts(sid, artifact_owner, skip={sid} if unindexed(sid) else ())
        except BaseException:
            mark_all()
            raise

    def mark_session(event: Any) -> None:
        with stale.lock:
            stale.sessions.add(event.sessionId)
            stale.artifacts.add(event.sessionId)

    def mark_artifacts(event: Any) -> None:
        with stale.lock:
            stale.artifacts.add(event.sessionId)

    def mark_all(_payload: Any = None) -> None:
        with stale.lock:
            stale.everything = True

    def readable(sid: str) -> bool:
        """The transcript is there; no byte of it is read."""
        form = hage.sessions.get(sid)
        path = form.get("transcript") if form else None
        return bool(path) and os.path.isfile(store_file(path))

    def extract(batch: Batch, store: Finds) -> None:
        store_batch(index(), hage.sessions.get(batch.session_id), batch)

    def check_messages() -> Found:
        done = backfill.progress()
        picked = len(disk.picks())
        found = (
            f"backfill {done['done']:,} of {done['total']:,} sessions;"
            f" index set {picked:,} sessions on disk"
        )
        return Found("ok", "the messages of sessions in search", found=found)

    def run(p: SearchParams, _call: Any) -> dict[str, Any]:
        kinds = list(KINDS) if p.kinds is None else p.kinds
        for kind in [*kinds, *(p.filters.kind or [])]:
            if kind not in KINDS:
                raise ValueError(f"no search kind {kind!r}; the kinds are {', '.join(KINDS)}")
        if p.filters.kind is not None:
            kinds = [k for k in kinds if k in p.filters.kind]
        task_ids = None
        if p.filters.task is not None:
            names = [p.filters.task] if isinstance(p.filters.task, str) else p.filters.task
            task_ids = []
            for name in names:
                task = hage.tasks.get(name)
                if task is None:
                    raise ValueError(f"no task named {name!r}")
                task_ids.append(task["taskId"])
        places = tuple(p.filters.state) if p.filters.state is not None else None
        for place in places or ():
            if place not in PLACES:
                raise ValueError(f"no state {place!r}; the states are {', '.join(PLACES)}")
        scope_binding = None
        statuses = p.filters.status
        for status in statuses or ():
            if status not in ARTIFACT_STATUSES:
                raise ValueError(
                    f"no artifact status {status!r}; the statuses are {', '.join(ARTIFACT_STATUSES)}"
                )
        if p.scope != "all":
            form = hage.sessions.resolve(p.scope)
            scope_binding = binding_of(form["agent"], form["agentSessionId"])
        searched = [k for k in kinds if p.scope == "all" or k == "messages"]
        since = None
        if p.filters.lastActivity is not None:
            at = time.time() if p.filters.asOf is None else p.filters.asOf
            since = at - p.filters.lastActivity
        catch_up()
        index().sync_exited(exited_now())
        on = enabled()
        if on:
            worker.kick()
        ran = {"on": False, "reason": None if on else meaning_reason()}
        if p.scope != "all" and scope_binding is None:
            found: dict[str, dict[str, Any]] = {}
            ran["reason"] = ran["reason"] or "the session has no agent conversation yet"
        else:
            found = index().search(
                p.query,
                kinds=searched,
                places=places,
                task_ids=task_ids,
                binding=scope_binding,
                since=since,
                statuses=statuses,
                limit=p.limitPerKind,
                offset=p.offset,
                sort=p.sort,
                cut=hage.settings.get("meaningCut") / 100,
                meaning=meaning if on else None,
            )
        result = {kind: found.get(kind) or section(p.sort, p.offset) for kind in searched}
        if "messages" in result:
            result["messages"]["progress"] = backfill.progress()
            mark_gone(result["messages"]["hits"])
        if p.query.strip():
            result["meaning"] = found.get("meaning", ran)
        return result

    def gone(session_id: str | None, binding: str | None) -> bool:
        if session_id is not None:
            return not readable(session_id)
        path = index().disk_path(binding) if binding is not None else None
        return path is None or not os.path.isfile(store_file(path))

    def mark_gone(hits: list[dict[str, Any]]) -> None:
        seen: dict[tuple[str | None, str | None], bool] = {}
        for hit in hits:
            who = (hit["sessionId"], hit["binding"])
            if who not in seen:
                seen[who] = gone(*who)
            hit["transcriptGone"] = seen[who]

    def context(p: ContextParams, _call: Any) -> dict[str, Any]:
        needles = needles_of(p.query)
        if p.hit.kind == "messages":
            return message_context(p, needles)
        if p.hit.kind not in KINDS:
            raise ValueError(f"no search kind {p.hit.kind!r}; the kinds are {', '.join(KINDS)}")
        row = index().doc(p.hit.kind, p.hit.key)
        if row is None:
            raise ValueError(f"no {p.hit.kind[:-1]} {p.hit.key!r} in search")
        extra = json.loads(row["extra"])
        out: dict[str, Any] = {"hit": p.hit.key}
        if p.hit.kind == "sessions":
            out["session"] = facts_of(row)
        if p.hit.kind in ("sessions", "tasks"):
            out["labels"] = marked_labels(extra.get("labels", []), needles)
        if p.hit.kind == "artifacts":
            owner = index().session_by_id(row["session_id"])
            out["session"] = facts_of(owner) if owner is not None else None
            content = artifacts.content_of(row["text"], extra["label"])
            out["path"] = extra["label"].split("\n", 1)[0]
            out.update(line_windows(content, needles, p.before, p.after))
        return out

    def message_context(p: ContextParams, needles: list[str]) -> dict[str, Any]:
        found = index().context(p.hit.key, p.before, p.after)
        if found is None:
            raise ValueError(f"no message {p.hit.key!r}")
        owner = index().session_by_binding(found["binding"])
        return {
            "hit": p.hit.key,
            "sessionId": found["sessionId"],
            "messages": [
                {**m, "highlights": spans_of(m["text"], needles)} for m in found["messages"]
            ],
            "position": found["position"],
            "total": found["total"],
            "session": facts_of(owner) if owner is not None else None,
            "transcriptGone": gone(found["sessionId"], found["binding"]),
        }

    def check_key(p: KeyParams, _call: Any) -> dict[str, Any]:
        """What a Resume of this session needs. Held sessions: their folder and transcript. A
        forgotten one: its folder, and its saved config is the last model and effort it used."""
        form = held_session(p.key)
        if form is not None:
            return {
                **disk.check_entry(p.key, {"cwd": form["cwd"], "path": form["transcript"]}),
                "lastUsed": None,
            }
        for t in hage.sessions.forgotten():
            if binding_of(t["agent"], t["agentSessionId"]) == p.key:
                return {
                    **disk.check_entry(p.key, {"cwd": t["cwd"]}, transcript=False),
                    "lastUsed": t["config"] or None,
                }
        return {**disk.check_entry(p.key), "lastUsed": None}

    def resume_key(p: ResumeParams, _call: Any) -> dict[str, Any]:
        """A session hage holds and has seen exit resumes on its own conversation; a session
        on disk is adopted by its binding first. The caller is the agent that asked, if any."""
        form = held_session(p.key)
        if form is None:
            return disk.resume(p, _call)
        if not is_exited(form):
            raise ValueError(f"{p.key} is in hage and has not exited: nothing to resume")
        return disk.resume_held(form["id"], p.key, p.model, p.effort, caller_of(_call))

    backfill = _Backfill(hage, index, readable)

    hage.messages.extractor(EXTRACTOR, extract)
    rpcs: dict[str, tuple[Any, Callable[[Any, Any], Any]]] = {
        "search": (SearchParams, run),
        "context": (ContextParams, context),
        "disk": (None, disk.view),
        "rescan": (None, disk.rescan),
        "index": (TargetsParams, disk.index),
        "unindex": (TargetsParams, disk.unindex),
        "check": (KeyParams, check_key),
        "resume": (ResumeParams, resume_key),
    }
    for name, (model, fn) in rpcs.items():
        hage.rpc(name, fn, params=model, result=SearchResult, web=True)

    def cli(p: CommandCall, _call: Any) -> CommandResult:
        """`hage search <verb>`: each verb runs the RPC of the same name, with the command's caller."""

        def verb(name: str) -> Callable[[dict[str, Any]], Any]:
            model, fn = rpcs[name]
            return lambda d: fn(model.model_validate(d), p)

        return command(p.argv, {name: verb(name) for name in CLI_VERBS})

    hage.rpc("cli", cli, params=CommandCall, result=CommandResult)
    hage.on("sweep.done", mark_all)
    hage.on("sweep.done", lambda _payload: backfill.plan())
    hage.on("messages.lookedBack", backfill.looked_back)
    hage.every(BACKFILL_EVERY, backfill.step)
    hage.every(TICK_SECONDS, worker.tick)
    hage.on("task.archived", mark_all)
    hage.on("task.removed", mark_all)
    hage.on("session.found", mark_session)
    hage.on("session.archived", mark_session)
    hage.on("session.forgotten", mark_all)
    hage.on("artifacts.changed", mark_artifacts)
    hage.doctor.check(
        "fts5",
        fts5_probe,
        fix="Use a Python built with SQLite 3.34 or later and its FTS5 module.",
        feature=hage.doctor.Feature(
            words="Search over sessions and tasks by text",
            impact="sessions and tasks are not searched",
        ),
    )
    hage.doctor.check(
        "messages",
        check_messages,
        fix="Nothing to do: the messages of each session are read once, by themselves.",
    )
    hage.doctor.check(
        "embedder",
        embedder_probe,
        fix="Install hage with the search extra: uv tool install 'hage[search]'.",
        feature=hage.doctor.Feature(
            words="Meaning search: find items by what they mean",
            impact="items are found by their words only",
        ),
        off=meaning_off,
    )
    hage.doctor.check(
        "model",
        lambda: model_probe(meaning.model_dir),
        fix="Run a search with meaning search on; hage fetches the model then (it needs network).",
        feature=hage.doctor.Feature(
            words=f"Meaning model {MODEL_DIR}",
            impact="meaning search cannot run until the model is fetched",
        ),
        off=meaning_off,
    )
    hage.doctor.check(
        "index",
        lambda: index_probe(Path(hage.home) / DB),
        fix="Meaning search fills the index in the background while hage runs.",
        feature=hage.doctor.Feature(
            words="Meaning index: vectors of sessions, tasks, messages and artifacts",
            impact="items without vectors are found by their words only",
        ),
        off=meaning_off,
    )

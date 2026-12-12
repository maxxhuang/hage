"""Meaning match for the search index: chunk vectors from a small static embedder.

- The model is `potion-base-32M` (model2vec, MIT), pinned by revision and file hash. It is
  fetched on first use into the hage home, loaded from there, and unloaded after ten minutes
  with no use. A search loads it again; a search that finds it not fetched starts the fetch in
  the background and runs without meaning.
- A doc's text is cut into chunks of 1,024 characters; each chunk is one float16 row of
  `search-vectors.f16` in the hage home, memory-mapped. `vec_chunk` in `search.db` says which
  row is which chunk of which doc.
- A change of model wipes the vectors and the backfill embeds every doc again.
- numpy and model2vec are imported inside the functions that use them, so the text match
  loads without the `search` extra.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import threading
import time
import urllib.request
from collections.abc import Callable, Collection, Iterable
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger("hage.ext.search")

MODEL = "minishlab/potion-base-32M"
REVISION = "1e5a03f8eeb2c98b928fbbd846f22f816360919f"
MODEL_ID = f"{MODEL}@{REVISION[:12]}"
MODEL_DIR = "potion-base-32M"
FILES = {
    "config.json": "63c00d90824c832c04ec1d02b6a983fb90489bf049f29fbff15ba481b8a432ee",
    "tokenizer.json": "7d75cbc54318138807c401b0f0c9721117c628b39de8e8e0edb6cb17e0ee7d18",
    "model.safetensors": "99f6c33204c9231a7391871b7a3c91409b532c8f587a9ea44fc282303d8dec28",
}
VECTORS = "search-vectors.f16"
CHUNK = 1024
MIN_QUERY = 3
# The gate: fewer text hits than this over all searched kinds, and the meaning hits are capped.
GATE_BELOW = 3
GATE_MAX = 5
GATE_MARGIN = 0.20
VECTOR_CUT = 0.50
FLOORS = {"sessions": 0.30, "tasks": 0.30, "messages": 0.34, "artifacts": 0.28}
FLOOR = 0.30
IDLE_SECONDS = 600
RETRY_SECONDS = 600
BATCH = 32
BLOCK = 4096
WORDS = 3

VECTOR_SCHEMA = """
CREATE TABLE vec_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO vec_meta (key, value) VALUES ('next', '0');
CREATE TABLE vec_chunk (row INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL, n INTEGER NOT NULL);
CREATE INDEX vec_chunk_doc ON vec_chunk (doc_id);
CREATE TABLE vec_free (row INTEGER PRIMARY KEY);
"""

# A hit of the vector list: (similarity, doc id, chunk number), best first.
Candidate = tuple[float, int, int]

SHORT_QUERY = f"the query is under {MIN_QUERY} characters"
NO_VECTORS = "the index has no vectors of its model yet"


class NoMeaning(Exception):
    """A query gets no vector; the text says why."""


class Embedder(Protocol):
    dims: int

    def embed(self, texts: list[str]) -> Any: ...


class _Static:
    def __init__(self, model: Any) -> None:
        self._model = model
        self.dims = int(model.dim)

    def embed(self, texts: list[str]) -> Any:
        import numpy as np

        vectors = np.asarray(
            self._model.encode(list(texts), use_multiprocessing=False), dtype=np.float32
        )
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-12)


def load_model(directory: Path) -> Embedder:
    from model2vec import StaticModel

    return _Static(StaticModel.from_pretrained(str(directory)))


def model_present(directory: Path) -> bool:
    return all((directory / name).exists() for name in FILES)


def fetch_model(directory: Path) -> None:
    """Download the pinned files; each is kept only when its SHA-256 matches."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = directory / name
        if target.exists():
            continue
        part = directory / f"{name}.part"
        sha = hashlib.sha256()
        url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}"
        with urllib.request.urlopen(url, timeout=60) as reply, part.open("wb") as out:
            while block := reply.read(1 << 20):
                sha.update(block)
                out.write(block)
        if sha.hexdigest() != digest:
            part.unlink()
            raise ValueError(f"{name} of {MODEL_ID} is not the pinned file")
        part.replace(target)


def chunks(text: str) -> list[str]:
    return [text[at : at + CHUNK] for at in range(0, len(text), CHUNK)]


def pick(
    kind: str, cands: list[Candidate], *, gate: bool, cut: float = VECTOR_CUT
) -> list[Candidate]:
    """The meaning hits of one kind. Without the gate: every hit at the cut. With it: up to
    GATE_MAX hits within GATE_MARGIN of the best, not under the kind's floor."""
    if not gate:
        return [c for c in cands if c[0] >= cut]
    if not cands:
        return []
    cut = max(cands[0][0] - GATE_MARGIN, FLOORS.get(kind, FLOOR))
    return [c for c in cands[:GATE_MAX] if c[0] >= cut]


def _failure(exc: Exception) -> str:
    if isinstance(exc, ImportError):
        return "its model did not load: install the hage[search] extra"
    return f"its model did not load: {exc}"


def meta(db: Any, key: str) -> str | None:
    row = db.execute("SELECT value FROM vec_meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def _allocate(db: Any, count: int) -> list[int]:
    free = [r[0] for r in db.execute("SELECT row FROM vec_free ORDER BY row LIMIT ?", (count,))]
    if free:
        db.executemany("DELETE FROM vec_free WHERE row = ?", [(r,) for r in free])
    start = int(meta(db, "next") or 0)
    more = count - len(free)
    db.execute("UPDATE vec_meta SET value = ? WHERE key = 'next'", (str(start + more),))
    return [*free, *range(start, start + more)]


def drop_doc(db: Any, doc_id: int) -> None:
    rows = [r[0] for r in db.execute("SELECT row FROM vec_chunk WHERE doc_id = ?", (doc_id,))]
    if rows:
        db.execute("DELETE FROM vec_chunk WHERE doc_id = ?", (doc_id,))
        db.executemany("INSERT INTO vec_free (row) VALUES (?)", [(r,) for r in rows])


def pending(db: Any, limit: int) -> list[tuple[int, str, str]]:
    """The docs with text and no vectors, newest first: (doc id, sig, text)."""
    return [
        (r[0], r[1], r[2])
        for r in db.execute(
            "SELECT d.id, d.sig, d.text FROM doc d WHERE d.text <> '' AND NOT EXISTS"
            " (SELECT 1 FROM vec_chunk c WHERE c.doc_id = d.id)"
            " ORDER BY d.last_activity DESC, d.id LIMIT ?",
            (limit,),
        )
    ]


def stats(db: Any) -> tuple[int, int, int]:
    """(docs with text, docs with vectors, chunks)."""
    docs = db.execute("SELECT COUNT(*) FROM doc WHERE text <> ''").fetchone()[0]
    embedded, chunk_rows = db.execute(
        "SELECT COUNT(DISTINCT doc_id), COUNT(*) FROM vec_chunk"
    ).fetchone()
    return docs, embedded, chunk_rows


class Meaning:
    """The model and the vector file of one hage home. The model is loaded on first use."""

    def __init__(
        self,
        home: Path,
        *,
        load: Callable[[Path], Embedder] = load_model,
        fetch: Callable[[Path], None] = fetch_model,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = home / VECTORS
        self.model_dir = home / "search-model" / MODEL_DIR
        self.dims = 0
        self._load = load
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._model: Embedder | None = None
        self._used = 0.0
        self._retry_at = 0.0
        self._failure = ""
        self._fetching: threading.Thread | None = None
        self._fetch_lock = threading.Lock()

    def _loaded(self) -> Embedder:
        if self._model is None:
            if not model_present(self.model_dir):
                self._fetch(self.model_dir)
            self._model = self._load(self.model_dir)
            self.dims = self._model.dims
            log.info("the meaning model is loaded")
        self._used = self._clock()
        return self._model

    def load(self) -> None:
        with self._lock:
            self._loaded()

    def ready(self) -> bool:
        return self._model is not None

    def wanted(self, db: Any) -> bool:
        """Docs without vectors, or vectors of another model: the model is needed."""
        stale = meta(db, "model") not in (None, MODEL_ID)
        return stale or bool(pending(db, 1))

    def embed(self, texts: list[str]) -> Any:
        with self._lock:
            return self._loaded().embed(texts)

    def query_vector(self, query: str) -> Any:
        """The query's vector. A fetched model that is not loaded (the idle unload drops it) is
        loaded here; one not fetched yet is fetched in the background. Raises NoMeaning."""
        if self.backing_off():
            minutes = math.ceil((self._retry_at - self._clock()) / 60)
            raise NoMeaning(f"{self._failure}; hage tries again in {minutes} min")
        if self._model is None and not model_present(self.model_dir):
            self._fetch_in_background()
            raise NoMeaning(f"its model ({MODEL_DIR}, about 130 MB) is being fetched")
        try:
            return self.embed([query])[0]
        except Exception as exc:
            log.warning("meaning search skipped this query", exc_info=True)
            self.back_off(_failure(exc))
            raise NoMeaning(self._failure) from exc

    def _fetch_in_background(self) -> None:
        # Not self._lock: the fetch holds that one for the whole download.
        with self._fetch_lock:
            if self._fetching is not None and self._fetching.is_alive():
                return
            self._fetching = threading.Thread(
                target=self._fetch_now, name="hage-search-model", daemon=True
            )
            self._fetching.start()

    def _fetch_now(self) -> None:
        try:
            self.load()
        except Exception as exc:
            log.warning("the meaning model was not fetched", exc_info=True)
            self.back_off(_failure(exc))

    def back_off(self, failure: str = "its model failed") -> None:
        self._failure = failure
        self._retry_at = self._clock() + RETRY_SECONDS

    def backing_off(self) -> bool:
        return self._clock() < self._retry_at

    def unload_if_idle(self) -> None:
        with self._lock:
            if self._model is not None and self._clock() - self._used >= IDLE_SECONDS:
                self._model = None
                log.info("the meaning model is unloaded after %d idle minutes", IDLE_SECONDS // 60)

    def highlights(self, qvec: Any, text: str) -> list[list[int]]:
        """The WORDS words of `text` nearest the query, as [start, end] spans."""
        import numpy as np

        spans = [m.span() for m in re.finditer(r"\w{3,}", text)]
        if not spans:
            return []
        try:
            vectors = self.embed([text[s:e] for s, e in spans])
        except Exception:
            log.warning("meaning highlights unavailable", exc_info=True)
            return []
        best = np.argsort(-(vectors @ qvec))[:WORDS]
        return [list(map(int, spans[i])) for i in sorted(best)]

    def ensure_model(self, db: Any) -> None:
        """Wipe the vectors of another model. The caller holds the index's write lock."""
        if meta(db, "model") == MODEL_ID and meta(db, "dims") == str(self.dims):
            return
        db.execute("DELETE FROM vec_chunk")
        db.execute("DELETE FROM vec_free")
        db.execute("UPDATE vec_meta SET value = '0' WHERE key = 'next'")
        db.executemany(
            "INSERT OR REPLACE INTO vec_meta (key, value) VALUES (?, ?)",
            [("model", MODEL_ID), ("dims", str(self.dims))],
        )
        if self.path.exists():
            os.truncate(self.path, 0)

    def store(self, db: Any, batch: Iterable[tuple[int, str, Any]]) -> None:
        """Keep the vectors of docs whose sig is still the one they were embedded at."""
        import numpy as np

        plans = []
        for doc_id, sig, vectors in batch:
            row = db.execute("SELECT sig FROM doc WHERE id = ?", (doc_id,)).fetchone()
            if row is None or row[0] != sig:
                continue
            if db.execute("SELECT 1 FROM vec_chunk WHERE doc_id = ? LIMIT 1", (doc_id,)).fetchone():
                continue
            plans.append((doc_id, _allocate(db, len(vectors)), vectors))
        if not plans:
            return
        self._write_rows(
            [r for _, rows, _ in plans for r in rows],
            np.concatenate([vectors for _, _, vectors in plans]),
        )
        for doc_id, rows, _ in plans:
            db.executemany(
                "INSERT INTO vec_chunk (row, doc_id, n) VALUES (?, ?, ?)",
                [(r, doc_id, n) for n, r in enumerate(rows)],
            )

    def _write_rows(self, rows: list[int], vectors: Any) -> None:
        import numpy as np

        need = (max(rows) + 1) * self.dims * 2
        self.path.touch(exist_ok=True)
        size = self.path.stat().st_size
        if size < need:
            os.truncate(self.path, max(need, 2 * size))
        count = self.path.stat().st_size // (self.dims * 2)
        mapped = np.memmap(self.path, dtype="<f2", mode="r+", shape=(count, self.dims))
        mapped[np.asarray(rows, dtype=np.int64)] = vectors.astype("<f2")
        mapped.flush()
        del mapped

    def indexed(self, db: Any, dims: int) -> bool:
        """The index holds vectors of this model."""
        if meta(db, "model") != MODEL_ID or meta(db, "dims") != str(dims):
            return False
        return db.execute("SELECT 1 FROM vec_chunk LIMIT 1").fetchone() is not None

    def rank(
        self,
        db: Any,
        qvec: Any,
        kinds: list[str],
        places: tuple[str, ...],
        task_ids: Collection[str] | None,
        binding: str | None,
        since: float | None,
        statuses: tuple[str, ...],
    ) -> dict[str, list[Candidate]]:
        """Each doc's best chunk, by similarity, for each kind; only the vectors of this model."""
        import numpy as np

        dims = int(qvec.shape[0])
        if not kinds or not self.indexed(db, dims):
            return {}
        where = [
            f"d.kind IN ({','.join('?' * len(kinds))})",
            f"d.place IN ({','.join('?' * len(places))})",
        ]
        args: list[Any] = [*kinds, *places]
        if task_ids is not None:
            where.append(f"d.task_id IN ({','.join('?' * len(task_ids))})")
            args.extend(task_ids)
        if binding is not None:
            where.append("d.binding = ?")
            args.append(binding)
        if since is not None:
            where.append("d.last_activity >= ?")
            args.append(since)
        where.append(
            "(d.kind <> 'artifacts' OR json_extract(d.extra, '$.status') IN"
            f" ({','.join('?' * len(statuses))}))"
        )
        args.extend(statuses)
        rows = db.execute(
            "SELECT c.row, c.doc_id, c.n, d.kind FROM vec_chunk c JOIN doc d ON d.id = c.doc_id"
            f" WHERE {' AND '.join(where)}",
            args,
        ).fetchall()
        count = self.path.stat().st_size // (dims * 2) if self.path.exists() else 0
        rows = [r for r in rows if r[0] < count]
        if not rows:
            return {}
        at = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
        mapped = np.memmap(self.path, dtype="<f2", mode="r", shape=(count, dims))
        scores = np.empty(len(rows), dtype=np.float32)
        for start in range(0, len(rows), BLOCK):
            part = at[start : start + BLOCK]
            scores[start : start + len(part)] = mapped[part].astype(np.float32) @ qvec
        del mapped
        found: dict[str, list[Candidate]] = {kind: [] for kind in kinds}
        seen: set[int] = set()
        for i in np.argsort(-scores, kind="stable"):
            _, doc_id, n, kind = rows[i]
            if doc_id not in seen:
                seen.add(doc_id)
                found[kind].append((float(scores[i]), doc_id, n))
        return found

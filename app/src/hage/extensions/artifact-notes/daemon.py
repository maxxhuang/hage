"""Artifact notes: one sentence from the model about an artifact, in its `description`.

An artifact this extension sees change to kept, with no description, is described; Describe
names artifacts (any status) to describe again. A found artifact is never described on its own:
one model call per find costs too much. The model reads the value, title and context, and for a
file its first 4 KB of text. Nothing is fetched for a URL. An artifact the model gave no
sentence for is tried again only by Describe or a new keep.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from pydantic import BaseModel

from hage.extension_api import Hage, ModelUnavailable

HEAD_BYTES = 4096
SENTENCE_MAX = 200
WORKERS = 2
OFF = "model summaries are off (HAGE_INFERENCE=on turns them on)"

SYSTEM = """You are given one artifact of an AI coding-agent session: a file or a URL that
the session made or named, the words around it in the conversation, and for a file its
first lines.

Say what this artifact is about in one sentence of under 25 words. Rules:
- Name the concrete subject: what the file holds, or what the page is.
- Do not repeat the path or the URL.
- Do not guess what a URL's page says beyond its address and the words around it.
- If you cannot tell, write exactly: unknown

Reply with JSON only: {"sentence": "<the sentence>"}"""

_JSON = re.compile(r"\{.*\}", re.S)


class Ids(BaseModel):
    ids: list[int]


class Queued(BaseModel):
    queued: int
    off: str | None = None


class Status(BaseModel):
    queued: int
    running: int
    off: str | None = None


def note_input(a: dict[str, Any]) -> str:
    lines = [f"Kind: {a['kind']}", f"Value: {a['value']}"]
    for key, label in (
        ("title", "Title"),
        ("mediaType", "Media type"),
        ("context", "Words around it"),
    ):
        if a.get(key):
            lines.append(f"{label}: {a[key]}")
    head = _head(a["value"]) if a["kind"] == "file" else None
    if head:
        lines += ["First lines of the file:", "```", head, "```"]
    return "\n".join(lines)


def _head(path: str) -> str | None:
    """The first `HEAD_BYTES` of a text file; None for a binary or unreadable one."""
    try:
        with open(path, "rb") as f:
            data = f.read(HEAD_BYTES)
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(data) - 3:
            return None
        return data[: exc.start].decode("utf-8")


def sentence(model: Any, a: dict[str, Any]) -> str | None:
    match = _JSON.search(model.complete(SYSTEM, note_input(a)) or "")
    try:
        said = json.loads(match.group(0)).get("sentence") if match else None
    except ValueError, AttributeError:
        return None
    if not isinstance(said, str):
        return None
    said = " ".join((said.strip().splitlines() or [""])[0].split())
    if not said or said.lower().rstrip(".") == "unknown":
        return None
    if len(said) > SENTENCE_MAX:
        said = said[: SENTENCE_MAX - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return said


class Notes:
    def __init__(self, hage: Hage) -> None:
        self.hage = hage
        self._lock = threading.Lock()
        self._queue: list[int] = []
        self._again: set[int] = set()
        self._running: set[int] = set()
        self._workers = 0

    def changed(self, event: Any) -> None:
        if self.hage.model is None or not event.kept:
            return
        bare = [
            i for i in event.kept if (a := self.hage.artifacts.get(i)) and a["description"] is None
        ]
        with self._lock:
            for i in bare:
                self._enqueue(i)
            self._start()

    def describe(self, params: Ids, call: Any) -> dict[str, Any]:
        if self.hage.model is None:
            return {"queued": 0, "off": OFF}
        ids = [i for i in dict.fromkeys(params.ids) if self.hage.artifacts.get(i) is not None]
        with self._lock:
            for i in ids:
                self._enqueue(i)
                self._again.add(i)
            self._start()
        return {"queued": len(ids), "off": None}

    def status(self, params: Any, call: Any) -> dict[str, Any]:
        with self._lock:
            return {
                "queued": len(self._queue),
                "running": len(self._running),
                "off": OFF if self.hage.model is None else None,
            }

    def _enqueue(self, artifact_id: int) -> None:
        if artifact_id not in self._queue:
            self._queue.append(artifact_id)

    def _start(self) -> None:
        while self._queue and self._workers < WORKERS:
            self._workers += 1
            threading.Thread(target=self._work, name="artifact-notes", daemon=True).start()

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._workers -= 1
                    return
                artifact_id = self._queue.pop(0)
                again = artifact_id in self._again
                self._again.discard(artifact_id)
                self._running.add(artifact_id)
            try:
                self._one(artifact_id, again)
            finally:
                with self._lock:
                    self._running.discard(artifact_id)

    def _one(self, artifact_id: int, again: bool) -> None:
        model = self.hage.model
        if model is None:
            # Model summaries are off, or this copy was reloaded or switched off.
            with self._lock:
                self._queue.clear()
                self._again.clear()
            return
        a = self.hage.artifacts.get(artifact_id)
        if a is None or (a["description"] and not again):
            return
        try:
            said = sentence(model, a)
        except ModelUnavailable as exc:
            said = None
            self.hage.log.warning("artifact %s: model unavailable: %s", artifact_id, exc)
        except Exception as exc:  # noqa: BLE001
            # One artifact must not stop the others.
            said = None
            self.hage.log.warning("artifact %s: %s: %s", artifact_id, type(exc).__name__, exc)
        if said is None:
            return
        if self.hage.artifacts.get(artifact_id) is not None:
            self.hage.artifacts.describe(artifact_id, said)


def register(hage: Hage) -> None:
    notes = Notes(hage)
    hage.on("artifacts.changed", notes.changed)
    hage.rpc("describe", notes.describe, params=Ids, result=Queued, web=True, public=True)
    hage.rpc("status", notes.status, result=Status, web=True, public=True)
    hage.doctor.feature(
        "describe",
        "Artifact descriptions",
        impact="hage writes no sentence about a kept artifact, and Describe cannot run",
        needs=("model",),
        group="inference",
    )

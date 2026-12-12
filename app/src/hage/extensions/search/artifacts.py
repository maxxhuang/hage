"""The artifact rows of `search.db`: each artifact's labels and, for a text file, its first
bytes. A file is read again only when its size or time changed (`sync`)."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Any

from .model import Doc

ARTIFACT_CAP = 512 * 1024
SNIFF = 8192
BINARY_MEDIA = ("image/", "audio/", "video/", "font/")
MP2TS = "video/mp2t"
PDF = "application/pdf"
TAG = re.compile(r"<[^>]+>")


def _artifact_label(a: dict[str, Any], owner: dict[str, Any]) -> str:
    parts = [
        a["value"],
        a["title"],
        a["context"],
        a["description"],
        owner.get("name"),
        owner.get("task"),
        owner.get("cwd"),
    ]
    return "\n".join(p for p in parts if p)


def _artifact_stat(a: dict[str, Any]) -> list[float] | None:
    if a["kind"] != "file":
        return None
    try:
        st = os.stat(a["value"])
    except OSError:
        return None
    return [st.st_mtime, st.st_size]


def _looks_like_utf8(head: bytes) -> bool:
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        return exc.start >= len(head) - 3 and exc.reason == "unexpected end of data"
    return True


def _artifact_text(a: dict[str, Any]) -> tuple[str, bool]:
    """The text of a text file, up to `ARTIFACT_CAP` bytes, and whether it was cut."""
    path, media = a["value"], a["mediaType"] or ""
    if not os.path.isfile(path) or media == PDF:
        return "", False
    if media.startswith(BINARY_MEDIA) and media != MP2TS:
        return "", False
    try:
        with open(path, "rb") as f:
            raw = f.read(ARTIFACT_CAP + 1)
    except OSError:
        return "", False
    head = raw[:SNIFF]
    if b"\0" in head or not _looks_like_utf8(head):
        return "", False
    text = raw[:ARTIFACT_CAP].decode("utf-8", errors="replace")
    if media == "text/html" or path.lower().endswith((".html", ".htm")):
        text = TAG.sub(" ", text)
    return text, len(raw) > ARTIFACT_CAP


def content_of(text: str, label: str) -> str:
    return text[len(label) + 1 :] if len(text) > len(label) else ""


def sync(
    index: Any,
    rows: list[dict[str, Any]],
    session_id: str | None,
    owners: Callable[[str], dict[str, Any] | None],
) -> None:
    """Make the artifact rows of one session (or of all) match `rows`. A file is read again
    only when its size or time changed; a changed label reuses the stored text."""
    old = index.artifact_rows(session_id)
    keep: set[str] = set()
    docs: list[Doc] = []
    touch: dict[int, float] = {}
    for a in rows:
        key = str(a["id"])
        keep.add(key)
        owner = owners(a["sessionId"]) or {}
        place = owner.get("place", "forgotten")
        label = _artifact_label(a, owner)
        stat = _artifact_stat(a)
        prev = old.get(key)
        prior = json.loads(prev["extra"]) if prev is not None else None
        same = (
            prior is not None
            and prior["status"] == a["status"]
            and prior["label"] == label
            and prior["stat"] == stat
            and prior["ref"] == a["ref"]
            and prev["session_id"] == a["sessionId"]
            and prev["task_id"] == owner.get("taskId")
            and prev["place"] == place
        )
        if same:
            if prev["last_activity"] != a["lastAt"]:
                touch[prev["id"]] = a["lastAt"]
            continue
        if stat is None:
            content, capped = "", False
        elif prior is not None and prior["stat"] == stat:
            text = index.artifact_text(prev["id"])
            content, capped = content_of(text, prior["label"]), prior["capped"]
        else:
            content, capped = _artifact_text(a)
        text = f"{label}\n{content}" if content else label
        docs.append(
            Doc(
                kind="artifacts",
                key=key,
                session_id=a["sessionId"],
                task_id=owner.get("taskId"),
                title=a["title"] or a["value"],
                text=text,
                place=place,
                binding=None,
                last_activity=a["lastAt"],
                extra={
                    "status": a["status"],
                    "label": label,
                    "stat": stat,
                    "missing": a["kind"] == "file" and stat is None,
                    "capped": capped,
                    "ref": a["ref"],
                },
            )
        )
    index.sync_artifacts(session_id, keep, docs, touch)

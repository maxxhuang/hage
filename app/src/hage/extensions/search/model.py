"""The rows of `search.db` that a document makes: a `Doc`, a session's binding, and the messages of a
transcript, as the feed gives them."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

# A message's `seq` is its byte offset times ORDINALS, plus its position among the texts of
# that record: a record can hold several texts at one offset.
ORDINALS = 1000


@dataclass(frozen=True)
class Doc:
    kind: str
    key: str
    session_id: str | None
    task_id: str | None
    title: str
    text: str
    place: str
    binding: str | None
    last_activity: float
    extra: dict[str, Any]
    seq: int | None = None

    @property
    def sig(self) -> str:
        body = [self.session_id, self.task_id, self.title, self.text, self.place, self.binding]
        body.append(self.extra)
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


# Card G's title order (`fleet.js lineOf`); the folder comes last.
TITLE_ORDER = ("description", "subject", "agentTitle", "firstMessage")


def folder(cwd: str | None) -> str | None:
    """The last two parts of a path, as card G shows a folder."""
    parts = [p for p in (cwd or "").split("/") if p]
    return "/".join(parts[-2:]) or cwd or None


def card_title(facts: dict[str, Any]) -> tuple[str, str]:
    """A session's title and where it came from: your Description, else the ≈ Subject, else the
    agent's title, else the first message, else the folder."""
    for key in TITLE_ORDER:
        text = " ".join((facts.get(key) or "").split())
        if text:
            return text, key
    return folder(facts.get("cwd")) or "", "folder"


def labelled(pairs: list[tuple[str, str | None]]) -> list[list[str]]:
    """The labels that have text, each once: `[label, text]`, in order."""
    out: list[list[str]] = []
    seen: set[str] = set()
    for label, text in pairs:
        if text and text not in seen:
            seen.add(text)
            out.append([label, text])
    return out


def binding_of(agent: str, agent_session_id: str | None) -> str | None:
    return f"{agent}/{agent_session_id}" if agent_session_id else None


def message_docs(messages: list[dict[str, Any]], binding: str) -> list[Doc]:
    """The feed's text messages that are kept: the person's own words, agent text, and the
    text of the other provenances, but not injected user text (skills, reminders)."""
    docs: list[Doc] = []
    ordinal: Counter = Counter()
    for m in messages:
        if m.get("type") != "text" or not (m.get("text") or "").strip():
            continue
        if m.get("role") == "user" and m.get("said") == "injected":
            continue
        offset = m["ref"]["offset"]
        if offset is None:
            continue
        position = ordinal[offset]
        ordinal[offset] += 1
        if position >= ORDINALS:
            continue
        docs.append(
            Doc(
                kind="messages",
                key=f"{binding}#{offset * ORDINALS + position}",
                session_id=None,
                task_id=None,
                title="",
                text=m["text"],
                place="live",
                binding=binding,
                last_activity=m.get("at") or 0.0,
                extra={"role": m["role"], "turn": m["ref"]["turn"]},
                seq=offset * ORDINALS + position,
            )
        )
    return docs

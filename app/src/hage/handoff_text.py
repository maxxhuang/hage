"""Which Requests only point to a handoff: the Session ask's fallback skips them (ADR 0008)."""

from __future__ import annotations

import re
from collections.abc import Iterable

_HANDOFF = re.compile(r"\bhand(?:off|ed)", re.I)
_WORD = re.compile(r"[a-z0-9][a-z0-9_./-]*")
_SESSION_ID = re.compile(r"s_[0-9a-f]{6,}")
# The words a handoff pointer is made of. Anything else in a Request is work.
_POINTER = frozenset(
    "read resume continue pick up the a an and from of at in on to with per before after that "
    "this its it given path prior previous earlier file doc document full answer answering "
    "please then work s session".split()
)
# A dotted or slashed word is a file, so a pointer, only when its name says so.
_PATH_NAMES = ("handoff", "brief", "plan")
# A trailing "(from ...)" source of a Session ask, and the form that names a session's handoff.
_SUFFIX = re.compile(r"\s*\(from ([^()]*)\)\s*$", re.I)
_OWN_HANDOFF = re.compile(r"(.+?)'s handoff", re.I)


def points_only_to_handoff(text: str | None) -> bool:
    """A Request that names a handoff and no work: each word is a pointer, a file or path, or the
    name of a session. The Session ask's fallback skips it."""
    if not text or not _HANDOFF.search(text):
        return False
    prev = ""
    skip_name = False
    for word in _WORD.findall(text.lower()):
        if skip_name:
            skip_name = False
        elif word == "session" and prev in ("from", "of"):
            skip_name = True
        elif not _is_pointer(word, prev):
            return False
        prev = word
    return True


def _is_pointer(word: str, prev: str) -> bool:
    if _SESSION_ID.fullmatch(word) or word in _POINTER:
        return True
    if "handoff" in word or "handed" in word:
        return True
    if "/" in word or "." in word:
        return any(name in word for name in _PATH_NAMES) or prev in ("read", "at")
    return False


def drop_unnamed_source(ask: str, given: str | None) -> str:
    """Drops a trailing "(from ...handoff)" unless it names a session that `given` names: the
    text the model read. A bare "(from handoff.md)" names no session, so it goes."""
    m = _SUFFIX.search(ask)
    if not m or not _HANDOFF.search(m.group(1)):
        return ask
    own = _OWN_HANDOFF.fullmatch(m.group(1).strip())
    if own and _names(own.group(1), given or ""):
        return ask
    return ask[: m.start()]


def _names(name: str, text: str) -> bool:
    name = name.strip()
    if not name or _HANDOFF.search(name):
        return False
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.I) is not None


def fallback_request(turns: Iterable[tuple[str | None, bool]]) -> str | None:
    """The Session ask's fallback over a session's Requests in order, each with its control
    message verdict: the first that names work, else the first handoff pointer."""
    pointer = None
    for text, control in turns:
        if not text:
            continue
        if points_only_to_handoff(text):
            pointer = pointer or text
        elif not control:
            return text
    return pointer

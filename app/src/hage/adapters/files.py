"""The file half of an adapter: enumerate a session root, read with a checked cursor.

Shared by every agent that keeps newline-delimited transcripts in a directory tree —
which, on this machine, is all of them. An adapter supplies three facts: where the root
is, how to read identity out of a file's head, and how a record becomes an update.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from .base import Cursor, Discovered, ReadResult
from .transcripts import last_wrote, latest_compaction, read_delta, read_records, read_tail

log = logging.getLogger(__name__)

# A sweep stats every candidate file, so it must stay cheap. This bounds the damage when
# a root holds thousands of dead sessions — `pi` has 4,660.
SWEEP_LIMIT = 2000
# Inventory reads only bounded normalized windows, as the fleet's prose reader does.
INVENTORY_BUDGET = 64 * 1024
INVENTORY_LABEL_CHARS = 1000
_INVENTORY_HARNESS = re.compile(r"<(system-reminder|local-command-caveat)>.*?</\1>", re.DOTALL)
_INVENTORY_COMMAND = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_INVENTORY_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)

Identity = Callable[[str], "tuple[str | None, str | None]"]
Normalize = Callable[[dict[str, Any]], "list[dict[str, Any]]"]


def no_companions(path: str) -> Iterable[str]:
    return ()


@dataclass(frozen=True)
class FileSource:
    root: str
    # A session file sits exactly this many directories below the root. A file deeper or
    # shallower is not one: omp keeps its subagents' transcripts one level down (#194).
    depth: int
    identity: Identity
    normalize: Normalize
    # Matched on the file name. agy keeps other `.jsonl` files beside its transcript.
    pattern: str = "*.jsonl"
    # A subagent's file at the session depth: agy keeps each one as a conversation (#232).
    subagent: Callable[[str], bool] = lambda path: False
    # Other files the session's agent writes to: a parent transcript can stop while its
    # subagents work in their own files.
    companions: Callable[[str], Iterable[str]] = no_companions
    # Bytes that every record of a compaction holds, as the agent writes it (`latest_compaction`).
    compaction_markers: tuple[bytes, ...] = ()

    def wrote(self, path: str) -> float:
        """When the session last wrote, in its transcript or in a companion file."""
        at = last_wrote(path, self.normalize)
        for other in self.companions(path):
            try:
                at = max(at, last_wrote(other, self.normalize))
            except OSError:
                continue
        return at

    def enumerate(self, since: float | None) -> Iterator[Discovered]:
        """Newest activity first, identity from each head, no content read.

        A file whose head names no session is skipped rather than guessed at: a session
        id reconstructed from a path would be a fabricated identity, and the slug
        encoding is lossy for every agent here.
        """
        return self._enumerate(since)

    def inventory(
        self, *, companions: Callable[[str], Iterable[str]] | None = None
    ) -> Iterator[Discovered]:
        """Every date and candidate, with activity from transcript/companion stats only.

        An adapter whose normal companion reader scans conversation bodies supplies a
        header/path-only reader instead. Normal discovery keeps its existing reader.
        """
        return self._enumerate(None, inventory=True, companions=companions)

    def _enumerate(
        self,
        since: float | None,
        *,
        inventory: bool = False,
        companions: Callable[[str], Iterable[str]] | None = None,
    ) -> Iterator[Discovered]:
        companions = self.companions if companions is None else companions
        for path, mtime in self._candidates(since, limit=None if inventory else SWEEP_LIMIT):
            try:
                agent_session_id, cwd = self.identity(path)
                if not agent_session_id or self.subagent(path):
                    continue
                if inventory:
                    activity = mtime
                    for other in companions(path):
                        try:
                            activity = max(activity, os.stat(other).st_mtime)
                        except OSError:
                            continue
                else:
                    activity = self.wrote(path)
            except OSError as exc:
                log.debug("unreadable session %s: %s", path, exc)
                continue
            yield Discovered(
                agent_session_id=agent_session_id,
                path=path,
                cwd=cwd or "",
                last_activity_at=activity,
            )

    def _candidates(
        self, since: float | None, *, limit: int | None = SWEEP_LIMIT
    ) -> list[tuple[str, float]]:
        root = os.path.expanduser(self.root)
        if not os.path.isdir(root):
            return []
        found: list[tuple[str, float]] = []
        for dirpath, dirnames, filenames in os.walk(root):
            level = dirpath[len(root) :].count(os.sep)
            if level >= self.depth:
                dirnames[:] = []
            if level != self.depth:
                continue
            for name in filenames:
                if not fnmatch.fnmatch(name, self.pattern):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if since is not None and st.st_mtime < since:
                    continue
                found.append((path, st.st_mtime))
        found.sort(key=lambda row: row[1], reverse=True)
        if limit is not None and len(found) > limit:
            log.info("sweep of %s capped at %d of %d files", root, limit, len(found))
            found = found[:limit]
        return found

    def read(
        self,
        path: str,
        cursor: Cursor | None,
        budget: int | None = None,
        normalize: Normalize | None = None,
    ) -> ReadResult:
        """`normalize`: this read's normalizer, for an agent whose records depend on the file."""
        return replace(
            read_delta(path, cursor, normalize or self.normalize, budget),
            activity_at=self.wrote(path),
        )

    def read_tail(self, path: str, budget: int | None = None) -> ReadResult:
        return replace(read_tail(path, self.normalize, budget), activity_at=self.wrote(path))

    def latest_compaction(self, path: str) -> Cursor | None:
        return latest_compaction(path, self.compaction_markers, self.normalize)

    def inventory_label(
        self, found: Discovered, reported_title: Callable[[str], str | None] | None = None
    ) -> dict[str, str | None]:
        """Read strict normalized head/tail windows without reading companion activity.

        No whole records beyond the budget, model inference or prompt retention. Native
        titles win; the first prompt is only a fallback and is never read from the tail.
        """
        head: list[dict[str, Any]] = []
        tail: list[dict[str, Any]] = []
        if found.path:
            try:
                result = read_delta(
                    found.path,
                    None,
                    self.normalize,
                    INVENTORY_BUDGET,
                    activity=False,
                    strict_budget=True,
                )
                head = result.updates
                if result.truncated:
                    tail = read_tail(
                        found.path, self.normalize, INVENTORY_BUDGET, activity=False
                    ).updates
            except OSError:
                pass
        title = _inventory_title(tail) or _inventory_title(head)
        if not title and reported_title is not None:
            title = _inventory_excerpt(reported_title(found.agent_session_id))
        return {
            "agentTitle": title,
            "firstPrompt": None if title else _inventory_prompt(head),
        }

    def records(self, path: str) -> list[dict[str, Any]]:
        return read_records(path, self.normalize)

    def owns(self, path: str) -> bool:
        root = os.path.realpath(os.path.expanduser(self.root))
        relative = os.path.relpath(os.path.realpath(path), root)
        return (
            not relative.startswith(os.pardir)
            and relative.count(os.sep) == self.depth
            and fnmatch.fnmatch(os.path.basename(path), self.pattern)
            and not self.subagent(path)
        )


def _inventory_excerpt(text: Any) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    return text if len(text) <= INVENTORY_LABEL_CHARS else text[: INVENTORY_LABEL_CHARS - 1] + "…"


def _inventory_title(updates: list[dict[str, Any]]) -> str | None:
    for update in reversed(updates):
        if update.get("sessionUpdate") == "session_info_update":
            title = _inventory_excerpt(update.get("title"))
            if title:
                return title
    return None


def _inventory_prompt(updates: list[dict[str, Any]]) -> str | None:
    for update in updates:
        if update.get("sessionUpdate") != "user_message_chunk":
            continue
        if update.get("provenance") not in (None, "human", "unknown", "skill"):
            continue
        content = update.get("content") or {}
        text = content.get("text") if isinstance(content, dict) else None
        if not isinstance(text, str):
            continue
        command = _INVENTORY_COMMAND.search(text)
        if command:
            args = _INVENTORY_ARGS.search(text)
            return _inventory_excerpt(
                " ".join(
                    part
                    for part in (command.group(1).strip(), args and args.group(1).strip())
                    if part
                )
            )
        excerpt = _inventory_excerpt(_INVENTORY_HARNESS.sub("", text))
        if excerpt:
            return excerpt
    return None

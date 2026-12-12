"""New records of a JSONL file whose writer may rewrite it whole.

omp rewrites its transcript during a turn (an older `read` result becomes "[Superseded by a newer
read of this file]"), so a byte offset alone can land inside a record or past the end (#231).
"""

from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger(__name__)


class Tail:
    def __init__(self, path: str | None, *, from_end: bool) -> None:
        self.path = path
        self._offset = 0
        # The last complete line read, where it starts, and its record's `id`: a rewrite is
        # seen when that line is no longer there.
        self._last: tuple[int, bytes, Any] | None = None
        if from_end and path:
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                return
            self._offset = data.rfind(b"\n") + 1
            if self._offset:
                start = data.rfind(b"\n", 0, self._offset - 1) + 1
                self._remember(start, data[start : self._offset - 1])

    def records(self) -> list[tuple[int, dict[str, Any]]]:
        """Each new complete record, with the byte offset where its line starts."""
        if not self.path:
            return []
        try:
            with open(self.path, "rb") as fh:
                base = self._last[0] if self._last else self._offset
                fh.seek(base)
                data = fh.read()
                if self._last and not data.startswith(self._last[1] + b"\n"):
                    fh.seek(0)
                    data = fh.read()
                    self._resync(data)
                    base = 0
        except OSError:
            return []
        out: list[tuple[int, dict[str, Any]]] = []
        at = self._offset
        end = base + data.rfind(b"\n") + 1
        if end <= at:
            return out
        for line in data[at - base : end - base].split(b"\n")[:-1]:
            record = self._remember(at, line)
            if record is not None:
                out.append((at, record))
            at += len(line) + 1
        self._offset = end
        return out

    def _remember(self, at: int, line: bytes) -> dict[str, Any] | None:
        try:
            record = json.loads(line)
        except ValueError:
            return None
        if not isinstance(record, dict):
            return None
        self._last = (at, line, record.get("id"))
        return record

    def _resync(self, data: bytes) -> None:
        last_id = self._last[2] if self._last else None
        at = 0
        for line in data.split(b"\n")[:-1]:
            if last_id is not None and f'"{last_id}"'.encode() in line:
                record = self._remember(at, line)
                if record is not None and record.get("id") == last_id:
                    self._offset = at + len(line) + 1
                    return
            at += len(line) + 1
        log.warning(
            "%s was rewritten without record %s: reading on from its end", self.path, last_id
        )
        self._offset = data.rfind(b"\n") + 1
        self._last = None

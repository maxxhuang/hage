"""The rows the fleet page draws in its window (#728).

`session.list {window}` returns these rows, plus the rows a drawn row needs: its ancestors
(the tree it hangs in), the rows of its task (a task's badges and sections count them), and the
ids the page names in `keep` (a session its panel has open). `window` absent or `all` is the
full list, as the CLI and the Toad bridge read it.

`page_shows` is the page's `shown()` in `fleet.js` (`SessionList.shows`). The daemon's clock and
the page's differ, so the daemon keeps a row near the edge of the window (`CLOCK_MARGIN`), and the
page makes the exact cut.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

DAY = 86400.0
WINDOWS = ("live", "24h", "7d", "all")
CLOCK_MARGIN = 3600.0


def page_shows(
    row: Any, *, liveness: str, waiting: bool, window: str, now: float, margin: float = 0.0
) -> bool:
    if row.archived_at is not None:
        return False
    if liveness == "alive" or waiting or row.interrupted:
        return True
    if row.runs_in == "pane" and not row.transcript_path and now - row.created_at < DAY:
        return True
    if window == "live":
        return False
    if window == "all":
        return True
    span = DAY if window == "24h" else 7 * DAY
    return (row.last_activity_at or 0) >= now - span - margin


def silent(liveness: str, last_activity_at: float | None, now: float) -> bool:
    """Alive, and no write for more than a day: the page's `SessionList.silent`. Derived from
    the clock at each read; tests/fixtures/silent.json holds the cases both pass (#733)."""
    return liveness == "alive" and now - (last_activity_at or 0) > DAY


def closure(
    named: dict[str, Any],
    drawn: set[str],
    lookup: Callable[[str], Any | None],
    members: Callable[[str], Iterable[Any]],
) -> dict[str, Any]:
    """The named rows, the rows of each drawn one's task, and the ancestors of each named one.

    `lookup` gives a row by id (None when there is none); `members` gives a task's rows.
    """
    out = dict(named)
    for sid in drawn:
        task = named[sid].task_id
        if task:
            for member in members(task):
                out.setdefault(member.session_id, member)
    walked: set[str] = set()
    pending = [row.parent_id for row in named.values()]
    while pending:
        parent = pending.pop()
        if parent is None or parent in walked:
            continue
        walked.add(parent)
        row = out.get(parent)
        if row is None:
            row = lookup(parent)
        if row is None:
            continue
        out.setdefault(parent, row)
        pending.append(row.parent_id)
    return out


def needed(rows: list[Any], drawn: set[str], keep: set[str]) -> set[str]:
    by_id = {r.session_id: r for r in rows}
    named = {sid: by_id[sid] for sid in drawn | keep if sid in by_id}
    return set(
        closure(
            named,
            drawn,
            by_id.get,
            lambda task: [r for r in rows if r.task_id == task],
        )
    )

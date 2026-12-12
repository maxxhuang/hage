"""Which hage daemon created which agent session, shared by every daemon of one user.

A daemon's store is in its own home, so another daemon cannot see it. Without this,
the live daemon adopts the sessions a test daemon starts as foreign. Each file is
`<root>/<agent>/<agent_session_id>` and holds the creating daemon's home.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _file(root: Path, agent_type: str, agent_session_id: str) -> Path | None:
    if not (_SAFE.fullmatch(agent_type) and _SAFE.fullmatch(agent_session_id)):
        return None
    return root / agent_type / agent_session_id


def claim(root: Path, agent_type: str, agent_session_id: str, home: Path) -> None:
    path = _file(root, agent_type, agent_session_id)
    if path is None:
        log.warning(
            "%s session id %r cannot be a ledger file; not claimed", agent_type, agent_session_id
        )
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(home.expanduser().resolve()))
    except OSError as exc:
        log.warning("cannot claim %s session %s in %s: %s", agent_type, agent_session_id, root, exc)


def owner(root: Path, agent_type: str, agent_session_id: str) -> str | None:
    path = _file(root, agent_type, agent_session_id)
    if path is None:
        return None
    try:
        return path.read_text().strip() or None
    except OSError:
        return None

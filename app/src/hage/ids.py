"""The app mints its own session ids; an agent's id is bound to one later."""

from __future__ import annotations

import uuid


def new_session_id() -> str:
    return "s_" + uuid.uuid4().hex[:12]


def new_ask_id() -> str:
    """An ask is addressed by its own id, never as 'whatever this session is asking'."""
    return "a_" + uuid.uuid4().hex[:12]


def new_task_id() -> str:
    """The identity under the handle. The name is renameable; this is not."""
    return "t_" + uuid.uuid4().hex[:12]


def new_request_id() -> str:
    """One turn, from its start marker to its end marker in the journal."""
    return "r_" + uuid.uuid4().hex[:12]

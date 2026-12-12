"""The hop limit (#806): a turn's hop counts up from the human's prompt, and a message or a Drive
prompt at this hop or more is refused. A core setting, read by agent messages through
`hage.settings.core("maxHops")` and by a Drive prompt in core."""

from __future__ import annotations

from typing import Any

DEFAULT = 10
LOW, HIGH = 2, 100
REFUSED = "too many agent hops since the user last prompted; ask the user"


def limit(settings: dict[str, Any]) -> int:
    value = settings.get("maxHops")
    return value if _whole(value) and LOW <= value <= HIGH else DEFAULT


def checked(value: Any) -> int:
    if not _whole(value) or not LOW <= value <= HIGH:
        raise ValueError(f"maxHops is a whole number from {LOW} to {HIGH}")
    return value


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)

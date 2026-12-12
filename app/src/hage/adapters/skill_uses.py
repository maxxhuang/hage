"""What every skill-use reader shares (#446): the rules of #448 and the name from a path."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, NamedTuple

from .subagent_steps import subagent_jobs

Use = dict[str, Any]

_PLUGIN = re.compile(
    r"/plugins/(?:cache/[^/]+/(?P<cache>[^/]+)/[^/]+|marketplaces/[^/]+/plugins/(?P<market>[^/]+)"
    r"|(?P<own>[^/]+))/skills/(?:.+/)?(?P<skill>[^/]+)$"
)
_TYPED = re.compile(r"\s*[/$]([^\s]+)")


class Named(NamedTuple):
    full: str
    short: str
    folder: str


def is_skill_file(path: Any) -> bool:
    """Only a skill's root `SKILL.md` is a load; a file inside its folder is not (#448)."""
    return isinstance(path, str) and path.rsplit("/", 1)[-1] == "SKILL.md"


def named(name: str | None, path: str | None = None) -> Named:
    """The best name found: a name with a plugin as it is, else the plugin that the path shows
    (`.../plugins/cache/<market>/<plugin>/<version>/skills/**/<skill>`), else the short name."""
    plugin = folder = ""
    if path:
        path = path.removesuffix("/SKILL.md").rstrip("/")
        found = _PLUGIN.search(path)
        if found:
            plugin = found["cache"] or found["market"] or found["own"]
        folder = path.rsplit("/", 1)[-1]
    short = (name or folder).rsplit(":", 1)[-1]
    full = name if name and ":" in name else f"{plugin}:{short}" if plugin and short else short
    return Named(full, short, folder or short)


class Uses:
    """One transcript's uses. `turn` starts a turn; a skill is used once per turn."""

    def __init__(self) -> None:
        self.rows: list[Use] = []
        self._turn: Any = None
        self._typed = ""
        self._counted: set[tuple[Any, str]] = set()

    def turn(self, key: Any, typed: str | None = None) -> None:
        self._turn = key
        found = _TYPED.match(typed or "")
        self._typed = found.group(1).lower() if found else ""

    def used(self, origin: str, name: str | None, path: str | None, at: float | None) -> Use | None:
        """A use the record states. None: the skill is already used in this turn."""
        return self._add(origin, named(name, path), at)

    def loaded(self, name: str | None, path: str | None, at: float | None) -> Use | None:
        """The model loads a skill. When the person typed its name in this turn, it is that
        person's use, not the model's (#448)."""
        found = named(name, path)
        typed = self._typed in {found.full.lower(), found.short.lower(), found.folder.lower()}
        return self._add("human" if self._typed and typed else "model", found, at)

    def renamed(self, use: Use, name: str | None, path: str | None) -> None:
        found = named(name or use["short"], path)
        if ":" not in use["name"]:
            use["name"] = found.full

    def dropped(self, use: Use) -> None:
        self.rows.remove(use)
        self._counted.discard((use["turn"], use["short"].lower()))

    def _add(self, origin: str, found: Named, at: float | None) -> Use | None:
        key = (self._turn, found.short.lower())
        if key in self._counted:
            return None
        self._counted.add(key)
        use = {
            "name": found.full,
            "short": found.short,
            "origin": origin,
            "at": at,
            "turn": self._turn,
            "subagentId": None,
            "subagentLabel": None,
        }
        self.rows.append(use)
        return use


def in_time_order(uses: Iterable[Use]) -> list[Use]:
    return sorted(uses, key=lambda use: float("inf") if use["at"] is None else use["at"])


def with_subagents(
    own: list[Use],
    subagents: Iterable[tuple[dict[str, Any], Any]],
    read: Callable[[dict[str, Any], Any], list[Use] | None],
) -> list[Use]:
    """The session's own uses, then each subagent's, named by that subagent (concern 11)."""
    return in_time_order([dict(use) for use in own] + subagent_jobs(subagents, read))

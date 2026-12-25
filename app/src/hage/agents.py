"""The agent registry: the coding agents hage knows, in order.

Adapter extensions register their agents (`hage.agents.register`); core has none of its own.
The daemon takes the registry at its start; `hage doctor` and hage web build the same one
with a register-only load. A daemon in a test may be given adapters as well (`given`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .adapters.base import AgentAdapter

if TYPE_CHECKING:
    from .extension_host import ExtensionHost, RegisteredAgent
    from .paths import Paths

# The order of an adapter given to the daemon, not registered: after the built-in agents.
GIVEN_ORDER = 100


def ordered(
    given: dict[str, AgentAdapter], registered: dict[str, RegisteredAgent]
) -> dict[str, AgentAdapter]:
    every = [(GIVEN_ORDER, name, adapter) for name, adapter in given.items()]
    every += [(a.order, name, a.adapter) for name, a in registered.items() if name not in given]
    return {name: adapter for _, name, adapter in sorted(every, key=lambda e: e[0])}


def load(host: ExtensionHost, given: dict[str, AgentAdapter]) -> dict[str, AgentAdapter]:
    """Load the extensions on `host` and give every agent that is on: the given ones and
    the registered ones."""
    host.core_agents = frozenset(given)
    host.load()
    return ordered(given, host.agents())


def registry(paths: Paths) -> tuple[dict[str, AgentAdapter], dict[str, str]]:
    """Outside the daemon: the agents, each in the home of `paths` as the daemon puts it, and
    the extension that registered each."""
    from .extension_host import ExtensionHost

    host = ExtensionHost(paths)
    adapters = load(host, {})
    for adapter in adapters.values():
        adapter.hage_home = paths.home
    return adapters, {name: a.ext for name, a in host.agents().items()}


def form(name: str, adapter: AgentAdapter, ext: str | None) -> dict[str, Any]:
    """The agent form: the facts the page draws an agent with. An adapter extension's icon
    is served at `/ext/<id>/…`."""
    icon = f"/ext/{ext}/{adapter.icon}" if ext and adapter.icon else None
    note = adapter.hook_note
    return {
        "agent": name,
        "glyph": adapter.glyph,
        "brand": adapter.brand,
        "icon": icon,
        "paneAsks": adapter.pane_asks,
        "hookNote": {"text": note[0], "title": note[1]} if note else None,
        "interruptTitle": adapter.interrupt_title,
        "steersByPosition": adapter.steers_by_position,
        "extension": ext,
    }

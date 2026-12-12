"""The model catalog of each agent, kept in the store, and its refresh (#589, decided in
#554 and #555). A reply never waits for a refresh: it gives the stored catalog and says if a
refresh runs. Only the daemon writes the store."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Mapping
from typing import Any

from .adapters.base import AgentAdapter, OperationUnavailable
from .adapters.models import CatalogModel, ModelCatalog
from .store import Store

# One age for every agent, not a setting.
STALE_AFTER = 24 * 3600.0
REFRESH_TIMEOUT = 30.0

log = logging.getLogger(__name__)


class ModelCatalogs:
    def __init__(self, store: Store, adapters: Mapping[str, AgentAdapter]) -> None:
        self._store = store
        self._adapters = adapters
        self._refreshes: dict[str, asyncio.Task[None]] = {}

    def get(self, agent: str, *, refresh: bool = False) -> dict[str, Any]:
        """The `agent.models` reply. It starts a background refresh when asked, or when the
        last attempt is older than `STALE_AFTER`; a failed attempt counts, so a failure is
        not tried again before then."""
        adapter = self._adapter(agent)
        stored = self._store.model_catalog(agent)
        last = max(stored["refreshedAt"] or 0.0, stored["lastAttemptAt"] or 0.0)
        if refresh or time.time() - last > STALE_AFTER:
            self.refresh(agent, adapter)
        return self._reply(agent, stored)

    def refresh(self, agent: str, adapter: AgentAdapter | None = None) -> None:
        """One refresh at a time for each agent: a second request joins the one that runs.
        An agent with no list hage can ask for has nothing to refresh."""
        adapter = adapter or self._adapter(agent)
        if adapter.model_catalog is None or agent in self._refreshes:
            return
        task = asyncio.create_task(self._refresh(agent, adapter))
        self._refreshes[agent] = task
        task.add_done_callback(lambda _: self._refreshes.pop(agent, None))

    def refresh_installed(self) -> None:
        """At the daemon's start: each agent that is on, has a list, and is installed."""
        for agent, adapter in self._adapters.items():
            if adapter.model_catalog is None:
                continue
            try:
                adapter.probe()
            except OperationUnavailable:
                continue
            self.refresh(agent, adapter)

    def seen(self, agent: str, catalog: ModelCatalog) -> None:
        """`hage.models.seen` (#591): what a driven session reported, merged into the stored
        catalog. It counts as a refresh."""
        self._adapter(agent)
        before = self._store.model_catalog(agent)["catalog"]
        old = ModelCatalog.from_json(before) if before else None
        self._store.save_model_catalog(agent, merged(old, catalog).to_json(), time.time())

    def refreshing(self, agent: str) -> bool:
        return agent in self._refreshes

    async def close(self) -> None:
        tasks = list(self._refreshes.values())
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def _adapter(self, agent: str) -> AgentAdapter:
        adapter = self._adapters.get(agent)
        if adapter is None:
            raise OperationUnavailable(
                f"no agent {agent!r}; hage knows: {', '.join(self._adapters)}"
            )
        return adapter

    async def _refresh(self, agent: str, adapter: AgentAdapter) -> None:
        assert adapter.model_catalog is not None
        try:
            adapter.probe()
            async with asyncio.timeout(REFRESH_TIMEOUT):
                catalog: ModelCatalog | None = await adapter.model_catalog()
        except TimeoutError:
            error = f"timed out after {REFRESH_TIMEOUT:g} s"
        except OperationUnavailable as exc:
            error = exc.reason
        except Exception as exc:  # noqa: BLE001 - an agent's list that fails must not kill the daemon
            error = str(exc) or type(exc).__name__
        else:
            if catalog is not None:
                self._store.save_model_catalog(agent, catalog.to_json(), time.time())
            return
        log.warning("%s model catalog not refreshed: %s", agent, error)
        self._store.model_catalog_failed(agent, error, time.time())

    def _reply(self, agent: str, stored: dict[str, Any]) -> dict[str, Any]:
        catalog = stored["catalog"] or {}
        return {
            "agent": agent,
            "source": catalog.get("source"),
            "refreshedAt": stored["refreshedAt"],
            "efforts": catalog.get("efforts") or [],
            "models": catalog.get("models") or [],
            "refreshing": self.refreshing(agent),
            "lastError": stored["lastError"],
            "lastAttemptAt": stored["lastAttemptAt"],
        }


def merged(old: ModelCatalog | None, seen: ModelCatalog) -> ModelCatalog:
    """`seen`'s models replace the list. A model's efforts of None, and a `seen` with no
    default, keep what `old` had: only the current model has efforts in a session's report,
    and only a `session/new` reply before any stated config names the default."""
    before = {m.id: m for m in old.models} if old else {}
    names_default = any(m.default for m in seen.models)
    out = []
    for m in seen.models:
        was = before.get(m.id, CatalogModel(m.id))
        out.append(
            CatalogModel(
                m.id,
                m.label or was.label,
                m.default if names_default else was.default,
                m.efforts if m.efforts is not None else was.efforts,
                m.default_effort if m.default_effort is not None else was.default_effort,
            )
        )
    return ModelCatalog(seen.source, tuple(out))

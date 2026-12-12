"""The meaning worker: one thread that embeds the index's pending items while meaning search is
on. A model unloads after a time with no query; a failure backs the worker off (`Meaning`)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from .meaning import Meaning


class MeaningWorker:
    def __init__(
        self,
        meaning: Meaning,
        index: Callable[[], Any],
        enabled: Callable[[], bool],
        log: Any,
    ) -> None:
        self.meaning = meaning
        self.index = index
        self.enabled = enabled
        self.log = log
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def kick(self) -> None:
        with self.lock:
            if not self.enabled() or self.meaning.backing_off():
                return
            if self.thread is not None and self.thread.is_alive():
                return
            self.thread = threading.Thread(
                target=self._drain, name="hage-search-meaning", daemon=True
            )
            self.thread.start()

    def tick(self) -> None:
        self.meaning.unload_if_idle()
        if self.index().started():
            self.kick()

    def _drain(self) -> None:
        try:
            while self.enabled() and self.index().backfill(self.meaning) > 0:
                pass
        except Exception as exc:
            self.meaning.back_off(f"meaning indexing failed: {exc}")
            self.log.warning("meaning search is paused; it tries again later", exc_info=True)

"""Jobs run in order on up to `count` threads, off the event thread (a handler gets 5 s).

Jobs are memory only: a job that had not run at a daemon stop is lost.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from typing import Any


class Workers:
    def __init__(self, hage: Any, name: str, count: int = 1) -> None:
        self.hage = hage
        self.name = name
        self.count = count
        self.lock = threading.Lock()
        self.jobs: deque[tuple[str, Callable[[], None]]] = deque()
        self.running = 0

    def put(self, what: str, job: Callable[[], None]) -> None:
        with self.lock:
            self.jobs.append((what, job))
            if self.running >= self.count:
                return
            self.running += 1
        threading.Thread(target=self._work, name=self.name, daemon=True).start()

    def busy(self) -> tuple[int, int]:
        """The jobs that wait, and the threads that run."""
        with self.lock:
            return len(self.jobs), self.running

    def _work(self) -> None:
        while True:
            with self.lock:
                if not self.jobs:
                    self.running -= 1
                    return
                what, job = self.jobs.popleft()
            try:
                job()
            except Exception:  # noqa: BLE001 - one bad job must not stop the others
                self.hage.log.exception("%s failed", what)

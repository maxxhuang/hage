"""The one way a test waits for something: poll a check until a deadline, then fail with what did
not happen; or, to show that something does not happen, poll that it holds for the whole wait. A
fixed sleep races work that a loaded runner has not finished yet; see `test_fixed_sleeps.py`."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Callable
from typing import Any

import pytest

POLL = 0.01


async def until(check: Callable[[], Any], seconds: float = 5.0, what: str = "the check") -> Any:
    """The first true value of `check` (a function, sync or async), polled for `seconds`."""
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if inspect.isawaitable(value):
            value = await value
        if value:
            return value
        if time.monotonic() >= deadline:
            pytest.fail(f"{what} did not come true within {seconds:g} s", pytrace=False)
        await asyncio.sleep(POLL)


async def stays(check: Callable[[], Any], seconds: float = 0.2, what: str = "the check") -> None:
    """Fails as soon as `check` (sync or async) is false within `seconds`: the proof that nothing
    more happens."""
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if inspect.isawaitable(value):
            value = await value
        if not value:
            pytest.fail(f"{what} stopped holding within {seconds:g} s", pytrace=False)
        if time.monotonic() >= deadline:
            return
        await asyncio.sleep(POLL)


def until_sync(check: Callable[[], Any], seconds: float = 5.0, what: str = "the check") -> Any:
    """`until` for a test that does not run on an event loop."""
    deadline = time.monotonic() + seconds
    while True:
        if value := check():
            return value
        if time.monotonic() >= deadline:
            pytest.fail(f"{what} did not come true within {seconds:g} s", pytrace=False)
        time.sleep(POLL)

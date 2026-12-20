"""`Daemon.shutdown()` closes every connection it accepted (#942)."""

from __future__ import annotations

import asyncio
import gc

from conftest import running_daemon

from hage import jsonrpc

LIFETIMES = 20


async def _connect_forever(path: str, opened: list) -> None:
    while True:
        try:
            r, w = await asyncio.open_unix_connection(path)
            w.write(jsonrpc.request(1, "daemon.ping"))
            opened.append((r, w))
        except OSError:
            pass
        await asyncio.sleep(0)


async def test_shutdown_closes_every_connection_it_accepted(paths, adapter):
    gc.disable()
    left_open = 0
    try:
        for _ in range(LIFETIMES):
            opened = []
            async with running_daemon(paths, adapter) as d:
                task = asyncio.create_task(_connect_forever(str(paths.socket), opened))
                await asyncio.sleep(0.05)
                await d.shutdown()
                task.cancel()
            for r, w in opened:
                try:
                    async with asyncio.timeout(1):
                        await r.read()
                except TimeoutError:
                    left_open += 1
                except OSError:
                    pass
                w.close()
    finally:
        gc.enable()
    assert left_open == 0, f"{left_open} accepted connections got no reply and no EOF"

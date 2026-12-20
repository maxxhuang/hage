"""textual-serve's socket to hage web sends no ping, so a pause of hage web does not end the
Toad app (#1000)."""

from __future__ import annotations

import subprocess

import pytest
from test_conversation import toads_python

from hage.web.views import TOAD_PATCH

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(toads_python() is None, reason="needs an installed toad"),
]

PEER = """
import asyncio, os

import aiohttp
from aiohttp import web
from textual_serve.server import Server

PAST_THE_15_S_HEARTBEAT = 60


class JumpingClock(asyncio.SelectorEventLoop):
    jumped = 0.0

    def time(self):
        return super().time() + self.jumped


async def main():
    app = web.Application()
    app.router.add_get("/ws", Server("cat > /dev/null").handle_websocket)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(f"http://127.0.0.1:{port}/ws", autoping=False) as ws:
            await asyncio.sleep(0.2)
            asyncio.get_running_loop().jumped += PAST_THE_15_S_HEARTBEAT
            try:
                message = await asyncio.wait_for(ws.receive(), 1)
                print(message.type.name, flush=True)
            except TimeoutError:
                print("QUIET", flush=True)
    os._exit(0)


asyncio.run(main(), loop_factory=JumpingClock)
"""


def heard(tmp_path, pythonpath: str) -> str:
    out = subprocess.run(
        [toads_python(), "-c", PEER],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": pythonpath},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    return out.stdout.strip()


def test_textual_serve_pings_its_peer_without_the_patch(tmp_path):
    assert heard(tmp_path, "") == "PING"


def test_with_the_patch_textual_serve_never_pings_its_peer(tmp_path):
    assert heard(tmp_path, str(TOAD_PATCH)) == "QUIET"

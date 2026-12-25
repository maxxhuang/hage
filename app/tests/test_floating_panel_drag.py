import asyncio
import contextlib
import itertools
import json
import re
import shutil
import socket
from pathlib import Path

import httpx2
import pytest
import websockets
from conftest import call

from hage import web

CHROME_APP = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def find_chrome() -> str | None:
    if CHROME_APP.exists():
        return str(CHROME_APP)
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


CHROME = find_chrome()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Page:
    """One headless Chrome tab, driven over the DevTools protocol."""

    def __init__(self, ws):
        self.ws, self.ids = ws, itertools.count(1)

    async def send(self, method: str, **params) -> dict:
        n = next(self.ids)
        await self.ws.send(json.dumps({"id": n, "method": method, "params": params}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("id") == n:
                return m.get("result", {})

    async def js(self, expression: str):
        r = await self.send(
            "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
        )
        if "exceptionDetails" in r:
            raise AssertionError(f"{expression}: {r['exceptionDetails']}")
        return r["result"].get("value")

    async def until(self, expression: str, limit: float = 20.0):
        for _ in range(int(limit / 0.1)):
            if value := await self.js(expression):
                return value
            await asyncio.sleep(0.1)
        raise AssertionError(f"never true: {expression}")

    async def mouse(self, kind: str, x: float, y: float, held: bool) -> None:
        await self.send(
            "Input.dispatchMouseEvent",
            type=kind,
            x=x,
            y=y,
            button="left" if held or kind != "mouseMoved" else "none",
            buttons=1 if held else 0,
            clickCount=0 if kind == "mouseMoved" else 1,
        )


@contextlib.asynccontextmanager
async def chrome(tmp_path: Path):
    proc = await asyncio.create_subprocess_exec(
        CHROME,
        "--headless=new",
        "--disable-gpu",
        "--use-mock-keychain",
        "--no-first-run",
        f"--user-data-dir={tmp_path / 'profile'}",
        "--remote-debugging-port=0",
        "about:blank",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    drain = None
    try:
        found = None
        while not found:
            line = await asyncio.wait_for(proc.stderr.readline(), 30)
            if not line:
                pytest.fail(f"Chrome ended before it served DevTools (exit {await proc.wait()})")
            found = re.search(rb"ws://\S+", line)
        # A full stderr pipe would stop Chrome.
        drain = asyncio.create_task(proc.stderr.read())
        host = found.group(0).decode().split("/")[2]
        async with httpx2.AsyncClient() as c:
            targets = (await c.get(f"http://{host}/json")).json()
        tab = next(t for t in targets if t["type"] == "page")
        async with websockets.connect(tab["webSocketDebuggerUrl"], max_size=None) as ws:
            yield Page(ws)
    finally:
        proc.kill()
        await proc.wait()
        if drain:
            await drain


TOP = "Math.round(document.getElementById('ctx').getBoundingClientRect().top)"
BOTTOM = "Math.round(document.getElementById('ctx').getBoundingClientRect().bottom)"


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_a_north_drag_on_a_floating_panel_moves_its_top_edge_through_a_redraw(
    paths, daemon, tmp_path
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    server, url = web.build_server(paths, port=free_port())
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        async with httpx2.AsyncClient(base_url=url) as b:
            token = re.search(r'name="hage-token" content="([^"]*)"', (await b.get("/")).text)[1]
            put = await b.put(
                "/api/settings",
                json={"layout": "glass", "placement": "floating"},
                headers={"X-Hage-Token": token},
            )
            assert put.is_success
        async with chrome(tmp_path) as page:
            await page.send(
                "Emulation.setDeviceMetricsOverride",
                width=1440,
                height=900,
                deviceScaleFactor=1,
                mobile=False,
            )
            await page.send("Page.navigate", url=url + "/")
            await page.until(f"typeof rowOf === 'function' && Boolean(rowOf({sid!r}))")
            # A 640 px panel left at its lowest spot in a 900 px window.
            await page.js(
                f"pick({sid!r}); openPanel({sid!r}, null, 'conversation'); ui.ctxPos = {{x: 8, y: 244}}; placeCtx(); 1"
            )
            await page.until(
                "document.querySelector('#ctx > .conv-grip-n') !== null"
                " && document.getElementById('ctx').getBoundingClientRect().height === 640"
            )
            assert (await page.js(TOP), await page.js(BOTTOM)) == (244, 884)

            grip = await page.js(
                "(() => { const r = document.querySelector('#ctx > .conv-grip-n').getBoundingClientRect();"
                " return [r.left + r.width / 2, r.top + r.height / 2]; })()"
            )
            await page.mouse("mouseMoved", *grip, held=False)
            await page.mouse("mousePressed", *grip, held=True)
            for k in range(1, 11):
                await page.mouse("mouseMoved", grip[0], grip[1] + 6 * k, held=True)
            await page.mouse("mouseReleased", grip[0], grip[1] + 60, held=False)
            dragged = (await page.js(TOP), await page.js(BOTTOM))
            # The next poll redraws the panel, once the press has ended.
            await page.js("render(); 1")
            await page.until("!ui.renderWaiting")
            redrawn = (await page.js(TOP), await page.js(BOTTOM))
        assert (dragged, redrawn) == ((304, 884), (304, 884))
    finally:
        server.should_exit = True
        await serving

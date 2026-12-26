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
from waits import until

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
        return await until(
            lambda: self.js(expression), seconds=limit, what=f"the page check {expression}"
        )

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
# Three unchanged frames, not one: a spring can hold a single frame before it moves on.
SETTLED_RECT = (
    "(async () => { const rect = () => { const r = document.getElementById('ctx').getBoundingClientRect();"
    " return [r.left, r.top, r.width, r.height]; };"
    " let prev = rect(); let still = 0;"
    " for (let i = 0; i < 120; i++) {"
    " await new Promise((done) => requestAnimationFrame(done));"
    " const cur = rect();"
    " still = JSON.stringify(cur) === JSON.stringify(prev) ? still + 1 : 0;"
    " if (still >= 3) return cur;"
    " prev = cur; }"
    " return prev; })()"
)
NORTH_GRIP = (
    "(() => { const r = document.querySelector('#ctx > .conv-grip-n').getBoundingClientRect();"
    " return [r.left + r.width / 2, r.top + r.height / 2]; })()"
)


@contextlib.asynccontextmanager
async def panel_page(paths, tmp_path: Path, placement: str, extra: dict | None = None):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    server, url = web.build_server(paths, port=free_port())
    serving = asyncio.create_task(server.serve())
    try:
        await until(lambda: server.started, seconds=20, what="the web server")
        async with httpx2.AsyncClient(base_url=url) as b:
            token = re.search(r'name="hage-token" content="([^"]*)"', (await b.get("/")).text)[1]
            put = await b.put(
                "/api/settings",
                json={"layout": "glass", "placement": placement, **(extra or {})},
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
            yield page, sid
    finally:
        server.should_exit = True
        await serving


async def open_conversation(page: Page, sid: str) -> None:
    await page.js(
        f"pick({sid!r}); openPanel({sid!r}, null, 'conversation'); ui.ctxPos = {{x: 8, y: 244}}; placeCtx(); 1"
    )
    await page.until(
        "document.getElementById('ctx').classList.contains('conv-wide')"
        " && document.querySelector('#ctx > .conv-grip') !== null"
    )


async def drag_north_grip(page: Page, dy: float) -> None:
    grip = await page.js(NORTH_GRIP)
    await page.mouse("mouseMoved", *grip, held=False)
    await page.mouse("mousePressed", *grip, held=True)
    for k in range(1, 11):
        await page.mouse("mouseMoved", grip[0], grip[1] + dy * k / 10, held=True)
    await page.mouse("mouseReleased", grip[0], grip[1] + dy, held=False)


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_a_north_drag_on_a_floating_panel_moves_its_top_edge_through_a_redraw(
    paths, daemon, tmp_path
):
    async with panel_page(paths, tmp_path, "floating") as (page, sid):
        # A 640 px panel left at its lowest spot in a 900 px window.
        await open_conversation(page, sid)
        await page.until("document.getElementById('ctx').getBoundingClientRect().height === 640")
        assert (await page.js(TOP), await page.js(BOTTOM)) == (244, 884)

        await drag_north_grip(page, 60)
        dragged = (await page.js(TOP), await page.js(BOTTOM))
        # The next poll redraws the panel, once the press has ended.
        await page.js("render(); 1")
        await page.until("!ui.renderWaiting")
        redrawn = (await page.js(TOP), await page.js(BOTTOM))
    assert (dragged, redrawn) == ((304, 884), (304, 884))


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
@pytest.mark.parametrize(
    ("placement", "extra"),
    [("floating", None), ("anchored", {"convHeight": "400"}), ("docked", None)],
)
async def test_a_conversation_panel_reads_the_root_style_once_per_placement(
    paths, daemon, tmp_path, placement, extra
):
    async with panel_page(paths, tmp_path, placement, extra) as (page, sid):
        await open_conversation(page, sid)
        before = await page.js(SETTLED_RECT)
        await page.js(
            "(() => { const get = window.getComputedStyle; window.rootStyleReads = 0;"
            " window.getComputedStyle = (el, ...rest) => {"
            " if (el === document.documentElement) window.rootStyleReads++;"
            " return get.call(window, el, ...rest); }; return 1; })()"
        )
        await page.js("placeCtx(); 1")
        reads = await page.js("window.rootStyleReads")
        after = await page.js(SETTLED_RECT)
    assert reads == 1, f"placeCtx read the root's computed style {reads} times, expected 1"
    assert all(abs(a - b) <= 1 for a, b in zip(after, before, strict=True)), (
        f"placeCtx moved the panel from {before} to {after}"
    )


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_an_anchored_panel_keeps_its_dragged_spot_through_a_redraw(paths, daemon, tmp_path):
    async with panel_page(paths, tmp_path, "anchored", {"convHeight": "400"}) as (page, sid):
        await open_conversation(page, sid)
        before = await page.js(SETTLED_RECT)
        await drag_north_grip(page, -60)
        dragged = await page.js(SETTLED_RECT)
        await page.js("render(); 1")
        await page.until("!ui.renderWaiting")
        redrawn = await page.js(SETTLED_RECT)
    assert abs(dragged[1] - (before[1] - 60)) <= 1, (
        f"the north drag moved the panel to {dragged}, from {before}"
    )
    assert redrawn == dragged


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_a_floating_conversation_panel_keeps_its_spot_and_size_after_a_tab_switch(
    paths, daemon, tmp_path
):
    async with panel_page(paths, tmp_path, "floating") as (page, sid):
        await open_conversation(page, sid)
        placed = await page.js(SETTLED_RECT)
        await page.js(
            "[...document.querySelectorAll('#ctx [role=tab]')].find((b) => b.textContent === 'Activity').click(); 1"
        )
        await page.until("!document.getElementById('ctx').classList.contains('conv-wide')")
        await page.js(
            "[...document.querySelectorAll('#ctx [role=tab]')].find((b) => b.textContent === 'Conversation').click(); 1"
        )
        await page.until("document.getElementById('ctx').classList.contains('conv-wide')")
        back = await page.js(SETTLED_RECT)
        grips = await page.js("document.querySelectorAll('#ctx > .conv-grip').length")
    assert back == placed
    assert grips > 0


async def test_page_until_fails_with_the_suite_wait_message_when_never_true():
    page = Page(None)

    async def never(expression: str) -> None:
        return None

    page.js = never
    with pytest.raises(pytest.fail.Exception, match="did not come true within 0.2 s"):
        await page.until("false", limit=0.2)

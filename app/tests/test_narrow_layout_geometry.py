import asyncio
import re
import sys

import httpx2
import pytest
from conftest import call
from test_floating_panel_drag import CHROME, chrome, free_port
from waits import until

from hage import web

GEOMETRY = """(() => {
  const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect();
    return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width}; };
  const ctx = document.getElementById("ctx");
  const open = !ctx.hidden;
  const bar = open ? ctx.querySelector(".bar .where") : null;
  return {
    xside: parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--xside-w")) || 0,
    innerWidth,
    side: box(document.querySelector(".side")),
    wrap: box(document.querySelector(".wrap")),
    panel: open ? box(ctx) : null,
    where: bar ? bar.innerText : null,
  };
})()"""

WHERE = """(() => { const w = document.querySelector("#ctx .bar .where"); return w ? w.innerText : null; })()"""


async def load(page, url, sid):
    await page.js("window.__old = true; 1")
    await page.send("Page.navigate", url=url + "/")
    await page.until(
        f"!window.__old && typeof rowOf === 'function' && Boolean(rowOf({sid!r}))"
        " && parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--xside-w')) > 0"
    )


async def resize(page, width):
    await page.send(
        "Emulation.setDeviceMetricsOverride",
        width=width,
        height=900,
        deviceScaleFactor=1,
        mobile=False,
    )
    await page.until(f"innerWidth === {width}")


async def frames_later(page, expression):
    # Two frames after a resize, well before the page's next poll redraws the panel.
    return await page.js(
        f"new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r({expression}))))"
    )


async def open_panel(page, sid):
    await page.js(f"pick({sid!r}); openPanel({sid!r}, null, 'conversation'); 1")
    # A panel at rest has no transform: the spring that opens it has finished.
    await page.until(
        "!document.getElementById('ctx').hidden && document.getElementById('ctx').style.transform === ''"
        " && document.getElementById('ctx').style.opacity === '' && Boolean(document.querySelector('#ctx .bar'))"
    )


async def view(page, url, sid, width, settings, rail, put, panel=False):
    await resize(page, width)
    await put(settings)
    await load(page, url, sid)
    await page.js(
        f"localStorage.setItem('assistant.railWidth', '{rail}'); localStorage.setItem('assistant.railCollapsed', '0'); 1"
    )
    await load(page, url, sid)
    if panel:
        await open_panel(page, sid)
    return await page.js(GEOMETRY)


@pytest.fixture
async def served(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    server, url = web.build_server(paths, port=free_port())
    serving = asyncio.create_task(server.serve())
    try:
        await until(lambda: server.started, what="the web server")
        async with httpx2.AsyncClient(base_url=url) as b:
            token = re.search(r'name="hage-token" content="([^"]*)"', (await b.get("/")).text)[1]

            async def put(body):
                assert (
                    await b.put("/api/settings", json=body, headers={"X-Hage-Token": token})
                ).is_success

            yield sid, url, put
    finally:
        server.should_exit = True
        await serving


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_three_panes_keeps_the_list_and_the_inspector_clear_of_the_rail_and_the_sidebar(
    served, tmp_path
):
    sid, url, put = served
    async with chrome(tmp_path) as page:
        narrow = await view(page, url, sid, 880, {"layout": "panes"}, 456, put)
        panel_1000 = await view(page, url, sid, 1000, {"layout": "panes"}, 456, put, panel=True)
        wide_rail = await view(page, url, sid, 1440, {"layout": "panes"}, 900, put)
        beside_panel = await view(page, url, sid, 1440, {"layout": "panes"}, 490, put, panel=True)
        rail_690_panel = await view(page, url, sid, 1440, {"layout": "panes"}, 690, put, panel=True)

    assert narrow["wrap"]["r"] <= narrow["innerWidth"] - narrow["xside"], (
        "at 900 px or less the list stops at the rail, so its rows never run under it"
    )
    assert narrow["innerWidth"] - narrow["side"]["r"] - narrow["xside"] >= 320, (
        "the list keeps 320 px beside the sidebar and the rail"
    )
    assert panel_1000["panel"]["l"] >= panel_1000["side"]["r"], (
        "the inspector never covers the sidebar"
    )
    assert wide_rail["innerWidth"] - wide_rail["side"]["r"] - wide_rail["xside"] >= 320, (
        "the rail gives way so the list keeps 320 px beside it"
    )
    assert beside_panel["wrap"]["r"] <= beside_panel["panel"]["l"], (
        "the list stops at the inspector, so its rows never run under it"
    )
    assert rail_690_panel["xside"] == 524, (
        "a 690 px request gives 524 px in Three panes: the sidebar, the list and the inspector's floor stay in view"
    )
    assert rail_690_panel["panel"]["l"] - rail_690_panel["side"]["r"] >= 320, (
        "with the inspector open the rail gives way, so the list keeps 320 px beside the sidebar"
    )


# A probe the width of `--panel-space`: a fixed box, as the inspector is.
PANEL_SPACE = """(() => {
  const probe = document.createElement("div");
  probe.style.cssText = "position:fixed;left:0;top:0;height:1px;width:var(--panel-space)";
  document.body.append(probe);
  const width = probe.getBoundingClientRect().width;
  probe.remove();
  const root = document.documentElement;
  const xside = parseFloat(getComputedStyle(root).getPropertyValue("--xside-w")) || 0;
  return {
    width,
    bar: innerWidth - root.clientWidth,
    room: root.clientWidth - document.querySelector(".side").getBoundingClientRect().width - xside,
  };
})()"""


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_three_panes_panel_space_leaves_out_a_classic_scrollbar(served, tmp_path):
    sid, url, put = served
    async with chrome(tmp_path) as page:
        await view(page, url, sid, 1440, {"layout": "panes"}, 456, put)
        await page.js("document.documentElement.style.overflowY = 'scroll'; 1")
        space = await page.js(PANEL_SPACE)

    if space["bar"] == 0 and sys.platform == "darwin":
        # Headless Chrome on macOS keeps overlay scrollbars, even with a ::-webkit-scrollbar width.
        pytest.skip(
            "this browser draws no classic scrollbar, so the measure cannot tell the difference"
        )
    assert space["width"] == space["room"], (
        "--panel-space is the layout width without the scrollbar, so the inspector and the list never overflow"
    )


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_three_panes_inspector_floor_drops_to_240_px_below_1100_px(served, tmp_path):
    sid, url, put = served
    async with chrome(tmp_path) as page:
        narrow = await view(page, url, sid, 1000, {"layout": "panes"}, 456, put, panel=True)
        edge_low = await view(page, url, sid, 1099, {"layout": "panes"}, 456, put, panel=True)
        edge_high = await view(page, url, sid, 1100, {"layout": "panes"}, 456, put, panel=True)

    assert narrow["panel"]["w"] == 240, (
        "below 1100 px the inspector keeps 240 px, so the list keeps room beside it"
    )
    assert edge_low["panel"]["w"] == 240, "1099 px is still below the 1100 px line"
    assert edge_high["panel"]["w"] == 320, "from 1100 px the inspector's floor is back to 320 px"


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_a_floating_panel_at_900_px_or_less_shows_no_move_hint_and_follows_a_resize(
    served, tmp_path
):
    sid, url, put = served
    async with chrome(tmp_path) as page:
        wide = await view(
            page, url, sid, 1200, {"layout": "glass", "placement": "floating"}, 456, put, panel=True
        )
        assert wide["where"] is not None, "the open panel has its bar"
        assert wide["where"] == "drag here to move", (
            "a floating panel wider than 900 px says it can be moved"
        )
        await resize(page, 880)
        narrow = await frames_later(page, WHERE)
        await resize(page, 1200)
        again = await frames_later(page, WHERE)

    assert narrow == "", (
        "a bottom sheet cannot be moved, so it shows no move hint, at once after a live resize"
    )
    assert again == "drag here to move", (
        "the hint comes back at once when the window is wider than 900 px"
    )


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_the_rail_keeps_its_stored_width_through_a_live_resize(served, tmp_path):
    sid, url, put = served
    async with chrome(tmp_path) as page:
        start = await view(page, url, sid, 1440, {"layout": "panes"}, 456, put)
        await resize(page, 1000)
        await page.until(
            "parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--xside-w')) === 280"
        )
        narrow = await page.js(GEOMETRY)
        await resize(page, 1440)
        await page.until(
            "parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--xside-w')) === 456"
        )
        back = await page.js(GEOMETRY)
        stored = await page.js("localStorage.getItem('assistant.railWidth')")

    assert start["xside"] == 456 and narrow["xside"] == 280, (
        "the rail gives way at 1000 px: the minimum wins"
    )
    assert back["xside"] == 456, "a shrink then a grow keeps the rail at the width the person chose"
    assert stored == "456", "the stored width is the requested one, not the clamped one"


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_switching_to_three_panes_reclamps_a_wide_rail(served, tmp_path):
    sid, url, put = served
    async with chrome(tmp_path) as page:
        glass = await view(page, url, sid, 1440, {"layout": "glass"}, 690, put)
        await page.js("chooseSetting('layout', 'panes'); 1")
        await page.until(
            "parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--xside-w')) === 524"
        )
        panes = await page.js(GEOMETRY)

    assert glass["xside"] == 690, "in glass the rail takes the 690 px it asked for"
    assert panes["xside"] == 524, "switching to Three panes reclamps the rail at once"

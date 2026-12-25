import asyncio
import re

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
  return {
    xside: parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--xside-w")) || 0,
    innerWidth,
    side: box(document.querySelector(".side")),
    wrap: box(document.querySelector(".wrap")),
    panel: open ? box(ctx) : null,
    where: open && ctx.querySelector(".bar .where") ? ctx.querySelector(".bar .where").textContent : null,
  };
})()"""


async def load(page, url, sid):
    await page.js("window.__old = true; 1")
    await page.send("Page.navigate", url=url + "/")
    await page.until(
        f"!window.__old && typeof rowOf === 'function' && Boolean(rowOf({sid!r}))"
        " && parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--xside-w')) > 0"
    )


async def view(page, url, sid, width, settings, rail, put, panel=False):
    await page.send(
        "Emulation.setDeviceMetricsOverride",
        width=width,
        height=900,
        deviceScaleFactor=1,
        mobile=False,
    )
    await put(settings)
    await load(page, url, sid)
    await page.js(
        f"localStorage.setItem('assistant.railWidth', '{rail}'); localStorage.setItem('assistant.railCollapsed', '0'); 1"
    )
    await load(page, url, sid)
    if panel:
        await page.js(f"pick({sid!r}); openPanel({sid!r}, null, 'conversation'); 1")
        # A panel at rest has no transform: the spring that opens it has finished.
        await page.until(
            "!document.getElementById('ctx').hidden && document.getElementById('ctx').style.transform === ''"
            " && document.getElementById('ctx').style.opacity === '' && Boolean(document.querySelector('#ctx .bar'))"
        )
    return await page.js(GEOMETRY)


@pytest.mark.slow
@pytest.mark.skipif(CHROME is None, reason="needs Google Chrome or Chromium")
async def test_the_panes_list_and_panel_keep_clear_of_the_rail_and_the_sidebar(
    paths, daemon, tmp_path
):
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

            async with chrome(tmp_path) as page:
                narrow_floating = await view(
                    page,
                    url,
                    sid,
                    880,
                    {"layout": "glass", "placement": "floating"},
                    456,
                    put,
                    panel=True,
                )
                narrow = await view(page, url, sid, 880, {"layout": "panes"}, 456, put)
                panel_1000 = await view(
                    page, url, sid, 1000, {"layout": "panes"}, 456, put, panel=True
                )
                wide_rail = await view(page, url, sid, 1440, {"layout": "panes"}, 900, put)
                beside_panel = await view(
                    page, url, sid, 1440, {"layout": "panes"}, 490, put, panel=True
                )
                rail_690_panel = await view(
                    page, url, sid, 1440, {"layout": "panes"}, 690, put, panel=True
                )

        assert "drag here to move" not in narrow_floating["where"], (
            "a bottom sheet cannot be moved, so it shows no move hint"
        )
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
        assert rail_690_panel["panel"]["l"] - rail_690_panel["side"]["r"] >= 320, (
            "with the inspector open the rail gives way, so the list keeps 320 px beside the sidebar"
        )
    finally:
        server.should_exit = True
        await serving

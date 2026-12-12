"""A proxy in front of hage web that slows the page's polls, as a loaded daemon would (#839).

Each HTTP request whose path matches the pattern waits <delay> seconds first, and so does each
message the page sends on its page socket (`/api/page/ws`), each on its own. Other WebSockets (the
Toad frame's) and other requests pass at once. It sets Host and Origin to hage web's, and writes
its own port into HTML.

Run: uv run --no-project --with aiohttp python slow_polls_proxy.py <listen port> <hage web port>
<delay s> [path pattern, default ^/api/(rpc|sessions/|events)]

SLOW_MESSAGE (a regex) slows only the page socket messages that match it, and SLOW_UNLESS (a regex)
lets a matching message pass: `SLOW_MESSAGE='"session.list"' SLOW_UNLESS='"ids"'` slows the full
read alone, as a big fleet on a loaded daemon does.
"""

import asyncio
import os
import re
import sys

import aiohttp
from aiohttp import web

LISTEN, UPSTREAM, DELAY = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
SLOW = re.compile(sys.argv[4] if len(sys.argv) > 4 else r"^/api/(rpc|sessions/|events)")
SLOW_MESSAGE = re.compile(os.environ.get("SLOW_MESSAGE") or ".")
SLOW_UNLESS = re.compile(os.environ["SLOW_UNLESS"]) if os.environ.get("SLOW_UNLESS") else None
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade", "content-encoding"}


async def handle(request: web.Request) -> web.StreamResponse:
    url = f"http://127.0.0.1:{UPSTREAM}{request.rel_url}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP | {"host"}}
    headers["Host"] = f"127.0.0.1:{UPSTREAM}"
    if "Origin" in headers:
        headers["Origin"] = f"http://127.0.0.1:{UPSTREAM}"
    session: aiohttp.ClientSession = request.app["client"]
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return await relay(request, session, url, headers)
    if SLOW.match(request.path):
        await asyncio.sleep(DELAY)
    body = await request.read()
    async with session.request(
        request.method, url, headers=headers, data=body, allow_redirects=False
    ) as up:
        out = {k: v for k, v in up.headers.items() if k.lower() not in HOP}
        if up.headers.get("Content-Type", "").startswith("text/html"):
            here, there = f"127.0.0.1:{LISTEN}".encode(), f"127.0.0.1:{UPSTREAM}".encode()
            return web.Response(status=up.status, headers=out, body=(await up.read()).replace(there, here))
        resp = web.StreamResponse(status=up.status, headers=out)
        await resp.prepare(request)
        async for chunk in up.content.iter_any():
            await resp.write(chunk)
        await resp.write_eof()
        return resp


async def relay(request, session, url, headers) -> web.WebSocketResponse:
    ours = web.WebSocketResponse()
    await ours.prepare(request)
    plain = {k: v for k, v in headers.items() if not k.lower().startswith("sec-websocket")}
    # The page's token message passes at once; its calls, subscribe and follows wait.
    slowed = request.path == "/api/page/ws" and DELAY > 0
    pending = set()

    async def later(dst, data):
        await asyncio.sleep(DELAY)
        if not dst.closed:
            await dst.send_str(data)

    async with session.ws_connect(url, headers=plain) as theirs:

        async def pump(src, dst):
            async for msg in src:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    if slowed and src is ours and _slowed(msg.data):
                        task = asyncio.ensure_future(later(dst, msg.data))
                        pending.add(task)
                        task.add_done_callback(pending.discard)
                    else:
                        await dst.send_str(msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    await dst.send_bytes(msg.data)
                else:
                    break

        await asyncio.wait(
            [asyncio.ensure_future(pump(ours, theirs)), asyncio.ensure_future(pump(theirs, ours))],
            return_when=asyncio.FIRST_COMPLETED,
        )
    return ours


def _slowed(data: str) -> bool:
    return (
        '"token"' not in data
        and bool(SLOW_MESSAGE.search(data))
        and not (SLOW_UNLESS and SLOW_UNLESS.search(data))
    )


async def main() -> None:
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app["client"] = aiohttp.ClientSession(
        auto_decompress=False, timeout=aiohttp.ClientTimeout(total=None)
    )
    app.router.add_route("*", "/{tail:.*}", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", LISTEN).start()
    print(f"proxy :{LISTEN} -> :{UPSTREAM} delay {DELAY}s", flush=True)
    await asyncio.Event().wait()


asyncio.run(main())

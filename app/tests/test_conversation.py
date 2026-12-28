"""The Conversation tab: Toad served behind hage web, against a fake Toad on a real port."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

import httpx2
import pytest
import uvicorn
import websockets
from conftest import FakeAdapter, call, running_daemon
from test_web import ORIGIN, PORT, TOKEN, FakeHerdr, a_claude_session, no_ttys

from hage import toad as hage_toad
from hage import web
from hage.daemon import Daemon
from hage.paths import Paths
from hage.web import retention, servers
from hage.web.conversation import Conversations
from hage.web.retention import PROBE_EVERY, PROBE_TIMEOUT, RECYCLE_LATENCY, Usage, pressure
from hage.web.servers import Entry, read_records, started_at, write_records
from hage.web.spare import SPARE_SESSION, read_opened
from hage.web.views import PROBE_WINDOW, ToadServer

INDEX = (
    '<link href="http://127.0.0.1:{port}/static/css/xterm.css">'
    '<div data-session-websocket-url="ws://127.0.0.1:{port}/ws"></div>'
)


class FakeServer:
    def __init__(self, stop: asyncio.AbstractServer) -> None:
        self.server = stop
        self.returncode: int | None = None
        self.signals: list[int] = []
        self.pid = 70000 + id(self) % 10000
        self._done = asyncio.Event()

    async def wait(self) -> int:
        await self._done.wait()
        return self.returncode

    def signal(self, sig: int) -> None:
        self.signals.append(sig)
        self.server.close()
        self.returncode = -sig
        self._done.set()


READY = json.dumps(["open_url", {"url": "#hage:ready", "new_tab": False}])


def key_of(url: str) -> str:
    return url.split("/")[2]


class FakeToad:
    """Serves textual-serve's shape: an index with absolute URLs to its own port, and /ws."""

    def __init__(self, ready: bool = False) -> None:
        self.ready = ready
        self.launched: list[tuple[list[str], str, dict[str, str]]] = []
        self.servers: list[FakeServer] = []
        # Sockets open to apps now, and every envelope or input the bridge sent them.
        self.open_sockets = 0
        self.received: list[str | bytes] = []
        # The pid the patch tells hage web its app has, sent when a socket opens.
        self.app_pid: int | None = None
        self.skew: list[float] = [0.0]
        # A resize repaints after these real seconds, by port; a port not here is not answered.
        self.repaint_for: dict[int, float] = {}
        self.resizes: list[int] = []
        self.repainting = 0

    async def launch(self, argv, cwd, env, log_path) -> FakeServer:
        self.launched.append((argv, cwd, env))
        port = int(argv[argv.index("-p") + 1])
        server = await websockets.serve(
            self.echo, "127.0.0.1", port, process_request=self.page(port)
        )
        self.servers.append(FakeServer(server))
        return self.servers[-1]

    def page(self, port):
        def respond(connection, request):
            if request.path.startswith("/ws"):
                return None
            body = INDEX.format(port=port) if request.path == "/" else f"asked {request.path}"
            return connection.respond(200, body)

        return respond

    async def echo(self, connection) -> None:
        self.open_sockets += 1
        try:
            await connection.send(f"size {connection.request.path}")
            if self.ready:
                await connection.send(READY)
            if self.app_pid is not None:
                await connection.send(
                    json.dumps(["open_url", {"url": f"#hage:pid?pid={self.app_pid}"}])
                )
            port = connection.local_address[1]
            async for message in connection:
                self.received.append(message)
                if str(message).startswith('["resize"'):
                    await self._repaint(connection, port)
                else:
                    await connection.send(message)
        finally:
            self.open_sockets -= 1

    async def _repaint(self, connection, port: int) -> None:
        self.resizes.append(port)
        if port in self.repaint_for:
            self.repainting += 1
            try:
                await asyncio.sleep(self.repaint_for[port])
                await connection.send(b"screen")
            finally:
                self.repainting -= 1


@contextlib.asynccontextmanager
async def bridge(paths: Paths, toad: FakeToad | None, idle: float = 30.0, port: int = PORT, **kw):
    fake = {"launch": toad.launch, "toad": lambda: ["toad"]} if toad else {}
    views = Conversations(paths, **fake, idle=idle, **kw)
    app = web.create_app(
        paths, token="s3cret", port=port, herdr=FakeHerdr({}), ttys=no_ttys, conversations=views
    )
    client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url=f"http://127.0.0.1:{port}"
    )
    try:
        yield client, views, app
    finally:
        await client.aclose()
        await views.stop_all()


async def open_tab(b, sid) -> str:
    reply = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 200, reply.text
    return reply.json()["result"]["url"]


async def report(
    b,
    tab: str,
    shown: str | None,
    views: dict[str, str],
    leaving: bool = False,
    size: tuple[int, int] | None = None,
) -> dict:
    """One tab's report: `shown` is the URL of the view on show, `views` maps each session to
    the URL of a view the tab keeps. `leaving`: the page is going away. `size`: the tab's screen
    (columns, rows), which the first report of a start uses to refill (#744)."""
    body = {
        "tab": tab,
        "shown": key_of(shown) if shown else None,
        "views": [{"sid": sid, "view": key_of(url)} for sid, url in views.items()],
        "leaving": leaving,
        **({"size": {"width": size[0], "height": size[1]}} if size else {}),
    }
    reply = await b.post("/api/conversation/views", json=body, headers=TOKEN)
    assert reply.status_code == 200, reply.text
    return reply.json()["result"]


async def test_the_tab_starts_toad_on_the_session_through_hage_acp_proxy(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            url = await open_tab(b, sid)
    [(argv, cwd, env)] = toad.launched
    assert url.startswith("/conversation/") and url.endswith("/")
    assert argv[:2] == ["toad", "acp"]
    assert argv[2].endswith(f"-m hage --home {paths.home} acp-proxy {sid}")
    assert argv[3] == cwd == "/tmp"
    assert argv[argv.index("-H") + 1] == "127.0.0.1"
    assert "-t" not in argv
    assert env["XDG_CONFIG_HOME"] == str(paths.home / "toad/config")
    # Toad's own 100-character column would not grow with the panel.
    assert json.loads((paths.home / "toad/config/toad/toad.json").read_text()) == {
        "sidebar": {"hide": True},
        "ui": {"column": False, "sessions-bar": "never"},
        "diff": {"wrap": "wrap"},
        "tools": {"expand": "never"},
    }


async def test_a_second_open_of_the_tab_reuses_the_running_toad(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            first, second = await asyncio.gather(open_tab(b, sid), open_tab(b, sid))
            third = await open_tab(b, sid)
    assert first == second == third
    assert len(toad.launched) == 1


async def test_a_toad_that_crashed_is_started_again_before_it_is_reaped(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            first = await open_tab(b, sid)
            toad.servers[0].server.close()
            await toad.servers[0].server.wait_closed()
            second = await open_tab(b, sid)
            assert (await b.get(first)).status_code == 404
            assert (await b.get(second)).status_code == 200
    assert first != second
    assert len(toad.launched) == 2


async def test_the_tab_can_show_the_full_history_and_go_back(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            first = await open_tab(b, sid)
            full = await b.post(
                "/api/conversation", headers=TOKEN, json={"sessionId": sid, "fullHistory": True}
            )
            again = await open_tab(b, sid)
    assert full.json()["result"]["fullHistory"] is True
    assert len({first, full.json()["result"]["url"], again}) == 3
    commands = [argv[2] for argv, _, _ in toad.launched]
    assert [c.endswith("--full-history") for c in commands] == [False, True, False]
    assert toad.servers[0].returncode is not None and toad.servers[1].returncode is not None


async def test_a_switch_that_fails_keeps_the_toad_that_runs(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, views, _):
            first = await open_tab(b, sid)
            views.toad = lambda: None
            failed = await b.post(
                "/api/conversation", headers=TOKEN, json={"sessionId": sid, "fullHistory": True}
            )
            views.toad = lambda: ["toad"]
            again = await open_tab(b, sid)
    assert failed.json()["error"] == "no-toad"
    assert again == first
    assert len(toad.launched) == 1


async def test_the_tab_needs_the_token_and_a_session_hage_drives(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            guessed = await b.post(
                "/api/conversation", headers={"X-Hage-Token": "guess"}, json={"sessionId": sid}
            )
            await call(paths, "session.stop", {"sessionId": sid})
            stopped = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
    assert guessed.status_code == 403
    assert stopped.status_code == 409
    assert "hage does not drive" in stopped.json()["message"]
    assert toad.launched == []


NOT_DRIVEN = "hage does not drive this session: it has no conversation to show"


async def test_a_stopped_or_pane_session_gets_the_not_driven_text(paths):
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}) as d:
        sid = await a_claude_session(paths)
        d.store.create_session(
            session_id="s_pane",
            agent_type="claude",
            origin="created",
            cwd="/tmp",
            mode=None,
            created_at=time.time(),
            runs_in="pane",
        )
        await call(paths, "session.stop", {"sessionId": sid})
        async with bridge(paths, FakeToad()) as (b, _, _):
            stopped = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
            pane = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": "s_pane"})
    for refused in (stopped, pane):
        assert refused.status_code == 409
        assert refused.json() == {"error": "not-driven", "message": NOT_DRIVEN}


async def test_a_session_still_resuming_says_so_and_not_that_it_has_no_conversation(paths):
    ready = asyncio.Event()

    class SlowAdapter(FakeAdapter):
        async def resume_session(self, **kwargs):
            await ready.wait()
            return await super().resume_session(**kwargs)

    async with running_daemon(paths, SlowAdapter(), adapters={"claude": SlowAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        resume = asyncio.ensure_future(call(paths, "session.resume", {"sessionId": sid}))
        while not (await call(paths, "session.list"))["sessions"][0]["drives"]:
            await asyncio.sleep(0.01)
        async with bridge(paths, FakeToad()) as (b, _, _):
            resuming = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
        ready.set()
        await resume
    assert resuming.status_code == 409
    assert resuming.json()["error"] == "not-driven"
    assert "is starting in hage" in resuming.json()["message"]
    assert "no conversation" not in resuming.json()["message"]


async def test_an_open_reads_no_session_list_from_the_daemon(paths, monkeypatch):
    asked: list[dict] = []
    listed = Daemon._rpc_session_list

    async def spy(self, params, send):
        asked.append(params)
        return await listed(self, params, send)

    monkeypatch.setattr(Daemon, "_rpc_session_list", spy)
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}) as d:
        root = await a_claude_session(paths)
        sid = (
            await call(
                paths,
                "session.new",
                {"agent": "claude", "cwd": "/tmp", "parent": root, "start": "blank"},
            )
        )["sessionId"]
        task = await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        for member in ["s_mate1", "s_mate2", "s_mate3"]:
            d.store.create_session(
                session_id=member,
                agent_type="claude",
                origin="created",
                cwd="/tmp",
                mode=None,
                created_at=time.time(),
            )
            d.store.assign_session(member, task["taskId"], by="human", at=1.0)
        d.store.assign_session(sid, task["taskId"], by="human", at=1.0)
        async with bridge(paths, FakeToad()) as (b, _, _):
            asked.clear()
            await open_tab(b, sid)
            read = list(asked)
            unknown = await b.post(
                "/api/conversation", headers=TOKEN, json={"sessionId": "no-such-session"}
            )
    assert read == []
    assert unknown.status_code == 404
    assert unknown.json()["error"] == "no-session"


async def test_an_open_by_an_id_prefix_runs_the_session_it_names(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, views, _):
            url = await open_tab(b, sid[:8])
            assert views.views[key_of(url)].served.session_id == sid
    assert any(sid in argv[2] for argv, _, _ in toad.launched)


async def test_a_click_on_a_stopped_session_starts_nothing_and_leaves_the_spare(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        async with bridge(paths, toad) as (b, views, _):
            await views.start_spare()
            spare = views.spare
            stopped = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
            assert views.spare is spare
    assert stopped.status_code == 409
    assert stopped.json()["error"] == "not-driven"
    assert len(toad.launched) == 1


async def test_without_toad_the_tab_says_how_to_install_it(paths):
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        views = Conversations(paths, launch=FakeToad().launch, toad=lambda: None)
        app = web.create_app(
            paths, token="s3cret", port=PORT, herdr=FakeHerdr({}), ttys=no_ttys, conversations=views
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=ORIGIN
        ) as b:
            reply = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 409
    assert reply.json()["error"] == "no-toad"
    assert (
        f"uv tool install --python {hage_toad.PYTHON} batrachian-toad==0.6.20"
        in reply.json()["message"]
    )


async def test_the_page_points_the_browser_at_hage_never_at_toads_port(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            url = await open_tab(b, sid)
            page = await b.get(url)
            static = await b.get(url + "static/js/textual.js?v=1")
    port = toad.launched[0][0][-1]
    assert page.status_code == 200
    assert f":{port}" not in page.text
    assert f'href="{url}static/css/xterm.css"' in page.text
    assert f'data-session-websocket-url="ws://127.0.0.1:{PORT}{url}ws"' in page.text
    assert "frame-ancestors 'self'" in page.headers["content-security-policy"]
    assert static.text == "asked /static/js/textual.js?v=1"


async def test_an_unknown_key_reaches_no_toad(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            await open_tab(b, sid)
            reply = await b.get("/conversation/guess/")
    assert reply.status_code == 404
    assert 'data-view="ended"' in reply.text


async def test_the_fleet_page_may_frame_only_its_own_origin(paths):
    async with bridge(paths, FakeToad()) as (b, _, _):
        page = await b.get("/")
    csp = page.headers["content-security-policy"]
    assert "frame-src 'self'" in csp and "frame-ancestors 'none'" in csp


@contextlib.asynccontextmanager
async def served(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield
    finally:
        server.should_exit = True
        await task


def free_port() -> int:
    from hage.web.views import free_port as port

    return port()


async def until(s, text: str):
    """The next message that is `text`; the ones before it are the Toad's own."""
    while (message := await asyncio.wait_for(s.recv(), 5)) != text:
        pass
    return message


async def wait_for(check, seconds: float = 5.0) -> None:
    for _ in range(int(seconds / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the condition did not come true")


async def test_a_closed_socket_parks_the_toad_and_its_server_stops_only_when_the_view_ends(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, idle=0.2, port=port) as (b, views, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=80&height=24"
                async with websockets.connect(ws, origin=origin) as s:
                    assert await s.recv() == "size /ws?width=80&height=24"
                    await s.send('["stdin", "hi"]')
                    assert await s.recv() == '["stdin", "hi"]'
                    await s.send(b"\x01")
                    assert await s.recv() == b"\x01"
                await asyncio.sleep(0.6)
                assert toad.servers[0].signals == []
                assert toad.open_sockets == 1
                assert (await b.get(url)).status_code == 200
                ended = await b.post(
                    "/api/conversation/end", headers=TOKEN, json={"view": key_of(url)}
                )
                assert ended.status_code == 200
                await wait_for(lambda: toad.servers[0].signals)
                gone = await b.get(url)
    assert ended.json()["result"] == {"ended": True}
    assert toad.servers[0].signals == [signal.SIGTERM]
    assert toad.open_sockets == 0
    assert gone.status_code == 404


async def test_a_parked_toad_is_taken_by_another_tab_with_no_new_toad(paths):
    toad, port = FakeToad(ready=True), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=80&height=24"
                async with websockets.connect(ws, origin=origin) as s:
                    assert await s.recv() == "size /ws?width=80&height=24"
                    assert await s.recv() == READY
                await asyncio.sleep(0.2)
                assert toad.open_sockets == 1
                async with websockets.connect(ws, origin=origin) as s:
                    assert (await s.recv()).startswith(b"\x1b[?1049h")
                    assert await s.recv() == READY
                    await s.send('["stdin", "hi"]')
                    await until(s, '["stdin", "hi"]')
    assert len(toad.launched) == 1
    assert toad.open_sockets == 0
    assert toad.received.count('["stdin", "hi"]') == 1


async def test_a_reattached_view_is_drawn_again_at_the_size_of_its_new_socket(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{url}ws?width=80&height=24", origin=origin
                ) as s:
                    await s.recv()
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{url}ws?width=100&height=30", origin=origin
                ) as s:
                    await wait_for(lambda: len(toad.received) >= 2)
    resizes = [
        json.loads(m) for m in toad.received if isinstance(m, str) and m.startswith('["resize"')
    ]
    assert resizes == [
        ["resize", {"width": 100, "height": 31}],
        ["resize", {"width": 100, "height": 30}],
    ]


async def test_two_tabs_on_one_session_each_get_their_own_toad_view(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                first = await open_tab(b, sid)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{first}ws", origin=origin
                ) as one:
                    await one.recv()
                    second = await open_tab(b, sid)
                    async with websockets.connect(
                        f"ws://127.0.0.1:{port}{second}ws", origin=origin
                    ) as two:
                        await two.recv()
                        assert first != second
                        assert toad.open_sockets == 2
                        assert (await b.get(first)).status_code == 200
                        assert (await b.get(second)).status_code == 200
    assert len(toad.launched) == 1


async def test_the_bridge_keeps_five_views_and_ends_the_least_recently_shown_hidden_one(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sids = [await a_claude_session(paths) for _ in range(6)]
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                urls, tab = {}, {}
                for sid in sids[:5]:
                    urls[sid] = tab[sid] = await open_tab(b, sid)
                    await report(b, "t1", urls[sid], tab)
                urls[sids[5]] = await open_tab(b, sids[5])
                tab[sids[5]] = urls[sids[5]]
                await report(b, "t1", urls[sids[5]], tab)
                oldest = await b.get(urls[sids[0]])
                kept = [(await b.get(urls[s])).status_code for s in sids[1:]]
    assert oldest.status_code == 404
    assert kept == [200, 200, 200, 200, 200]


async def test_a_new_view_no_tab_has_reported_yet_is_not_ended_by_another_tabs_report(paths):
    now = [0.0]
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port, clock=lambda: now[0]) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                shown = await open_tab(b, a)
                await report(b, "t1", shown, {a: shown})
                # The tab asked for b2's view, and another tab reports before it shows it.
                fresh = await open_tab(b, b2)
                await report(b, "t2", shown, {a: shown})
                kept = await b.get(fresh)
                now[0] = 31.0
                await report(b, "t2", shown, {a: shown})
                ended = await b.get(fresh)
    assert kept.status_code == 200
    assert ended.status_code == 404


async def test_memory_pressure_never_ends_a_view_no_tab_has_shown_yet(paths):
    now = [0.0]
    toad, port = FakeToad(), free_port()
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(
            paths, toad, port=port, measure=measure, limit_mb=300, clock=lambda: now[0]
        ) as (b, views, app):
            async with served(app, port):
                ua = await open_tab(b, a)
                await report(b, "t1", ua, {a: ua})
                # b2's view is new and no tab has shown it: the owned memory is over the limit.
                fresh = await open_tab(b, b2)
                for sid in (a, b2):
                    pid = views.by_session[sid].process.pid
                    table += [
                        f"{pid} 1 {pid} 50000 toad acp --serve",
                        f"{pid + 1} {pid} {pid} 150000 toad",
                    ]
                got = await report(b, "t1", ua, {a: ua})
                kept = await b.get(fresh)
    assert got["evict"] == []
    assert kept.status_code == 200


async def test_the_bridge_reads_its_settings_off_the_loop(paths, monkeypatch):
    import threading

    from hage.web import settings

    threads = []
    read = settings.load

    def load(path):
        threads.append(threading.get_ident())
        return read(path)

    monkeypatch.setattr(settings, "load", load)
    views = Conversations(paths)
    await views.report("t1", None, ["x"])
    assert threads and threading.get_ident() not in threads


async def test_a_parked_view_a_tab_still_holds_is_dropped_by_the_tab_when_it_ends(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                parked = await open_tab(b, a)
                await report(b, "t1", None, {a: parked})
                second = await open_tab(b, b2)
                reply = await report(b, "t1", second, {a: parked, b2: second})
    assert reply["evict"] == [{"view": key_of(parked), "reason": "evicted-count"}]


async def test_a_reloading_page_keeps_its_view_under_count_one_while_another_tab_shows_one(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                first = await open_tab(b, a)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{first}ws", origin=origin
                ) as s:
                    await s.recv()
                    await report(b, "t1", first, {a: first})
                    other = await open_tab(b, b2)
                    # A tab that died without its page going away: its view on show stays protected.
                    await report(b, "dead", other, {b2: other})
                await wait_for(lambda: all(v.browser is None for v in views.views.values()))
                # The page going away names no view: nothing shown, nothing kept.
                await report(b, "t1", None, {})
                again = await open_tab(b, a)
    assert again == first


async def test_a_page_that_leaves_with_its_view_named_keeps_that_view_under_count_one(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                first = await open_tab(b, a)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{first}ws", origin=origin
                ) as s:
                    await s.recv()
                    await report(b, "t1", first, {a: first})
                    other = await open_tab(b, b2)
                    await report(b, "dead", other, {b2: other})
                await wait_for(lambda: all(v.browser is None for v in views.views.values()))
                await report(b, "t1", first, {a: first}, leaving=True)
                again = await open_tab(b, a)
    assert again == first


async def test_a_post_that_replaces_a_view_still_attached_takes_that_view(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                first = await open_tab(b, sid)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{first}ws", origin=origin
                ) as s:
                    await s.recv()
                    # The tab dropped its frame; its old socket's close is not processed yet.
                    reply = await b.post(
                        "/api/conversation",
                        headers=TOKEN,
                        json={"sessionId": sid, "replaces": key_of(first)},
                    )
                    again = reply.json()["result"]["url"]
                    assert len(views.views) == 1
    assert again == first


async def test_a_page_that_reloads_gets_its_own_view_back_under_a_count_of_one(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                first = await open_tab(b, a)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{first}ws", origin=origin
                ) as s:
                    await s.recv()
                    await report(b, "t1", first, {a: first})
                # The page reloads: its socket closes, its report says nothing shown, and the
                # reloaded page asks for its session again.
                await wait_for(lambda: all(v.browser is None for v in views.views.values()))
                await b.post(
                    "/api/conversation/views",
                    headers=TOKEN,
                    json={"tab": "t1", "shown": None, "views": []},
                )
                again = await open_tab(b, a)
    assert again == first


async def test_a_hidden_view_left_longer_than_the_age_limit_ends_and_the_view_on_show_stays(paths):
    now = [0.0]
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port, clock=lambda: now[0]) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepMinutes": "1"}, headers=TOKEN)
                hidden, shown = await open_tab(b, a), await open_tab(b, b2)
                now[0] = 61.0
                await report(b, "t1", shown, {b2: shown})
                gone, kept = await b.get(hidden), await b.get(shown)
    assert gone.status_code == 404
    assert kept.status_code == 200


async def test_the_count_setting_is_the_limit_on_the_views_kept(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                first = await open_tab(b, a)
                await report(b, "t1", first, {a: first})
                second = await open_tab(b, b2)
                await report(b, "t1", second, {a: first, b2: second})
                gone = await b.get(first)
    assert gone.status_code == 404


async def test_a_tab_is_told_which_of_its_attached_views_the_bridge_ended(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                ua = await open_tab(b, a)
                async with websockets.connect(f"ws://127.0.0.1:{port}{ua}ws", origin=origin) as s:
                    await s.recv()
                    ub = await open_tab(b, b2)
                    reply = await report(b, "t1", ub, {a: ua, b2: ub})
                    assert reply["evict"] == [{"view": key_of(ua), "reason": "evicted-count"}]
                    assert (await report(b, "t1", ub, {a: ua, b2: ub}))["evict"] == []


async def test_a_browser_that_goes_away_ends_its_socket_with_no_error(paths, capfd):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, _, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws"
                s = await websockets.connect(ws, origin=origin)
                await s.recv()
                # A sleep or a closed laptop: no close frame comes.
                s.transport.abort()
                await asyncio.sleep(0.2)
    assert "Exception in ASGI application" not in capfd.readouterr().err


async def test_a_socket_from_another_origin_is_refused(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, _, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                with pytest.raises(websockets.InvalidStatus):
                    async with websockets.connect(
                        f"ws://127.0.0.1:{port}{url}ws", origin="http://evil.example"
                    ):
                        pass


async def test_the_bridge_stops_every_toad_when_it_exits(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"])
        app = web.create_app(
            paths, token="s3cret", port=PORT, herdr=FakeHerdr({}), ttys=no_ttys, conversations=views
        )
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url=ORIGIN
            ) as b:
                await open_tab(b, sid)
            assert toad.servers[0].signals == []
    assert toad.servers[0].signals == [signal.SIGTERM]


class SlowLaunch:
    """A launch that starts a real process and serves its port `delay` seconds later, as a slow
    Toad does. `stubborn` ignores SIGTERM, so a stop takes the whole STOP_WAIT."""

    def __init__(self, delay: float, stubborn: bool = False) -> None:
        self.delay = delay
        self.code = "import signal, time\n"
        if stubborn:
            self.code += "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        self.code += "time.sleep(600)"
        self.started = asyncio.Event()
        self.pids: list[int] = []
        self.servers: list[Any] = []

    async def __call__(self, argv, cwd, env, log_path) -> ToadServer:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", self.code, start_new_session=True
        )
        self.pids.append(process.pid)
        self.started.set()
        await asyncio.sleep(self.delay)
        port = int(argv[argv.index("-p") + 1])
        self.servers.append(await websockets.serve(_hold, "127.0.0.1", port))
        return ToadServer(process)

    def close(self) -> None:
        for server in self.servers:
            server.close()


async def _hold(connection) -> None:
    async for _ in connection:
        pass


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_stopping_the_bridge_while_a_click_starts_its_toad_leaves_no_process(paths):
    launch = SlowLaunch(delay=0.5)
    views = Conversations(paths, launch=launch, toad=lambda: ["toad"], idle=30)
    click = asyncio.ensure_future(views.open({"sessionId": "s_click", "cwd": str(paths.home)}))
    await asyncio.wait_for(launch.started.wait(), 5)
    click.cancel()
    await views.stop_all()
    assert launch.pids and not any(alive(pid) for pid in launch.pids)
    launch.close()


async def test_stopping_the_bridge_while_the_spare_starts_leaves_no_process(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    launch = SlowLaunch(delay=0.5)
    views = Conversations(paths, launch=launch, toad=lambda: ["toad"], idle=30)
    views.warm()
    await asyncio.wait_for(launch.started.wait(), 5)
    await views.stop_all()
    assert launch.pids and not any(alive(pid) for pid in launch.pids)
    launch.close()


async def test_stopping_the_bridge_waits_for_a_bound_spare_that_is_stopping(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    launch = SlowLaunch(delay=0, stubborn=True)
    views = Conversations(paths, launch=launch, toad=lambda: ["toad"], idle=30)
    views.warm()
    await wait_for(lambda: views.spare is not None)
    view, _ = await views.open({"sessionId": "s_bound", "cwd": str(paths.home)})
    await views.end(view.key)
    await views.stop_all()
    assert launch.pids and not any(alive(pid) for pid in launch.pids)
    launch.close()


async def test_a_daemon_older_than_the_proxy_is_named_before_toad_starts(paths, monkeypatch):
    from hage.daemon import Daemon

    monkeypatch.delattr(Daemon, "_rpc_session_attach")
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            reply = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 409
    assert reply.json()["error"] == "old-daemon"
    assert "restart" in reply.json()["message"]
    assert toad.launched == []


async def test_the_tab_resumes_a_session_with_no_prompt_and_then_opens(paths):
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        async with bridge(paths, toad) as (b, _, _):
            resumed = await b.post(
                "/api/rpc",
                headers=TOKEN,
                json={"method": "session.resume", "params": {"sessionId": sid}},
            )
            listed = await b.post("/api/rpc", headers=TOKEN, json={"method": "session.list"})
            await open_tab(b, sid)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["result"]["sessionId"] == sid
    (row,) = listed.json()["result"]["sessions"]
    assert row["drives"] is True
    assert len(toad.launched) == 1


async def test_the_conversation_size_is_a_setting_in_pixels(paths):
    async with bridge(paths, FakeToad()) as (b, _, _):
        got = (await b.get("/api/settings", headers=TOKEN)).json()["result"]
        bad = [
            await b.put("/api/settings", json={key: value}, headers=TOKEN)
            for key, value in (
                ("convWidth", "399"),
                ("convWidth", "abc"),
                ("convHeight", "199"),
                ("convHeight", ""),
                ("convWidth", 980),
                ("convHeight", "4001"),
            )
        ]
        put = await b.put(
            "/api/settings", json={"convWidth": "1200", "convHeight": "800"}, headers=TOKEN
        )
        page = (await b.get("/")).text
    assert (got["convWidth"], got["convHeight"]) == ("980", "640")
    assert [r.status_code for r in bad] == [422] * 6
    assert "from 400 to 4000" in bad[0].json()["message"]
    assert put.json()["result"]["convWidth"] == "1200"
    assert 'data-conv-width="1200"' in page and 'data-conv-height="800"' in page


async def test_the_conversation_font_size_is_a_setting(paths):
    async with bridge(paths, FakeToad()) as (b, _, _):
        got = (await b.get("/api/settings", headers=TOKEN)).json()["result"]["convFontSize"]
        bad = [
            await b.put("/api/settings", json={"convFontSize": v}, headers=TOKEN)
            for v in ("7", "41", "big", 14)
        ]
        put = await b.put("/api/settings", json={"convFontSize": "13"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert got == "16"
    assert [r.status_code for r in bad] == [422] * 4
    assert put.json()["result"]["convFontSize"] == "13"
    assert 'data-conv-font-size="13"' in page


async def test_a_toad_setting_changed_in_the_tab_is_kept(paths):
    config = paths.home / "toad/config/toad/toad.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps({"ui": {"theme": "nord", "column": True}, "sidebar": {"hide": False}})
    )
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            await open_tab(b, sid)
    assert json.loads(config.read_text()) == {
        "ui": {"theme": "nord", "column": False, "sessions-bar": "never"},
        "sidebar": {"hide": True},
        "diff": {"wrap": "wrap"},
        "tools": {"expand": "never"},
    }


async def test_a_hidden_conversation_has_no_age_limit_unless_one_is_set_in_minutes(paths):
    async with bridge(paths, FakeToad()) as (b, _, _):
        got = (await b.get("/api/settings", headers=TOKEN)).json()["result"]["convKeepMinutes"]
        bad = [
            await b.put("/api/settings", json={"convKeepMinutes": v}, headers=TOKEN)
            for v in ("0", "241", "ten", 10)
        ]
        put = await b.put("/api/settings", json={"convKeepMinutes": "30"}, headers=TOKEN)
        page = (await b.get("/")).text
        cleared = await b.put("/api/settings", json={"convKeepMinutes": ""}, headers=TOKEN)
    assert got == ""
    assert [r.status_code for r in bad] == [422] * 4
    assert "whole number of minutes from 1 to 240, or empty" in bad[0].json()["message"]
    assert put.json()["result"]["convKeepMinutes"] == "30"
    assert 'data-conv-keep-minutes="30"' in page
    assert cleared.json()["result"]["convKeepMinutes"] == ""


async def test_an_age_limit_chosen_before_it_became_optional_stays(paths):
    async with bridge(paths, FakeToad()) as (b, _, _):
        await b.put("/api/settings", json={"convKeepMinutes": "10"}, headers=TOKEN)
    async with bridge(paths, FakeToad()) as (b, _, _):
        got = (await b.get("/api/settings", headers=TOKEN)).json()["result"]["convKeepMinutes"]
    assert got == "10"


async def test_how_many_toad_views_are_kept_is_a_setting_five_by_default(paths):
    async with bridge(paths, FakeToad()) as (b, _, _):
        got = (await b.get("/api/settings", headers=TOKEN)).json()["result"]["convKeepViews"]
        bad = [
            await b.put("/api/settings", json={"convKeepViews": v}, headers=TOKEN)
            for v in ("0", "21", "", 5)
        ]
        put = await b.put("/api/settings", json={"convKeepViews": "8"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert got == "5"
    assert [r.status_code for r in bad] == [422] * 4
    assert "whole number of views from 1 to 20" in bad[0].json()["message"]
    assert put.json()["result"]["convKeepViews"] == "8"
    assert 'data-conv-keep-views="8"' in page


FAKE_PROMPT = """
class PromptTextArea:
    multi_line = False

    def check_action(self, action, parameters):
        if action == "newline" and self.multi_line:
            return False
        if action == "submit" and self.multi_line:
            return False
        if action == "multiline_submit":
            return self.multi_line
        return True
"""

ASK = """
from toad.widgets.prompt import PromptTextArea
p = PromptTextArea()
for multi in (False, True):
    p.multi_line = multi
    print(multi, [p.check_action(a, ()) for a in ("submit", "newline", "multiline_submit", "tab_complete")])
"""


def test_the_patch_makes_enter_send_and_ctrl_j_a_new_line_in_both_toad_modes(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "toad/widgets").mkdir(parents=True)
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/widgets/__init__.py").write_text("")
    (tmp_path / "toad/widgets/prompt.py").write_text(FAKE_PROMPT)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run([sys.executable, "-c", ASK], env=env, capture_output=True, text=True)
    assert out.stderr == ""
    assert out.stdout.splitlines() == [
        "False [True, True, False, True]",
        "True [True, True, False, True]",
    ]


def test_toad_gets_the_patch_on_its_python_path(paths, monkeypatch):
    from hage.web.views import TOAD_PATCH, toad_env

    monkeypatch.setenv("PYTHONPATH", "/somewhere")
    assert toad_env(paths, "s_1")["PYTHONPATH"] == f"{TOAD_PATCH}:/somewhere"


async def test_each_session_has_its_own_prompt_history_and_shares_the_config(paths):
    """Toad keys its prompt history on the project folder: two sessions in one folder would
    share it."""
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        first, second = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad) as (b, _, _):
            await open_tab(b, first)
            await open_tab(b, second)
    [(_, cwd1, env1), (_, cwd2, env2)] = toad.launched
    assert cwd1 == cwd2
    assert env1["XDG_DATA_HOME"] == str(paths.home / "toad/sessions" / first)
    assert env2["XDG_DATA_HOME"] == str(paths.home / "toad/sessions" / second)
    assert env1["XDG_CONFIG_HOME"] == env2["XDG_CONFIG_HOME"]
    assert env1["XDG_STATE_HOME"] == env2["XDG_STATE_HOME"]


FAKE_USER_INPUT = """
class Markdown:
    def __init__(self, text, id=None):
        self.text = text


class UserInput:
    def __init__(self, content):
        self.content = content

    def compose(self):
        yield "label"
        yield Markdown(self.content, id="content")
"""

SHOW = """
from toad.widgets.user_input import UserInput
u = UserInput("one\\ntwo\\n\\n```\\ncode a\\ncode b\\n```\\nthree")
shown = [w for w in u.compose() if hasattr(w, "text")][0].text
print(repr(shown), repr(u.content))
"""


def test_the_patch_shows_each_line_of_a_sent_prompt(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "toad/widgets").mkdir(parents=True)
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/widgets/__init__.py").write_text("")
    (tmp_path / "toad/widgets/user_input.py").write_text(FAKE_USER_INPUT)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run([sys.executable, "-c", SHOW], env=env, capture_output=True, text=True)
    assert out.stderr == ""
    # A Markdown hard break outside the code block; the code and the copied text stay as written.
    assert out.stdout.strip() == (
        "'one  \\ntwo\\n\\n```\\ncode a\\ncode b\\n```\\nthree' "
        "'one\\ntwo\\n\\n```\\ncode a\\ncode b\\n```\\nthree'"
    )


FAKE_MESSAGES = """
class WorkStarted:
    pass


class WorkFinished:
    pass
"""

FAKE_AGENT = """
class ToolCall:
    def __init__(self, tool_call):
        self.tool_call = tool_call


class Agent:
    def __init__(self):
        self.posted = []

    def post_message(self, message):
        self.posted.append(message)
        return True
"""

BUSY = """
from toad.acp.agent import Agent, ToolCall
a = Agent()
for call_id, status in [("hage-turn-r1", "in_progress"), ("hage-turn-r1", "in_progress"),
                        ("t1", "in_progress"), ("t1", "completed"),
                        ("hage-turn-r1", "completed"), ("hage-turn-r2", "failed")]:
    a.post_message(ToolCall({"toolCallId": call_id, "status": status}))
print([type(m).__name__ for m in a.posted])
"""


def test_the_patch_runs_toads_busy_bar_while_a_turn_from_another_view_is_open(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "toad/acp").mkdir(parents=True)
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/messages.py").write_text(FAKE_MESSAGES)
    (tmp_path / "toad/acp/__init__.py").write_text("")
    (tmp_path / "toad/acp/agent.py").write_text(FAKE_AGENT)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run([sys.executable, "-c", BUSY], env=env, capture_output=True, text=True)
    assert out.stderr == ""
    assert out.stdout.strip() == str(
        [
            "WorkStarted",
            "ToolCall",
            "ToolCall",
            "ToolCall",
            "ToolCall",
            "WorkFinished",
            "ToolCall",
            "ToolCall",
        ]
    )


FAKE_TOOL_CALL = """
class ToolCall:
    def __init__(self, title, expanded):
        self.tool_call = {"title": title, "status": "pending"}
        self.has_content = False
        self.expanded = expanded

    @property
    def tool_call_header_content(self):
        return "🔧 " + self.tool_call["title"] + " ⌛"
"""

TITLES = """
from toad.widgets.tool_call import ToolCall
heredoc = "cat >> K.md <<'EOF'\\nline one\\nEOF"
for title, expanded in [(heredoc, False), (heredoc, True), ("grep -n x\\n", False)]:
    print(repr(ToolCall(title, expanded).tool_call_header_content))
"""


def test_the_patch_shows_a_closed_tool_card_with_the_first_line_of_its_title(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "toad/widgets").mkdir(parents=True)
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/widgets/__init__.py").write_text("")
    (tmp_path / "toad/widgets/tool_call.py").write_text(FAKE_TOOL_CALL)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run([sys.executable, "-c", TITLES], env=env, capture_output=True, text=True)
    assert out.stderr == ""
    assert out.stdout.splitlines() == [
        "\"🔧 cat >> K.md <<'EOF' … ⌛\"",
        "\"🔧 cat >> K.md <<'EOF'\\nline one\\nEOF ⌛\"",
        "'🔧 grep -n x\\n ⌛'",
    ]


FAKE_MARKDOWN = """
class MarkdownFence:
    DEFAULT_CSS = "MarkdownFence { overflow: scroll hidden; }"


class MarkdownTableContent:
    DEFAULT_CSS = "MarkdownTableContent > .cell { text-overflow: ellipsis; }"
"""

WRAP = """
from textual.widgets._markdown import MarkdownFence, MarkdownTableContent
fence, table = MarkdownFence.DEFAULT_CSS, MarkdownTableContent.DEFAULT_CSS
print(fence.index("scroll hidden") < fence.index("overflow: hidden hidden"), "text-wrap: wrap" in fence)
print(table.index("ellipsis") < table.index("text-overflow: fold"))
"""


def test_the_patch_wraps_a_long_line_in_a_code_block_and_a_table_cell(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "textual/widgets").mkdir(parents=True)
    (tmp_path / "textual/__init__.py").write_text("")
    (tmp_path / "textual/widgets/__init__.py").write_text("")
    (tmp_path / "textual/widgets/_markdown.py").write_text(FAKE_MARKDOWN)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run([sys.executable, "-c", WRAP], env=env, capture_output=True, text=True)
    assert out.stderr == ""
    # After Textual's own rules, so they win.
    assert out.stdout.splitlines() == ["True True", "True"]


STREAM = """
import asyncio
from textual.app import App
from textual.containers import Container
from textual.widgets import Static

class Stream(App):
    CSS = "Container { layout: stream; } Static { margin: 0 1 0 0; }"
    def compose(self):
        with Container():
            yield Static("1234567890 123456789")
            yield Static("END")

async def main():
    app = Stream()
    async with app.run_test(size=(20, 6)):
        for strip in app.screen._compositor.render_strips():
            print(strip.text.rstrip())
asyncio.run(main())
"""


def toads_python() -> str | None:
    """The Python of an installed `toad`, which has Textual; hage's own has none."""
    import shutil

    toad = shutil.which("toad")
    if toad is None:
        return None
    first = Path(toad).read_bytes().split(b"\n", 1)[0]
    return first[2:].decode().strip() if first.startswith(b"#!") else None


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad, for its Textual")
def test_the_patch_gives_a_block_with_a_side_margin_all_its_lines(tmp_path):
    import subprocess

    from hage.web.views import TOAD_PATCH

    (tmp_path / "stream.py").write_text(STREAM)
    env = {"PYTHONPATH": str(TOAD_PATCH), "PATH": "/usr/bin:/bin"}
    out = subprocess.run(
        [toads_python(), str(tmp_path / "stream.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.stderr == ""
    # Textual 8.2 measures it at the width with its margin: 1 line, and END hides the second.
    assert [line for line in out.stdout.splitlines() if line] == ["1234567890", "123456789", "END"]


HISTORY_AGENT = """
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}
    elif message.get("method") == "session/new":
        result = {"sessionId": "s"}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""

HISTORY = """
import asyncio, json, sys
from toad.app import ToadApp
from toad.widgets.conversation import Conversation

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {}, "run_command": {"*": f"{sys.executable} {sys.argv[1]}"}}

async def main():
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(40, 30)) as pilot:
        await pilot.pause(1)
        conversation = app.screen.query_one(Conversation)
        conversation.prompt_history.path.write_text(
            json.dumps({"input": "word " * 20, "timestamp": 0}) + "\\n")
        conversation.prompt.prompt_text_area.focus()
        await pilot.press("up")
        await pilot.pause(0.2)
        print(repr(conversation.prompt.text))
        for _ in range(15):
            await pilot.press("down")
        await pilot.pause(0.2)
        print(repr(conversation.prompt.text))
asyncio.run(main())
"""


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_the_patch_lets_down_leave_a_history_prompt_that_wraps(tmp_path):
    import subprocess

    from hage.web.views import TOAD_PATCH

    (tmp_path / "agent.py").write_text(HISTORY_AGENT)
    (tmp_path / "history.py").write_text(HISTORY)
    (tmp_path / "project").mkdir()
    env = {
        "PYTHONPATH": str(TOAD_PATCH),
        "PATH": "/usr/bin:/bin",
        **{
            name: str(tmp_path / name)
            for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")
        },
    }
    out = subprocess.run(
        [
            toads_python(),
            str(tmp_path / "history.py"),
            str(tmp_path / "agent.py"),
            str(tmp_path / "project"),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    # Toad 0.6.20 compares the cursor's line with the count of wrapped rows: on a prompt that
    # wraps, Down moves down the rows and never goes back to the empty prompt.
    assert out.stdout.splitlines() == [repr("word " * 20), "''"], out.stderr[-2000:]


CHECK_AGENT = """
import json, sys
checked = set()
def send(m):
    print(json.dumps(m), flush=True)
def dialog(n):
    names = [("☑ " if c in checked else "☐ ") + c for c in "AB"] + ["Decline"]
    options = [{"optionId": str(i), "name": name, "kind": "allow_once"} for i, name in enumerate(names)]
    send({"jsonrpc": "2.0", "id": n, "method": "session/request_permission", "params": {
        "sessionId": "s", "toolCall": {"toolCallId": "q", "title": "Which?"}, "options": options}})
n = 0
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}
    elif message.get("method") == "session/new":
        result = {"sessionId": "s"}
    else:
        checked ^= {"AB"[int(message["result"]["outcome"]["optionId"])]}
        n += 1
        dialog(n)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    if message.get("method") == "session/new":
        dialog(n)
"""

CHECK = """
import asyncio, json, sys, time
from toad.app import ToadApp
from toad.widgets.question import Option, Question

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {}, "run_command": {"*": f"{sys.executable} {sys.argv[1]}"}}

async def until(pilot, read, expected, what):
    deadline = time.monotonic() + 30
    while read() != expected:
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what}: expected {expected!r}, shown {read()!r}")
        await pilot.pause(0.05)

async def main():
    states = iter(json.loads(sys.argv[3]))
    app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
    async with app.run_test(size=(60, 30)) as pilot:
        def options():
            questions = app.screen.query(Question)
            laid_out = [o for o in app.screen.query(Option) if o.region]
            labels = [str(label.content) for o in laid_out for label in o.query("#label")]
            if len(questions) != 1 or labels != [a.text for a in questions.first().options]:
                return []
            return laid_out

        def asked():
            questions = app.screen.query(Question)
            if len(questions) != 1:
                return None
            return f"{[o.text for o in questions.first().options]} {questions.first().selection}"

        async def shown(step):
            await until(pilot, asked, next(states), step)
            print(asked())

        for n in (0, 0, 2):
            await until(pilot, lambda: len(options()), 3, "the dialog's choices")
            await pilot.click(options()[n])
            await shown(f"click choice {n}")
        await pilot.press("up", "space")
        await shown("up, space")
        await pilot.press("space")
        await shown("space")
        await pilot.press("down", "space")
        await shown("down, space")
asyncio.run(main())
"""


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_the_patch_lets_a_click_or_space_check_and_clear_a_check_box_choice(tmp_path):
    import subprocess

    from hage.web.views import TOAD_PATCH

    (tmp_path / "agent.py").write_text(CHECK_AGENT)
    (tmp_path / "check.py").write_text(CHECK)
    (tmp_path / "project").mkdir()
    env = {
        "PYTHONPATH": str(TOAD_PATCH),
        "PATH": "/usr/bin:/bin",
        **{
            name: str(tmp_path / name)
            for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")
        },
    }
    # Toad 0.6.20: a click only moves the cursor to a choice, Space does nothing, and each new
    # dialog puts the cursor on its first line. Decline is no check box: it sends nothing.
    expected = [
        "['☑ A', '☐ B', 'Decline'] 0",
        "['☐ A', '☐ B', 'Decline'] 0",
        "['☐ A', '☐ B', 'Decline'] 2",
        "['☐ A', '☑ B', 'Decline'] 1",
        "['☐ A', '☐ B', 'Decline'] 1",
        "['☐ A', '☐ B', 'Decline'] 2",
    ]
    out = subprocess.run(
        [
            toads_python(),
            str(tmp_path / "check.py"),
            str(tmp_path / "agent.py"),
            str(tmp_path / "project"),
            json.dumps(expected),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.stdout.splitlines() == expected, out.stderr[-2000:]


LONG_ASK_AGENT = """
import json, sys
text = "\\n".join(f"- line {n}" for n in range(1, 25))
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}
    elif message.get("method") == "session/new":
        result = {"sessionId": "s"}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    if message.get("method") == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": "ask", "method": "session/request_permission",
            "params": {"sessionId": "s", "options": [
                {"optionId": "a", "name": "Allow", "kind": "allow_once"},
                {"optionId": "r", "name": "Decline", "kind": "reject_once"}],
            "toolCall": {"toolCallId": "q", "kind": "other", "title": "Which one?",
                "content": [{"type": "content", "content": {"type": "text", "text": text}}]}}}),
            flush=True)
"""

LONG_ASK = """
import asyncio, json, sys, time
from toad.app import ToadApp
from toad.widgets.question import Question

agent = {"identity": "fake.custom.batrachian.ai", "name": "fake", "short_name": "agent", "url": "",
         "protocol": "acp", "type": "coding", "author_name": "", "author_url": "",
         "publisher_name": "", "publisher_url": "", "description": "", "tags": [], "help": "",
         "actions": {}, "run_command": {"*": f"{sys.executable} {sys.argv[1]}"}}

def shown(app):
    screen = " ".join(strip.text for strip in app.screen._compositor.render_strips())
    return [n for n in (1, 24) if f"line {n} " in screen + " "]

def focused(app):
    return app.focused is not None and any(
        isinstance(w, Question) for w in app.focused.ancestors_with_self)

async def until(pilot, read, expected, what):
    deadline = time.monotonic() + 30
    await pilot.pause(0.05)
    while read() != expected:
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what}: expected {expected!r}, shown {read()!r}")
        await pilot.pause(0.05)

async def main():
    for height, before, after in json.loads(sys.argv[3]):
        app = ToadApp(agent_data=agent, project_dir=sys.argv[2])
        async with app.run_test(size=(100, height)) as pilot:
            await until(pilot, lambda: shown(app), before, f"{height} rows, the dialog")
            await until(pilot, lambda: focused(app), True, f"{height} rows, the dialog's focus")
            print(height, shown(app), end=" ")
            await pilot.press("pagedown")
            await until(pilot, lambda: shown(app), after, f"{height} rows, after PageDown")
            print(shown(app))
asyncio.run(main())
"""


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_the_patch_gives_a_long_dialog_the_free_rows_and_page_keys_scroll_it(tmp_path):
    import subprocess

    from hage.web.views import TOAD_PATCH

    (tmp_path / "agent.py").write_text(LONG_ASK_AGENT)
    (tmp_path / "ask.py").write_text(LONG_ASK)
    (tmp_path / "project").mkdir()
    env = {
        "PYTHONPATH": str(TOAD_PATCH),
        "PATH": "/usr/bin:/bin",
        **{
            name: str(tmp_path / name)
            for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")
        },
    }
    # Toad 0.6.20 caps the dialog text at half the screen and only the mouse wheel scrolls it.
    states = [[40, [1, 24], [1, 24]], [24, [1], [24]]]
    out = subprocess.run(
        [
            toads_python(),
            str(tmp_path / "ask.py"),
            str(tmp_path / "agent.py"),
            str(tmp_path / "project"),
            json.dumps(states),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    expected = [f"{height} {before} {after}" for height, before, after in states]
    assert out.stdout.splitlines() == expected, out.stderr[-2000:]


FAKE_WATCHER = """
class DirectoryChanged:
    pass


class DirectoryWatcher:
    def __init__(self, widget):
        self._widget = widget

    def on_any_event(self, event):
        self._widget.post_message(DirectoryChanged())
"""

STORM = """
import time
from toad.directory_watcher import DirectoryWatcher

class Widget:
    def __init__(self):
        self.posted = []

    def post_message(self, message):
        self.posted.append(type(message).__name__)

widget = Widget()
watcher = DirectoryWatcher(widget)
for _ in range(5000):
    watcher.on_any_event(None)
print(len(widget.posted))
time.sleep(1.5)
print(widget.posted)
watcher.on_any_event(None)
time.sleep(1.5)
print(widget.posted)
"""


def test_the_patch_turns_a_storm_of_file_events_into_one_directory_change(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "toad").mkdir()
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/directory_watcher.py").write_text(FAKE_WATCHER)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run(
        [sys.executable, "-c", STORM], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stderr == ""
    assert out.stdout.splitlines() == [
        "0",
        "['DirectoryChanged']",
        "['DirectoryChanged', 'DirectoryChanged']",
    ]


STEADY = """
import time
from toad.directory_watcher import DirectoryWatcher

class Widget:
    def __init__(self):
        self.posted = 0

    def post_message(self, message):
        self.posted += 1

widget = Widget()
watcher = DirectoryWatcher(widget)
end = time.monotonic() + 7
while time.monotonic() < end:
    watcher.on_any_event(None)
    time.sleep(0.1)
print(widget.posted)
"""


def test_the_patch_still_refreshes_while_file_events_never_stop(tmp_path):
    import subprocess
    import sys

    from hage.web.views import TOAD_PATCH

    (tmp_path / "toad").mkdir()
    (tmp_path / "toad/__init__.py").write_text("")
    (tmp_path / "toad/directory_watcher.py").write_text(FAKE_WATCHER)
    env = {"PYTHONPATH": f"{TOAD_PATCH}:{tmp_path}", "PATH": "/usr/bin:/bin"}
    out = subprocess.run(
        [sys.executable, "-c", STEADY], env=env, capture_output=True, text=True, timeout=30
    )
    assert out.stderr == ""
    assert out.stdout.strip() == "1"


async def test_each_tab_reports_its_views_and_the_bridge_ends_hidden_ones_under_memory_pressure(
    paths,
):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=300) as (b, views, app):
            async with served(app, port):
                ua, ub = await open_tab(b, a), await open_tab(b, b2)
                for sid in (a, b2):
                    pid = views.by_session[sid].process.pid
                    table += [
                        f"{pid} 1 {pid} 50000 toad acp --serve",
                        f"{pid + 1} {pid} {pid} 150000 toad",
                    ]
                async with websockets.connect(f"ws://127.0.0.1:{port}{ub}ws", origin=origin) as s:
                    await s.recv()
                    got = await report(b, "t1", ua, {a: ua, b2: ub})
                    assert got["evict"] == [{"view": key_of(ub), "reason": "evicted-pressure"}]
                    assert (await report(b, "t1", ua, {a: ua, b2: ub}))["evict"] == []
                    assert (await b.get(ub)).status_code == 404
                    await wait_for(lambda: toad.open_sockets == 0)
    assert got["limitMb"] == 300 and got["usedMb"] == round(400000 / 1024)
    assert got["usage"][a] == {
        "serverMb": 49,
        "appsMb": 146,
        "proxiesMb": 0,
        "apps": 1,
        "views": 1,
    }


async def test_a_view_shown_by_a_tab_that_went_silent_is_no_longer_protected(paths):
    now = [0.0]
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, port=port, clock=lambda: now[0]) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                ua = await open_tab(b, a)
                await report(b, "silent", ua, {a: ua})
                now[0] = 1000.0
                ub = await open_tab(b, b2)
                await report(b, "t1", ub, {b2: ub})
                gone = await b.get(ua)
    assert gone.status_code == 404


async def test_the_end_endpoint_ends_a_parked_view_and_says_when_there_is_none(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            url = await open_tab(b, sid)
            ended = await b.post("/api/conversation/end", headers=TOKEN, json={"view": key_of(url)})
            again = await b.post("/api/conversation/end", headers=TOKEN, json={"view": key_of(url)})
            guessed = await b.post("/api/conversation/end", json={"view": key_of(url)})
            page = await b.get(url)
    assert ended.json()["result"] == {"ended": True}
    assert again.json()["result"] == {"ended": False}
    assert guessed.status_code == 403
    assert page.status_code == 404


async def test_a_tab_that_stopped_reporting_is_forgotten(paths):
    now = [0.0]
    views = Conversations(paths, clock=lambda: now[0])
    await views.report("t1", None, frozenset())
    now[0] = 1000.0
    await views.report("t2", None, frozenset())
    assert list(views.reports) == ["t2"]


async def wait_until_pid(view) -> int:
    while view.app_pid is None:
        await asyncio.sleep(0.1)
    return view.app_pid


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
async def test_a_reattached_real_toad_says_ready_again_and_takes_input(paths):
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, None, port=port, ready_wait=90) as (b, views, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=100&height=30"
                async with websockets.connect(ws, origin=origin) as s:
                    for _ in range(90):
                        message = await asyncio.wait_for(s.recv(), 90)
                        if isinstance(message, str) and "#hage:ready" in message:
                            break
                    else:
                        raise AssertionError("the first Toad never said it takes input")
                app_pid = await asyncio.wait_for(wait_until_pid(views.views[key_of(url)]), 30)
                parent = subprocess.run(
                    ["ps", "-o", "ppid=", "-p", str(app_pid)], capture_output=True, text=True
                ).stdout.strip()
                assert parent == str(views.by_session[sid].process.pid)
                await wait_for(lambda: all(v.browser is None for v in views.views.values()))
                async with websockets.connect(ws, origin=origin) as s:
                    assert (await asyncio.wait_for(s.recv(), 30)).startswith(b"\x1b[?1049h")
                    assert "#hage:ready" in await asyncio.wait_for(s.recv(), 30)
                    await s.send('["stdin", "ab743"]')
                    screen = b""
                    deadline = asyncio.get_running_loop().time() + 60
                    while b"ab743" not in screen and asyncio.get_running_loop().time() < deadline:
                        message = await asyncio.wait_for(s.recv(), 60)
                        if isinstance(message, bytes):
                            screen += message
    assert b"ab743" in screen


async def test_a_view_never_pings_its_toad(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "0")
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=80&height=24"
                async with websockets.connect(ws, origin=f"http://127.0.0.1:{port}") as s:
                    assert await s.recv() == "size /ws?width=80&height=24"
                    assert views.views[key_of(url)].upstream.ping_interval is None


async def test_the_spare_never_pings_its_toad(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    async with bridge(paths, FakeToad()) as (_, views, _):
        await views.start_spare()
        assert views.spare.upstream.ping_interval is None


async def test_a_cold_open_takes_the_spare_that_was_started_before_it(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, views, _):
            await views.start_spare()
            [(spare_argv, _, spare_env)] = toad.launched
            url = await open_tab(b, sid)
            assert [argv for argv, _, _ in toad.launched if f"acp-proxy {sid}" in argv[2]] == []
            view = views.views[key_of(url)]
            assert view.served.session_id == sid
            assert view.served.port == int(spare_argv[spare_argv.index("-p") + 1])
    bind = json.loads(Path(spare_env["HAGE_TOAD_SPARE"]).read_text())
    assert bind["sessionId"] == sid
    assert bind["cwd"] == "/tmp"
    assert bind["env"]["XDG_DATA_HOME"] == str(paths.home / "toad" / "sessions" / sid)
    assert bind["env"]["HAGE_TOAD_DRAFT"] == str(
        paths.home / "toad" / "sessions" / sid / "hage-draft.txt"
    )
    assert bind["env"]["TOAD_LOG"].endswith(f"/{sid}.txt")


async def test_a_spare_starts_with_no_session_so_it_can_start_no_agent(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        async with bridge(paths, toad) as (_, views, _):
            await views.start_spare()
    [(argv, _, env)] = toad.launched
    assert argv[2].endswith(f"-m hage --home {paths.home} acp-proxy")
    assert "HAGE_TOAD_SPARE" in env


async def test_a_full_history_open_does_not_take_the_spare(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, views, _):
            await views.start_spare()
            reply = await b.post(
                "/api/conversation", headers=TOKEN, json={"sessionId": sid, "fullHistory": True}
            )
            assert reply.status_code == 200, reply.text
            assert views.spare is not None
    assert len(toad.launched) == 2


async def test_a_cold_open_with_no_spare_ready_starts_its_own_toad(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "0")
    toad = FakeToad()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, toad) as (b, views, _):
            url = await open_tab(b, sid)
            assert views.views[key_of(url)].served.session_id == sid
    assert len(toad.launched) == 1
    assert "HAGE_TOAD_SPARE" not in toad.launched[0][2]
    assert (
        "-m hage --home" in toad.launched[0][0][2] and f"acp-proxy {sid}" in toad.launched[0][0][2]
    )


def test_a_spare_is_the_first_view_memory_pressure_ends(paths):
    usage = {"_spare": Usage(server=100, apps=900, proxies=50, app_count=1, views=1)}
    live = [("kept", "s1", 5.0), ("spare", "_spare", float("-inf"))]
    assert pressure(live, {"kept"}, usage, limit=500) == ["spare"]


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
async def test_a_spare_real_toad_takes_its_session_and_says_ready_once(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, None, port=port, ready_wait=90) as (b, views, app):
            async with served(app, port):
                await views.start_spare()
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=100&height=30"
                said = 0
                async with websockets.connect(ws, origin=origin) as s:
                    for _ in range(90):
                        message = await asyncio.wait_for(s.recv(), 90)
                        if isinstance(message, str) and "#hage:ready" in message:
                            said += 1
                            break
                    await s.send('["stdin", "sp745"]')
                    screen = b""
                    deadline = asyncio.get_running_loop().time() + 60
                    while b"sp745" not in screen and asyncio.get_running_loop().time() < deadline:
                        message = await asyncio.wait_for(s.recv(), 60)
                        if isinstance(message, bytes):
                            screen += message
    assert said == 1
    assert b"sp745" in screen


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
def test_a_spare_reads_its_bind_file_off_the_toads_loop(tmp_path):
    from hage.web.views import TOAD_PATCH

    fixture = tmp_path / "agent.json"
    fixture.write_text(json.dumps({"replay": []}))
    work = tmp_path / "work"
    work.mkdir()
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PYTHONPATH": str(TOAD_PATCH),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "HAGE_TOAD_SPARE": str(tmp_path / "never-bound.json"),
    }
    harness = Path(__file__).parent / "toad_cards.py"
    out = subprocess.run(
        [toads_python(), str(harness), "spare", str(fixture), str(work)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout)
    assert got["reads"] > 0
    assert got["onLoop"] == 0


async def test_a_spare_bound_to_a_session_stops_with_its_view(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    row = {"sessionId": "s_bound745", "cwd": "/tmp"}
    async with bridge(paths, toad) as (_, views, _):
        await views.start_spare()
        view, _ = await views.open(row)
        served = view.served
        assert served.from_spare and served.session_id == "s_bound745"
        await views.end(view.key)
        assert "s_bound745" not in views.by_session
        await wait_for(lambda: served.process.returncode is not None)


async def test_a_spare_whose_bind_cannot_be_written_is_not_the_sessions_toad(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    row = {"sessionId": "s_nobind", "cwd": "/tmp"}
    async with bridge(paths, toad) as (_, views, _):
        await views.start_spare()
        spare = views.spare.served

        def disk_full(*_: Any) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(views, "_write_bind", disk_full)
        with pytest.raises(OSError):
            await views.open(row)
        await wait_for(lambda: spare.process.returncode is not None)
        monkeypatch.undo()
        monkeypatch.setenv("HAGE_CONV_SPARE", "1")
        view, reused = await views.open(row)
        assert view.served is not spare
        assert not reused


async def test_a_second_tab_on_a_bound_spare_session_gets_a_server_of_its_own(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    row = {"sessionId": "s_two745", "cwd": "/tmp"}
    async with bridge(paths, toad) as (_, views, _):
        await views.start_spare()
        first, _ = await views.open(row)
        first.browser = object()
        second, reused = await views.open(row)
        assert second.served is not first.served
        assert not reused
        assert first.key in views.views and second.key in views.views
        # The used spare is refilled in the background, so the newest launch may be the new spare.
        assert any("acp-proxy s_two745" in launch[0][2] for launch in toad.launched)


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
async def test_a_spare_session_evicted_and_opened_again_says_ready_and_takes_input(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, None, port=port, ready_wait=90) as (b, views, app):
            async with served(app, port):
                await views.start_spare()
                first = views.views[key_of(await open_tab(b, sid))]
                await views._end(first, "evicted-count")
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=100&height=30"
                screen = b""
                async with websockets.connect(ws, origin=origin) as s:
                    for _ in range(90):
                        message = await asyncio.wait_for(s.recv(), 90)
                        if isinstance(message, str) and "#hage:ready" in message:
                            break
                    else:
                        raise AssertionError("the reopened Toad never said it takes input")
                    await s.send('["stdin", "re745"]')
                    deadline = asyncio.get_running_loop().time() + 60
                    while b"re745" not in screen and asyncio.get_running_loop().time() < deadline:
                        message = await asyncio.wait_for(s.recv(), 60)
                        if isinstance(message, bytes):
                            screen += message
    assert b"re745" in screen


@pytest.mark.slow
@pytest.mark.skipif(toads_python() is None, reason="needs an installed toad")
async def test_a_spare_session_submits_its_prompt_to_the_agent_not_the_shell(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, None, port=port, ready_wait=90) as (b, views, app):
            async with served(app, port):
                await views.start_spare()
                first = views.views[key_of(await open_tab(b, sid))]
                await views._end(first, "evicted-count")
                url = await open_tab(b, sid)
                ws = f"ws://127.0.0.1:{port}{url}ws?width=100&height=30"
                screen = b""
                async with websockets.connect(ws, origin=origin) as s:
                    for _ in range(90):
                        message = await asyncio.wait_for(s.recv(), 90)
                        if isinstance(message, str) and "#hage:ready" in message:
                            break
                    await s.send('["stdin", "sh745"]')
                    await s.send('["stdin", "\\r"]')
                    deadline = asyncio.get_running_loop().time() + 20
                    while asyncio.get_running_loop().time() < deadline:
                        try:
                            message = await asyncio.wait_for(s.recv(), 2)
                        except TimeoutError:
                            break
                        if isinstance(message, bytes):
                            screen += message
    assert b"command not found" not in screen


async def open_reply(b, sid: str) -> dict:
    reply = await b.post("/api/conversation", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 200, reply.text
    return reply.json()["result"]


async def test_a_restart_refills_the_free_kept_slots_with_the_sessions_opened_last(paths):
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sids = [await a_claude_session(paths) for _ in range(3)]
        async with bridge(paths, FakeToad(ready=True), port=port) as (b, _, _):
            for sid in sids:
                await open_tab(b, sid)
        toad = FakeToad(ready=True)
        async with bridge(paths, toad, port=port) as (b, views, _):
            await report(b, "t2", None, {}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
            started = [next(s for s in sids if s in argv[2]) for argv, _, _ in toad.launched]
            again = await open_reply(b, sids[1])
    assert started == [sids[2], sids[1], sids[0]]
    assert again["refilled"] is True
    assert len(toad.launched) == 3


async def test_a_refill_fills_the_kept_slots_the_spare_does_not_take(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "0")
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sids = [await a_claude_session(paths) for _ in range(2)]
        async with bridge(paths, FakeToad(ready=True), port=port) as (b, _, _):
            await b.put("/api/settings", json={"convKeepViews": "2"}, headers=TOKEN)
            for sid in sids:
                await open_tab(b, sid)
        monkeypatch.setenv("HAGE_CONV_SPARE", "1")
        async with bridge(paths, FakeToad(ready=True), port=port) as (b, views, _):
            views.warm()
            await wait_for(lambda: views.spare is not None)
            await report(b, "t2", None, {}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
            refilled = sorted(v.served.session_id for v in views.views.values() if not v.spare)
    assert refilled == sorted(sids)


async def test_the_list_of_views_opened_last_is_as_long_as_the_views_kept(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "0")
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sids = [await a_claude_session(paths) for _ in range(3)]
        async with bridge(paths, FakeToad(ready=True)) as (b, _, _):
            await b.put("/api/settings", json={"convKeepViews": "2"}, headers=TOKEN)
            for sid in sids:
                await open_tab(b, sid)
    assert read_opened(paths.opened_views) == [sids[2], sids[1]]


async def test_a_refill_never_starts_or_resumes_a_session_hage_does_not_drive(paths):
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, sid)
        await call(paths, "session.stop", {"sessionId": sid})
        toad = FakeToad()
        async with bridge(paths, toad, port=port) as (b, views, _):
            await report(b, "t2", None, {}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
    assert toad.launched == []


async def test_a_refill_never_evicts_a_view_a_person_used(paths):
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        first, second = [await a_claude_session(paths) for _ in range(2)]
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, second)
            await open_tab(b, first)
        toad = FakeToad()
        async with bridge(paths, toad, port=port) as (b, views, _):
            await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
            url = await open_tab(b, first)
            await report(b, "t2", url, {first: url}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
            kept = (await b.get(url)).status_code
    assert [next(s for s in (first, second) if s in argv[2]) for argv, _, _ in toad.launched] == [
        first
    ]
    assert kept == 200


async def test_a_refilled_view_nobody_opened_ends_before_a_view_a_person_used(paths):
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        old, last, new = [await a_claude_session(paths) for _ in range(3)]
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, last)
            await open_tab(b, old)
        async with bridge(paths, FakeToad(), port=port) as (b, views, _):
            await b.put("/api/settings", json={"convKeepViews": "2"}, headers=TOKEN)
            old_url = await open_tab(b, old)
            await report(b, "t2", None, {old: old_url}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
            await open_tab(b, new)
            old_kept = (await b.get(old_url)).status_code
            last_reply = await open_reply(b, last)
    assert old_kept == 200
    assert last_reply["refilled"] is False


async def test_a_refill_stops_at_the_memory_limit(paths):
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        first, second = [await a_claude_session(paths) for _ in range(2)]
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, second)
            await open_tab(b, first)
        toad = FakeToad()

        async def big() -> str:
            return "".join(f"{s.pid} 1 {s.pid} 900000 toad acp --serve\n" for s in toad.servers)

        async with bridge(paths, toad, port=port, limit_mb=512, measure=big) as (b, views, _):
            url = await open_tab(b, first)
            await report(b, "t2", url, {first: url}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
    assert len(toad.launched) == 1


async def test_the_list_of_views_opened_last_is_read_and_written_off_the_loop(paths, monkeypatch):
    import threading

    from hage.web import spare as spare_module

    loop = threading.get_ident()
    threads = []
    write = spare_module.write_atomic
    read = spare_module.read_object

    def record_write(path, data):
        threads.append(threading.get_ident())
        write(path, data)

    def record_read(path):
        threads.append(threading.get_ident())
        return read(path)

    monkeypatch.setattr(spare_module, "write_atomic", record_write)
    monkeypatch.setattr(spare_module, "read_object", record_read)
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, sid)
        async with bridge(paths, FakeToad(), port=port) as (b, views, _):
            await report(b, "t2", None, {}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
    assert len(threads) >= 2
    assert loop not in threads


async def test_a_refill_waits_until_the_toad_of_a_click_takes_input(paths):
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        first, second, third = [await a_claude_session(paths) for _ in range(3)]
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, first)
            await open_tab(b, second)
        toad = FakeToad()
        origin = f"http://127.0.0.1:{port}"
        async with bridge(paths, toad, port=port) as (b, views, app):
            async with served(app, port):
                url = await open_tab(b, third)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{url}ws?width=80&height=24", origin=origin
                ) as s:
                    await s.recv()
                    await report(b, "t2", url, {third: url}, size=(100, 30))
                    await asyncio.sleep(0.3)
                    waiting = (len(toad.launched), views.refill_done)
                    await s.send(READY)
                    await wait_for(lambda: len(toad.launched) == 3)
                    await wait_for(lambda: views.refill_done)
    assert waiting == (1, False)


GIB = 1024**3


async def test_the_memory_limit_comes_from_ram_then_the_settings_field(paths):
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        async with bridge(paths, toad, port=port, ram_bytes=8 * GIB) as (b, _, _):
            first = await report(b, "t1", None, {})
            too_small = await b.put("/api/settings", json={"convMemoryMb": "100"}, headers=TOKEN)
            set_one = await b.put("/api/settings", json={"convMemoryMb": "2048"}, headers=TOKEN)
            second = await report(b, "t1", None, {})
            cleared = await b.put("/api/settings", json={"convMemoryMb": ""}, headers=TOKEN)
            third = await report(b, "t1", None, {})
    assert first["limitMb"] == 1024
    assert too_small.status_code == 422
    assert set_one.json()["result"]["convMemoryMb"] == "2048"
    assert second["limitMb"] == 2048
    assert cleared.json()["result"]["convMemoryMb"] == ""
    assert third["limitMb"] == 1024


async def test_the_env_limit_wins_over_the_settings_field(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_PRESSURE_MB", "600")
    toad, port = FakeToad(), free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        async with bridge(paths, toad, port=port, ram_bytes=8 * GIB) as (b, _, _):
            await b.put("/api/settings", json={"convMemoryMb": "2048"}, headers=TOKEN)
            got = await report(b, "t1", None, {})
    assert got["limitMb"] == 600


async def test_each_view_reports_its_own_app_memory_once_its_app_says_its_pid(paths):
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=5000) as (
            b,
            views,
            app,
        ):
            async with served(app, port):
                ua = await open_tab(b, a)
                pid = views.by_session[a].process.pid
                table += [
                    f"{pid} 1 {pid} 50000 toad acp --serve",
                    f"{pid + 1} {pid} {pid} 150000 toad",
                    f"{pid + 2} {pid + 1} {pid} 30000 python -m hage acp-proxy s",
                ]
                toad.app_pid = pid + 1
                async with websockets.connect(f"ws://127.0.0.1:{port}{ua}ws", origin=origin) as s:
                    await s.recv()
                    key = key_of(ua)
                    await wait_for(lambda: views.views[key].app_pid == pid + 1)
                    got = await report(b, "t1", ua, {a: ua})
    assert got["views"] == {key: {"appMb": 176}}


async def open_hidden_view_that_has_its_first_paint(b, views, toad, a, table, port) -> str:
    """A view of session `a` with its app's pid and first paint known, then parked (its socket
    closed). `table` holds its processes: the app and its proxy."""
    origin = f"http://127.0.0.1:{port}"
    ua = await open_tab(b, a)
    pid = views.by_session[a].process.pid
    table += [
        f"{pid} 1 {pid} 50000 toad acp --serve",
        f"{pid + 1} {pid} {pid} 150000 toad",
        f"{pid + 2} {pid + 1} {pid} 30000 python -m hage acp-proxy s",
    ]
    toad.app_pid = pid + 1
    async with websockets.connect(f"ws://127.0.0.1:{port}{ua}ws", origin=origin) as s:
        await s.recv()
        await wait_for(lambda: views.views[key_of(ua)].app_pid == pid + 1)
        await report(b, "t1", ua, {a: ua})
    await wait_for(lambda: views.views[key_of(ua)].browser is None)
    return ua


async def test_a_hidden_view_whose_app_doubles_its_memory_after_its_first_paint_is_recycled(paths):
    toad, port = FakeToad(ready=True), free_port()
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=5000) as (
            b,
            views,
            app,
        ):
            async with served(app, port):
                ua = await open_hidden_view_that_has_its_first_paint(b, views, toad, a, table, port)
                base = views.views[key_of(ua)].rss_base
                table[1] = (
                    f"{views.by_session[a].process.pid + 1} {views.by_session[a].process.pid} {views.by_session[a].process.pid} 400000 toad"
                )
                got = await report(b, "t1", None, {a: ua})
                gone = await b.get(ua)
                cause = views.take_cause(a)
                again = views.take_cause(a)
    assert got["evict"] == [{"view": key_of(ua), "reason": "recycled"}]
    assert gone.status_code == 404
    assert cause == {"rule": "rss", "unit": "KiB", "base": base, "current": 430000}
    assert again is None


async def test_a_view_on_show_is_never_recycled_however_much_memory_it_uses(paths):
    toad, port = FakeToad(ready=True), free_port()
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=5000) as (
            b,
            views,
            app,
        ):
            async with served(app, port):
                ua = await open_hidden_view_that_has_its_first_paint(b, views, toad, a, table, port)
                table[1] = (
                    f"{views.by_session[a].process.pid + 1} {views.by_session[a].process.pid} {views.by_session[a].process.pid} 400000 toad"
                )
                got = await report(b, "t1", ua, {a: ua})
                still = await b.get(ua)
    assert got["evict"] == []
    assert still.status_code == 200


async def test_a_recycled_view_keeps_its_draft_file(paths):
    toad, port = FakeToad(ready=True), free_port()
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=5000) as (
            b,
            views,
            app,
        ):
            async with served(app, port):
                ua = await open_hidden_view_that_has_its_first_paint(b, views, toad, a, table, port)
                draft = Path(toad.launched[0][2]["HAGE_TOAD_DRAFT"])
                draft.parent.mkdir(parents=True, exist_ok=True)
                draft.write_text("an unsent prompt")
                table[1] = (
                    f"{views.by_session[a].process.pid + 1} {views.by_session[a].process.pid} {views.by_session[a].process.pid} 400000 toad"
                )
                got = await report(b, "t1", None, {a: ua})
    assert got["evict"] == [{"view": key_of(ua), "reason": "recycled"}]
    assert draft.read_text() == "an unsent prompt"


QUIET_S = 0.0
# Well above 2 x LATENCY_FLOOR_MS, so a loaded test host cannot hide the slowdown.
SLOW_S = 1.0


async def open_parked_view(b, views, port: int, sid: str) -> str:
    """A view of session `sid` with its first paint, then parked: its socket is closed, and its
    Toad keeps running and is probed like any hidden view."""
    origin = f"http://127.0.0.1:{port}"
    ua = await open_tab(b, sid)
    async with websockets.connect(f"ws://127.0.0.1:{port}{ua}ws", origin=origin) as s:
        await s.recv()
        await wait_for(lambda: views.views[key_of(ua)].ready is not None)
    await wait_for(lambda: views.views[key_of(ua)].browser is None)
    return ua


@contextlib.asynccontextmanager
async def parked_views(paths: Paths, sessions: int):
    """A bridge over a fake Toad, with `sessions` sessions each opened and parked. Its clock is
    real time plus `toad.skew`, which each probe round moves on by PROBE_EVERY. Yields the Toad,
    the client, the views and the URL of each session's view, by session."""
    toad, port = FakeToad(ready=True), free_port()

    async def measure() -> str:
        return ""

    def clock() -> float:
        return time.monotonic() + toad.skew[0]

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sids = [await a_claude_session(paths) for _ in range(sessions)]
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=5000, clock=clock) as (
            b,
            views,
            app,
        ):
            async with served(app, port):
                urls = {sid: await open_parked_view(b, views, port, sid) for sid in sids}
                yield toad, b, views, urls


def port_of(views, url: str) -> int:
    return views.views[key_of(url)].served.port


def repaint(toad: FakeToad, views, urls: dict[str, str], seconds: dict[str, float]) -> None:
    """The view of each session repaints in `seconds[sid]` real seconds (QUIET_S if absent)."""
    for sid, url in urls.items():
        if key_of(url) in views.views:
            toad.repaint_for[port_of(views, url)] = seconds.get(sid, QUIET_S)


async def probe_round(
    b, toad: FakeToad, views, urls: dict[str, str], seconds: dict[str, float]
) -> dict:
    """One probe round: the clock moves on by PROBE_EVERY, and every hidden view is probed at
    once. The report after the last answer is returned, so it decides this round's recycles."""
    toad.skew[0] += PROBE_EVERY
    repaint(toad, views, urls, seconds)
    await wait_for(lambda: not views._tasks)
    probed = {key: view for key, view in views.views.items() if not view.spare}
    before = {key: toad.resizes.count(view.served.port) for key, view in probed.items()}
    await report(b, "t1", None, urls)

    def answered() -> bool:
        return toad.repainting == 0 and all(
            toad.resizes.count(view.served.port) - before[key] == 2 and view.probe.sent is None
            for key, view in probed.items()
            if key in views.views
        )

    await wait_for(answered, seconds=10.0)
    return await report(b, "t1", None, urls)


async def test_one_view_steadily_slower_than_the_others_is_recycled_and_only_it(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        sids = list(urls)
        got = [
            await probe_round(b, toad, views, urls, seconds={sids[2]: SLOW_S})
            for _ in range(PROBE_WINDOW)
        ]
        alive = set(views.views)
        cause = views.take_cause(sids[2])
    recycled = [e["view"] for g in got for e in g["evict"] if e["reason"] == "recycled"]
    assert recycled == [key_of(urls[sids[2]])]
    assert {key_of(urls[sid]) for sid in sids[:2]} <= alive
    assert cause["rule"] == "latency"
    assert cause["unit"] == "ms"
    assert cause["current"] >= SLOW_S * 1000
    assert cause["base"] < cause["current"] / RECYCLE_LATENCY
    assert cause["ratio"] > RECYCLE_LATENCY


async def test_a_load_spike_that_slows_every_hidden_view_in_the_same_rounds_recycles_none(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        for _ in range(PROBE_WINDOW):
            await probe_round(b, toad, views, urls, seconds={})
        got = [
            await probe_round(b, toad, views, urls, seconds=dict.fromkeys(urls, SLOW_S))
            for _ in range(4)
        ]
        alive = set(views.views)
    assert [r["evict"] for r in got] == [[], [], [], []]
    assert {key_of(url) for url in urls.values()} <= alive


async def test_a_view_the_spike_slows_more_than_the_others_is_not_recycled(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        for _ in range(PROBE_WINDOW):
            await probe_round(b, toad, views, urls, seconds={})
        x, y, z = list(urls)
        spike = {x: 1.0, y: 0.4, z: 0.4}
        got = [
            await probe_round(b, toad, views, urls, seconds=spike) for _ in range(PROBE_WINDOW + 1)
        ]
        alive = set(views.views)
    assert [r["evict"] for r in got] == [[]] * (PROBE_WINDOW + 1)
    assert {key_of(url) for url in urls.values()} <= alive


async def test_only_this_view_is_slow_three_times_its_own_quiet_latency_is_recycled(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        x, y, z = list(urls)
        quiet = dict.fromkeys(urls, 0.2)
        for _ in range(2):
            await probe_round(b, toad, views, urls, seconds=quiet)
        got = [
            await probe_round(b, toad, views, urls, seconds={x: 0.6, y: 0.2, z: 0.2})
            for _ in range(PROBE_WINDOW)
        ]
        alive = set(views.views)
    recycled = [e["view"] for g in got for e in g["evict"] if e["reason"] == "recycled"]
    assert recycled == [key_of(urls[x])]
    assert {key_of(urls[y]), key_of(urls[z])} <= alive


async def test_with_two_views_only_the_degraded_one_is_recycled(paths):
    async with parked_views(paths, 2) as (toad, b, views, urls):
        x, y = list(urls)
        quiet = dict.fromkeys(urls, 0.08)
        for _ in range(2):
            await probe_round(b, toad, views, urls, seconds=quiet)
        got = [
            await probe_round(b, toad, views, urls, seconds={x: 0.4, y: 0.08})
            for _ in range(PROBE_WINDOW)
        ]
        alive = set(views.views)
    recycled = [e["view"] for g in got for e in g["evict"] if e["reason"] == "recycled"]
    assert recycled == [key_of(urls[x])]
    assert key_of(urls[y]) in alive


async def test_after_a_lasting_rise_only_this_view_is_slow_three_times_its_quiet_latency_is_recycled(
    paths, monkeypatch
):
    monkeypatch.setattr(retention, "QUIET_ROUNDS", 4)
    async with parked_views(paths, 3) as (toad, b, views, urls):
        x, y, z = list(urls)
        await probe_round(b, toad, views, urls, seconds={})
        rise = dict.fromkeys(urls, 0.25)
        for _ in range(retention.QUIET_ROUNDS):
            await probe_round(b, toad, views, urls, seconds=rise)
        got = [
            await probe_round(b, toad, views, urls, seconds={x: 0.75, y: 0.25, z: 0.25})
            for _ in range(PROBE_WINDOW)
        ]
        alive = set(views.views)
    recycled = [e["view"] for g in got for e in g["evict"] if e["reason"] == "recycled"]
    assert recycled == [key_of(urls[x])]
    assert {key_of(urls[y]), key_of(urls[z])} <= alive


async def test_a_spike_that_moves_between_views_recycles_none(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        x, y, z = list(urls)
        everyone = dict.fromkeys(urls, SLOW_S)
        rounds = [{x: SLOW_S}, everyone, everyone, {y: SLOW_S, z: SLOW_S}]
        got = [await probe_round(b, toad, views, urls, seconds=s) for s in rounds]
        alive = set(views.views)
    assert [r["evict"] for r in got] == [[], [], [], []]
    assert {key_of(url) for url in urls.values()} <= alive


async def test_a_single_hidden_view_is_not_recycled_for_latency_with_a_spare(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    async with parked_views(paths, 1) as (toad, b, views, urls):
        await wait_for(lambda: views.spare is not None)
        [url] = urls.values()
        got = [
            await probe_round(b, toad, views, urls, seconds=dict.fromkeys(urls, SLOW_S))
            for _ in range(PROBE_WINDOW + 1)
        ]
        still = key_of(url) in views.views
    assert [r["evict"] for r in got] == [[]] * (PROBE_WINDOW + 1)
    assert still


async def test_a_repaint_probe_leaves_a_hidden_view_at_the_size_it_had(paths):
    toad, port = FakeToad(ready=True), free_port()
    table = []

    async def measure() -> str:
        return "\n".join(table)

    def last_resize() -> list:
        resizes = [m for m in toad.received if isinstance(m, str) and m.startswith('["resize"')]
        return json.loads(resizes[-1])

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(
            paths,
            toad,
            port=port,
            measure=measure,
            limit_mb=5000,
            clock=lambda: time.monotonic() + toad.skew[0],
        ) as (b, views, app):
            async with served(app, port):
                ua = await open_hidden_view_that_has_its_first_paint(b, views, toad, a, table, port)
                view = views.views[key_of(ua)]
                want = ["resize", {"width": view.size[0], "height": view.size[1]}]
                toad.repaint_for[view.served.port] = 0.01
                for _ in range(2):
                    toad.skew[0] += PROBE_EVERY
                    await report(b, "t1", None, {a: ua})
                    await wait_for(lambda: view.probe.sent is None)
                    await wait_for(lambda: last_resize() == want)
                    assert last_resize() == want


async def test_a_repaint_probe_keeps_the_size_the_browser_last_sent(paths):
    toad, port = FakeToad(ready=True), free_port()
    origin = f"http://127.0.0.1:{port}"
    table = []

    async def measure() -> str:
        return "\n".join(table)

    def resizes() -> list:
        return [json.loads(m) for m in toad.received if isinstance(m, str) and '"resize"' in m]

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(
            paths,
            toad,
            port=port,
            measure=measure,
            limit_mb=5000,
            clock=lambda: time.monotonic() + toad.skew[0],
        ) as (b, views, app):
            async with served(app, port):
                ua = await open_tab(b, a)
                pid = views.by_session[a].process.pid
                table += [
                    f"{pid} 1 {pid} 50000 toad acp --serve",
                    f"{pid + 1} {pid} {pid} 150000 toad",
                    f"{pid + 2} {pid + 1} {pid} 30000 python -m hage acp-proxy s",
                ]
                toad.app_pid = pid + 1
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{ua}ws?width=80&height=24", origin=origin
                ) as s:
                    await s.recv()
                    view = views.views[key_of(ua)]
                    await wait_for(lambda: view.app_pid == pid + 1)
                    await report(b, "t1", ua, {a: ua})
                    await s.send(json.dumps(["resize", {"width": 120, "height": 50}]))
                    await wait_for(lambda: len(resizes()) == 1)
                    toad.repaint_for[view.served.port] = 0.01
                    toad.skew[0] += PROBE_EVERY
                    await report(b, "t1", None, {a: ua})
                    await wait_for(lambda: len(resizes()) == 3 and view.probe.sent is None)
                    assert resizes()[-1] == ["resize", {"width": 120, "height": 50}]


async def test_a_parked_view_its_tab_still_holds_is_recycled_too(paths):
    toad, port = FakeToad(ready=True), free_port()
    origin = f"http://127.0.0.1:{port}"
    table = []

    async def measure() -> str:
        return "\n".join(table)

    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a = await a_claude_session(paths)
        async with bridge(paths, toad, port=port, measure=measure, limit_mb=5000) as (
            b,
            views,
            app,
        ):
            async with served(app, port):
                ua = await open_tab(b, a)
                pid = views.by_session[a].process.pid
                table += [
                    f"{pid} 1 {pid} 50000 toad acp --serve",
                    f"{pid + 1} {pid} {pid} 150000 toad",
                    f"{pid + 2} {pid + 1} {pid} 30000 python -m hage acp-proxy s",
                ]
                toad.app_pid = pid + 1
                async with websockets.connect(f"ws://127.0.0.1:{port}{ua}ws", origin=origin) as s:
                    await s.recv()
                    await wait_for(lambda: views.views[key_of(ua)].app_pid == pid + 1)
                    await report(b, "t1", ua, {a: ua})
                    await report(b, "t1", None, {a: ua})
                    table[1] = f"{pid + 1} {pid} {pid} 400000 toad"
                    got = await report(b, "t1", None, {a: ua})
                    assert got["evict"] == [{"view": key_of(ua), "reason": "recycled"}]


async def test_a_refilled_view_counts_toward_the_memory_limit_from_the_environment(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_PRESSURE_MB", "512")
    port = free_port()
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        first, second = [await a_claude_session(paths) for _ in range(2)]
        async with bridge(paths, FakeToad(), port=port) as (b, _, _):
            await open_tab(b, second)
            await open_tab(b, first)
        toad = FakeToad()

        async def big() -> str:
            return "".join(f"{s.pid} 1 {s.pid} 900000 toad acp --serve\n" for s in toad.servers)

        async with bridge(paths, toad, port=port, measure=big) as (b, views, _):
            await report(b, "t2", None, {}, size=(100, 30))
            await wait_for(lambda: views.refill_done)
    assert len(toad.launched) == 1


async def test_a_spare_counts_toward_the_owned_memory_of_the_bridge(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    toad = FakeToad()
    seen = {}

    async def measure() -> str:
        pid = seen["pid"]
        return f"{pid} 1 {pid} 5000 toad acp --serve\n"

    async with bridge(paths, toad, measure=measure) as (_, views, _):
        await views.start_spare()
        seen["pid"] = views.spare.served.process.pid
        usage, _ = await views._owned()
    assert usage[SPARE_SESSION].server == 5000 and usage[SPARE_SESSION].views == 1


ANSWER_LATE_S = 3.0


def view_socket(b, url: str):
    """A browser socket to a view of the bridge, as a tab's Toad frame opens it."""
    origin = str(b.base_url).rstrip("/")
    return websockets.connect(origin.replace("http", "ws", 1) + url + "ws", origin=origin)


async def start_round(
    b, toad: FakeToad, views, urls: dict[str, str], seconds: dict[str, float]
) -> None:
    """Starts a probe round as the next report does, and returns before any view answers."""
    toad.skew[0] += PROBE_EVERY
    repaint(toad, views, urls, seconds)
    await wait_for(lambda: not views._tasks)
    await report(b, "t1", None, urls)


async def test_a_probe_answer_after_the_timeout_gives_no_ratio_and_no_recycle(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        sids = list(urls)
        late = key_of(urls[sids[2]])
        for _ in range(PROBE_WINDOW - 1):
            await probe_round(b, toad, views, urls, seconds={sids[2]: SLOW_S})
        toad.skew[0] += PROBE_EVERY
        repaint(toad, views, urls, {sids[2]: SLOW_S})
        toad.repaint_for[port_of(views, urls[sids[2]])] = ANSWER_LATE_S
        await wait_for(lambda: not views._tasks)
        await report(b, "t1", None, urls)
        quick = [v for key, v in views.views.items() if key != late]
        await wait_for(lambda: all(v.probe.sent is None for v in quick))
        toad.skew[0] += PROBE_TIMEOUT + 1
        await wait_for(lambda: views.views[late].probe.sent is None, seconds=10.0)
        ratios = len(views.views[late].probe.ratios)
        got = await report(b, "t1", None, urls)
    assert ratios == PROBE_WINDOW - 1
    assert got["evict"] == []


async def test_a_view_attached_mid_round_does_not_hold_the_round_open(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        sids = list(urls)
        quick = [key_of(urls[sid]) for sid in sids[:2]]
        await start_round(b, toad, views, urls, seconds={sids[2]: SLOW_S})
        await wait_for(lambda: all(views.views[k].probe.sent is None for k in quick))
        async with view_socket(b, urls[sids[2]]):
            await wait_for(lambda: all(len(views.views[k].probe.ratios) == 1 for k in quick))


async def test_a_view_ended_mid_round_does_not_hold_the_round_open(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        sids = list(urls)
        quick = [key_of(urls[sid]) for sid in sids[:2]]
        await start_round(b, toad, views, urls, seconds={sids[2]: SLOW_S})
        await wait_for(lambda: all(views.views[k].probe.sent is None for k in quick))
        await b.post("/api/conversation/end", headers=TOKEN, json={"view": key_of(urls[sids[2]])})
        await wait_for(lambda: all(len(views.views[k].probe.ratios) == 1 for k in quick))


async def test_a_view_ended_after_its_answer_adds_no_sample_to_the_others_median(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        sids = list(urls)
        first, slow, ended = (key_of(urls[sid]) for sid in sids)
        await start_round(b, toad, views, urls, seconds={sids[1]: SLOW_S})
        await wait_for(lambda: views.views[ended].probe.sent is None)
        await b.post("/api/conversation/end", headers=TOKEN, json={"view": ended})
        await wait_for(lambda: views.views[slow].probe.sent is None)
        await wait_for(lambda: len(views.views[first].probe.ratios) == 1)
        base = views.views[first].probe.base
        latency = views.views[slow].probe.latency
    assert base == latency


async def test_a_view_a_tab_shows_again_starts_its_ratios_again(paths):
    async with parked_views(paths, 3) as (toad, b, views, urls):
        sids = list(urls)
        shown = key_of(urls[sids[2]])
        for _ in range(PROBE_WINDOW - 1):
            await probe_round(b, toad, views, urls, seconds={sids[2]: SLOW_S})
        await report(b, "t1", urls[sids[2]], urls)
        await report(b, "t1", None, urls)
        got = await probe_round(b, toad, views, urls, seconds={sids[2]: SLOW_S})
        ratios = len(views.views[shown].probe.ratios) if shown in views.views else None
    assert got["evict"] == []
    assert ratios == 1


async def test_a_view_whose_toad_cannot_be_reached_is_ended_and_its_server_stops(paths):
    toad = FakeToad()
    views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=0.2)
    view, _ = await views.open({"sessionId": "s_unreachable", "cwd": str(paths.home)})

    async def refuse(view, upstream_url) -> None:
        raise OSError("the Toad refused the socket")

    views._connect = refuse
    with pytest.raises(OSError):
        await views.attach(view, object(), "ws://127.0.0.1:1/ws", (80, 24))
    assert view.key not in views.views
    await wait_for(lambda: toad.servers[0].signals)
    assert toad.servers[0].signals == [signal.SIGTERM]
    await views.stop_all()


async def test_views_of_a_tab_that_is_gone_are_counted_with_no_report_left(paths, monkeypatch):
    monkeypatch.setattr(retention, "REPORT_STALE", 0.05)
    toad, port = FakeToad(), free_port()
    origin = f"http://127.0.0.1:{port}"
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        a, b2 = await a_claude_session(paths), await a_claude_session(paths)
        async with bridge(paths, toad, idle=0.2, port=port) as (b, views, app):
            async with served(app, port):
                await b.put("/api/settings", json={"convKeepViews": "1"}, headers=TOKEN)
                ua, ub = await open_tab(b, a), await open_tab(b, b2)
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}{ua}ws?width=80&height=24", origin=origin
                ) as sa:
                    await sa.recv()
                    async with websockets.connect(
                        f"ws://127.0.0.1:{port}{ub}ws?width=80&height=24", origin=origin
                    ) as sb:
                        await sb.recv()
                await wait_for(lambda: len(views.views) == 1)
                # ua was opened first and left first: the count ends it, not the socket closed first.
                gone, kept = await b.get(ua), await b.get(ub)
    assert gone.status_code == 404
    assert kept.status_code == 200


async def real_sleep(*, stubborn: bool = False, argv0: str | None = None):
    """A process in its own group, as a Toad server is: `argv0` names it as `toad acp --serve`."""
    if argv0:
        return await asyncio.create_subprocess_exec(
            "/bin/bash", "-c", f'exec -a "{argv0}" sleep 600', start_new_session=True
        )
    code = "import signal, time\n"
    if stubborn:
        code += "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    code += "print('ready', flush=True)\ntime.sleep(600)"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, start_new_session=True, stdout=asyncio.subprocess.PIPE
    )
    # A TERM sent before the child ignores it would end a stubborn one.
    await proc.stdout.readline()
    return proc


async def dead_pid() -> int:
    gone = await asyncio.create_subprocess_exec("true")
    await gone.wait()
    return gone.pid


async def recorded(proc, session: str = "s_orphan", web: int | None = None) -> Entry:
    """A record of `proc`, started by `web` (a `hage web` that no longer runs, by default)."""
    started = (await started_at([proc.pid]))[proc.pid]
    owner = web if web is not None else await dead_pid()
    return Entry(proc.pid, started, session, "toad acp --serve", owner)


async def end_process(proc) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    await proc.wait()


async def real_group(*, other: bool = False):
    """A Toad server's group whose Toad app ignores TERM, as one with a busy loop does."""
    member = "import signal, sys, time\n{ignore}print('ready', flush=True)\ntime.sleep(600)"
    members = [(member.format(ignore="signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"), ["toad"])]
    if other:
        members.append((member.format(ignore=""), []))
    code = (
        "import subprocess, sys, time\n"
        f"members = [subprocess.Popen([sys.executable, '-c', c, *a], stdout=subprocess.PIPE)"
        f" for c, a in {members!r}]\n"
        "for m in members:\n"
        "    m.stdout.readline()\n"
        "print(*(m.pid for m in members), flush=True)\n"
        "time.sleep(600)"
    )
    leader = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, start_new_session=True, stdout=asyncio.subprocess.PIPE
    )
    return leader, [int(pid) for pid in (await leader.stdout.readline()).split()]


async def end_group(leader, members: list[int]) -> None:
    for member in members:
        with contextlib.suppress(ProcessLookupError):
            if os.getpgid(member) == leader.pid:
                os.kill(member, signal.SIGKILL)
    if leader.returncode is None:
        leader.kill()
    await leader.wait()


def path_with_broken_ps(directory: Path, how: Literal["fails", "cut", "killed"]) -> str:
    real = subprocess.run(
        ["which", "ps"], capture_output=True, text=True, check=True
    ).stdout.strip()
    body = {
        "fails": "exit 1",
        "cut": f'{real} "$@" | head -n 2',
        # Lists only its caller, hage web, then fails, as a ps cut short does.
        "killed": f'{real} "$@" | awk -v me="$PPID" \'$1 == me\'; exit 1',
    }[how]
    (directory / "ps").write_text(f"#!/bin/sh\n{body}\n")
    (directory / "ps").chmod(0o755)
    return f"{directory}:{os.environ['PATH']}"


def records_file(paths) -> Path:
    return paths.home / "toad" / "servers.json"


async def test_the_start_times_of_running_and_ended_pids_name_only_the_running_ones():
    running = await real_sleep()
    try:
        assert list(await started_at([running.pid, await dead_pid()])) == [running.pid]
    finally:
        await end_process(running)


async def test_the_report_lists_each_recorded_server_and_whether_a_view_owns_it(paths):
    orphan = await real_sleep()
    try:
        gone = await dead_pid()
        write_records(records_file(paths), [await recorded(orphan, "s_gone", web=gone)])
        toad = FakeToad()
        views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=30)
        view, _ = await views.open({"sessionId": "s_kept", "cwd": str(paths.home)})
        got = await views.report("tab", None, [view.key])
        assert sorted(got["servers"], key=lambda s: s["session"]) == [
            {"pid": orphan.pid, "session": "s_gone", "web": gone, "owned": False},
            {"pid": toad.servers[0].pid, "session": "s_kept", "web": os.getpid(), "owned": True},
        ]
        assert alive(orphan.pid)
        await views.stop_all()
    finally:
        await end_process(orphan)


async def test_a_probe_tick_ends_a_toad_server_of_this_hage_web_that_has_no_record(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    stray = await real_sleep(argv0="toad acp --serve -p 9")
    try:
        toad = FakeToad()
        views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=30)
        view, _ = await views.open({"sessionId": "s_tick", "cwd": str(paths.home)})
        await views.report("tab", None, [view.key])
        await asyncio.wait_for(stray.wait(), 10)
        assert stray.returncode in (-signal.SIGTERM, -signal.SIGKILL)
        assert view.key in views.views
        await views.stop_all()
    finally:
        await end_process(stray)


async def test_a_closed_tab_counts_parked_views_in_lru_order_and_spares_the_attached_one(
    paths, monkeypatch
):
    monkeypatch.setattr(retention, "REPORT_STALE", 0.05)
    toad = FakeToad()
    views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=30)

    async def keep_one():
        return 1, float("inf")

    views._keep = keep_one
    a, _ = await views.open({"sessionId": "s_a", "cwd": str(paths.home)})
    b, _ = await views.open({"sessionId": "s_b", "cwd": str(paths.home)})
    c, _ = await views.open({"sessionId": "s_c", "cwd": str(paths.home)})
    for view in (a, b, c):
        view.seen = True
    a.browser = object()
    a.used = 0.0
    tab_b, tab_c = object(), object()
    b.browser = tab_b
    views.detach(b, tab_b)
    c.browser = tab_c
    views.detach(c, tab_c)
    await wait_for(lambda: b.key not in views.views)
    await asyncio.sleep(0.2)
    assert a.key in views.views and c.key in views.views
    await views.stop_all()


async def test_the_age_limit_runs_the_full_count_so_an_attached_view_past_it_ends(
    paths, monkeypatch
):
    monkeypatch.setattr(retention, "REPORT_STALE", 0.1)
    toad = FakeToad()
    views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=30)

    async def keep_five():
        return 5, 0.6

    views._keep = keep_five
    a, _ = await views.open({"sessionId": "s_a", "cwd": str(paths.home)})
    b, _ = await views.open({"sessionId": "s_b", "cwd": str(paths.home)})
    a.seen = b.seen = True
    a.browser = object()
    a.used = time.monotonic() - 10
    tab_b = object()
    b.browser = tab_b
    views.detach(b, tab_b)
    await asyncio.sleep(0.3)
    assert a.key in views.views
    await wait_for(lambda: a.key not in views.views, 5)
    await views.stop_all()


async def test_a_recorded_server_with_no_owner_is_ended_when_hage_web_starts(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    orphan = await real_sleep()
    try:
        write_records(records_file(paths), [await recorded(orphan)])
        views = Conversations(paths, toad=lambda: None, idle=30)
        views.warm()
        await asyncio.wait_for(orphan.wait(), 10)
        assert orphan.returncode == -signal.SIGTERM
        await wait_for(lambda: not read_records(records_file(paths)))
        await views.stop_all()
    finally:
        await end_process(orphan)


async def test_a_sweep_stopped_after_its_term_leaves_the_server_recorded_for_the_next_start(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    monkeypatch.setattr(servers, "STOP_WAIT", 1.0)
    stubborn = await real_sleep(stubborn=True)
    try:
        write_records(records_file(paths), [await recorded(stubborn)])
        first = Conversations(paths, toad=lambda: None, idle=30)
        first.warm()
        await asyncio.sleep(0.3)
        await first.stop_all()
        assert alive(stubborn.pid)
        assert list(read_records(records_file(paths))) == [stubborn.pid]
        second = Conversations(paths, toad=lambda: None, idle=30)
        second.warm()
        await asyncio.wait_for(stubborn.wait(), 10)
        assert stubborn.returncode == -signal.SIGKILL
        await wait_for(lambda: not read_records(records_file(paths)))
        await second.stop_all()
    finally:
        await end_process(stubborn)


async def test_a_recorded_server_whose_start_time_no_longer_matches_is_not_signalled(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    reused = await real_sleep()
    try:
        stale = Entry(
            reused.pid,
            "Thu Jan  1 00:00:00 1970",
            "s_reused",
            "toad acp --serve",
            await dead_pid(),
        )
        write_records(records_file(paths), [stale])
        views = Conversations(paths, toad=lambda: None, idle=30)
        views.warm()
        await wait_for(lambda: not read_records(records_file(paths)))
        await views.stop_all()
        assert alive(reused.pid)
        assert reused.returncode is None
    finally:
        await end_process(reused)


def group_launch(toad: FakeToad, groups: list):
    async def launch(argv, cwd, env, log_path):
        await toad.launch(argv, cwd, env, log_path)
        leader, members = await real_group()
        groups.append((leader, members))
        return ToadServer(leader)

    return launch


async def test_a_view_that_ends_after_its_server_leader_died_ends_the_rest_of_its_group(
    paths, monkeypatch
):
    monkeypatch.setattr(servers, "STOP_WAIT", 0.5)
    groups: list = []
    views = Conversations(
        paths, launch=group_launch(FakeToad(), groups), toad=lambda: ["toad"], idle=0.1
    )
    try:
        view, _ = await views.open({"sessionId": "s_view", "cwd": str(paths.home)})
        leader, [app] = groups[0]
        os.kill(leader.pid, signal.SIGKILL)
        await leader.wait()
        assert alive(app)
        await views.end(view.key)
        await wait_for(lambda: not alive(app), 10)
        await wait_for(lambda: not read_records(records_file(paths)))
    finally:
        await views.stop_all()
        for leader, members in groups:
            await end_group(leader, members)


async def test_stopping_hage_web_ends_a_member_of_a_server_group_that_ignores_term(
    paths, monkeypatch
):
    monkeypatch.setattr(servers, "STOP_WAIT", 0.5)
    groups: list = []
    views = Conversations(
        paths, launch=group_launch(FakeToad(), groups), toad=lambda: ["toad"], idle=30
    )
    try:
        await views.open({"sessionId": "s_stop", "cwd": str(paths.home)})
        leader, [app] = groups[0]
        await views.stop_all()
        assert leader.returncode == -signal.SIGTERM
        await wait_for(lambda: not alive(app), 10)
        assert not read_records(records_file(paths))
    finally:
        await views.stop_all()
        for leader, members in groups:
            await end_group(leader, members)


async def test_a_view_whose_server_has_no_recorded_start_time_still_ends_its_whole_group(
    paths, monkeypatch
):
    monkeypatch.setattr(servers, "STOP_WAIT", 0.5)
    groups: list = []
    views = Conversations(
        paths, launch=group_launch(FakeToad(), groups), toad=lambda: ["toad"], idle=0.1
    )
    try:
        view, _ = await views.open({"sessionId": "s_unrecorded", "cwd": str(paths.home)})
        leader, [app] = groups[0]
        records_file(paths).unlink()
        await views.end(view.key)
        await wait_for(lambda: leader.returncode is not None)
        assert leader.returncode == -signal.SIGTERM
        await wait_for(lambda: not alive(app), 10)
    finally:
        await views.stop_all()
        for leader, members in groups:
            await end_group(leader, members)


async def test_a_sweep_ends_the_group_of_a_recorded_server_whose_leader_is_gone_then_drops_it(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    monkeypatch.setattr(servers, "STOP_WAIT", 1.0)
    leader, members = await real_group()
    [app] = members
    try:
        entry = await recorded(leader)
        os.kill(leader.pid, signal.SIGKILL)
        await leader.wait()
        write_records(records_file(paths), [entry])
        first = Conversations(paths, toad=lambda: None, idle=30)
        first.warm()
        await asyncio.sleep(0.3)
        await first.stop_all()
        assert alive(app)
        assert list(read_records(records_file(paths))) == [leader.pid]
        second = Conversations(paths, toad=lambda: None, idle=30)
        second.warm()
        await wait_for(lambda: not alive(app), 10)
        await wait_for(lambda: not read_records(records_file(paths)))
        await second.stop_all()
    finally:
        await end_group(leader, members)


async def test_a_sweep_leaves_a_process_of_another_program_in_a_dead_servers_group(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    monkeypatch.setattr(servers, "STOP_WAIT", 0.5)
    leader, members = await real_group(other=True)
    app, other = members
    try:
        entry = await recorded(leader)
        os.kill(leader.pid, signal.SIGKILL)
        await leader.wait()
        write_records(records_file(paths), [entry])
        views = Conversations(paths, toad=lambda: None, idle=30)
        views.warm()
        await wait_for(lambda: views._sweep_task is not None and views._sweep_task.done(), 10)
        await views.stop_all()
        assert not alive(app)
        assert alive(other)
        assert os.getpgid(other) == leader.pid
        assert not read_records(records_file(paths))
    finally:
        await end_group(leader, members)


@pytest.mark.parametrize("how", ["fails", "cut", "killed"])
async def test_a_sweep_whose_process_read_fails_keeps_the_record_for_the_next_sweep(
    paths, monkeypatch, tmp_path, how
):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    monkeypatch.setattr(servers, "STOP_WAIT", 0.5)
    leader, members = await real_group()
    [app] = members
    try:
        entry = await recorded(leader)
        os.kill(leader.pid, signal.SIGKILL)
        await leader.wait()
        write_records(records_file(paths), [entry])
        with monkeypatch.context() as broken:
            broken.setenv("PATH", path_with_broken_ps(tmp_path, how))
            first = Conversations(paths, toad=lambda: None, idle=30)
            first.warm()
            await wait_for(lambda: first._sweep_task is not None and first._sweep_task.done(), 10)
            await first.stop_all()
        assert alive(app)
        assert list(read_records(records_file(paths))) == [leader.pid]
        second = Conversations(paths, toad=lambda: None, idle=30)
        second.warm()
        await wait_for(lambda: not alive(app), 10)
        await wait_for(lambda: not read_records(records_file(paths)))
        await second.stop_all()
    finally:
        await end_group(leader, members)


async def test_a_ps_read_that_fails_after_its_first_rows_measures_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", path_with_broken_ps(tmp_path, "killed"))
    assert await retention.process_table() is None


async def test_a_live_hage_web_of_the_same_home_keeps_its_servers(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    other_web = await real_sleep()
    server = await real_sleep()
    try:
        write_records(records_file(paths), [await recorded(server, "s_other", web=other_web.pid)])
        views = Conversations(paths, toad=lambda: None, idle=30)
        views.warm()
        await wait_for(lambda: views._sweep_task is not None and views._sweep_task.done())
        await views.stop_all()
        assert alive(server.pid)
        assert list(read_records(records_file(paths))) == [server.pid]
    finally:
        await end_process(server)
        await end_process(other_web)


async def test_a_bound_spare_takes_its_session_in_the_record_and_no_sweep_ends_it(
    paths, monkeypatch
):
    monkeypatch.setenv("HAGE_CONV_SPARE", "1")
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    toad = FakeToad()
    real = []

    async def launch(argv, cwd, env, log_path):
        server = await toad.launch(argv, cwd, env, log_path)
        # The spare's pid is a live process, so the sweep could judge its record.
        real.append(await real_sleep())
        server.pid = real[-1].pid
        return server

    views = Conversations(paths, launch=launch, toad=lambda: ["toad"], idle=30)
    try:
        views.warm()
        await wait_for(lambda: views.spare is not None)
        await views.open({"sessionId": "s_bound", "cwd": str(paths.home)})
        pid = real[0].pid
        assert read_records(records_file(paths))[pid].session == "s_bound"
        await views._sweep("probe")
        assert alive(pid) and real[0].returncode is None
    finally:
        await views.stop_all()
        for proc in real:
            await end_process(proc)


async def test_a_closed_tab_ends_the_view_left_longest_ago_whatever_order_its_sockets_close_in(
    paths, monkeypatch
):
    monkeypatch.setattr(retention, "REPORT_STALE", 0.05)
    toad = FakeToad()
    views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=30)

    async def keep_one():
        return 1, float("inf")

    views._keep = keep_one
    left_later, left_first = (
        await views.open({"sessionId": "s_later", "cwd": str(paths.home)}),
        await views.open({"sessionId": "s_first", "cwd": str(paths.home)}),
    )
    later, first = left_later[0], left_first[0]
    for view in (later, first):
        view.seen = True
    later.used, first.used = 2.0, 1.0
    tab_later, tab_first = object(), object()
    later.browser, first.browser = tab_later, tab_first
    # The tab closes its sockets in the opposite order to the one they were left in.
    views.detach(later, tab_later)
    views.detach(first, tab_first)
    await wait_for(lambda: first.key not in views.views)
    await asyncio.sleep(0.2)
    assert later.key in views.views
    await views.stop_all()


async def test_a_view_the_count_ends_is_logged_with_its_rank_and_how_long_it_was_detached(
    paths, caplog
):
    toad = FakeToad()
    views = Conversations(paths, launch=toad.launch, toad=lambda: ["toad"], idle=30)

    async def keep_one():
        return 1, float("inf")

    views._keep = keep_one
    old, new = (
        (await views.open({"sessionId": "s_old", "cwd": str(paths.home)}))[0],
        (await views.open({"sessionId": "s_new", "cwd": str(paths.home)}))[0],
    )
    old.seen = new.seen = True
    old.used, new.used = 1.0, 2.0
    tab = object()
    old.browser = tab
    views.detach(old, tab)
    caplog.set_level(logging.INFO, logger="hage.web")
    await views._enforce()
    assert old.key not in views.views
    line = next(r.getMessage() for r in caplog.records if "ending a view" in r.getMessage())
    assert "s_old" in line and "evicted-count" in line
    assert "rank (1, 1.0)" in line and "detached" in line
    await views.stop_all()


async def test_a_server_the_sweep_ends_is_written_to_the_web_log(paths, monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "1")
    orphan = await real_sleep()
    stream = io.StringIO()
    handler = web.setup_log(stream)
    try:
        write_records(records_file(paths), [await recorded(orphan, "s_logged")])
        views = Conversations(paths, toad=lambda: None, idle=30)
        views.warm()
        await asyncio.wait_for(orphan.wait(), 10)
        await wait_for(lambda: not read_records(records_file(paths)))
        await views.stop_all()
        assert f"pid {orphan.pid}" in stream.getvalue()
        assert "reason probe" not in stream.getvalue()
        assert "reason start" in stream.getvalue()
    finally:
        logging.getLogger("hage.web").removeHandler(handler)
        logging.getLogger("hage.web").setLevel(logging.NOTSET)
        await end_process(orphan)

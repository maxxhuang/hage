"""The page socket (#839): rpc calls, events and journal follows on one WebSocket per page."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading

import httpx2
import pytest
import websockets
from conftest import call
from fastapi import FastAPI, WebSocket
from test_conversation import free_port, served
from test_web import FakeHerdr, no_ttys, token_in

from hage import web
from hage.web.page_socket import CALLS_AT_ONCE, PageLink

WAIT = 5


@contextlib.asynccontextmanager
async def page(paths):
    """hage web on a real port: an HTTP client with the token, and a way to open its socket."""
    port = free_port()
    app = web.create_app(paths, token="s3cret", port=port, herdr=FakeHerdr(), ttys=no_ttys)
    async with served(app, port):
        async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{port}") as b:
            yield b, port


def socket_url(port: int) -> str:
    return f"ws://127.0.0.1:{port}/api/page/ws"


@contextlib.asynccontextmanager
async def page_socket(port: int, token: str = "s3cret", path: str = "/api/page/ws"):
    async with websockets.connect(
        f"ws://127.0.0.1:{port}{path}", origin=f"http://127.0.0.1:{port}"
    ) as s:
        await s.send(json.dumps({"token": token}))
        assert await recv(s) == {"ready": True}
        yield s


async def recv(s) -> dict:
    return json.loads(await asyncio.wait_for(s.recv(), WAIT))


async def replies(s, count: int) -> dict:
    """The next `count` call replies, by id."""
    got = {}
    while len(got) < count:
        said = await recv(s)
        got[said["id"]] = said
    return got


def as_socket_says(reply: httpx2.Response) -> dict:
    """What the socket must say for a POST /api/rpc reply."""
    if reply.status_code == 200:
        return reply.json()
    return {"status": reply.status_code, "body": reply.json()}


async def test_a_call_on_the_socket_gives_what_post_gives(paths, daemon):
    await call(paths, "task.new", {"name": "web-ui", "description": "the browser view"})
    asked = [
        {"method": "task.list"},
        # Not forwarded: the same 403 and detail.
        {"method": "daemon.stop"},
        # Refused by the daemon: its words, with a 502.
        {"method": "ask.pending", "params": {"sessionId": "nope"}},
        # An extension method that no extension serves.
        {"method": "ext.nobody.thing", "params": {}},
    ]
    async with page(paths) as (b, port):
        posted = [
            await b.post("/api/rpc", json=a, headers={"X-Hage-Token": "s3cret"}) for a in asked
        ]
        async with page_socket(port) as s:
            for n, a in enumerate(asked):
                await s.send(json.dumps({"id": n, **a}))
            got = await replies(s, len(asked))
    assert [r.status_code for r in posted] == [200, 403, 502, 502]
    for n, reply in enumerate(posted):
        assert got[n] == {"id": n, **as_socket_says(reply)}
    assert "web-ui" in json.dumps(got[0]["result"])


async def test_a_bad_call_on_the_socket_is_refused_and_the_socket_stays(paths, daemon):
    async with page(paths) as (_, port), page_socket(port) as s:
        await s.send(json.dumps({"id": "x", "params": {}}))
        refused = await recv(s)
        await s.send(json.dumps({"id": "y", "method": "task.list"}))
        good = await recv(s)
    assert refused["id"] == "x" and refused["status"] == 422
    assert good["id"] == "y" and "result" in good


async def test_a_socket_from_another_origin_is_refused(paths, daemon):
    async with page(paths) as (_, port):
        with pytest.raises(websockets.InvalidStatus):
            async with websockets.connect(socket_url(port), origin="http://evil.example"):
                pass
        with pytest.raises(websockets.InvalidStatus):
            async with websockets.connect(socket_url(port)):
                pass


@pytest.mark.parametrize("first", [{"token": "guess"}, {"id": 1, "method": "task.list"}, "hi"])
async def test_a_socket_with_a_wrong_or_missing_token_is_closed_unanswered(paths, daemon, first):
    async with page(paths) as (_, port):
        async with websockets.connect(socket_url(port), origin=f"http://127.0.0.1:{port}") as s:
            await s.send(json.dumps(first) if isinstance(first, dict) else first)
            with pytest.raises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(s.recv(), WAIT)
    assert closed.value.rcvd.code == 1008


async def test_events_come_on_the_socket(paths, daemon):
    async with page(paths) as (_, port), page_socket(port) as s:
        await s.send(json.dumps({"subscribe": "events"}))
        first = await recv(s)
    assert first == {"event": "extensions.ready", "data": None}


async def test_a_journal_follow_comes_on_the_socket_and_ends_with_the_seq(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
    await call(paths, "session.stop", {"sessionId": sid})
    async with page(paths) as (b, port):
        http = await b.get(
            f"/api/sessions/{sid}/journal?lastTurn=1", headers={"X-Hage-Token": "s3cret"}
        )
        async with page_socket(port) as s:
            await s.send(json.dumps({"follow": 7, "sessionId": sid, "lastTurn": True}))
            lines = []
            while not (lines and ("end" in lines[-1] or "error" in lines[-1])):
                said = await recv(s)
                assert said["follow"] == 7
                lines.append(said["line"])
            await s.send(json.dumps({"follow": 8, "sessionId": "s_nothere"}))
            refused = await recv(s)
    assert lines == [json.loads(x) for x in http.text.splitlines() if x]
    assert lines[-1]["end"]["ended"] is True
    assert refused["follow"] == 8 and refused["line"]["error"] == "daemon-error"


async def test_an_unfollow_ends_the_daemons_watch(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with page(paths) as (_, port), page_socket(port) as s:
        await s.send(json.dumps({"follow": "f1", "sessionId": sid}))
        await until(lambda: daemon.live[sid]._subscribers)
        await s.send(json.dumps({"unfollow": "f1"}))
        await until(lambda: not daemon.live[sid]._subscribers)


async def test_a_closed_socket_leaves_no_watch_in_the_daemon(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with page(paths) as (_, port):
        async with page_socket(port) as s:
            await s.send(json.dumps({"follow": 1, "sessionId": sid}))
            await s.send(json.dumps({"subscribe": "events"}))
            await recv(s)
            await until(lambda: daemon.live[sid]._subscribers)
        await until(lambda: not daemon.live[sid]._subscribers)


async def test_a_session_list_reads_the_settings_file_off_hage_webs_loop(
    paths, daemon, monkeypatch
):
    threads = []
    load = web.settings.load

    def recorded(file):
        threads.append(threading.get_ident())
        return load(file)

    monkeypatch.setattr(web.settings, "load", recorded)
    async with page(paths) as (b, port):
        posted = await b.post(
            "/api/rpc", json={"method": "session.list"}, headers={"X-Hage-Token": "s3cret"}
        )
        async with page_socket(port) as s:
            await s.send(json.dumps({"id": 1, "method": "session.list"}))
            said = await recv(s)
    assert posted.status_code == 200 and "result" in said
    assert len(threads) == 2 and threading.get_ident() not in threads


async def test_one_stop_ends_the_server_at_once_while_a_page_socket_is_open(paths, daemon, caplog):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    port = free_port()
    server, url = web.build_server(paths, port=port)
    logging.getLogger("uvicorn.error").addHandler(caplog.handler)
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    async with httpx2.AsyncClient(base_url=url) as b:
        token = token_in((await b.get("/")).text)
    try:
        async with page_socket(port, token) as s:
            await s.send(json.dumps({"follow": 1, "sessionId": sid}))
            await s.send(json.dumps({"subscribe": "events"}))
            await recv(s)
            server.should_exit = True
            await asyncio.wait_for(asyncio.shield(serving), 2)
            with pytest.raises(websockets.ConnectionClosed):
                while True:
                    await recv(s)
    finally:
        logging.getLogger("uvicorn.error").removeHandler(caplog.handler)
        server.should_exit = True
        await serving
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def until(check, seconds: float = WAIT) -> None:
    for _ in range(int(seconds / 0.01)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition did not come true")


class HeldCalls:
    """A forward whose calls wait until released; it counts those that run and those cancelled."""

    def __init__(self) -> None:
        self.running = 0
        self.most = 0
        self.cancelled = 0
        self.go = asyncio.Event()

    async def forward(self, method, params):
        self.running += 1
        self.most = max(self.most, self.running)
        try:
            await self.go.wait()
            return {"result": method}
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.running -= 1


async def nothing(*_):
    return
    yield


@contextlib.asynccontextmanager
async def link_served(forward):
    app = FastAPI()

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        link = PageLink(
            socket,
            token="s3cret",
            forward=forward,
            events=nothing,
            journal=nothing,
            stopping=asyncio.Event(),
        )
        await link.run()

    port = free_port()
    async with served(app, port):
        yield port


async def test_at_most_six_calls_of_one_socket_run_at_once(paths):
    held = HeldCalls()
    async with link_served(held.forward) as port, page_socket(port, path="/ws") as s:
        for n in range(10):
            await s.send(json.dumps({"id": n, "method": f"m{n}"}))
        await until(lambda: held.running == CALLS_AT_ONCE)
        await asyncio.sleep(0.2)
        assert held.running == CALLS_AT_ONCE
        held.go.set()
        got = await replies(s, 10)
    assert CALLS_AT_ONCE == 6 and held.most == 6
    assert got == {n: {"id": n, "result": f"m{n}"} for n in range(10)}


async def test_a_socket_close_cancels_its_calls_in_hage_web(paths):
    held = HeldCalls()
    async with link_served(held.forward) as port:
        async with page_socket(port, path="/ws") as s:
            for n in range(8):
                await s.send(json.dumps({"id": n, "method": "m"}))
            await until(lambda: held.running == CALLS_AT_ONCE)
        await until(lambda: held.running == 0)
    assert held.cancelled == CALLS_AT_ONCE

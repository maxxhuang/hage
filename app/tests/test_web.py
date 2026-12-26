"""The web bridge, driven through its ASGI app against a real daemon on a real socket."""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
import os
import re
import shlex
import socket
import sys
import threading

import httpx2
import pytest
from conftest import FAKE_TEMP_ROOT, FakeAdapter, call, running_daemon

from hage import toad, web
from hage.agents import form as agent_form
from hage.paths import Paths
from hage.web.terminal import HerdrError, Pane, Panes

PORT = 8765
ORIGIN = f"http://127.0.0.1:{PORT}"
TOKEN = {"X-Hage-Token": "s3cret"}


class FakeHerdr:
    def __init__(self, panes: dict[str, Pane] | None = None) -> None:
        self._panes = panes
        self.focused: list[str] = []
        self.opened: list[tuple[str, str]] = []
        self.made: list[tuple[str, str]] = []
        self.envs: list[dict | None] = []
        self.started: list[tuple[str, str, list[str]]] = []
        self.start_reply: dict | HerdrError = {"agent_session": {"kind": "id", "value": "seen-1"}}
        self.prompted: list[tuple[str, str]] = []
        self.waited: list[str] = []
        self.wait_error: HerdrError | None = None
        self.named: list[str] = []
        self.name_error: HerdrError | None = None
        self.order: list[str] = []
        self.prompt_error: HerdrError | None = None
        self.closed: list[str] = []

    async def panes(self):
        if self._panes is None:
            return None
        return Panes(self._panes, {p.pane_id: "idle" for p in self._panes.values()})

    async def focus(self, pane_id: str) -> dict:
        if self._panes is None:
            raise HerdrError("herdr is not running")
        self.focused.append(pane_id)
        return {"raised": True, "viewMoves": True, "herdrVersion": "0.9.3"}

    async def open(self, cwd: str, command: str, label: str, env=None) -> dict:
        if self._panes is None:
            raise HerdrError("herdr is not running")
        self.opened.append((cwd, command))
        self.envs.append(env)
        return {"pane": "w9:p1", "raised": True}

    async def new_pane(self, cwd: str, label: str, workspace_label: str, env=None) -> str:
        if self._panes is None:
            raise HerdrError("herdr is not running")
        self.made.append((cwd, workspace_label))
        self.envs.append(env)
        return "w9:p2"

    async def start_agent(self, pane_id: str, name: str, kind: str, argv: list[str]) -> dict:
        self.started.append((pane_id, kind, argv))
        if isinstance(self.start_reply, HerdrError):
            raise self.start_reply
        return self.start_reply

    async def prompt(self, pane_id: str, text: str) -> None:
        if self.prompt_error:
            raise self.prompt_error
        self.prompted.append((pane_id, text))
        self.order.append("prompt")

    async def wait_ready(self, pane_id: str) -> None:
        self.waited.append(pane_id)
        if self.wait_error:
            raise self.wait_error

    async def wait_for_session(self, pane_id: str) -> None:
        self.named.append(pane_id)
        self.order.append("named")
        if self.name_error:
            raise self.name_error

    async def close_pane(self, pane_id: str) -> None:
        self.closed.append(pane_id)


async def no_ttys(pids):
    return {}


class Browser(httpx2.AsyncClient):
    """A client of one hage web app, with the app's running pane starts."""

    def __init__(self, app, base_url: str):
        super().__init__(transport=httpx2.ASGITransport(app=app), base_url=base_url)
        self.pane_starts: set[asyncio.Task[None]] = app.state.pane_starts


@contextlib.asynccontextmanager
async def browser(paths: Paths, base_url: str = ORIGIN, herdr=None, ttys=no_ttys, toad=None):
    app = web.create_app(
        paths,
        token="s3cret",
        port=PORT,
        herdr=herdr or FakeHerdr(),
        ttys=ttys,
        find_toad=lambda: toad,
    )
    client = Browser(app, base_url)
    try:
        yield client
    finally:
        await client.aclose()


def token_in(page: str) -> str:
    return re.search(r'name="hage-token" content="([^"]+)"', page).group(1)


async def test_the_page_carries_a_token_that_reads_the_fleet(paths, daemon):
    await call(paths, "task.new", {"name": "web-ui", "description": "the browser view"})
    async with browser(paths) as b:
        page = await b.get("/")
        assert page.status_code == 200
        reply = await b.post(
            "/api/rpc",
            json={"method": "task.list"},
            headers={"X-Hage-Token": token_in(page.text)},
        )
    assert reply.status_code == 200
    assert [t["name"] for t in reply.json()["result"]["tasks"]] == ["web-ui"]


async def test_the_page_names_the_core_methods_open_to_page_halves(paths):
    routes = {"terminal.focus", "terminal.open", "terminal.watch", "session.journal"}
    assert web.PAGE_CORE - routes <= web.FORWARDED
    assert not {"session.prompt", "ask.answer", "settings.set"} & web.PAGE_CORE
    async with browser(paths) as b:
        page = (await b.get("/")).text
    assert f'data-page-core="{" ".join(sorted(web.PAGE_CORE))}"' in page


async def test_without_the_token_the_same_request_reads_nothing(paths, daemon):
    await call(paths, "task.new", {"name": "web-ui", "description": "the browser view"})
    request = {"method": "task.list"}
    async with browser(paths) as b:
        bare = await b.post("/api/rpc", json=request)
        forged = await b.post("/api/rpc", json=request, headers={"X-Hage-Token": "guess"})
        good = await b.post("/api/rpc", json=request, headers={"X-Hage-Token": "s3cret"})
    assert good.status_code == 200 and "web-ui" in good.text
    for refused in (bare, forged):
        assert refused.status_code == 403
        assert "web-ui" not in refused.text


async def test_a_foreign_host_gets_neither_the_token_nor_the_fleet(paths, daemon):
    await call(paths, "task.new", {"name": "web-ui", "description": "the browser view"})
    request = {"method": "task.list"}
    good = {"X-Hage-Token": "s3cret"}
    for origin in ("http://rebound.example:8765", "http://127.0.0.1:9999"):
        async with browser(paths, base_url=origin) as b:
            page = await b.get("/")
            reply = await b.post("/api/rpc", json=request, headers=good)
        assert page.status_code == 403 and "s3cret" not in page.text
        assert reply.status_code == 403 and "web-ui" not in reply.text
    async with browser(paths, base_url=f"http://localhost:{PORT}") as b:
        assert "web-ui" in (await b.post("/api/rpc", json=request, headers=good)).text


async def test_a_method_off_the_allow_list_never_reaches_the_daemon(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.setMode", "params": {"sessionId": sid, "mode": "plan"}},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 403


async def test_spawning_and_closing_a_session_are_forwarded(paths, daemon):
    parent = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    async with browser(paths) as b:

        async def rpc(method: str, **params) -> dict:
            reply = await b.post(
                "/api/rpc",
                json={"method": method, "params": params},
                headers={"X-Hage-Token": "s3cret"},
            )
            assert reply.status_code == 200, reply.text
            return reply.json()["result"]

        agents = await rpc("agent.list")
        assert [a["agent"] for a in agents["agents"]] == ["fake"]
        child = await rpc(
            "session.new",
            parent=parent["sessionId"],
            fork=False,
            agent="fake",
            description="From the page",
        )
        assert child["parentId"] == parent["sessionId"]
        await rpc("session.stop", sessionId=child["sessionId"])
        await rpc("session.forget", sessionId=child["sessionId"])
    assert [r["sessionId"] for r in (await call(paths, "session.list"))["sessions"]] == [
        parent["sessionId"]
    ]


async def test_driving_a_session_is_forwarded_and_no_request_waits_for_a_turn(
    paths, daemon, adapter
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    agent = adapter.created[-1]
    turn = agent.hold_turn()
    async with browser(paths) as b:

        async def rpc(method: str, **params) -> dict:
            reply = await asyncio.wait_for(
                b.post(
                    "/api/rpc",
                    json={"method": method, "params": params},
                    headers={"X-Hage-Token": "s3cret"},
                ),
                2,
            )
            assert reply.status_code == 200, reply.text
            return reply.json()["result"]

        sent = await rpc("session.prompt", sessionId=sid, text="go", wait=True)
        assert sent["sent"] == "started" and "stopReason" not in sent
        assert agent.prompts == ["go"]
        assert (await rpc("session.cancel", sessionId=sid))["notSent"] == []
        turn.set_result("cancelled")
        assert (await rpc("session.stop", sessionId=sid))["liveness"] == "exited-clean"


async def test_curating_tasks_is_forwarded_and_lands_in_the_daemon(paths, daemon):
    async with browser(paths) as b:
        rpc = {"headers": {"X-Hage-Token": "s3cret"}}
        made = await b.post(
            "/api/rpc",
            json={"method": "task.new", "params": {"description": "From the page"}},
            **rpc,
        )
        assert made.status_code == 200
        await b.post(
            "/api/rpc",
            json={"method": "task.rename", "params": {"task": "from-the-page", "name": "web"}},
            **rpc,
        )
    assert [t["name"] for t in (await call(paths, "task.list"))["tasks"]] == ["web"]


async def test_describing_a_session_is_forwarded_and_lands_in_the_daemon(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={
                "method": "session.describe",
                "params": {"sessionId": sid, "description": "From the page"},
            },
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 200
    (row,) = (await call(paths, "session.list"))["sessions"]
    assert row["description"] == "From the page"


async def test_a_sessions_subagents_are_forwarded(paths, daemon, adapter):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    adapter.subagent_list = [{"id": "a1", "state": "running"}]
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.subagents", "params": {"sessionId": sid}},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 200
    assert reply.json()["result"]["subagents"] == [{"id": "a1", "state": "running"}]


async def test_a_sessions_background_jobs_are_forwarded(paths, daemon, adapter):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    adapter.job_list = [{"id": "bq1", "state": "running"}]
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.backgroundJobs", "params": {"sessionId": sid}},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 200
    assert reply.json()["result"]["backgroundJobs"] == [{"id": "bq1", "state": "running"}]


async def test_a_sessions_skills_are_forwarded(paths, daemon, adapter):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    adapter.skill_list = [{"name": "tdd", "origin": "model"}]
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.skills", "params": {"sessionId": sid}},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 200
    assert reply.json()["result"]["skills"] == [{"name": "tdd", "origin": "model"}]


async def test_the_list_carries_subagents_only_when_the_tree_shows_them(paths, daemon, adapter):
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    adapter.subagent_list = [{"id": "a1", "state": "running"}]

    async def row(b) -> dict:
        reply = await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
        return reply.json()["result"]["sessions"][0]

    async with browser(paths) as b:
        default = await row(b)
        await b.put("/api/settings", json={"subagentsTree": "off"}, headers=TOKEN)
        off = await row(b)
        await b.put("/api/settings", json={"subagentsTree": "running"}, headers=TOKEN)
        on = await row(b)
    assert "subagents" not in off
    assert default["subagents"] == on["subagents"] == [{"id": "a1", "state": "running"}]


async def test_the_subagent_tree_settings_are_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        for bad in ({"subagentsTree": "on"}, {"subagentNodes": "fringe"}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        await b.put(
            "/api/settings", json={"subagentsTree": "all", "subagentNodes": "rail"}, headers=TOKEN
        )
        page = (await b.get("/")).text
    assert 'data-subagents-tree="all"' in page and 'data-subagent-nodes="rail"' in page


async def test_with_no_daemon_the_page_loads_and_says_so(paths):
    async with browser(paths) as b:
        page = await b.get("/")
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.list"},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert page.status_code == 200
    assert reply.status_code == 503
    assert reply.json()["error"] == "daemon-unreachable"


async def test_with_no_daemon_the_stopped_mark_is_read_off_the_loop(paths, monkeypatch):
    """The mark is a file read on each refused call, so it runs off the daemon loop (concern 30)."""
    loop_thread = threading.get_ident()
    ran_on: list[int] = []
    real_down = web._down

    def down(paths):
        ran_on.append(threading.get_ident())
        return real_down(paths)

    monkeypatch.setattr(web, "_down", down)
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "session.list"},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 503
    assert ran_on and loop_thread not in ran_on


async def test_a_daemon_error_comes_back_as_the_daemons_words(paths, daemon):
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={"method": "ask.pending", "params": {"sessionId": "nope"}},
            headers={"X-Hage-Token": "s3cret"},
        )
    assert reply.status_code == 502
    assert reply.json()["error"] == "daemon-error"
    assert "no session matches 'nope'" in reply.json()["message"]


async def test_a_taken_session_name_comes_back_with_its_holder(paths, daemon):
    made = [await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}) for _ in range(2)]
    await call(paths, "session.name", {"sessionId": made[0]["sessionId"], "name": "docs"})
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            json={
                "method": "session.name",
                "params": {"sessionId": made[1]["sessionId"], "name": "docs"},
            },
            headers={"X-Hage-Token": "s3cret"},
        )
    assert (reply.json()["code"], reply.json()["data"]) == (
        -32011,
        {"holder": made[0]["sessionId"]},
    )


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_the_served_bridge_binds_loopback_and_carries_the_token(paths, daemon):
    await call(paths, "task.new", {"name": "web-ui", "description": "the browser view"})
    port = free_port()
    server, url = web.build_server(paths, port=port)
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        bound = {sock.getsockname()[0] for s in server.servers for sock in s.sockets}
        assert bound == {"127.0.0.1"}
        async with httpx2.AsyncClient(base_url=url) as b:
            page = await b.get("/")
            reply = await b.post(
                "/api/rpc",
                json={"method": "task.list"},
                headers={"X-Hage-Token": token_in(page.text)},
            )
        assert "web-ui" in reply.text
    finally:
        server.should_exit = True
        await serving


async def test_the_legend_lists_every_registered_agent(paths):
    from conftest import every_adapter

    async with browser(paths) as b:
        page = (await b.get("/")).text
        script = (await b.get("/static/fleet.js")).text
    assert f'data-agents="{" ".join(every_adapter())}"' in page
    forms = json.loads(html.unescape(re.search(r'data-agent-forms="([^"]*)"', page).group(1)))
    assert [f["agent"] for f in forms] == list(every_adapter())
    assert next(f for f in forms if f["agent"] == "pi")["icon"] == "/ext/pi/icon.svg"
    assert '["claude", "omp", "pi"]' not in script


async def test_the_page_loads_its_script_and_forbids_inline_script(paths):
    async with browser(paths) as b:
        page = await b.get("/")
        script = await b.get("/static/fleet.js")
    assert script.status_code == 200 and "X-Hage-Token" in script.text
    assert "script-src 'self'" in page.headers["content-security-policy"]


async def test_the_page_and_its_files_are_revalidated_so_an_update_is_never_stale(paths):
    async with browser(paths) as b:
        for path in ("/", "/static/fleet.js", "/static/style.css"):
            assert (await b.get(path)).headers["cache-control"] == "no-cache"


async def a_claude_session(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "claude", "cwd": "/tmp"}))["sessionId"]


async def test_each_row_says_what_terminal_it_has(paths):
    herdr = FakeHerdr({"agent-1": Pane("w1:p2", "w1", "/tmp")})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        await a_claude_session(paths)
        async with browser(paths, herdr=herdr) as b:
            listed = (
                await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
            ).json()
    (row,) = listed["result"]["sessions"]
    assert listed["result"]["herdr"] is True
    assert row["terminal"]["pane"] == "w1:p2"
    assert row["terminal"]["resume"]["command"] == (
        "cd /tmp && claude --resume agent-1 --permission-mode bypassPermissions"
    )
    assert "hage drives" in row["terminal"]["resume"]["warning"]


async def test_without_herdr_the_rows_carry_no_pane_and_still_a_command(paths):
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        await a_claude_session(paths)
        async with browser(paths, herdr=FakeHerdr(None)) as b:
            listed = (
                await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
            ).json()
    (row,) = listed["result"]["sessions"]
    assert listed["result"]["herdr"] is False
    assert row["terminal"]["pane"] is None
    assert row["terminal"]["resume"]["command"].startswith("cd /tmp && claude --resume agent-1")


async def test_focus_jumps_herdr_to_the_sessions_own_pane(paths):
    herdr = FakeHerdr({"agent-1": Pane("w1:p2", "w1", "/tmp")})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr) as b:
            reply = await b.post("/api/focus", json={"sessionId": sid}, headers=TOKEN)
    assert reply.status_code == 200
    assert reply.json()["result"] == {
        "pane": "w1:p2",
        "raised": True,
        "viewMoves": True,
        "herdrVersion": "0.9.3",
    }
    assert herdr.focused == ["w1:p2"]


async def test_the_temp_cwd_switch_is_forwarded_and_focus_still_finds_a_hidden_row(paths):
    herdr = FakeHerdr({"agent-1": Pane("w1:p2", "w1", "/tmp")})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = (await call(paths, "session.new", {"agent": "claude", "cwd": f"{FAKE_TEMP_ROOT}/x"}))[
            "sessionId"
        ]
        async with browser(paths, herdr=herdr) as b:
            hidden = await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
            shown = await b.post(
                "/api/rpc",
                headers=TOKEN,
                json={"method": "session.list", "params": {"tempCwd": "show"}},
            )
            focus = await b.post("/api/focus", json={"sessionId": sid}, headers=TOKEN)
    assert hidden.json()["result"]["sessions"] == []
    assert hidden.json()["result"]["hiddenTempCwd"] == 1
    assert [r["tempCwd"] for r in shown.json()["result"]["sessions"]] == [True]
    assert focus.status_code == 200


async def test_a_session_in_no_pane_cannot_be_focused(paths):
    herdr = FakeHerdr({"someone-else": Pane("w1:p2", "w1", "/tmp")})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr) as b:
            reply = await b.post("/api/focus", json={"sessionId": sid}, headers=TOKEN)
    assert reply.status_code == 409
    assert herdr.focused == []


async def test_open_types_only_the_command_the_bridge_computed(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        async with browser(paths, herdr=herdr) as b:
            reply = await b.post(
                "/api/open", headers=TOKEN, json={"sessionId": sid, "command": "rm -rf ~"}
            )
    assert reply.status_code == 200
    assert herdr.opened == [
        ("/tmp", "cd /tmp && claude --resume agent-1 --permission-mode bypassPermissions")
    ]


async def test_open_gives_the_panes_shell_the_session_id_and_this_home(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        async with browser(paths, herdr=herdr) as b:
            await b.post("/api/open", headers=TOKEN, json={"sessionId": sid})
    assert herdr.envs == [{"HAGE_SESSION_ID": sid, "HAGE_HOME": str(paths.home)}]


async def test_open_is_refused_while_a_process_runs_the_conversation(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr) as b:
            reply = await b.post("/api/open", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 409
    assert "Take over, Move to Herdr or Fork into hage" in reply.json()["message"]
    assert herdr.opened == []


async def test_without_herdr_open_is_refused_in_herdrs_words(paths):
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        async with browser(paths, herdr=FakeHerdr(None)) as b:
            reply = await b.post("/api/open", json={"sessionId": sid}, headers=TOKEN)
    assert reply.status_code == 409
    assert "herdr is not running" in reply.json()["message"]


async def test_watch_opens_hage_watch_in_herdr_for_a_session_hage_drives(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr) as b:
            reply = await b.post(
                "/api/watch", headers=TOKEN, json={"sessionId": sid, "command": "rm -rf ~"}
            )
    assert reply.json()["result"] == {
        "pane": "w9:p1",
        "raised": True,
        "view": "watch",
        "toadMissing": True,
    }
    [(cwd, command)] = herdr.opened
    assert cwd == "/tmp"
    assert command.endswith(f"-m hage --home {paths.home} watch {sid}")


async def test_watch_opens_toad_through_the_proxy_with_hages_own_toad_config(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr, toad=["/bin/toad"]) as b:
            reply = await b.post("/api/watch", headers=TOKEN, json={"sessionId": sid})
    assert reply.json()["result"]["view"] == "toad"
    assert reply.json()["result"]["toadMissing"] is False
    [(cwd, command)] = herdr.opened
    argv = shlex.split(command)
    config = paths.home / "toad/config"
    assert argv[0] == "env" and f"XDG_CONFIG_HOME={config}" in argv
    assert f"XDG_DATA_HOME={paths.home / 'toad/sessions' / sid}" in argv, "its own prompt history"
    assert f"PYTHONPATH={toad.PATCH}" in argv, "the same patched Toad as the web tab"
    assert argv[argv.index("/bin/toad") :] == [
        "/bin/toad",
        "acp",
        shlex.join([sys.executable, "-m", "hage", "--home", str(paths.home), "acp-proxy", sid]),
        "/tmp",
    ]
    assert json.loads((config / "toad/toad.json").read_text()) == {
        "sidebar": {"hide": True},
        "ui": {"column": False, "sessions-bar": "never"},
        "diff": {"wrap": "wrap"},
        "tools": {"expand": "never"},
    }


async def test_terminal_view_hage_watch_opens_hage_watch_even_with_toad(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr, toad=["/bin/toad"]) as b:
            await b.put("/api/settings", headers=TOKEN, json={"terminalView": "watch"})
            reply = await b.post("/api/watch", headers=TOKEN, json={"sessionId": sid})
    assert reply.json()["result"]["view"] == "watch"
    assert reply.json()["result"]["toadMissing"] is False
    [(_, command)] = herdr.opened
    assert command.endswith(f"watch {sid}")


async def test_watch_is_refused_for_a_session_hage_does_not_drive(paths):
    herdr = FakeHerdr({})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        async with browser(paths, herdr=herdr) as b:
            reply = await b.post("/api/watch", headers=TOKEN, json={"sessionId": sid})
    assert reply.status_code == 409
    assert "hage does not drive" in reply.json()["message"]
    assert herdr.opened == []


def ndjson(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line]


def journal_kinds(lines: list[dict]) -> list[str]:
    return [x["update"]["sessionUpdate"] for x in lines if "update" in x]


async def test_the_journal_stream_needs_the_token(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with browser(paths) as b:
        reply = await b.get(f"/api/sessions/{sid}/journal")
    assert reply.status_code == 403


async def test_the_journal_stream_replays_from_the_cursor_and_ends_with_the_seq(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
    await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
    await call(paths, "session.stop", {"sessionId": sid})
    async with browser(paths) as b:
        latest = await b.get(f"/api/sessions/{sid}/journal?lastTurn=1", headers=TOKEN)
        *turn, end = ndjson(latest.text)
        cursor = turn[0]["seq"]
        after = ndjson(
            (await b.get(f"/api/sessions/{sid}/journal?since={cursor}", headers=TOKEN)).text
        )

    assert latest.headers["content-type"].startswith("application/x-ndjson")
    assert journal_kinds(turn) == ["turn_started", "agent_message_chunk", "turn_ended"]
    assert turn[0]["update"]["prompt"] == "two"
    assert end == {
        "end": {
            "sessionId": sid,
            "ended": True,
            "seq": turn[-1]["seq"],
            "fromCompaction": False,
            "trimmed": False,
        }
    }
    assert journal_kinds(after) == ["agent_message_chunk", "turn_ended"]


async def test_the_journal_stream_ends_with_the_daemons_words_when_it_refuses(paths, daemon):
    async with browser(paths) as b:
        reply = await b.get("/api/sessions/s_nothere/journal", headers=TOKEN)
    [said] = ndjson(reply.text)
    assert said["error"] == "daemon-error" and "s_nothere" in said["message"]


async def test_recent_text_needs_the_token(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with browser(paths) as b:
        reply = await b.get(f"/api/sessions/{sid}/recent")
    assert reply.status_code == 403


async def test_recent_text_of_a_live_session_is_its_last_reply_read_once(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    await call(paths, "session.prompt", {"sessionId": sid, "text": "one"})
    await call(paths, "session.prompt", {"sessionId": sid, "text": "two"})
    async with browser(paths) as b:
        reply = await asyncio.wait_for(b.get(f"/api/sessions/{sid}/recent", headers=TOKEN), 5)
    assert reply.json()["result"]["recent"] == {
        "text": "echo:two",
        "cut": False,
        "prompt": "two",
        "working": False,
    }


async def test_recent_text_comes_with_the_colours_of_the_toad_theme_in_use(paths, daemon):
    config = toad.config_file(paths)
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"ui": {"theme": "nord"}}))
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with browser(paths) as b:
        reply = await b.get(f"/api/sessions/{sid}/recent", headers=TOKEN)
    colours = reply.json()["result"]["toad"]
    assert (colours["bg"], colours["fg"]) == ("#2e3440", "#d8dee9")


async def test_recent_text_comes_with_the_token_classes_of_its_fences(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    await call(paths, "session.prompt", {"sessionId": sid, "text": "\n```python\nreturn 1\n```"})
    async with browser(paths) as b:
        reply = await asyncio.wait_for(b.get(f"/api/sessions/{sid}/recent", headers=TOKEN), 5)
    assert reply.json()["result"]["fences"] == [
        {"code": "return 1", "spans": [[0, 6, "k", ""], [7, 8, "m", ""]]}
    ]


async def test_recent_text_is_bounded_however_long_the_reply(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    await call(paths, "session.prompt", {"sessionId": sid, "text": "x" * 50_000})
    async with browser(paths) as b:
        reply = await b.get(f"/api/sessions/{sid}/recent", headers=TOKEN)
    got = reply.json()["result"]["recent"]
    assert got["cut"] is True and len(got["text"]) == 4000
    assert len(reply.content) < 6000


async def test_recent_text_of_a_session_with_no_reply_is_none(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    async with browser(paths) as b:
        reply = await b.get(f"/api/sessions/{sid}/recent", headers=TOKEN)
    assert reply.json()["result"]["recent"] is None


async def test_recent_text_refused_by_the_daemon_says_why(paths, daemon):
    async with browser(paths) as b:
        reply = await b.get("/api/sessions/s_nothere/recent", headers=TOKEN)
    assert reply.status_code == 502 and "s_nothere" in reply.json()["message"]


async def test_the_journal_stream_follows_a_live_session_until_it_stops(paths, daemon):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    port = free_port()
    server, url = web.build_server(paths, port=port)
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        async with httpx2.AsyncClient(base_url=url) as b:
            token = token_in((await b.get("/")).text)
            async with b.stream(
                "GET", f"/api/sessions/{sid}/journal?lastTurn=1", headers={"X-Hage-Token": token}
            ) as stream:
                lines = stream.aiter_lines()
                await call(paths, "session.prompt", {"sessionId": sid, "text": "live"})
                first = json.loads(await asyncio.wait_for(anext(lines), 2))
                await call(paths, "session.stop", {"sessionId": sid})
                rest = [json.loads(x) async for x in lines if x]
    finally:
        server.should_exit = True
        await serving

    assert first["update"] == first["update"] | {"sessionUpdate": "turn_started", "prompt": "live"}
    assert rest[-1]["end"]["ended"] is True


async def test_one_stop_ends_the_server_at_once_while_a_journal_stream_is_open(
    paths, daemon, caplog
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    server, url = web.build_server(paths, port=free_port())
    logging.getLogger("uvicorn.error").addHandler(caplog.handler)
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    async with httpx2.AsyncClient(base_url=url) as b:
        token = token_in((await b.get("/")).text)
        async with b.stream(
            "GET", f"/api/sessions/{sid}/journal", headers={"X-Hage-Token": token}
        ) as stream:
            lines = stream.aiter_lines()
            await call(paths, "session.prompt", {"sessionId": sid, "text": "live"})
            await asyncio.wait_for(anext(lines), 2)
            server.should_exit = True
            await asyncio.wait_for(asyncio.shield(serving), 1)
            rest = [x async for x in lines]
    logging.getLogger("uvicorn.error").removeHandler(caplog.handler)
    assert all(json.loads(x).get("error") is None for x in rest if x)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_a_browser_that_leaves_the_journal_stream_leaves_no_watch_in_the_daemon(
    paths, daemon
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    port = free_port()
    server, url = web.build_server(paths, port=port)
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        async with httpx2.AsyncClient(base_url=url) as b:
            token = token_in((await b.get("/")).text)
            async with b.stream(
                "GET", f"/api/sessions/{sid}/journal", headers={"X-Hage-Token": token}
            ):
                for _ in range(200):
                    if daemon.live[sid]._subscribers:
                        break
                    await asyncio.sleep(0.01)
                assert daemon.live[sid]._subscribers
        for _ in range(200):
            if not daemon.live[sid]._subscribers:
                break
            await asyncio.sleep(0.01)
    finally:
        server.should_exit = True
        await serving
    assert not daemon.live[sid]._subscribers


async def test_focus_and_open_need_the_token(paths):
    herdr = FakeHerdr({"agent-1": Pane("w1:p2", "w1", "/tmp")})
    async with running_daemon(paths, FakeAdapter(), adapters={"claude": FakeAdapter()}):
        sid = await a_claude_session(paths)
        async with browser(paths, herdr=herdr) as b:
            for route in ("/api/focus", "/api/open", "/api/watch"):
                reply = await b.post(
                    route, json={"sessionId": sid}, headers={"X-Hage-Token": "guess"}
                )
                assert reply.status_code == 403
    assert herdr.focused == [] and herdr.opened == []


async def test_every_supported_agent_has_its_own_icon_served(paths, daemon):
    from conftest import every_adapter

    from hage.agents import registry

    _, exts = registry(paths)
    async with browser(paths) as b:
        for agent in every_adapter():
            icon = await b.get(agent_form(agent, every_adapter()[agent], exts.get(agent))["icon"])
            assert icon.status_code == 200, (
                f"no icon for {agent}: follow docs/agents/adding-a-coding-agent.md, step 7"
            )
            assert icon.headers["content-type"].startswith("image/svg+xml")
            assert "<script" not in icon.text.lower()


COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\(")


def css_blocks(css: str) -> list[tuple[str, list[tuple[str, str]]]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    blocks = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        decls = [d.split(":", 1) for d in body.split(";") if ":" in d]
        blocks.append((selector.strip(), [(p.strip(), v.strip()) for p, v in decls]))
    return blocks


async def test_every_colour_is_a_token_the_dark_theme_redefines(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
    blocks = css_blocks(css)
    literal = [
        (sel, prop)
        for sel, decls in blocks
        for prop, value in decls
        if COLOUR.search(value) and not prop.startswith("--")
    ]
    assert literal == [], "a colour outside a token stays the same in the dark theme"
    light = {p for sel, decls in blocks if sel == ":root" for p, v in decls if COLOUR.search(v)}
    dark = {p for sel, decls in blocks if sel == ':root[data-theme="dark"]' for p, _ in decls}
    assert light and light <= dark, f"the dark theme leaves these light: {sorted(light - dark)}"


async def test_no_layout_hides_a_needs_you_heading(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
    hidden = [
        sel for sel, decls in css_blocks(css) if "needs" in sel and ("display", "none") in decls
    ]
    assert hidden == [], "the headings of Needs you follow one rule in every layout"


async def test_the_narrow_session_sheet_stops_at_the_assistant_rail(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
    [sheet] = [dict(decls) for sel, decls in css_blocks(css) if sel == ".ctx:not(.ctx-inline)"]
    assert sheet.get("right") == "var(--xside-w,0px)", (
        "the sheet stops at the rail, so its controls stay clickable"
    )
    assert sheet.get("max-width") == "none", (
        "the base max-width cap leaves a 16 px gap between the narrow sheet and the rail"
    )


PANES_DOCKED = ':root[data-layout="panes"] .ctx-docked'
PANES_WIDE = ':root[data-layout="panes"] .ctx-docked.panel-wide'


def panes_inspector_blocks(css: str, selector: str) -> list[dict[str, str]]:
    return [dict(decls) for sel, decls in css_blocks(css) if sel == selector]


async def test_three_panes_keeps_the_list_320_px_beside_the_rail(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
    root, below_1100 = panes_inspector_blocks(css, ':root[data-layout="panes"]')
    assert "var(--xside-w,0px)" in root.get("--panel-space", ""), (
        "the panel space subtracts the rail, so the list keeps 320 px beside it"
    )
    assert root.get("--panel-space", "").startswith("calc(100% -"), (
        "the panel space is the layout width, which leaves out a classic scrollbar"
    )
    assert root.get("--panes-list") == "320px" and root.get("--panes-panel") == "320px", (
        "the list's 320 px and the inspector's 320 px floor are set here"
    )
    assert below_1100.get("--panes-panel") == "240px", (
        "below 1100 px the inspector's floor is 240 px, so the list keeps room beside it"
    )
    assert root.get("--panel-room") == "calc(var(--panel-space) - var(--panes-list))", (
        "the panel room is the space less the list's 320 px"
    )
    for name, selector in (("docked", PANES_DOCKED), ("wide", PANES_WIDE)):
        [base, *_] = panes_inspector_blocks(css, selector)
        assert (
            "max(var(--panes-panel)," in base["width"] and "var(--panel-space)" in base["width"]
        ), (
            f"the {name} inspector keeps a 320 px floor, and never runs past the sidebar and the rail"
        )


def test_no_layout_sheet_is_sized_by_100vw():
    """100vw counts a classic scrollbar, so a box sized by it runs under the bar (#1196). The
    glass bleeds stay: they reach past `#root`, which clips them at its own edge."""
    from pathlib import Path

    pkg = Path(web.__file__).parent.parent
    sheets = sorted(
        path
        for pattern in (
            "web/static/**/*.css",
            "extensions/*/page*.css",
            "extensions/*/page/**/*.css",
        )
        for path in pkg.glob(pattern)
    )
    # The card's containing block is its shrink-to-fit popover, so 100% would not reach the viewport.
    exempt = {"extensions/agent-messages/page.css": "max-width:calc(100vw - 16px)"}
    assert sheets, "no layout sheets found: the glob is wrong"
    offenders = []
    for sheet in sheets:
        name = sheet.relative_to(pkg).as_posix()
        css = re.sub(r"inset:(?:0|100%) -100vw", "", sheet.read_text())
        if name in exempt:
            css = css.replace(exempt[name], "")
        if "100vw" in css:
            offenders.append(name)
    assert not offenders, f"sized by 100vw, use 100% (#1196): {offenders}"


async def test_the_narrow_three_panes_inspector_is_a_sheet_across_the_rail(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
    for name, selector in (("docked", PANES_DOCKED), ("wide", PANES_WIDE)):
        blocks = panes_inspector_blocks(css, selector)
        assert len(blocks) == 2 and blocks[-1].get("width") == "auto", (
            f"at 900 px or less the {name} inspector is a sheet with width:auto, so it spans to the rail"
        )


async def test_three_panes_list_stops_at_the_panel_and_the_rail(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
    roots = panes_inspector_blocks(css, ':root[data-layout="panes"] #root')
    assert roots[0].get("margin-right") == "calc(var(--ctx-room,0px) + var(--xside-w,0px))", (
        "the list's right margin takes the panel and the rail, so its rows never run under either"
    )
    assert roots[-1].get("margin-right") == "var(--xside-w,0px)", (
        "at 900 px or less the panel is a sheet, so the list stops at the rail only"
    )


async def test_the_panel_header_fits_a_320_px_panel(paths):
    async with browser(paths) as b:
        css = (await b.get("/static/style.css")).text
        conv = (await b.get("/static/conversation.css")).text
    [tabs] = [dict(decls) for sel, decls in css_blocks(conv) if sel == ".ctx .bar .ctabs"]
    assert tabs.get("flex") != "none" and tabs.get("flex-wrap") == "wrap", (
        "the tab strip shrinks and wraps, so locate and the close button stay on the bar"
    )
    [head] = [dict(decls) for sel, decls in css_blocks(css) if sel == ".ctx .ch"]
    assert head.get("flex-wrap") == "wrap", (
        "the conversation head wraps, so Full history stays under the rail"
    )


DEFAULT_SETTINGS = {
    "layout": "glass",
    "placement": "anchored",
    "highlight": "slate",
    "theme": "light",
    "activityHalo": "5",
    "waitsBar": "badge",
    "hover": "panel",
    "tempDirs": "hide",
    "historyStyle": "list",
    "lineage": "stack",
    "fleetLines": "show",
    "subagentsTree": "recent",
    "subagentNodes": "rail",
    "skillsTree": "all",
    "skillNodes": "rail",
    "spawnForm": "popover",
    "runIn": "hage",
    "promptPlace": "panel",
    "convPrompt": "hide",
    "sendKey": "enter",
    "terminalView": "toad",
    "toadCloseKey": "auto",
    "glowRunning": "lime",
    "glowDecision": "sky",
    "glowError": "ember",
    "glowAction": "lavender",
    "glowOffer": "gold",
    "glowResult": "silver",
    "glowJob": "mint",
    "textLength": "80",
    "convWidth": "980",
    "convHeight": "640",
    "convFontSize": "16",
    "convKeepViews": "5",
    "convKeepMinutes": "",
    "convMemoryMb": "",
}


async def test_with_no_settings_saved_the_page_reads_the_defaults(paths):
    async with browser(paths) as b:
        reply = await b.get("/api/settings", headers=TOKEN)
        page = (await b.get("/")).text
    assert reply.status_code == 200
    assert 'data-subagents-tree="recent"' in page
    assert 'data-subagent-nodes="rail"' in page
    assert reply.json()["result"] == DEFAULT_SETTINGS


async def test_a_saved_setting_outlives_the_run_and_its_token(paths):
    async with browser(paths) as b:
        saved = await b.put("/api/settings", json={"theme": "dark"}, headers=TOKEN)
    assert saved.status_code == 200
    assert saved.json()["result"] == {**DEFAULT_SETTINGS, "theme": "dark"}
    other_run = web.create_app(paths, token="n3w", port=PORT, herdr=FakeHerdr(), ttys=no_ttys)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=other_run), base_url=ORIGIN
    ) as b:
        b.headers["X-Hage-Token"] = "n3w"
        await b.put("/api/settings", json={"placement": "docked"})
        reply = await b.get("/api/settings")
    assert reply.json()["result"] == {**DEFAULT_SETTINGS, "theme": "dark", "placement": "docked"}


async def test_a_save_writes_only_the_chosen_settings_so_a_new_default_still_applies(paths):
    async with browser(paths) as b:
        await b.put("/api/settings", json={"theme": "dark"}, headers=TOKEN)
        await b.put("/api/settings", json={"placement": "docked"}, headers=TOKEN)
    stored = json.loads((paths.home / "web-settings.json").read_text())
    assert stored == {"theme": "dark", "placement": "docked"}


async def test_an_unknown_setting_or_value_is_refused_and_nothing_is_written(paths):
    async with browser(paths) as b:
        await b.put("/api/settings", json={"highlight": "lift"}, headers=TOKEN)
        for bad in ({"theme": "sepia"}, {"font": "big"}, {"theme": "dark", "placement": 3}):
            reply = await b.put("/api/settings", json=bad, headers=TOKEN)
            assert reply.status_code == 422, bad
            assert reply.json()["error"] == "bad-setting"
        kept = await b.get("/api/settings", headers=TOKEN)
    assert kept.json()["result"] == {**DEFAULT_SETTINGS, "highlight": "lift"}


async def test_the_activity_halo_lasts_5_s_unless_set_to_another_offered_value(paths):
    async with browser(paths) as b:
        assert (await b.get("/api/settings", headers=TOKEN)).json()["result"]["activityHalo"] == "5"
        for bad in ({"activityHalo": "7"}, {"activityHalo": 5}, {"activityHalo": ""}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        saved = await b.put("/api/settings", json={"activityHalo": "off"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert saved.json()["result"]["activityHalo"] == "off"
    assert 'data-activity-halo="off"' in page


async def test_a_glow_colour_is_a_named_swatch_or_off_never_crimson_or_violet(paths):
    async with browser(paths) as b:
        for bad in (
            {"glowOffer": "crimson"},
            {"glowResult": "violet"},
            {"glowRunning": "violet"},
            {"glowError": "#FF0000"},
            {"glowAction": ""},
            {"glowUnseen": "rose"},
        ):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        await b.put(
            "/api/settings",
            json={"glowOffer": "sky", "glowError": "off", "glowResult": "silver"},
            headers=TOKEN,
        )
        page = (await b.get("/")).text
    assert 'data-glow-offer="sky"' in page
    assert 'data-glow-error="off"' in page
    assert 'data-glow-result="silver"' in page
    assert 'data-glow-running="lime"' in page


async def test_the_temp_dirs_setting_hides_by_default_and_is_kept(paths):
    async with browser(paths) as b:
        assert (await b.get("/api/settings", headers=TOKEN)).json()["result"]["tempDirs"] == "hide"
        assert (
            await b.put("/api/settings", json={"tempDirs": "all"}, headers=TOKEN)
        ).status_code == 422
        await b.put("/api/settings", json={"tempDirs": "show"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert 'data-temp-dirs="show"' in page


async def test_the_text_length_is_80_by_default_and_takes_a_number_or_empty_for_whole(paths):
    async with browser(paths) as b:
        assert (await b.get("/api/settings", headers=TOKEN)).json()["result"]["textLength"] == "80"
        for bad in (
            {"textLength": "abc"},
            {"textLength": 80},
            {"textLength": "9"},
            {"textLength": "1000"},
            {"textLength": "-30"},
            {"textLength": "8.5"},
            {"textLength": " 40"},
            {"textLength": None},
        ):
            reply = await b.put("/api/settings", json=bad, headers=TOKEN)
            assert reply.status_code == 422, bad
            assert reply.json()["error"] == "bad-setting"
        assert (await b.put("/api/settings", json={"textLength": "120"}, headers=TOKEN)).json()[
            "result"
        ]["textLength"] == "120"
        whole = await b.put("/api/settings", json={"textLength": ""}, headers=TOKEN)
        page = (await b.get("/")).text
    assert whole.json()["result"]["textLength"] == ""
    assert 'data-text-length=""' in page


async def test_the_activity_history_style_is_a_setting_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        for bad in (
            {"historyStyle": "A"},
            {"historyStyle": "grid"},
            {"historyCount": "8"},
            {"historyRead": "48"},
        ):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        saved = await b.put("/api/settings", json={"historyStyle": "pairs"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert saved.json()["result"] == {**DEFAULT_SETTINGS, "historyStyle": "pairs"}
    assert 'data-history-style="pairs"' in page and "data-history-count" not in page


async def test_the_lineage_drawing_and_the_spawn_form_are_settings_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        for bad in ({"lineage": "B"}, {"lineage": "tree"}, {"spawnForm": "modal"}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        saved = await b.put(
            "/api/settings", json={"lineage": "orbit", "spawnForm": "composer"}, headers=TOKEN
        )
        page = (await b.get("/")).text
    assert saved.json()["result"] == {
        **DEFAULT_SETTINGS,
        "lineage": "orbit",
        "spawnForm": "composer",
    }
    assert 'data-lineage="orbit"' in page and 'data-spawn-form="composer"' in page


async def test_fleet_lines_is_a_setting_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        for bad in ({"fleetLines": "hide"}, {"fleetLines": ""}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        saved = await b.put("/api/settings", json={"fleetLines": "press"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert saved.json()["result"] == {**DEFAULT_SETTINGS, "fleetLines": "press"}
    assert 'data-fleet-lines="press"' in page


async def test_waiting_on_you_is_a_setting_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        for bad in ({"waitsBar": "edge"}, {"waitsBar": ""}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        saved = await b.put("/api/settings", json={"waitsBar": "strip"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert saved.json()["result"] == {**DEFAULT_SETTINGS, "waitsBar": "strip"}
    assert 'data-waits-bar="strip"' in page


async def test_a_dismissed_problem_is_kept_by_the_bridge_across_a_restart_beside_the_settings(
    paths,
):
    async with browser(paths) as b:
        assert (await b.get("/api/dismissed", headers=TOKEN)).json()["result"] == {}
        await b.put("/api/settings", json={"theme": "dark"}, headers=TOKEN)
        saved = await b.put(
            "/api/dismissed",
            headers=TOKEN,
            json={"dismiss": {"hook:omp": "omp|not installed|", "unmatched:pi": "pi"}},
        )
        await b.put("/api/settings", json={"placement": "docked"}, headers=TOKEN)
    assert saved.json()["result"] == {"hook:omp": "omp|not installed|", "unmatched:pi": "pi"}
    other_run = web.create_app(paths, token="n3w", port=PORT, herdr=FakeHerdr(), ttys=no_ttys)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=other_run), base_url=ORIGIN
    ) as b:
        b.headers["X-Hage-Token"] = "n3w"
        kept = (await b.get("/api/dismissed")).json()["result"]
        forgot = (
            await b.put("/api/dismissed", json={"forget": ["unmatched:pi", "never:there"]})
        ).json()["result"]
        settings_now = (await b.get("/api/settings")).json()["result"]
    assert kept == {"hook:omp": "omp|not installed|", "unmatched:pi": "pi"}
    assert forgot == {"hook:omp": "omp|not installed|"}
    assert settings_now == {**DEFAULT_SETTINGS, "theme": "dark", "placement": "docked"}
    stored = json.loads((paths.home / "web-settings.json").read_text())
    assert stored == {
        "theme": "dark",
        "placement": "docked",
        "dismissed": {"hook:omp": "omp|not installed|"},
    }


async def test_a_bad_dismissal_is_refused_and_needs_the_token(paths):
    async with browser(paths) as b:
        assert (await b.get("/api/dismissed")).status_code == 403
        for bad in (
            {"dismiss": {"hook:omp": 3}},
            {"dismiss": ["hook:omp"]},
            {"forget": "hook:omp"},
            {"dismiss": {"x" * 300: "a"}},
            {"other": {}},
        ):
            reply = await b.put("/api/dismissed", json=bad, headers=TOKEN)
            assert reply.status_code == 422, bad
    assert not (paths.home / "web-settings.json").exists()


async def test_the_layout_is_inset_glass_and_a_layout_not_built_is_refused(paths):
    async with browser(paths) as b:
        page = (await b.get("/")).text
        for bad in ({"layout": "A"}, {"layout": "B"}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
    assert 'data-layout="glass"' in page


async def test_three_panes_is_a_layout_the_bridge_keeps(paths):
    async with browser(paths) as b:
        saved = await b.put("/api/settings", json={"layout": "panes"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert saved.json()["result"] == {**DEFAULT_SETTINGS, "layout": "panes"}
    assert 'data-layout="panes"' in page
    assert '<script src="/static/layouts.js">' in page


async def test_focus_and_sheet_is_a_layout_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        saved = await b.put("/api/settings", json={"layout": "focus"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert saved.json()["result"] == {**DEFAULT_SETTINGS, "layout": "focus"}
    assert 'data-layout="focus"' in page
    assert '<script src="/static/sheet.js"></script>' in page


async def test_a_task_opens_in_the_session_panel_not_in_a_rail(paths):
    async with browser(paths) as b:
        page = (await b.get("/")).text
    assert '<script src="/static/task-panel.js"></script>' in page
    assert 'id="sheet"' not in page


async def test_the_page_loads_the_rename_control_and_its_dialog(paths):
    async with browser(paths) as b:
        page = (await b.get("/")).text
        served = await b.get("/static/session-naming.js")
    assert '<script src="/static/session-naming.js"></script>' in page
    assert 'id="namer"' in page
    assert served.status_code == 200


async def test_the_page_uses_the_system_font_and_loads_no_font_from_outside(paths):
    async with browser(paths) as b:
        reply = await b.get("/")
    assert "fonts.googleapis.com" not in reply.text
    assert "fonts.g" not in reply.headers["content-security-policy"]
    assert '"IBM Plex' not in "".join(f.read_text() for f in web.STATIC.glob("*.[cj]s*"))


async def test_the_recent_text_takes_toads_font_from_hage_before_any_toad_serves(paths):
    async with browser(paths) as b:
        font = await b.get("/static/fonts/RobotoMono-VariableFont_wght.ttf")
    assert font.status_code == 200
    assert font.content[:4] == b"\x00\x01\x00\x00"
    script = (web.STATIC / "conversation.js").read_text()
    assert '"/static/fonts/RobotoMono-VariableFont_wght.ttf"' in script
    assert "static/fonts/RobotoMono" not in script.replace('"/static/fonts/RobotoMono', "")


def test_the_history_style_is_not_a_floating_bar_or_a_url_parameter():
    script = (web.STATIC.parent.parent / "extensions" / "history" / "page.js").read_text()
    assert "switcher(" not in script and "p92-bar" not in script
    assert "URLSearchParams" not in script


async def test_a_bad_stored_text_length_means_the_default(paths):
    (paths.home / "web-settings.json").write_text('{"textLength": "lots", "theme": "dark"}')
    async with browser(paths) as b:
        reply = await b.get("/api/settings", headers=TOKEN)
    assert reply.json()["result"] == {**DEFAULT_SETTINGS, "theme": "dark"}


async def test_an_unreadable_settings_file_means_the_defaults(paths):
    for junk in ("{not json", '["dark"]', '{"theme": "sepia", "placement": "docked"}'):
        (paths.home / "web-settings.json").write_text(junk)
        async with browser(paths) as b:
            reply = await b.get("/api/settings", headers=TOKEN)
        expected = (
            {**DEFAULT_SETTINGS, "placement": "docked"} if "docked" in junk else DEFAULT_SETTINGS
        )
        assert reply.json()["result"] == expected, junk


async def test_settings_need_the_token(paths):
    async with browser(paths) as b:
        read = await b.get("/api/settings")
        write = await b.put(
            "/api/settings", json={"theme": "dark"}, headers={"X-Hage-Token": "guess"}
        )
    assert read.status_code == 403 and write.status_code == 403
    assert not (paths.home / "web-settings.json").exists()


async def test_the_page_is_served_already_wearing_the_saved_settings(paths):
    async with browser(paths) as b:
        assert 'data-theme="light"' in (await b.get("/")).text
        await b.put("/api/settings", json={"theme": "dark", "placement": "floating"}, headers=TOKEN)
        page = (await b.get("/")).text
    assert 'data-theme="dark"' in page and 'data-placement="floating"' in page
    assert "{{" not in page


async def test_the_prompt_box_place_and_the_send_key_are_kept_and_drawn(paths):
    async with browser(paths) as b:
        page = (await b.get("/")).text
        assert 'data-prompt-place="panel"' in page and 'data-send-key="enter"' in page
        await b.put(
            "/api/settings", json={"promptPlace": "composer", "sendKey": "mod"}, headers=TOKEN
        )
        page = (await b.get("/")).text
        wrong = await b.put("/api/settings", json={"promptPlace": "dock"}, headers=TOKEN)
    assert 'data-prompt-place="composer"' in page and 'data-send-key="mod"' in page
    assert wrong.status_code == 422


async def test_the_page_offers_every_option_the_server_accepts(paths):
    from hage.web.settings import OPTIONS

    script = (web.STATIC / "fleet.js").read_text()
    for key, options in OPTIONS.items():
        if key.startswith("glow"):
            continue  # status-glow.js offers these; see the test below
        for option in options:
            assert re.search(rf'\["{option}",', script), f"{key}: {option} is not offered"


def test_each_setting_on_the_page_root_is_its_own_attribute():
    root = re.search(r"<html[^>]*>", (web.STATIC / "fleet.html").read_text())[0]
    assert re.findall(r'"data-', root) == []
    assert "data-glow-action" in root
    assert 'data-glow-job="{{glowJob}}"' in root


def test_the_page_root_carries_every_setting_so_a_reload_keeps_it():
    from hage.web.settings import DEFAULTS

    root = re.search(r"<html[^>]*>", (web.STATIC / "fleet.html").read_text())[0]
    for key in DEFAULTS:
        attribute = re.sub(r"[A-Z]", lambda m: "-" + m[0].lower(), key)
        assert f'data-{attribute}="{{{{{key}}}}}"' in root, f"{key} is not drawn on <html>"


def test_the_glow_colour_rows_and_the_server_agree_on_swatches_and_defaults():
    from hage.web.settings import OPTIONS

    script = (web.STATIC / "status-glow.js").read_text()
    choices = re.findall(r'"(\w+)"', re.search(r"const CHOICES = \[([^\]]*)\]", script)[1])
    refused = re.findall(
        r"^\s+(\w+): \{", re.search(r"const REFUSED = \{(.*?)\};", script, re.S)[1], re.M
    )
    defaults = dict(re.findall(r'key: "(glow\w+)", swatch: "(\w+)"', script))
    assert refused == ["crimson", "violet"]
    assert defaults.keys() == {k for k in OPTIONS if k.startswith("glow")}
    for key, swatch in defaults.items():
        assert OPTIONS[key][0] == swatch, key
        assert sorted(OPTIONS[key]) == sorted(c for c in choices if c not in refused), key


async def test_the_agy_tool_list_is_read_and_changed_from_the_page(paths, adapter):
    """The one write to a hook setting the page may make: which agy tools wait for a human."""
    from hage.extensions.agy import hook as agy_hook
    from hage.extensions.agy.adapter import AgyAdapter

    agy = {"agy": AgyAdapter(home=str(paths.home / "agy"))}
    async with running_daemon(paths, adapter, adapters=agy), browser(paths) as b:
        headers = {"X-Hage-Token": "s3cret"}
        read = await b.post("/api/rpc", json={"method": "settings.get"}, headers=headers)
        assert read.json()["result"]["askTools"]["agy"] == list(agy_hook.ASK_TOOLS)
        changed = await b.post(
            "/api/rpc",
            headers=headers,
            json={"method": "settings.set", "params": {"askTools": {"agy": ["view_file"]}}},
        )
        assert changed.status_code == 200
        assert (await call(paths, "settings.get"))["askTools"]["agy"] == ["view_file"]


async def test_an_empty_agy_tool_list_from_the_page_asks_about_nothing(paths, adapter):
    from hage.extensions.agy.adapter import AgyAdapter

    agy = {"agy": AgyAdapter(home=str(paths.home / "agy"))}
    async with running_daemon(paths, adapter, adapters=agy), browser(paths) as b:
        changed = await b.post(
            "/api/rpc",
            headers={"X-Hage-Token": "s3cret"},
            json={"method": "settings.set", "params": {"askTools": {"agy": []}}},
        )
        assert changed.json()["result"]["askTools"]["agy"] == []
        assert (await call(paths, "settings.get"))["askTools"]["agy"] == []


async def _asking(paths: Paths, adapter: FakeAdapter, daemon) -> tuple[str, asyncio.Task]:
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    agent = adapter.created[-1]
    asking = asyncio.create_task(
        agent.request_permission(
            {
                "toolCallId": "t1",
                "kind": "execute",
                "title": "rm -rf .",
                "rawInput": {"command": "rm -rf ."},
            },
            [
                {"optionId": "yes", "kind": "allow_once", "name": "Yes"},
                {"optionId": "no", "kind": "reject_once", "name": "No"},
            ],
        )
    )
    for _ in range(200):
        if daemon.store.pending_asks():
            break
        await asyncio.sleep(0.01)
    return daemon.store.pending_asks()[0].ask_id, asking


async def test_the_page_reads_an_ask_verbatim(paths, daemon, adapter):
    ask_id, asking = await _asking(paths, adapter, daemon)
    async with browser(paths) as b:
        shown = await b.post(
            "/api/rpc", headers=TOKEN, json={"method": "ask.show", "params": {"askId": ask_id}}
        )
    assert shown.json()["result"]["toolCall"]["rawInput"]["command"] == "rm -rf ."
    asking.cancel()


async def test_an_answer_from_the_page_reaches_the_agent_and_is_recorded_as_web(
    paths, daemon, adapter
):
    """The bridge names the page as the answerer: the page cannot claim to be the CLI."""
    ask_id, asking = await _asking(paths, adapter, daemon)
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            headers=TOKEN,
            json={
                "method": "ask.answer",
                "params": {"askId": ask_id, "kind": "reject_once", "answeredBy": "cli"},
            },
        )
    assert reply.status_code == 200
    assert await asking == {"outcome": "selected", "optionId": "no"}
    assert (await call(paths, "ask.show", {"askId": ask_id}))["answeredBy"] == "web"


async def _as_an_agent(paths, adapter, daemon) -> tuple[str, asyncio.Task, dict]:
    """An ask, and the caller facts of the agent session that raised it."""
    ask_id, asking = await _asking(paths, adapter, daemon)
    row = daemon.store.list()[0]
    daemon.live_pids[row.session_id] = os.getppid()
    return ask_id, asking, {"env": {"FAKE_SESSION_ID": row.agent_session_id}, "pid": os.getpid()}


async def test_the_page_answers_as_the_human_even_with_an_agents_caller_facts(
    paths, daemon, adapter
):
    ask_id, asking, agent = await _as_an_agent(paths, adapter, daemon)
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            headers=TOKEN,
            json={
                "method": "ask.answer",
                "params": {"askId": ask_id, "kind": "reject_once", **agent},
            },
        )
    assert reply.status_code == 200, reply.text
    assert await asking == {"outcome": "selected", "optionId": "no"}


async def test_the_page_hands_back_as_the_human_even_with_an_agents_caller_facts(
    paths, daemon, adapter
):
    ask_id, asking, agent = await _as_an_agent(paths, adapter, daemon)
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            headers=TOKEN,
            json={"method": "ask.handBack", "params": {"askId": ask_id, **agent}},
        )
    asking.cancel()
    # Past the ban, the fake agent refuses: it has no dialog of its own to hand back to.
    assert "shows no dialog" in reply.json()["message"]


async def test_a_late_answer_from_the_page_carries_the_daemons_code(paths, daemon, adapter):
    ask_id, asking = await _asking(paths, adapter, daemon)
    await call(paths, "ask.answer", {"askId": ask_id, "kind": "allow_once"})
    await asking
    async with browser(paths) as b:
        reply = await b.post(
            "/api/rpc",
            headers=TOKEN,
            json={"method": "ask.answer", "params": {"askId": ask_id, "kind": "reject_once"}},
        )
    assert reply.status_code == 502
    assert reply.json()["code"] == -32005


async def test_the_activity_history_and_its_evidence_are_forwarded(paths, tmp_path):
    from test_activity_rpc import ended_session

    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter) as d, browser(paths) as b:
        await call(paths, "session.discover")
        sid = d.store.list()[0].session_id
        headers = {"X-Hage-Token": "s3cret"}
        got = await b.post(
            "/api/rpc",
            headers=headers,
            json={"method": "session.activity", "params": {"sessionId": sid, "limit": 1}},
        )
        assert got.status_code == 200
        [entry] = got.json()["result"]["entries"]
        evidence = await b.post(
            "/api/rpc",
            headers=headers,
            json={
                "method": "session.range",
                "params": {
                    "sessionId": sid,
                    "start": entry["startOffset"],
                    "end": entry["endOffset"],
                },
            },
        )
        assert evidence.status_code == 200
        assert evidence.json()["result"]["updates"][0]["content"]["text"] == "ask 1"


async def test_the_prototype_turn_route_is_gone(paths):
    async with browser(paths) as b:
        reply = await b.post("/api/proto92/turns", headers=TOKEN, json={"sessionId": "s_1"})
    assert reply.status_code in (404, 405)


# -- a spawn into a Herdr pane (#187) ----------------------------------------


async def spawn_in_pane(b, **params) -> httpx2.Response:
    return await b.post(
        "/api/rpc",
        json={
            "method": "session.new",
            "params": {"agent": "fake", "cwd": "/work/repo", "runsIn": "pane", **params},
        },
        headers=TOKEN,
    )


async def settled(b: Browser) -> None:
    """The pane start runs on after the spawn reply; wait for it to end."""
    async with asyncio.timeout(10):
        await asyncio.gather(*list(b.pane_starts))


async def session_rows(paths: Paths) -> list[dict]:
    return (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]


async def test_a_pane_spawn_opens_a_pane_and_starts_the_agent_there(paths, adapter, daemon):
    adapter.pane_known_id = False
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        reply = await spawn_in_pane(b, prompt="hello")
        assert reply.status_code == 200, reply.text
        made = reply.json()["result"]
        await settled(b)
    assert made["paneId"] == "w9:p2"
    assert herdr.made == [("/work/repo", "repo")]
    assert herdr.started == [("w9:p2", "fake", ["fake", "--mode", "bypassPermissions", "hello"])]
    (row,) = await session_rows(paths)
    assert (row["runsIn"], row["agentSessionId"]) == ("pane", "seen-1")


async def test_a_pane_spawn_gives_the_panes_shell_its_hage_session_id(
    paths, adapter, daemon, monkeypatch
):
    monkeypatch.setattr(adapter, "terminal_session_env", True)
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        made = (await spawn_in_pane(b, prompt="hello")).json()["result"]
        await settled(b)
    assert herdr.envs == [{"HAGE_SESSION_ID": made["sessionId"], "HAGE_HOME": str(paths.home)}]


async def test_a_pane_spawn_without_herdr_leaves_no_session(paths, daemon):
    async with browser(paths, herdr=FakeHerdr(None)) as b:
        reply = await spawn_in_pane(b)
    assert reply.status_code == 409
    assert "Herdr did not open a pane" in reply.json()["message"]
    assert await session_rows(paths) == []


async def test_an_agent_that_did_not_start_in_its_pane_stays_as_an_exited_session(paths, daemon):
    herdr = FakeHerdr({})
    herdr.start_reply = HerdrError(
        "agent target pane w9:p2 is not an available shell", "agent_pane_busy"
    )
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b)).status_code == 200
        await settled(b)
    (row,) = await session_rows(paths)
    assert row["exitedAt"] is not None
    assert row["livenessReason"] == (
        "its pane did not start: agent target pane w9:p2 is not an available shell"
    )
    assert herdr.closed == ["w9:p2"]


async def test_a_first_prompt_with_a_line_break_is_typed_in_once_the_agent_is_ready(
    paths, adapter, daemon
):
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.started == [
        ("w9:p2", "fake", ["fake", "--session-id", "pane-1", "--mode", "bypassPermissions"])
    ]
    assert herdr.prompted == [("w9:p2", "fix it\nthen test")]
    (row,) = await session_rows(paths)
    assert row["runsIn"] == "pane"


async def test_a_first_prompt_held_back_by_a_dialog_is_typed_in_once_the_human_answers_it(
    paths, adapter, daemon
):
    herdr = FakeHerdr({})
    herdr.start_reply = HerdrError("agent is not ready", "agent_not_ready")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.waited == ["w9:p2"]
    assert herdr.prompted == [("w9:p2", "fix it\nthen test")]


async def test_a_typed_first_prompt_waits_for_the_pane_to_name_its_chat(
    paths, adapter, daemon, monkeypatch
):
    # cursor names its chat only after its trust dialog; Herdr calls the pane ready before that.
    monkeypatch.setattr(adapter, "pane_prompt_waits_for_session", True)
    monkeypatch.setattr(adapter, "herdr_names_sessions", lambda: True)
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.named == ["w9:p2"]
    assert herdr.order == ["named", "prompt"]
    assert herdr.prompted == [("w9:p2", "fix it\nthen test")]


async def test_a_typed_first_prompt_is_not_typed_into_a_dialog_that_names_no_chat(
    paths, adapter, daemon, monkeypatch
):
    monkeypatch.setattr(adapter, "pane_prompt_waits_for_session", True)
    monkeypatch.setattr(adapter, "herdr_names_sessions", lambda: True)
    herdr = FakeHerdr({})
    herdr.name_error = HerdrError("the agent named no session", "timeout")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.prompted == []
    (row,) = await session_rows(paths)
    assert row["unsentPrompt"]["text"] == "fix it\nthen test"
    assert "the agent named no session" in row["unsentPrompt"]["reason"]


async def test_a_typed_first_prompt_after_a_pending_start_waits_for_the_chat_name_too(
    paths, adapter, daemon, monkeypatch
):
    monkeypatch.setattr(adapter, "pane_prompt_waits_for_session", True)
    monkeypatch.setattr(adapter, "herdr_names_sessions", lambda: True)
    herdr = FakeHerdr({})
    herdr.start_reply = HerdrError("timed out waiting for agent startup", "timeout")
    herdr.name_error = HerdrError("the agent named no session", "timeout")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.waited == ["w9:p2"]
    assert herdr.prompted == []


async def test_a_typed_first_prompt_is_not_typed_when_herdr_names_no_session(
    paths, adapter, daemon, monkeypatch
):
    monkeypatch.setattr(adapter, "pane_prompt_waits_for_session", True)
    monkeypatch.setattr(adapter, "herdr_names_sessions", lambda: False)
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert (herdr.waited, herdr.named, herdr.prompted) == ([], [], [])
    (row,) = await session_rows(paths)
    assert row["unsentPrompt"]["text"] == "fix it\nthen test"
    assert "integration" in row["unsentPrompt"]["reason"]


async def test_a_typed_first_prompt_of_an_agent_without_the_flag_does_not_wait_for_a_name(
    paths, adapter, daemon
):
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.named == []


@pytest.mark.parametrize(
    "refusal",
    [
        HerdrError("agent is not ready", "agent_not_ready"),
        # With a first prompt, Herdr waits for the first turn to end; a longer turn times out.
        HerdrError("timed out waiting for agent startup", "timeout"),
    ],
    ids=["dialog", "long-first-turn"],
)
async def test_an_agent_still_starting_in_its_pane_is_kept(paths, daemon, refusal):
    herdr = FakeHerdr({})
    herdr.start_reply = refusal
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b)).status_code == 200
        await settled(b)
    (row,) = await session_rows(paths)
    assert row["runsIn"] == "pane"


async def test_a_first_prompt_is_sent_once_an_agent_busy_past_the_start_wait_is_idle(
    paths, adapter, daemon
):
    # A claude fork resumes the parent's /loop; its scheduled turn can outlast the start.
    herdr = FakeHerdr(Panes({}, {"w9:p2": "idle"}))
    herdr.start_reply = HerdrError("timed out waiting for agent startup", "timeout")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    assert herdr.prompted == [("w9:p2", "fix it\nthen test")]


async def test_a_one_line_first_prompt_stays_on_argv_when_the_start_times_out(
    paths, adapter, daemon
):
    adapter.pane_known_id = False
    herdr = FakeHerdr(Panes({}, {"w9:p2": "idle"}))
    herdr.start_reply = HerdrError("timed out waiting for agent startup", "timeout")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="hello")).status_code == 200
        await settled(b)
    assert herdr.started == [("w9:p2", "fake", ["fake", "--mode", "bypassPermissions", "hello"])]
    assert herdr.prompted == []


async def test_a_first_prompt_still_not_sent_after_the_wait_is_kept_on_the_row(
    paths, adapter, daemon
):
    herdr = FakeHerdr({})
    herdr.start_reply = HerdrError("timed out waiting for agent startup", "timeout")
    herdr.wait_error = HerdrError("timed out waiting for agent status", "timeout")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
    (row,) = await session_rows(paths)
    assert row["unsentPrompt"]["text"] == "fix it\nthen test"
    assert "timed out waiting for agent status" in row["unsentPrompt"]["reason"]


async def test_a_first_prompt_herdr_refuses_after_the_start_is_kept_on_the_row(
    paths, adapter, daemon, caplog
):
    herdr = FakeHerdr({})
    herdr.prompt_error = HerdrError("pane w9:p2 is gone", "pane_not_found")
    async with browser(paths, herdr=herdr) as b:
        assert (await spawn_in_pane(b, prompt="fix it\nthen test")).status_code == 200
        await settled(b)
        assert "could not tell the daemon" not in caplog.text
    (row,) = await session_rows(paths)
    assert row["unsentPrompt"]["text"] == "fix it\nthen test"
    assert row["unsentPrompt"]["reason"] == "pane w9:p2 is gone"


async def test_an_unsent_first_prompt_is_dismissed_from_the_page(paths, adapter, daemon):
    herdr = FakeHerdr({})
    herdr.start_reply = HerdrError("timed out waiting for agent startup", "timeout")
    herdr.wait_error = HerdrError("timed out waiting for agent status", "timeout")
    async with browser(paths, herdr=herdr) as b:
        made = (await spawn_in_pane(b, prompt="fix it\nthen test")).json()["result"]
        await settled(b)
        reply = await b.post(
            "/api/rpc",
            json={
                "method": "session.dismissUnsentPrompt",
                "params": {"sessionId": made["sessionId"]},
            },
            headers=TOKEN,
        )
        assert reply.status_code == 200, reply.text
    (row,) = await session_rows(paths)
    assert row["unsentPrompt"] is None


async def test_move_to_herdr_opens_a_pane_that_resumes_the_conversation(paths, adapter, daemon):
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo", "mode": "plan"})
    herdr = FakeHerdr({})
    async with browser(paths, herdr=herdr) as b:
        reply = await b.post(
            "/api/rpc",
            headers=TOKEN,
            json={"method": "session.moveToHerdr", "params": {"sessionId": made["sessionId"]}},
        )
        assert reply.status_code == 200, reply.text
        await settled(b)
    assert reply.json()["result"]["paneId"] == "w9:p2"
    assert adapter.created[0].stopped
    assert herdr.started == [("w9:p2", "fake", ["fake", "--resume", "agent-1", "--mode", "plan"])]
    (row,) = await session_rows(paths)
    assert (row["runsIn"], row["drives"]) == ("pane", False)


async def test_move_to_herdr_without_herdr_ends_nothing(paths, adapter, daemon):
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    async with browser(paths, herdr=FakeHerdr(None)) as b:
        reply = await b.post(
            "/api/rpc",
            headers=TOKEN,
            json={"method": "session.moveToHerdr", "params": {"sessionId": made["sessionId"]}},
        )
    assert reply.status_code == 409
    assert not adapter.created[0].stopped
    (row,) = await session_rows(paths)
    assert row["drives"] is True


async def switch(b, extension: str, on: bool) -> None:
    body = {"method": "extensions.setOn", "params": {"id": extension, "on": on}}
    await b.post("/api/rpc", json=body, headers=TOKEN)


async def test_the_list_asks_for_skills_unless_the_setting_is_off(paths, daemon, adapter):
    adapter.skill_list = [
        {
            "name": "tdd",
            "short": "tdd",
            "origin": "model",
            "at": 5.0,
            "turn": None,
            "subagentId": None,
            "subagentLabel": None,
        }
    ]
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async def row(b) -> dict:
        reply = await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
        return reply.json()["result"]["sessions"][0]

    async with browser(paths) as b:
        on = await row(b)
        await b.put("/api/settings", json={"skillsTree": "off"}, headers=TOKEN)
        # The built-in skill-beads declares `sessionData: ["skills"]`, so the uses stay listed.
        beads_on = await row(b)
        await switch(b, "skill-beads", False)
        off = await row(b)
    assert on["skills"] == adapter.skill_list
    assert beads_on["skills"] == adapter.skill_list
    assert "skills" not in off


async def test_the_list_asks_for_skills_while_a_loaded_extension_declares_it_needs_them(
    paths, adapter
):
    adapter.skill_list = [
        {
            "name": "tdd",
            "short": "tdd",
            "origin": "model",
            "at": 5.0,
            "turn": None,
            "subagentId": None,
            "subagentLabel": None,
        }
    ]
    folder = paths.home / "extensions" / "beads"
    folder.mkdir(parents=True)
    (folder / "page.js").write_text("export default function register(hage) {}\n")
    manifest = {
        "id": "beads",
        "name": "Beads",
        "description": "a page half that reads skill uses",
        "api": 141,
        "page": "page.js",
        "sessionData": ["skills"],
    }
    (folder / "extension.json").write_text(json.dumps(manifest))
    async with running_daemon(paths, adapter):
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

        async def row(b) -> dict:
            reply = await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
            return reply.json()["result"]["sessions"][0]

        async with browser(paths) as b:
            await b.put("/api/settings", json={"skillsTree": "off"}, headers=TOKEN)
            await switch(b, "skill-beads", False)
            declared = await row(b)
            await switch(b, "beads", False)
            switched_off = await row(b)
    assert declared["skills"] == adapter.skill_list
    assert "skills" not in switched_off


async def test_a_list_read_that_began_before_a_toggle_does_not_keep_its_old_answer(
    paths, daemon, adapter, monkeypatch
):
    adapter.skill_list = [
        {
            "name": "tdd",
            "short": "tdd",
            "origin": "model",
            "at": 5.0,
            "turn": None,
            "subagentId": None,
            "subagentLabel": None,
        }
    ]
    real, reached, gate = web.Client, asyncio.Event(), asyncio.Event()

    class Held:
        def __init__(self, inner):
            self.inner = inner

        @classmethod
        async def connect(cls, paths):
            return cls(await real.connect(paths))

        async def call(self, method, params, on_notification=None):
            result = await self.inner.call(method, params, on_notification)
            if method == "extensions.list" and not reached.is_set():
                reached.set()
                await gate.wait()
            return result

        async def close(self):
            await self.inner.close()

    monkeypatch.setattr(web, "Client", Held)
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})

    async def row(b) -> dict:
        reply = await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
        return reply.json()["result"]["sessions"][0]

    async with browser(paths) as b:
        await b.put("/api/settings", json={"skillsTree": "off"}, headers=TOKEN)
        slow = asyncio.create_task(row(b))
        await asyncio.wait_for(reached.wait(), 10)
        await switch(b, "skill-beads", False)
        gate.set()
        await slow
        after = await row(b)
    assert "skills" not in after


async def test_the_list_asks_for_plan_progress(paths, daemon, adapter):
    adapter.plan_found = {
        "done": 0,
        "total": 1,
        "current": "Read",
        "items": [{"text": "Read", "status": "pending"}],
        "at": 5.0,
    }
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    async with browser(paths) as b:
        reply = await b.post("/api/rpc", json={"method": "session.list"}, headers=TOKEN)
    assert reply.json()["result"]["sessions"][0]["plan"] == {**adapter.plan_found, "stale": False}


async def test_the_skill_settings_are_kept_by_the_bridge(paths):
    async with browser(paths) as b:
        assert 'data-skills-tree="all"' in (await b.get("/")).text
        for bad in ({"skillsTree": "running"}, {"skillNodes": "beads"}):
            assert (await b.put("/api/settings", json=bad, headers=TOKEN)).status_code == 422, bad
        await b.put(
            "/api/settings", json={"skillsTree": "recent", "skillNodes": "tab"}, headers=TOKEN
        )
        page = (await b.get("/")).text
    assert 'data-skills-tree="recent"' in page and 'data-skill-nodes="tab"' in page


# Selectors that mean a failure or a warning: no human is required, so they are not crimson.
FAILURE_SELECTORS = (
    ".warn.sig",
    ".hint.warn-s",
    ".ack-failed",
    ".resuming",
    ".stale-age",
    ".live-tool.failed",
    ".rwarn",
    ".chipin.needed",
)


def test_crimson_means_a_human_is_required_and_a_failure_has_its_own_colour():
    from pathlib import Path

    pkg = Path(web.__file__).parent.parent
    files = [pkg / "web/static" / n for n in ("style.css", "drive.css", "conversation.css")]
    files += sorted((pkg / "extensions").glob("*/page.css"))
    blocks = [b for f in files for b in css_blocks(f.read_text())]
    tokens: dict[str, dict[str, str]] = {}
    for sel, decls in css_blocks(files[0].read_text()):
        tokens.setdefault(sel, {}).update(decls)
    assert tokens[":root"]["--signal"] == "#B5123A"
    assert tokens[':root[data-theme="dark"]']["--signal"] == "#FF375F"
    assert tokens[":root"]["--failure"] != tokens[":root"]["--signal"]
    failures = [(sel, decls) for sel, decls in blocks if any(f in sel for f in FAILURE_SELECTORS)]
    seen = {f for f in FAILURE_SELECTORS for sel, _ in failures if f in sel}
    assert seen == set(FAILURE_SELECTORS)
    crimson = [sel for sel, decls in failures for _, v in decls if "--signal" in v]
    assert crimson == [], "a failure takes --failure, not the ask crimson"


class SlowDaemon:
    """A daemon connection whose watch never answers: it records what it was asked and when the
    bridge lets it go."""

    def __init__(self) -> None:
        self.params: dict | None = None
        self.closed = asyncio.Event()

    async def call(self, method, params=None, on_notification=None):
        self.params = params
        await asyncio.Event().wait()

    async def close(self) -> None:
        self.closed.set()


async def test_a_recent_text_read_asks_a_byte_bound_and_ends_when_the_browser_leaves(
    paths, monkeypatch
):
    slow, reading = SlowDaemon(), []

    async def connect(_paths):
        if not reading:
            raise FileNotFoundError
        return slow

    monkeypatch.setattr(web.Client, "connect", connect)
    port = free_port()
    server, url = web.build_server(paths, port=port)
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        async with httpx2.AsyncClient(base_url=url) as b:
            token = token_in((await b.get("/")).text)
        reading.append(True)
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(
            f"GET /api/sessions/s_1/recent HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"X-Hage-Token: {token}\r\n\r\n".encode()
        )
        await writer.drain()
        while slow.params is None:
            await asyncio.sleep(0.01)
        writer.close()
        await asyncio.wait_for(slow.closed.wait(), 2)
    finally:
        server.should_exit = True
        await serving
    assert 0 < slow.params["maxBytes"] <= 1_048_576

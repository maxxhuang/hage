"""Seam 4: hage extensions through the web bridge."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx2
from conftest import call, running_daemon
from test_extension_daemon import no_builtins, probe  # noqa: F401
from test_extension_load import write_ext
from test_web import TOKEN, browser, free_port, token_in

from hage import extension_host, web


async def test_an_ext_method_goes_through_only_when_it_says_web(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter), browser(paths) as b:
        ok = await b.post(
            "/api/rpc", json={"method": "ext.probe.echo", "params": {"text": "w"}}, headers=TOKEN
        )
        refused = await b.post("/api/rpc", json={"method": "ext.probe.private"}, headers=TOKEN)
        listed = await b.post("/api/rpc", json={"method": "extensions.list"}, headers=TOKEN)
    assert ok.json()["result"] == {"said": "w/web"}
    assert refused.status_code == 502 and "not forwarded by hage web" in refused.json()["message"]
    assert listed.json()["result"]["extensions"][0]["id"] == "probe"


async def test_the_events_stream_needs_the_token(paths, adapter):
    async with running_daemon(paths, adapter), browser(paths) as b:
        assert (await b.get("/api/events")).status_code == 403


async def test_the_events_stream_carries_extension_events_and_the_reload_hint(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        server, url = web.build_server(paths, port=free_port())
        serving = asyncio.create_task(server.serve())
        try:
            while not server.started:
                await asyncio.sleep(0.01)
            async with httpx2.AsyncClient(base_url=url) as b:
                token = {"X-Hage-Token": token_in((await b.get("/")).text)}
                async with b.stream("GET", "/api/events", headers=token) as stream:
                    lines = stream.aiter_lines()
                    ready = json.loads(await asyncio.wait_for(anext(lines), 2))
                    await call(paths, "ext.probe.emit")
                    emitted = json.loads(await asyncio.wait_for(anext(lines), 2))
                    await call(paths, "extensions.reload", {"startedBy": "tab-1"})
                    hint = json.loads(await asyncio.wait_for(anext(lines), 2))
        finally:
            server.should_exit = True
            await serving
    assert ready == {"event": "extensions.ready", "data": None}
    assert emitted == {"event": "probe.changed", "data": {"what": "tree"}}
    assert hint == {
        "event": "extensions.changed",
        "data": {"pageChanged": False, "startedBy": "tab-1"},
    }


async def test_one_stop_ends_the_server_at_once_while_a_page_holds_the_events_stream(
    paths, adapter, monkeypatch
):
    stopped = []

    async def stop_all(self):
        stopped.append(True)

    monkeypatch.setattr(web.Conversations, "stop_all", stop_all)
    async with running_daemon(paths, adapter):
        server, url = web.build_server(paths, port=free_port())
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        async with httpx2.AsyncClient(base_url=url) as b:
            token = {"X-Hage-Token": token_in((await b.get("/")).text)}
            async with b.stream("GET", "/api/events", headers=token) as stream:
                lines = stream.aiter_lines()
                await asyncio.wait_for(anext(lines), 2)
                server.should_exit = True
                await asyncio.wait_for(asyncio.shield(serving), 1)
    assert stopped == [True]


def page_ext(paths, id_="viewer", root=None, **manifest):
    folder = write_ext(root or paths.home / "extensions", id_, daemon=None, page=True, **manifest)
    (folder / "parts").mkdir()
    (folder / "parts" / "table.js").write_text("export const rows = 1;\n")
    (folder / "icon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    return folder


async def test_a_loaded_extension_s_files_are_served_from_its_folder(paths, adapter):
    page_ext(paths)
    async with running_daemon(paths, adapter), browser(paths) as b:
        module = await b.get("/ext/viewer/page.js")
        nested = await b.get("/ext/viewer/parts/table.js")
        icon = await b.get("/ext/viewer/icon.svg")
    assert module.status_code == 200 and "register(hage)" in module.text
    assert module.headers["content-type"].startswith("text/javascript")
    assert module.headers["cache-control"] == "no-cache"
    assert nested.text == "export const rows = 1;\n"
    assert icon.headers["content-type"].startswith("image/svg+xml")


async def test_files_of_an_extension_that_is_not_loaded_are_not_served(paths, adapter):
    page_ext(paths)
    page_ext(paths, "broken", needs={"absent": 1})
    async with running_daemon(paths, adapter), browser(paths) as b:
        await call(paths, "extensions.setOn", {"id": "viewer", "on": False})
        off = await b.get("/ext/viewer/page.js")
        skipped = await b.get("/ext/broken/page.js")
        unknown = await b.get("/ext/nobody/page.js")
    assert [off.status_code, skipped.status_code, unknown.status_code] == [404, 404, 404]


async def test_a_path_cannot_leave_the_extension_s_folder(paths, adapter):
    page_ext(paths)
    (paths.home / "extensions" / "secret.txt").write_text("no")
    async with running_daemon(paths, adapter), browser(paths) as b:
        for path in (
            "/ext/viewer/../secret.txt",
            "/ext/viewer/%2e%2e/secret.txt",
            "/ext/viewer/parts/../../secret.txt",
            "/ext/viewer/parts",
        ):
            got = await b.get(path)
            assert got.status_code != 200 and got.text != "no", path


async def test_a_local_copy_that_shadows_a_built_in_is_the_one_served(
    paths, adapter, tmp_path, monkeypatch
):
    builtins = tmp_path / "builtins"
    page_ext(paths, "viewer", root=builtins)
    (builtins / "viewer" / "page.js").write_text("// built-in\n")
    page_ext(paths, "viewer")
    (paths.home / "extensions" / "viewer" / "page.js").write_text("// local\n")
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)
    async with running_daemon(paths, adapter), browser(paths) as b:
        served = await b.get("/ext/viewer/page.js")
    assert served.text == "// local\n"


async def test_with_the_daemon_down_no_extension_file_is_served(paths):
    page_ext(paths)
    async with browser(paths) as b:
        assert (await b.get("/ext/viewer/page.js")).status_code == 503


async def test_the_page_loads_the_extension_host_after_the_core_scripts(paths, adapter):
    async with running_daemon(paths, adapter), browser(paths) as b:
        page = (await b.get("/")).text
    scripts = re.findall(r'<script src="([^"]+)"', page)
    assert scripts[-1] == "/static/ext-host.js"


async def test_the_list_names_each_extension_s_public_methods_and_events(paths, adapter):
    probe(paths)
    async with running_daemon(paths, adapter):
        row = (await call(paths, "extensions.list"))["extensions"][0]
    assert row["public"] == {"methods": ["echo"], "events": ["changed"]}


def test_the_core_settings_an_extension_reads_are_one_list_in_python_and_in_the_page():
    page = Path(extension_host.__file__).parent / "web" / "static" / "ext-host.js"
    listed = re.search(r"const CORE_SETTINGS = \[(.*?)\];", page.read_text(), re.S)
    assert listed is not None
    assert sorted(re.findall(r'"(\w+)"', listed.group(1))) == sorted(extension_host.CORE_SETTINGS)

"""Adapter extensions (#308, #420): an extension that registers a coding agent."""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon
from test_extension_load import host_for, statuses, write_ext
from test_journal_watch import chunk, kinds, usage, watched
from test_web import browser
from waits import until

from hage import preflight
from hage.cli import RemoteError
from hage.daemon import Daemon
from hage.extension_api import OnlyInRegister
from hage.paths import Paths
from hage.store import Store


def adapter_ext(
    root: Path, id_: str, *, agent: str | None = None, order: int = 50, **manifest
) -> Path:
    manifest.setdefault("agents", [agent or id_])
    return write_ext(
        root,
        id_,
        api=30,
        daemon=(
            "from hage.agent_api import AgentAdapter\n"
            "class Adapter(AgentAdapter):\n"
            f"    agent_type = {agent or id_!r}\n"
            "def register(hage):\n"
            f"    hage.agents.register(Adapter(), order={order})\n"
        ),
        **manifest,
    )


def test_an_extension_registers_an_agent(paths: Paths):
    adapter_ext(paths.home / "extensions", "tortoise", order=7)
    host = host_for(paths)
    host.load()
    [(name, agent)] = host.agents().items()
    assert (name, agent.adapter.agent_type, agent.order, agent.ext) == (
        "tortoise",
        "tortoise",
        7,
        "tortoise",
    )


def test_agents_are_in_order(paths: Paths):
    root = paths.home / "extensions"
    adapter_ext(root, "late", order=90)
    adapter_ext(root, "early", order=10)
    host = host_for(paths)
    host.load()
    assert list(host.agents()) == ["early", "late"]


def test_a_second_registration_of_a_taken_agent_fails_its_extension(paths: Paths):
    root = paths.home / "extensions"
    adapter_ext(root, "first", agent="tortoise")
    adapter_ext(root, "second", agent="tortoise")
    host = host_for(paths)
    host.load()
    assert statuses(host)["first"] == ("loaded", None)
    status, reason = statuses(host)["second"]
    assert status == "failed" and "tortoise" in reason and "first" in reason
    assert host.agents()["tortoise"].ext == "first"


def test_an_agent_core_has_is_taken(paths: Paths):
    adapter_ext(paths.home / "extensions", "mine", agent="claude")
    host = host_for(paths)
    host.core_agents = frozenset({"claude"})
    host.load()
    assert statuses(host)["mine"][0] == "failed"
    assert host.agents() == {}


def test_an_agent_that_is_off_is_not_registered(paths: Paths):
    adapter_ext(paths.home / "extensions", "tortoise")
    host = host_for(paths)
    host.set_disabled("tortoise", True)
    host.load(register_off=True)
    assert host.agents() == {}


def test_register_only_records_an_agent(paths: Paths):
    write_ext(
        paths.home / "extensions",
        "late",
        api=30,
        agents=["late"],
        daemon=(
            "from hage.agent_api import AgentAdapter\n"
            "class Adapter(AgentAdapter):\n"
            "    agent_type = 'late'\n"
            "def register(hage):\n"
            "    hage.rpc('add', lambda p, c: hage.agents.register(Adapter(), order=1))\n"
        ),
    )
    host = host_for(paths)
    host.load()
    with pytest.raises(OnlyInRegister):
        host.current.loaded["late"].rpcs["add"].fn(None, None)


def test_an_agent_not_named_in_the_manifest_fails_its_extension(paths: Paths):
    adapter_ext(paths.home / "extensions", "sly", agent="tortoise", agents=["sly"])
    host = host_for(paths)
    host.load()
    status, reason = statuses(host)["sly"]
    assert status == "failed" and "agents of extension.json" in reason


TORTOISE = (
    "from conftest import FakeAdapter\n"
    "class Tortoise(FakeAdapter):\n"
    "    agent_type = 'tortoise'\n"
    "    glyph, brand, icon = 'T', '#123456', 'shell.svg'\n"
    "    hook = None\n"
    "def register(hage):\n"
    "    hage.agents.register(Tortoise(), order=5)\n"
)


@contextlib.asynccontextmanager
async def daemon_with(paths: Paths, builtins: Path):
    """A daemon that takes its agents from the extensions, as `Daemon.create` does."""
    d = Daemon(
        paths,
        Store.open(paths.db),
        {"fake": FakeAdapter()},
        scan=lambda: [],
        is_directory=lambda _: True,
        extension_builtins=builtins,
        extension_agents=True,
    )
    task = asyncio.create_task(d.serve())
    for _ in range(200):
        if paths.socket.exists():
            break
        await asyncio.sleep(0.01)
    try:
        yield d
    finally:
        await d.shutdown()
        d.store.close()
        task.cancel()
        await asyncio.wait({task})


@pytest.fixture
def builtins(tmp_path: Path) -> Path:
    root = tmp_path / "builtins"
    folder = write_ext(root, "tortoise", api=30, agents=["tortoise"], daemon=TORTOISE)
    (folder / "shell.svg").write_text("<svg/>")
    return root


def row(rows: dict, id_: str) -> dict:
    return next(r for r in rows["extensions"] if r["id"] == id_)


async def test_the_daemon_takes_an_extensions_agent_at_its_start(paths: Paths, builtins: Path):
    async with daemon_with(paths, builtins):
        listed = await call(paths, "agent.list")
    tortoise, fake = listed["agents"]
    assert (tortoise["agent"], fake["agent"]) == ("tortoise", "fake")
    assert tortoise["form"] == {
        "agent": "tortoise",
        "glyph": "T",
        "brand": "#123456",
        "icon": "/ext/tortoise/shell.svg",
        "paneAsks": None,
        "hookNote": None,
        "interruptTitle": None,
        "steersByPosition": False,
        "extension": "tortoise",
    }
    assert fake["form"]["extension"] is None


async def test_a_reload_of_an_adapter_extension_needs_a_restart(paths: Paths, builtins: Path):
    async with daemon_with(paths, builtins) as d:
        before = d.adapters["tortoise"]
        assert row(await call(paths, "extensions.list"), "tortoise")["restartNeeded"] is False
        daemon_py = builtins / "tortoise" / "daemon.py"
        daemon_py.write_text(daemon_py.read_text().replace("order=5", "order=6"))
        await call(paths, "extensions.reload")
        assert d.adapters["tortoise"] is before
        assert row(await call(paths, "extensions.list"), "tortoise")["restartNeeded"] is True


async def test_an_agent_switched_off_stays_until_the_restart(paths: Paths, builtins: Path):
    async with daemon_with(paths, builtins):
        await call(paths, "extensions.setOn", {"id": "tortoise", "on": False})
        listed = await call(paths, "agent.list")
        assert "tortoise" in [a["agent"] for a in listed["agents"]]
        assert row(await call(paths, "extensions.list"), "tortoise")["restartNeeded"] is True
    async with daemon_with(paths, builtins):
        listed = await call(paths, "agent.list")
        assert [a["agent"] for a in listed["agents"]] == ["fake"]
        assert row(await call(paths, "extensions.list"), "tortoise")["restartNeeded"] is False


async def test_the_icon_of_an_agent_switched_off_is_served_until_the_restart(
    paths: Paths, builtins: Path
):
    async with daemon_with(paths, builtins), browser(paths) as b:
        await call(paths, "extensions.setOn", {"id": "tortoise", "on": False})
        served = await b.get("/ext/tortoise/shell.svg")
    async with daemon_with(paths, builtins), browser(paths) as b:
        gone = await b.get("/ext/tortoise/shell.svg")
    assert (served.status_code, served.text, gone.status_code) == (200, "<svg/>", 404)


@pytest.mark.parametrize("lists_extensions", [True, False])
async def test_doctor_follows_the_running_daemon_until_the_restart(
    paths: Paths, builtins: Path, capsys, monkeypatch, lists_extensions: bool
):
    from hage import extension_host
    from hage.cli import _main
    from hage.client import Client

    if not lists_extensions:
        # An agent caller: the daemon refuses it `extensions.list`, but not `agent.list`.
        given = Client.call

        async def refusing(self, method, params=None, on_notification=None):
            if method == "extensions.list":
                raise RemoteError(-32001, "refused")
            return await given(self, method, params, on_notification)

        monkeypatch.setattr(Client, "call", refusing)

    daemon_py = builtins / "tortoise" / "daemon.py"
    daemon_py.write_text(
        daemon_py.read_text().replace(
            "    hook = None\n",
            (
                "    class hook:\n"
                "        @staticmethod\n"
                "        def state(home): return {'installed': True, 'settings': '/x/s.json'}\n"
            ),
        )
    )
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)
    doctor = ["--home", str(paths.home), "doctor"]
    async with daemon_with(paths, builtins):
        await call(paths, "extensions.setOn", {"id": "tortoise", "on": False})
        await _main(doctor)
        window = capsys.readouterr().out
    await _main(doctor)
    after = capsys.readouterr().out
    assert (
        "  off   tortoise\n        off at the next daemon start; until then the daemon runs"
        " its agents\n"
    ) in window
    assert "hook installed, agent off" not in window
    assert "hook installed, agent off" in after and "off at the next daemon start" not in after


@pytest.mark.parametrize(("breaks", "flag"), [("failed", "FAIL"), ("skipped", "warn")])
async def test_doctor_says_the_daemon_runs_the_agents_of_a_broken_adapter_extension(
    paths, builtins, capsys, monkeypatch, breaks, flag
):
    from hage import extension_host
    from hage.cli import _main

    monkeypatch.setattr(extension_host, "BUILTINS", builtins)
    doctor = ["--home", str(paths.home), "doctor"]
    async with daemon_with(paths, builtins), browser(paths) as b:
        if breaks == "failed":
            daemon_py = builtins / "tortoise" / "daemon.py"
            daemon_py.write_text(daemon_py.read_text() + "raise RuntimeError('broken')\n")
        else:
            manifest = builtins / "tortoise" / "extension.json"
            manifest.write_text(
                json.dumps({**json.loads(manifest.read_text()), "needs": {"nowhere": 1}})
            )
        await call(paths, "extensions.reload")
        rows = (await call(paths, "extensions.list"))["extensions"]
        status = next(r["status"] for r in rows if r["id"] == "tortoise")
        agents = [a["agent"] for a in (await call(paths, "agent.list"))["agents"]]
        icon = (await b.get("/ext/tortoise/shell.svg")).status_code
        capsys.readouterr()
        code = await _main(doctor)
        out = capsys.readouterr().out
    await _main(doctor)
    after = capsys.readouterr().out
    assert status == breaks and "tortoise" in agents and icon == 200
    lines = out.splitlines()
    at = lines.index(f"  {flag:<6}tortoise")
    said = []
    for line in lines[at + 1 :]:
        if not line.startswith(" " * 8):
            break
        said.append(line.strip())
    assert said[1:2] == [
        "not loaded at the next daemon start; until then the daemon runs its agents"
    ], said
    assert code == (1 if breaks == "failed" else 0), out
    assert f"  {flag:<6}tortoise" in after and "not loaded at the next daemon start" not in after


async def test_hage_extensions_says_an_adapter_extension_needs_a_restart(
    paths: Paths, builtins: Path, capsys
):
    from hage.cli import _main

    async with daemon_with(paths, builtins):
        await _main(["--home", str(paths.home), "extensions", "off", "tortoise"])
        capsys.readouterr()
        assert await _main(["--home", str(paths.home), "extensions"]) == 0
    lines = capsys.readouterr().out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("tortoise"))
    assert lines[at + 1] == (
        "    restart needed: it registers a coding agent, and the daemon"
        " takes the change at its next start"
    )


async def test_an_agent_that_is_off_is_not_seen_but_its_rows_stay(paths: Paths, builtins: Path):
    paths.settings.write_text(json.dumps({"disabledExtensions": ["tortoise"]}))
    async with daemon_with(paths, builtins) as d:
        d.store.create_session(
            session_id="s_t",
            agent_type="tortoise",
            origin="foreign",
            cwd="/w",
            mode=None,
            created_at=1.0,
        )
        listed = await call(paths, "session.list", {"tempCwd": "show"})
        assert [r["sessionId"] for r in listed["sessions"]] == []
        assert d.store.get("s_t").agent_type == "tortoise"
        refused = call(paths, "session.new", {"agent": "tortoise", "cwd": "/w"})
        with pytest.raises(RemoteError):
            await refused
        answer = await call(
            paths,
            "hook.permission",
            {"agent": "tortoise", "event": "session_start", "payload": {"sessionId": "x"}},
        )
        assert answer["stdout"] is None and "off" in answer["declined"]


@pytest.mark.parametrize("breaks", ["failed", "skipped"])
async def test_an_agent_whose_extension_did_not_load_is_treated_as_off(
    paths: Paths, builtins: Path, breaks: str
):
    manifest = builtins / "tortoise" / "extension.json"
    if breaks == "failed":
        daemon_py = builtins / "tortoise" / "daemon.py"
        daemon_py.write_text(daemon_py.read_text() + "raise RuntimeError('broken')\n")
    else:
        manifest.write_text(
            json.dumps({**json.loads(manifest.read_text()), "needs": {"nowhere": 1}})
        )
    async with daemon_with(paths, builtins) as d:
        assert row(await call(paths, "extensions.list"), "tortoise")["status"] == breaks
        d.store.create_session(
            session_id="s_t",
            agent_type="tortoise",
            origin="foreign",
            cwd="/w",
            mode=None,
            created_at=1.0,
        )
        listed = await call(paths, "session.list", {"tempCwd": "show"})
        assert [r["sessionId"] for r in listed["sessions"]] == []
        assert d.store.get("s_t").agent_type == "tortoise"
        answer = await call(
            paths,
            "hook.permission",
            {"agent": "tortoise", "event": "session_start", "payload": {"sessionId": "x"}},
        )
        assert answer["stdout"] is None and breaks in answer["declined"]


async def test_the_hook_of_an_agent_that_is_off_can_be_removed(paths: Paths, builtins: Path):
    daemon_py = builtins / "tortoise" / "daemon.py"
    daemon_py.write_text(
        daemon_py.read_text().replace(
            "    hook = None\n",
            (
                "    class hook:\n"
                "        @staticmethod\n"
                "        def uninstall(home): return {'removed': True}\n"
                "        @staticmethod\n"
                "        def state(home): return {'installed': False, 'settings': 'x'}\n"
            ),
        )
    )
    paths.settings.write_text(json.dumps({"disabledExtensions": ["tortoise"]}))
    async with daemon_with(paths, builtins):
        removed = await call(paths, "hook.uninstall", {"agent": "tortoise"})
    assert removed["removed"] is True and removed["state"]["installed"] is False


def test_doctor_says_the_hook_of_an_agent_that_is_off_is_still_installed(paths: Paths):
    write_ext(
        paths.home / "extensions",
        "tortoise",
        api=30,
        agents=["tortoise"],
        daemon=(
            "from hage.agent_api import AgentAdapter\n"
            "class Hook:\n"
            "    def state(self, home): return {'installed': True, 'settings': '/x/settings.json'}\n"
            "class Tortoise(AgentAdapter):\n"
            "    agent_type = 'tortoise'\n"
            "    hook = Hook()\n"
            "def register(hage):\n"
            "    hage.agents.register(Tortoise(), order=5)\n"
        ),
    )
    paths.settings.write_text(json.dumps({"disabledExtensions": ["tortoise"]}))
    found = preflight.diagnose(paths).found["tortoise-hook-off"]
    assert found.state == "broken" and "hook installed, agent off" in found.reason


@pytest.mark.usefixtures("present_agents")
def test_doctor_keeps_the_ids_of_pis_checks(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {"pi-acp", "pi", "pi-extension", "pi-channel", "pi-sessions"} <= set(diagnosis.found)
    assert {"pi-create", "pi-liveness", "pi-discover", "pi-standing", "pi-live-delivery"} <= {
        d.feature.id for d in diagnosis.features
    }


def test_every_agent_of_the_registry_works_in_the_home_it_was_given(paths: Paths):
    """The registry builds the agents for a process outside the daemon (hage web, `hage
    update-companions`); the daemon sets each one's home, and so must the registry."""
    from hage.agents import registry

    adapters, _ = registry(paths)
    assert {name: a.hage_home for name, a in adapters.items()} == {
        name: paths.home for name in adapters
    }
    assert Path(adapters["cursor"].config_dir).is_relative_to(paths.home)


def test_omp_is_the_built_in_omp_extension(paths: Paths):
    from hage.agents import form, registry

    adapters, extension_of = registry(paths)
    assert list(adapters)[:3] == ["claude", "omp", "pi"]
    assert extension_of["omp"] == "omp"
    assert form("omp", adapters["omp"], "omp") == {
        "agent": "omp",
        "glyph": "π",
        "brand": "#C45A3A",
        "icon": "/ext/omp/icon.svg",
        "paneAsks": "Its asks are only observed here: answer them in the pane.",
        "hookNote": None,
        "interruptTitle": None,
        "steersByPosition": False,
        "extension": "omp",
    }


@pytest.mark.usefixtures("present_agents")
def test_doctor_keeps_the_ids_of_omps_checks(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {"omp", "omp-extension", "omp-channel", "omp-sessions"} <= set(diagnosis.found)
    assert {"omp-create", "omp-extension", "omp-discover", "omp-standing", "omp-live-delivery"} <= {
        d.feature.id for d in diagnosis.features
    }


def test_agy_is_the_built_in_agy_extension(paths: Paths):
    from hage.agents import form, registry

    adapters, extension_of = registry(paths)
    assert list(adapters)[:4] == ["claude", "omp", "pi", "agy"]
    assert extension_of["agy"] == "agy"
    assert form("agy", adapters["agy"], "agy") == {
        "agent": "agy",
        "glyph": "◆",
        "brand": "#3186FF",
        "icon": "/ext/agy/icon.svg",
        "paneAsks": "Its asks reach hage only for the tools in Settings → agy → Tools:"
        " answer the rest in the pane.",
        "hookNote": None,
        "interruptTitle": "restarts agy; the conversation continues",
        "steersByPosition": True,
        "extension": "agy",
    }


@pytest.mark.usefixtures("present_agents")
def test_doctor_keeps_the_ids_of_agys_checks(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {"agy", "agy-hook", "agy-summaries-db", "agy-sessions"} <= set(diagnosis.found)
    assert {"agy-create", "agy-asks", "agy-titles", "agy-discover", "agy-standing"} <= {
        d.feature.id for d in diagnosis.features
    }


def test_the_handoff_reads_agy_through_its_records_reader(paths: Paths):
    from hage.agents import registry

    adapters, _ = registry(paths)
    entries = [
        ({"type": "USER_INPUT", "content": "x <USER_REQUEST> Fix it </USER_REQUEST>"}, None),
        (
            {
                "type": "PLANNER_RESPONSE",
                "content": "On it",
                "tool_calls": [{"name": "view_file", "args": {"Path": "/a"}}],
            },
            None,
        ),
        ({"type": "GENERIC", "content": "done"}, None),
    ]
    assert list(adapters["agy"].records_reader(entries)) == [
        ("user", "Fix it"),
        ("assistant", "On it"),
        ("calls", 'view_file(Path="/a")'),
        ("result", "done"),
    ]


def test_codex_is_the_built_in_codex_extension(paths: Paths):
    from hage.agents import form, registry

    adapters, extension_of = registry(paths)
    assert list(adapters)[:5] == ["claude", "omp", "pi", "agy", "codex"]
    assert extension_of["codex"] == "codex"
    assert form("codex", adapters["codex"], "codex") == {
        "agent": "codex",
        "glyph": "◎",
        "brand": "#000000",
        "icon": "/ext/codex/icon.svg",
        "paneAsks": None,
        "hookNote": None,
        "interruptTitle": None,
        "steersByPosition": True,
        "extension": "codex",
    }


@pytest.mark.usefixtures("present_agents")
def test_doctor_keeps_the_ids_of_codexs_checks(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {
        "codex",
        "codex-hook",
        "codex-sessions",
        "codex-session-index",
        "codex-state-db",
        "codex-daemon",
    } <= set(diagnosis.found)
    assert {
        "codex-create",
        "codex-queue",
        "codex-standing",
        "codex-reopen",
        "codex-discover",
        "codex-titles",
        "codex-older-titles",
        "codex-terminals",
        "codex-asks",
    } <= {d.feature.id for d in diagnosis.features}


def test_the_handoff_reads_codex_through_its_records_reader(paths: Paths):
    from hage.agents import registry

    adapters, _ = registry(paths)

    def item(payload):
        return {"type": "response_item", "payload": payload}

    entries = [
        (
            item(
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Fix it"}],
                }
            ),
            None,
        ),
        (item({"type": "function_call", "name": "shell", "arguments": {"cmd": "ls"}}), None),
        (item({"type": "function_call_output", "output": "a.py"}), None),
        (
            item(
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Done"}],
                }
            ),
            None,
        ),
    ]
    assert list(adapters["codex"].records_reader(entries)) == [
        ("user", "Fix it"),
        ("calls", 'shell(cmd="ls")'),
        ("result", "a.py"),
        ("assistant", "Done"),
    ]


def test_cursor_is_the_built_in_cursor_extension(paths: Paths):
    from hage.agents import form, registry

    adapters, extension_of = registry(paths)
    assert list(adapters)[-2:] == ["cursor", "opencode"]
    assert extension_of["cursor"] == "cursor"
    assert form("cursor", adapters["cursor"], "cursor") == {
        "agent": "cursor",
        "glyph": "▲",
        "brand": "#000000",
        "icon": "/ext/cursor/icon.svg",
        "paneAsks": None,
        "hookNote": None,
        "interruptTitle": None,
        "steersByPosition": True,
        "extension": "cursor",
    }


@pytest.mark.usefixtures("present_agents")
def test_doctor_keeps_the_ids_of_cursors_checks(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {
        "cursor-agent",
        "cursor-projects",
        "cursor-store",
    } <= set(diagnosis.found)
    assert {
        "cursor-read",
        "cursor-store",
        "cursor-resume",
    } <= {d.feature.id for d in diagnosis.features}


def test_opencode_is_the_built_in_opencode_extension_after_cursor(paths: Paths):
    from hage.agents import form, registry

    adapters, extension_of = registry(paths)
    assert list(adapters)[-1] == "opencode"
    assert extension_of["opencode"] == "opencode"
    assert form("opencode", adapters["opencode"], "opencode") == {
        "agent": "opencode",
        "glyph": "▣",
        "brand": "#131010",
        "icon": "/ext/opencode/icon.svg",
        "paneAsks": None,
        "hookNote": None,
        "interruptTitle": None,
        "steersByPosition": False,
        "extension": "opencode",
    }


@pytest.mark.usefixtures("present_agents")
def test_doctor_has_the_ids_of_opencodes_checks_and_features(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {"opencode", "opencode-db", "opencode-store", "opencode-login"} <= set(diagnosis.found)
    assert {
        "opencode-read",
        "opencode-store",
        "opencode-version",
        "opencode-create",
        "opencode-login",
        "opencode-standing",
        "opencode-question",
        "opencode-process-cleanup",
    } <= {d.feature.id for d in diagnosis.features}


def test_doctor_says_ok_for_the_opencode_store_when_there_is_none_yet(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    opencode = tmp_path / "opencode"
    opencode.write_text("#!/bin/sh\necho 1.2.3\n")
    opencode.chmod(0o755)
    monkeypatch.setenv("HAGE_OPENCODE", str(opencode))
    diagnosis = preflight.diagnose(paths)
    assert diagnosis.found["opencode-store"].state == "ok"
    assert diagnosis.found["opencode-db"].state == "missing"


def test_claude_is_the_built_in_claude_extension_with_the_lowest_order(paths: Paths):
    from hage.agents import form, registry

    adapters, extension_of = registry(paths)
    assert list(adapters)[:5] == ["claude", "omp", "pi", "agy", "codex"]
    assert extension_of["claude"] == "claude"
    assert form("claude", adapters["claude"], "claude") == {
        "agent": "claude",
        "glyph": "✳",
        "brand": "#D97757",
        "icon": "/ext/claude/icon.svg",
        "paneAsks": "Its asks show here and in the pane: the first answer wins.",
        "hookNote": None,
        "interruptTitle": None,
        "steersByPosition": False,
        "extension": "claude",
    }


def test_the_registered_claude_adapter_ends_no_prompted_run_at_a_failed_compaction(paths: Paths):
    """A claude extension below the level of `prompted` would get the one-argument form (#1301)."""
    from hage.agents import registry

    failed = {
        "sessionUpdate": "tool_call_update",
        "status": "failed",
        "rawOutput": {"error": "Error during compaction: refused"},
        "_meta": {"claudeCode": {"toolName": "compact"}},
    }
    end = registry(paths)[0]["claude"].unprompted_turn_end
    assert (end(failed, prompted=True), end(failed, prompted=False)) == (None, "end_turn")


def test_core_has_no_agent_of_its_own(paths: Paths):
    import hage.agents

    assert not hasattr(hage.agents, "default_adapters")
    assert not hasattr(hage.agents, "CORE_ORDER")


@pytest.mark.usefixtures("present_agents")
def test_doctor_keeps_the_ids_of_claudes_checks(paths: Paths):
    diagnosis = preflight.diagnose(paths)
    assert {
        "claude",
        "claude-agent-acp",
        "claude-hook",
        "claude-sessions",
        "claude-channel",
    } <= set(diagnosis.found)
    assert {
        "claude-create",
        "claude-reopen",
        "claude-asks",
        "claude-discover",
        "claude-standing",
        "claude-live-delivery",
    } <= {d.feature.id for d in diagnosis.features}


def test_the_handoff_reads_claude_through_its_records_reader(paths: Paths):
    from hage.agents import registry

    adapters, _ = registry(paths)
    entries = [
        ({"type": "user", "uuid": "1", "message": {"content": "Fix it"}}, None),
        (
            {
                "type": "assistant",
                "uuid": "2",
                "parentUuid": "1",
                "message": {
                    "content": [
                        {"type": "text", "text": "On it"},
                        {"type": "tool_use", "name": "Read", "input": {"file_path": "/a"}},
                    ]
                },
            },
            None,
        ),
        (
            {
                "type": "user",
                "uuid": "3",
                "parentUuid": "2",
                "message": {"content": [{"type": "tool_result", "content": "a"}]},
            },
            None,
        ),
    ]
    assert list(adapters["claude"].records_reader(entries)) == [
        ("user", "Fix it"),
        ("assistant", "On it"),
        ("calls", 'Read(file_path="/a")'),
        ("result", "a"),
    ]


async def test_a_child_is_seeded_through_its_parents_records_reader(paths: Paths, tmp_path: Path):
    def reader(entries):
        for record, _ in entries:
            yield "user", record["said"]

    adapter = FakeAdapter()
    adapter.records_reader = reader
    adapter.can_fork = False
    adapter.read_records = lambda path: [
        {"record": json.loads(line), "said": None} for line in Path(path).read_text().splitlines()
    ]
    talk = tmp_path / "parent.jsonl"
    talk.write_text('{"said": "Find the login bug"}\n')
    async with running_daemon(paths, adapter) as daemon:
        parent = (await call(paths, "session.new", {"agent": "fake", "cwd": "/w"}))["sessionId"]
        daemon.store.set_transcript(parent, str(talk))
        assert (await call(paths, "agent.list"))["agents"][0]["seed"] is True
        child = await call(
            paths, "session.new", {"parent": parent, "agent": "fake", "start": "seed", "cwd": "/w"}
        )
    text = (paths.handoffs / child["sessionId"] / "handoff.md").read_text()
    assert "[User]: Find the login bug" in text


OLD_HOOK = (
    "from conftest import LoopingAdapter\n"
    "class Loop(LoopingAdapter):\n"
    "    agent_type = 'loop'\n"
    "    glyph, brand, icon = 'L', '#123456', 'shell.svg'\n"
    "    hook = None\n"
    "    @staticmethod\n"
    "    def unprompted_turn_end(update):\n"
    "        return 'end_turn' if 'cost' in update else None\n"
    "def register(hage):\n"
    "    hage.agents.register(Loop(), order=5)\n"
)


async def test_a_one_argument_turn_end_hook_below_its_level_still_ends_the_turn(
    paths: Paths, tmp_path: Path
):
    """Before level 146 the hook took the update only (#1301)."""
    root = tmp_path / "builtins"
    (write_ext(root, "loop", api=30, agents=["loop"], daemon=OLD_HOOK) / "shell.svg").write_text(
        "<svg/>"
    )
    async with daemon_with(paths, root) as d:
        sid = (await call(paths, "session.new", {"agent": "loop", "cwd": "/tmp"}))["sessionId"]
        session = d.adapters["loop"].created[0]
        for update in (
            chunk("hi", "m1"),
            {**usage(9), "cost": {"amount": 0.01, "currency": "USD"}},
        ):
            session.emit(update)
        await until(
            lambda: any(
                e["update"]["sessionUpdate"] == "turn_ended" for e in d.journal.read(sid).entries
            )
        )
        replay = await watched(paths, sid)
    assert kinds(replay) == ["turn_started", "agent_message_chunk", "usage_update", "turn_ended"]
    assert replay[-1]["update"]["stopReason"] == "end_turn"

from __future__ import annotations

import asyncio
import inspect
import re

import pytest
from conftest import call
from opencode_wire import (
    CWD,
    REQUEST,
    SESSION,
    Plugin,
    hage,
    intercepted_signals,
    is_live,
    live,
    none_pending,
    not_live,
    one_pending,
    pending,
    row,
    shown,
    until,
)

from hage.adapters.base import (
    Capabilities,
    Discovered,
    OperationUnavailable,
    PaneStart,
    ProcessHandle,
)
from hage.cli import RemoteError
from hage.daemon import Writer
from hage.extensions.opencode import hook as opencode_hook
from hage.extensions.opencode import store as opencode_store
from hage.extensions.opencode.adapter import OpencodeAdapter


@pytest.fixture
def store(tmp_path) -> str:
    return str(tmp_path / "data" / "opencode" / "opencode.db")


def function_text(source: str, name: str) -> str:
    found = re.search(rf"^function {name}\(.*?^}}$", source, re.DOTALL | re.MULTILINE)
    assert found, f"no function {name} in the plugin"
    return found.group(0)


def test_the_plugins_store_rule_names_the_same_variables_and_files_as_store_py() -> None:
    """Names only: the cases that run the rule need bun (test_opencode_plugin.py)."""
    plugin = opencode_hook.TEMPLATE.read_text()
    rule = function_text(plugin, "storePath")
    python = inspect.getsource(opencode_store.store_path)
    assert set(re.findall(r"env\.([A-Z_]+)", rule)) == set(
        re.findall(r'environ\.get\("([A-Z_]+)"\)', python)
    )
    assert re.search(r'^const STORE_NAME = "(.*)";$', plugin, re.MULTILINE).group(1) == (
        opencode_store.STORE
    )
    assert '".local/share"' in rule and '".local", "share"' in python
    assert '"opencode"' in rule and '"opencode"' in python
    assert '":memory:"' in rule and '":memory:"' in python


async def test_a_held_connection_makes_a_session_live_by_the_server_pid_until_it_drops(
    paths, adapter, live_pid, store
):
    async with hage(paths, adapter, store), Plugin(paths, live_pid, store) as plugin:
        turn = await plugin.start_turn()
        await is_live(paths)
        found = await row(paths)
        assert (found["agent"], found["pid"], found["cwd"]) == ("opencode", live_pid, CWD)
        await turn.close()
        await not_live(paths)


async def test_two_sessions_of_one_server_are_live_by_their_own_connections(
    paths, adapter, live_pid, store
):
    other = "ses_d6bc19000003OtherOtherOtherOt"
    async with hage(paths, adapter, store), Plugin(paths, live_pid, store) as plugin:
        first = await plugin.start_turn(SESSION)
        await is_live(paths)
        await plugin.start_turn(other)
        await is_live(paths, other)
        await first.close()
        await not_live(paths, SESSION)
        assert await live(paths, other)
        assert (await row(paths, other))["pid"] == live_pid


@pytest.mark.parametrize(
    "kind, decision, result",
    [("allow_once", "once", "ran"), ("reject_once", "reject", "not-run")],
)
async def test_a_hage_answer_reaches_the_asking_connection_and_the_dialog_end_is_the_result(
    paths, adapter, live_pid, store, kind, decision, result
):
    async with hage(paths, adapter, store), Plugin(paths, live_pid, store) as plugin:
        await plugin.start_turn()
        answer = await plugin.ask()
        ask = await one_pending(paths)
        detail = await shown(paths, ask["askId"])
        assert detail["toolCall"]["title"] == "shell(echo hvask1)"
        assert [o["kind"] for o in detail["options"]] == ["allow_once", "reject_once"]
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": kind})
        assert (await asyncio.wait_for(answer, 5))["result"]["stdout"] == {"decision": decision}
        await plugin.say("permission.replied", reply=decision, callKey=REQUEST)
        await none_pending(paths)

        async def learned() -> bool:
            return (await shown(paths, ask["askId"])).get("result") == result

        await until(learned)
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["chosenKind"]) == ("answered", kind)


async def test_an_ask_answered_at_opencodes_dialog_first_ends_there_and_a_late_answer_is_refused(
    paths, adapter, live_pid, store
):
    async with hage(paths, adapter, store), Plugin(paths, live_pid, store) as plugin:
        await plugin.start_turn()
        answer = await plugin.ask()
        ask = await one_pending(paths)
        await plugin.say("permission.replied", reply="reject", callKey=REQUEST)
        await none_pending(paths)
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["endedBy"], done["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )
        with pytest.raises(RemoteError):
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert not ((await asyncio.wait_for(answer, 5)).get("result") or {}).get("stdout")


async def test_an_ask_that_hage_opens_after_its_end_arrived_still_ends_at_the_dialog(
    paths, adapter, live_pid, store, monkeypatch
):
    async with hage(paths, adapter, store) as daemon, Plugin(paths, live_pid, store) as plugin:
        await plugin.start_turn()
        await is_live(paths)

        end_seen = asyncio.Event()
        open_ask, take_end = daemon.asks.from_hook, daemon.asks.end_calls

        async def opens_after_the_end(*args, **kwargs) -> dict:
            await end_seen.wait()
            return await open_ask(*args, **kwargs)

        def end_calls(agent_type, hook) -> None:
            take_end(agent_type, hook)
            if any(e.call_key == REQUEST for e in hook.endings):
                end_seen.set()

        monkeypatch.setattr(daemon.asks, "from_hook", opens_after_the_end)
        monkeypatch.setattr(daemon.asks, "end_calls", end_calls)

        await plugin.ask()
        await plugin.say("permission.replied", reply="reject", callKey=REQUEST)
        await asyncio.wait_for(end_seen.wait(), 5)

        async def resolved() -> bool:
            return len((await call(paths, "ask.pending"))["recentlyResolved"]) == 1

        await until(resolved)
        assert await pending(paths) == []
        [ask] = (await call(paths, "ask.pending"))["recentlyResolved"]
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["endedBy"], done["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )


async def test_a_killed_server_ends_liveness_and_its_open_ask(paths, adapter, live_pid, store):
    async with hage(paths, adapter, store):
        async with Plugin(paths, live_pid, store) as plugin:
            await plugin.start_turn()
            await is_live(paths)
            await plugin.ask()
            ask = await one_pending(paths)
        await not_live(paths)
        await none_pending(paths)
        assert (await shown(paths, ask["askId"]))["state"] != "pending"


async def test_no_hage_action_signals_the_process_of_a_held_plugin_connection(
    paths, adapter, live_pid, store, monkeypatch
):
    async with hage(paths, adapter, store) as daemon, Plugin(paths, live_pid, store) as plugin:
        await plugin.start_turn()
        await is_live(paths)
        found = await row(paths)
        assert daemon.held_pids[found["sessionId"]] == live_pid

        refused = {}
        with intercepted_signals(monkeypatch, live_pid) as signalled:
            for method, params in [
                ("session.takeOver", {}),
                ("session.takeOver", {"force": True}),
                ("session.moveToHerdr", {}),
                ("session.moveToHerdr", {"force": True}),
                ("session.stop", {}),
                ("session.cancel", {}),
            ]:
                with pytest.raises(RemoteError) as why:
                    await call(paths, method, {"sessionId": found["sessionId"], **params})
                refused[method] = str(why.value)
            await call(paths, "session.discover")
            await daemon.sweep()
        assert signalled == []
        assert set(refused) == {
            "session.takeOver",
            "session.moveToHerdr",
            "session.stop",
            "session.cancel",
        }
        assert await live(paths)


@pytest.mark.parametrize("terminal", [None, "none", "own"])
@pytest.mark.parametrize("force", [False, True])
async def test_the_end_of_a_terminal_refuses_a_held_plugin_connections_process_with_or_without_a_claim(
    paths, adapter, live_pid, store, monkeypatch, terminal, force
):
    async with hage(paths, adapter, store) as daemon, Plugin(paths, live_pid, store) as plugin:
        await plugin.start_turn()
        await is_live(paths)
        found = await row(paths)
        assert daemon.held_pids[found["sessionId"]] == live_pid
        claim = Discovered(SESSION, None, CWD, 0.0, live_pid, terminal) if terminal else None
        writer = Writer(ProcessHandle(pid=live_pid, argv=()), claim)
        with intercepted_signals(monkeypatch, live_pid) as signalled:
            with pytest.raises(OperationUnavailable, match="hage never ends it"):
                await daemon._end_terminal(
                    daemon.store.get(found["sessionId"]),
                    daemon._adapter_for("opencode"),
                    writer,
                    force,
                )
        assert signalled == []
        assert daemon.held_pids[found["sessionId"]] == live_pid


@pytest.mark.parametrize("method", ["session.takeOver", "session.moveToHerdr"])
async def test_a_hand_over_stops_at_the_held_process_when_the_adapter_allows_every_step_before(
    paths, adapter, live_pid, store, monkeypatch, method
):
    allowed = Capabilities(create=True, prompt=True, cancel=True, load=True, resume=True)
    monkeypatch.setattr(OpencodeAdapter, "static_capabilities", allowed)
    monkeypatch.setattr(OpencodeAdapter, "session_capabilities", lambda self, origin: allowed)
    monkeypatch.setattr(
        OpencodeAdapter,
        "pane_start",
        lambda self, **kw: PaneStart(argv=["opencode"], agent_session_id=None, mode=None),
    )
    async with hage(paths, adapter, store) as daemon, Plugin(paths, live_pid, store) as plugin:
        monkeypatch.setattr(daemon, "is_directory", lambda path: True)
        monkeypatch.setattr(daemon, "_probe_failure", lambda agent_type, adapter: None)
        await plugin.start_turn()
        await is_live(paths)
        found = await row(paths)
        with intercepted_signals(monkeypatch, live_pid) as signalled:
            with pytest.raises(RemoteError, match="hage never ends it"):
                await call(paths, method, {"sessionId": found["sessionId"], "force": True})
        assert signalled == []
        assert daemon.held_pids[found["sessionId"]] == live_pid

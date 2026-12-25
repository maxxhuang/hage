"""The daemon drives OpenCode sessions over the fake `opencode acp`, and reads hage's plugin in
the sessions it did not start."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import re
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from opencode_rig import Rig, until
from opencode_wire import (
    CWD,
    OTHER,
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
    rows,
    shown,
)
from opencode_wire import until as until_async
from test_opencode_adapter import Db
from waits import stays

from hage.adapters.base import (
    Capabilities,
    Discovered,
    OperationUnavailable,
    PaneStart,
    ProcessHandle,
)
from hage.cli import RemoteError
from hage.daemon import Writer
from hage.extensions.opencode import adapter as opencode_adapter
from hage.extensions.opencode import hook as opencode_hook
from hage.extensions.opencode import store as opencode_store
from hage.extensions.opencode.adapter import OpencodeAdapter


def daemon_with(paths, adapter, rig: Rig):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "opencode": rig.adapter})


def journal_text(d, sid: str) -> str:
    return "".join(
        e["update"]["content"]["text"]
        for e in d.journal.read(sid).entries
        if (e.get("update") or {}).get("sessionUpdate") == "agent_message_chunk"
    )


async def pending_ask(paths) -> dict:
    async with asyncio.timeout(20):
        while True:
            if asks := (await call(paths, "ask.pending"))["asks"]:
                return asks[0]
            await asyncio.sleep(0.02)


def work_in(tmp_path: Path) -> str:
    folder = tmp_path / "work"
    folder.mkdir(exist_ok=True)
    return str(folder)


async def new_session(paths, tmp_path: Path, mode: str | None = None) -> dict:
    params = {"agent": "opencode", "cwd": work_in(tmp_path)}
    return await call(paths, "session.new", {**params, **({"mode": mode} if mode else {})})


async def test_the_daemon_creates_steers_cancels_and_resumes(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path)
        assert (made["mode"], made["gate"]["coverage"]) == ("auto", "none")
        sid = made["sessionId"]
        done = await call(paths, "session.prompt", {"sessionId": sid, "text": "hello"})
        assert done["stopReason"] == "end_turn"

        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts()[-1:] == ["hold"], "the held turn")
        steered = await call(paths, "session.prompt", {"sessionId": sid, "text": "and this"})
        assert steered["sent"] == "steered"
        assert (await turn)["stopReason"] == "end_turn"
        assert "steered and this" in journal_text(d, sid)

        held = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts()[-1:] == ["hold"] and len(rig.prompts()) == 3, "a turn")
        await call(paths, "session.cancel", {"sessionId": sid})
        assert (await held)["stopReason"] == "cancelled"

        await call(paths, "session.stop", {"sessionId": sid})
        resumed = await call(paths, "session.resume", {"sessionId": sid})
        assert resumed["agentSessionId"] == made["agentSessionId"]
        assert [e["params"]["sessionId"] for e in rig.sent("session/resume")] == [
            made["agentSessionId"]
        ]
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_prompt_a_process_cannot_steer_is_queued_and_a_cancel_gives_it_back(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs("--no-steering", root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig):
        sid = (await new_session(paths, tmp_path))["sessionId"]
        held = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts() == ["hold"], "the held turn")
        queued = await call(paths, "session.prompt", {"sessionId": sid, "text": "later"})
        assert queued["sent"] == "queued"
        assert rig.prompts() == ["hold"]
        cancelled = await call(paths, "session.cancel", {"sessionId": sid})
        assert cancelled["notSent"] == ["later"]
        assert (await held)["stopReason"] == "cancelled"
        assert rig.prompts() == ["hold"]
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_steer_the_agent_refuses_is_reported_as_queued(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs("--steer-error", root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig):
        sid = (await new_session(paths, tmp_path))["sessionId"]
        held = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts() == ["hold"], "the held turn")
        queued = await call(paths, "session.prompt", {"sessionId": sid, "text": "later"})
        assert queued["sent"] == "queued"
        assert rig.prompts() == ["hold"]
        cancelled = await call(paths, "session.cancel", {"sessionId": sid})
        assert cancelled["notSent"] == ["later"]
        assert (await held)["stopReason"] == "cancelled"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_gated_session_asks_in_hage_with_allow_and_deny_only(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path, mode="default")
        assert made["gate"]["coverage"] == "partial"
        sid = made["sessionId"]
        turn = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "ask"}))
        ask = await pending_ask(paths)
        assert ask["kinds"] == ["allow_once", "reject_once"]
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert (await turn)["stopReason"] == "end_turn"
        assert "ran" in journal_text(d, sid)

        turn = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "ask"}))
        ask = await pending_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        assert (await turn)["stopReason"] == "cancelled"
        assert journal_text(d, sid).count("ran") == 1
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_question_is_answered_with_hage_answer(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        sid = (await new_session(paths, tmp_path, mode="default"))["sessionId"]
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "question"})
        )
        ask = await pending_ask(paths)
        await call(
            paths,
            "ask.answer",
            {"askId": ask["askId"], "kind": "answer", "answers": {"Which colour?": "red"}},
        )
        assert (await turn)["stopReason"] == "end_turn"
        assert journal_text(d, sid) == 'answered {"q0": "red"}'
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_stop_during_a_turn_leaves_no_turn_running(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig):
        sid = (await new_session(paths, tmp_path))["sessionId"]
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts() == ["hold"], "the held turn")
        await call(paths, "session.stop", {"sessionId": sid})
        await turn
        methods = [e.get("method") or e.get("fake") for e in rig.entries()]
        assert methods.index("session/cancel") < methods.index("eof")
        assert rig.fact("eof")[0]["in_turn"] is False


async def row_of(paths, session_id: str) -> dict:
    return (await call(paths, "session.list", {"ids": [session_id]}))["sessions"][0]


async def test_the_daemon_forks_a_session_that_goes_on_apart_from_its_parent(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path, mode="default")
        parent = made["sessionId"]
        await call(paths, "session.prompt", {"sessionId": parent, "text": "the parent said this"})
        rig.put_in_hages_store(made["agentSessionId"])
        d._read_paths.clear()

        fork = await call(paths, "session.new", {"parent": parent, "start": "fork"})
        child = fork["sessionId"]
        assert child != parent and fork["agentSessionId"] != made["agentSessionId"]
        assert [e["params"]["sessionId"] for e in rig.sent("session/fork")] == [
            made["agentSessionId"]
        ]
        listed = await row_of(paths, child)
        assert (listed["forked"], listed["mode"], listed["agent"]) == (True, "default", "opencode")
        assert (await row_of(paths, parent))["agentSessionId"] == made["agentSessionId"]

        done = await call(paths, "session.prompt", {"sessionId": child, "text": "the child says"})
        assert done["stopReason"] == "end_turn"
        assert "echo the child says" in journal_text(d, child)
        done = await call(paths, "session.prompt", {"sessionId": parent, "text": "and the parent"})
        assert done["stopReason"] == "end_turn"
        assert "the child says" not in journal_text(d, parent)
        for sid in (child, parent):
            await call(paths, "session.stop", {"sessionId": sid})


async def test_the_daemon_refuses_to_fork_a_parent_that_runs_a_turn(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path)
        sid = made["sessionId"]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "hello"})
        rig.put_in_hages_store(made["agentSessionId"])
        d._read_paths.clear()
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts()[-1:] == ["hold"], "the held turn")
        with pytest.raises(RemoteError, match="the session or one of its subagents works now"):
            await call(paths, "session.new", {"parent": sid, "start": "fork"})
        assert rig.sent("session/fork") == []
        await call(paths, "session.cancel", {"sessionId": sid})
        assert (await turn)["stopReason"] == "cancelled"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_the_daemon_looks_up_a_forks_parent_store_off_its_loop(
    paths, adapter, tmp_path, opencode_rigs, monkeypatch
) -> None:
    """A daemon that restarted knows no store of the session yet: the lookup opens one. The
    feed's own tasks may look on the loop; the fork's lookup must not."""
    rig = opencode_rigs(root=tmp_path / "rig")
    forking = asyncio.current_task()
    looked_by: list[asyncio.Task | None] = []
    real = opencode_adapter.holds_session

    def look(*args):
        try:
            looked_by.append(asyncio.current_task())
        except RuntimeError:
            looked_by.append(None)
        return real(*args)

    monkeypatch.setattr(opencode_adapter, "holds_session", look)
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path)
        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hello"})
        rig.put_in_hages_store(made["agentSessionId"])
        d._read_paths.clear()
        rig.adapter._where.clear()
        looked_by.clear()
        source = await d._fork_source(d.store.get(made["sessionId"]), {}, True)
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
    assert source.agent_session_id == made["agentSessionId"]
    assert looked_by and forking not in looked_by


def users_session(rig: Rig, tmp_path: Path, agent_session_id: str = "ses_users") -> Db:
    (rig.root / "user").mkdir(parents=True, exist_ok=True)
    db = Db(rig.root / "user" / "opencode.db")
    db.session(agent_session_id, title="Mine", cwd=work_in(tmp_path), idle=int(time.time() * 1000))
    return db


async def discovered_row(paths, agent_session_id: str) -> dict:
    await call(paths, "session.discover", {"since": 0})
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return next(r for r in rows if r["agentSessionId"] == agent_session_id)


async def test_a_session_of_the_users_store_is_not_resumed_and_starts_no_process(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    db = users_session(rig, tmp_path)
    async with daemon_with(paths, adapter, rig):
        listed = await discovered_row(paths, "ses_users")
        assert (listed["origin"], listed["resumable"]) == ("foreign", False)
        assert "hage cannot resume" in listed["notResumableReason"]
        for method, params in (("session.resume", {}), ("session.prompt", {"text": "hi"})):
            with pytest.raises(RemoteError, match="hage cannot resume"):
                await call(paths, method, {"sessionId": listed["sessionId"], **params})
    db.close()
    assert rig.fact("env") == []


async def test_a_session_of_the_users_store_takes_no_setting_and_is_not_forked(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    db = users_session(rig, tmp_path)
    async with daemon_with(paths, adapter, rig):
        sid = (await discovered_row(paths, "ses_users"))["sessionId"]
        with pytest.raises(RemoteError, match="hage cannot resume"):
            await call(
                paths, "session.setConfig", {"sessionId": sid, "config": {"model": "fake/other"}}
            )
        assert (await call(paths, "session.config", {"sessionId": sid}))["config"] == {}
        for method, params in (
            ("session.setMode", {"mode": "plan"}),
            ("session.cancel", {}),
            ("session.stop", {}),
        ):
            with pytest.raises(RemoteError):
                await call(paths, method, {"sessionId": sid, **params})
        with pytest.raises(RemoteError, match="hage cannot fork"):
            await call(paths, "session.new", {"parent": sid, "start": "fork"})
    db.close()
    assert rig.fact("env") == []


async def test_a_prompt_for_a_session_of_the_users_store_is_not_held_through_an_update(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    db = users_session(rig, tmp_path)
    async with daemon_with(paths, adapter, rig) as d:
        sid = (await discovered_row(paths, "ses_users"))["sessionId"]
        d.drain.begin()
        with pytest.raises(RemoteError, match="hage cannot resume"):
            await call(paths, "session.prompt", {"sessionId": sid, "text": "after the update"})
        assert d.store.held_prompts() == []
        d.drain.end()
    db.close()


async def test_a_session_open_in_a_standalone_terminal_is_not_resumed_or_taken_over(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    db = users_session(rig, tmp_path)
    table: list[ProcessHandle] = []
    tui = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        table.append(
            ProcessHandle(pid=tui.pid, argv=("opencode", "-s", "ses_users", "--standalone"))
        )
        adapters = {"fake": adapter, "opencode": rig.adapter}
        async with running_daemon(paths, adapter, scan=lambda: list(table), adapters=adapters):
            listed = await discovered_row(paths, "ses_users")
            assert (listed["pid"], listed["terminalPid"], listed["resumable"]) == (
                tui.pid,
                None,
                False,
            )
            assert "runs in a terminal" in listed["notResumableReason"]
            for method, params in (
                ("session.resume", {}),
                ("session.prompt", {"text": "hi"}),
                ("session.takeOver", {}),
            ):
                with pytest.raises(RemoteError):
                    await call(paths, method, {"sessionId": listed["sessionId"], **params})
            assert tui.returncode is None
    finally:
        tui.kill()
        await tui.wait()
        db.close()
    assert rig.fact("env") == []


STOPPED_AGO = 600.0
SESSIONS = ("ses_a", "ses_b")


class Stopped:
    """Two OpenCode sessions in one store, both marked interrupted by a daemon stop in the past."""

    def __init__(self, d, db: Db) -> None:
        self.d, self.db, self.at = d, db, time.time() - STOPPED_AGO

    def ms(self, seconds_after_stop: float) -> int:
        return int((self.at + seconds_after_stop) * 1000)

    def write(self, agent_session_id: str, seconds_after_stop: float) -> None:
        self.db.message(
            agent_session_id,
            f"{agent_session_id}-{seconds_after_stop}",
            "user",
            {"text": "more", "files": []},
            self.ms(seconds_after_stop),
        )

    async def marked(self) -> list[str]:
        await self.d._continued_elsewhere()
        return [
            agent_session_id
            for agent_session_id in SESSIONS
            if self.d.store.get(f"s_{agent_session_id}").interrupted
        ]


@pytest.fixture
def stopped(tmp_path):
    db = Db(tmp_path / "opencode.db")
    at = time.time() - STOPPED_AGO
    for agent_session_id in SESSIONS:
        db.session(agent_session_id, updated=int((at - 100) * 1000))
    os.utime(db.path, (at - 50, at - 50))
    yield db
    db.close()


@contextlib.asynccontextmanager
async def interrupted_in_one_store(paths, db: Db):
    async with running_daemon(
        paths, None, adapters={"opencode": opencode_adapter.OpencodeAdapter(db.path)}
    ) as d:
        state = Stopped(d, db)
        for agent_session_id in SESSIONS:
            d.store.adopt(
                session_id=f"s_{agent_session_id}",
                agent_type="opencode",
                agent_session_id=agent_session_id,
                cwd="/work",
                transcript_path=None,
                last_activity_at=time.time(),
                discovered_at=time.time(),
            )
            d.store.set_interrupted(f"s_{agent_session_id}", {"at": state.at, "turnCut": False})
        yield state


async def test_a_write_by_one_interrupted_session_leaves_the_marks_of_the_others_in_its_store(
    paths, stopped
) -> None:
    async with interrupted_in_one_store(paths, stopped) as state:
        assert await state.marked() == ["ses_a", "ses_b"]
        state.write("ses_a", 300)
        assert await state.marked() == ["ses_b"]
        state.write("ses_b", 400)
        assert await state.marked() == []


async def test_a_write_inside_the_grace_after_a_stop_clears_no_mark_in_a_shared_store(
    paths, stopped
) -> None:
    async with interrupted_in_one_store(paths, stopped) as state:
        state.write("ses_a", 2)
        assert await state.marked() == ["ses_a", "ses_b"]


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

        await until_async(learned)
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

        await until_async(resolved)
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
    monkeypatch.setattr(OpencodeAdapter, "refuse_resume", lambda self, *args: None)
    monkeypatch.setattr(OpencodeAdapter, "has_conversation", lambda self, *args: True)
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


async def test_a_session_hage_made_moves_to_a_standalone_pane_in_hages_data_home_with_no_hage_env(
    paths, adapter, tmp_path, opencode_rigs, monkeypatch
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path, mode="default")
        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hello"})
        rig.put_in_hages_store(made["agentSessionId"])
        monkeypatch.setattr(d, "_probe_failure", lambda agent_type, adapter: None)

        moved = await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})

        pane = moved["pane"]
        assert pane["argv"] == ["opencode", "--standalone", "-s", made["agentSessionId"]]
        assert pane["env"] == {"XDG_DATA_HOME": str(rig.adapter.home.data)}
        assert (moved["mode"], moved["runsIn"]) == ("default", "pane")


async def test_a_session_hage_made_in_auto_moves_to_a_pane_that_states_auto(
    paths, adapter, tmp_path, opencode_rigs, monkeypatch
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path, mode="auto")
        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hello"})
        rig.put_in_hages_store(made["agentSessionId"])
        monkeypatch.setattr(d, "_probe_failure", lambda agent_type, adapter: None)

        moved = await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})

        assert moved["pane"]["argv"] == [
            "opencode",
            "--auto",
            "--standalone",
            "-s",
            made["agentSessionId"],
        ]
        assert moved["mode"] == "auto"


async def test_a_session_hage_made_in_plan_is_not_ended_when_the_pane_cannot_take_it(
    paths, adapter, tmp_path, opencode_rigs, monkeypatch
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path, mode="plan")
        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hello"})
        rig.put_in_hages_store(made["agentSessionId"])
        monkeypatch.setattr(d, "_probe_failure", lambda agent_type, adapter: None)

        with pytest.raises(RemoteError, match="plan"):
            await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})

        assert made["sessionId"] in d.live
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})


async def test_a_fork_of_a_session_hage_made_resumes_in_a_standalone_pane_in_hages_data_home(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig) as d:
        made = await new_session(paths, tmp_path, mode="default")
        parent = made["sessionId"]
        await call(paths, "session.prompt", {"sessionId": parent, "text": "the parent said this"})
        rig.put_in_hages_store(made["agentSessionId"])
        d._read_paths.clear()

        fork = await call(
            paths, "session.new", {"parent": parent, "start": "fork", "runsIn": "pane"}
        )

        forked_id = rig.sent("session/fork")[0]
        assert forked_id["params"]["sessionId"] == made["agentSessionId"]
        pane = fork["pane"]
        assert pane["argv"][:3] == ["opencode", "--standalone", "-s"]
        assert pane["argv"][3] != made["agentSessionId"]
        assert pane["env"] == {"XDG_DATA_HOME": str(rig.adapter.home.data)}
        assert (fork["forked"], fork["runsIn"], fork["mode"]) == (True, "pane", "default")
        await call(paths, "session.stop", {"sessionId": parent})


@contextlib.asynccontextmanager
async def pane_process():
    pane = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        yield pane
    finally:
        with contextlib.suppress(ProcessLookupError):
            pane.kill()
        await pane.wait()


async def assert_the_pane_is_its_one_writer(paths, d, rig, table, pane, sid, opened) -> None:
    """The pane's standalone TUI runs in hage's data home: the sweep must see it as the
    session's own terminal, or the row reads ended and a resume makes a second writer."""
    table.append(ProcessHandle(pid=pane.pid, argv=tuple(opened["argv"])))
    agent_session_id = d.store.get(sid).agent_session_id
    d.store.set_transcript(sid, rig.adapter.read_path_for(agent_session_id))

    listed = await discovered_row(paths, agent_session_id)

    assert (listed["pid"], listed["live"], listed["resumable"]) == (pane.pid, True, False)
    assert d.store.get(sid).exited_at is None
    with pytest.raises(RemoteError, match="terminal"):
        await call(paths, "session.resume", {"sessionId": sid})
    assert sid not in d.live


async def test_a_session_hage_made_and_moved_to_a_pane_is_never_resumed_beside_the_pane(
    paths, adapter, tmp_path, opencode_rigs, monkeypatch
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    table: list[ProcessHandle] = []
    adapters = {"fake": adapter, "opencode": rig.adapter}
    async with (
        pane_process() as pane,
        running_daemon(paths, adapter, scan=lambda: list(table), adapters=adapters) as d,
    ):
        made = await new_session(paths, tmp_path, mode="default")
        await call(paths, "session.prompt", {"sessionId": made["sessionId"], "text": "hello"})
        rig.put_in_hages_store(made["agentSessionId"])
        monkeypatch.setattr(d, "_probe_failure", lambda agent_type, adapter: None)
        moved = await call(paths, "session.moveToHerdr", {"sessionId": made["sessionId"]})

        await assert_the_pane_is_its_one_writer(
            paths, d, rig, table, pane, made["sessionId"], moved["pane"]
        )


async def test_a_fork_into_a_pane_of_a_session_hage_made_is_never_resumed_beside_the_pane(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    table: list[ProcessHandle] = []
    adapters = {"fake": adapter, "opencode": rig.adapter}
    async with (
        pane_process() as pane,
        running_daemon(paths, adapter, scan=lambda: list(table), adapters=adapters) as d,
    ):
        made = await new_session(paths, tmp_path, mode="default")
        parent = made["sessionId"]
        await call(paths, "session.prompt", {"sessionId": parent, "text": "the parent said this"})
        rig.put_in_hages_store(made["agentSessionId"])
        d._read_paths.clear()
        fork = await call(
            paths, "session.new", {"parent": parent, "start": "fork", "runsIn": "pane"}
        )
        assert fork["agentSessionId"] == fork["pane"]["argv"][3]

        await assert_the_pane_is_its_one_writer(
            paths, d, rig, table, pane, fork["sessionId"], fork["pane"]
        )
        await call(paths, "session.stop", {"sessionId": parent})


async def listed(paths) -> list[tuple[str, bool]]:
    return [(s["sessionId"], s["live"]) for s in await rows(paths)]


@contextlib.asynccontextmanager
async def fire_server(paths, rig: Rig):
    """hage's plugin in the server of a session hage drives, where an automation fire asks."""
    server = await asyncio.create_subprocess_exec("sleep", "60")
    try:
        async with Plugin(paths, server.pid, str(rig.adapter.home.store)) as plugin:
            yield plugin, server
    finally:
        with contextlib.suppress(ProcessLookupError):
            server.kill()
        await server.wait()


@pytest.mark.parametrize(
    "kind, decision, end, result",
    [
        ("allow_once", "once", {"event": "session.tool.success"}, "ran"),
        ("reject_once", "reject", {"event": "permission.replied", "reply": "reject"}, "not-run"),
    ],
)
async def test_a_fire_ask_from_hages_plugin_waits_on_the_driven_session_and_its_answer_goes_back(
    paths, adapter, tmp_path, opencode_rigs, kind, decision, end, result
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig), fire_server(paths, rig) as (plugin, _):
        made = await new_session(paths, tmp_path, mode="default")
        native = made["agentSessionId"]
        before = await listed(paths)
        answer = await plugin.ask(session=native, server="driven")
        ask = await one_pending(paths)
        assert ask["sessionId"] == made["sessionId"]
        assert (await shown(paths, ask["askId"]))["toolCall"]["title"] == "shell(echo hvask1)"
        assert await listed(paths) == before
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": kind})
        assert (await asyncio.wait_for(answer, 5))["result"]["stdout"] == {"decision": decision}
        await plugin.tell(session=native, server="driven", callKey=REQUEST, **end)

        async def learned() -> bool:
            return (await shown(paths, ask["askId"])).get("result") == result

        await until_async(learned)
        done = await shown(paths, ask["askId"])
        assert (done["state"], done["chosenKind"]) == ("answered", kind)
        assert await live(paths, native)
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})


@pytest.mark.parametrize("method", ["session.cancel", "session.stop"])
async def test_an_interrupt_or_stop_cancels_a_driven_fire_ask_so_the_plugin_rejects_it(
    paths, adapter, tmp_path, opencode_rigs, method
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig), fire_server(paths, rig) as (plugin, _):
        made = await new_session(paths, tmp_path, mode="default")
        answer = await plugin.ask(session=made["agentSessionId"], server="driven")
        ask = await one_pending(paths)
        await call(paths, method, {"sessionId": made["sessionId"]})
        said = (await asyncio.wait_for(answer, 5))["result"]
        assert "cancelled" in (said["stdout"] or {})
        await none_pending(paths)
        assert (await shown(paths, ask["askId"]))["state"] == "cancelled"
        if method == "session.cancel":
            await call(paths, "session.stop", {"sessionId": made["sessionId"]})


async def test_a_plugin_ask_while_a_hage_prompt_runs_is_left_to_acp(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig), fire_server(paths, rig) as (plugin, _):
        made = await new_session(paths, tmp_path, mode="default")
        sid = made["sessionId"]
        turn = asyncio.create_task(call(paths, "session.prompt", {"sessionId": sid, "text": "ask"}))
        gate = await pending_ask(paths)
        answer = await plugin.ask(session=made["agentSessionId"], server="driven")
        said = (await asyncio.wait_for(answer, 5))["result"]
        assert said["stdout"] is None and said["declined"]
        assert [a["askId"] for a in await pending(paths)] == [gate["askId"]]
        await call(paths, "ask.answer", {"askId": gate["askId"], "kind": "allow_once"})
        assert (await turn)["stopReason"] == "end_turn"
        await call(paths, "session.stop", {"sessionId": sid})


async def test_a_driven_plugin_ask_for_a_session_hage_does_not_drive_is_declined_and_adopts_nothing(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig), fire_server(paths, rig) as (plugin, _):
        before = await listed(paths)
        answer = await plugin.ask(session=OTHER, server="driven")
        said = (await asyncio.wait_for(answer, 5))["result"]
        assert said["stdout"] is None and said["declined"]
        assert await pending(paths) == []
        assert await listed(paths) == before


async def test_a_fire_ask_on_a_driven_session_cannot_be_handed_back(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig), fire_server(paths, rig) as (plugin, _):
        made = await new_session(paths, tmp_path, mode="default")
        await plugin.ask(
            session=made["agentSessionId"],
            server="driven",
            subagent={"id": "ses_child", "type": "general"},
        )
        ask = await one_pending(paths)
        assert ask["canHandBack"] is False
        with pytest.raises(RemoteError, match="hage drives this session"):
            await call(paths, "ask.handBack", {"askId": ask["askId"]})
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})


async def test_the_driven_plugin_ask_ends_with_the_server(
    paths, adapter, tmp_path, opencode_rigs
) -> None:
    rig = opencode_rigs(root=tmp_path / "rig")
    async with daemon_with(paths, adapter, rig), fire_server(paths, rig) as (plugin, server):
        made = await new_session(paths, tmp_path, mode="default")
        native = made["agentSessionId"]
        await plugin.ask(session=native, server="driven")
        ask = await one_pending(paths)
        server.kill()
        await server.wait()
        await none_pending(paths)
        assert (await shown(paths, ask["askId"]))["state"] != "pending"
        await stays(lambda: live(paths, native), what="the driven session's liveness")
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})

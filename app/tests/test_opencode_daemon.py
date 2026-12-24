"""The daemon drives OpenCode sessions over the fake `opencode acp`."""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from opencode_rig import Rig, until
from test_opencode_adapter import Db

from hage.adapters.base import ProcessHandle
from hage.cli import RemoteError
from hage.extensions.opencode import adapter as opencode_adapter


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
        rig.hold(made["agentSessionId"])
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
        rig.hold(made["agentSessionId"])
        d._read_paths.clear()
        turn = asyncio.create_task(
            call(paths, "session.prompt", {"sessionId": sid, "text": "hold"})
        )
        await until(lambda: rig.prompts()[-1:] == ["hold"], "the held turn")
        with pytest.raises(RemoteError, match="turn"):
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
        rig.hold(made["agentSessionId"])
        d._read_paths.clear()
        rig.adapter._where.clear()
        looked_by.clear()
        source = await d._fork_source(d.store.get(made["sessionId"]), {}, True)
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
    assert source.agent_session_id == made["agentSessionId"]
    assert looked_by and forking not in looked_by


def users_session(rig: Rig, tmp_path: Path, agent_session_id: str = "ses_users") -> Db:
    """A session of the user's own OpenCode store, which hage's folders cannot see."""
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
        row = await discovered_row(paths, "ses_users")
        assert (row["origin"], row["resumable"]) == ("foreign", False)
        assert "hage cannot resume" in row["notResumableReason"]
        for method, params in (("session.resume", {}), ("session.prompt", {"text": "hi"})):
            with pytest.raises(RemoteError, match="hage cannot resume"):
                await call(paths, method, {"sessionId": row["sessionId"], **params})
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
            row = await discovered_row(paths, "ses_users")
            assert (row["terminalPid"], row["resumable"]) == (tui.pid, False)
            assert "hage cannot resume" in row["notResumableReason"]
            for method, params in (
                ("session.resume", {}),
                ("session.prompt", {"text": "hi"}),
                ("session.takeOver", {}),
            ):
                with pytest.raises(RemoteError):
                    await call(paths, method, {"sessionId": row["sessionId"], **params})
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

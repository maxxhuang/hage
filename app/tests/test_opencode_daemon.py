"""The daemon drives OpenCode sessions over the fake `opencode acp`."""

from __future__ import annotations

import asyncio
from pathlib import Path

from conftest import call, running_daemon
from opencode_rig import Rig, until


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

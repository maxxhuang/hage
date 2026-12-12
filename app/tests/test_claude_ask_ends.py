"""A claude ask ends where claude ends it (#61, decided in #53).

claude shows its own dialog beside the hook and does not stop the hook when the dialog
wins. Its observing hooks say what happened, keyed by `tool_use_id`: `PreToolUse` binds
the id to the ask, `PostToolUse`, `PostToolUseFailure`, `PostToolBatch` and
`PermissionDenied` end it.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.cli import RemoteError
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import Paths

SESSION = "claude-abc"
REJECTED = (
    "The user doesn't want to proceed with this tool use. The tool use was rejected"
    " (eg. if it was a file edit, the new_string was NOT written to the file)."
    " To tell you how to proceed, the user said:\nuse a dry run"
)


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "settings.json"
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(path))
    monkeypatch.setenv(claude_hook.MANAGED_ENV, str(tmp_path / "managed.json"))
    return path


def hook(
    event: str,
    tool_input: dict | None = None,
    tool_name: str = "Bash",
    session: str = SESSION,
    **extra,
) -> dict:
    payload = {
        "session_id": session,
        "transcript_path": "/tmp/project.jsonl",
        "cwd": "/tmp/project",
        "permission_mode": "default",
        "prompt_id": "p1",
        "hook_event_name": event,
        "tool_name": tool_name,
        "tool_input": {"command": "rm -rf /tmp/x"} if tool_input is None else tool_input,
    }
    if event == "PermissionRequest":
        payload["permission_suggestions"] = []
    payload.update(extra)
    return {"agent": "claude", "payload": payload}


def daemon(paths: Paths, adapter: FakeAdapter):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()})


async def asked(paths: Paths, tool_use_id: str, **kw) -> tuple[asyncio.Task, dict]:
    await call(paths, "hook.permission", hook("PreToolUse", tool_use_id=tool_use_id, **kw))
    before = {a["askId"] for a in (await call(paths, "ask.pending"))["asks"]}
    parked = asyncio.create_task(call(paths, "hook.permission", hook("PermissionRequest", **kw)))
    for _ in range(400):
        new = [a for a in (await call(paths, "ask.pending"))["asks"] if a["askId"] not in before]
        if new:
            return parked, new[0]
        await asyncio.sleep(0.01)
    raise AssertionError("no ask appeared")


async def shown(paths: Paths, ask: dict) -> dict:
    return await call(paths, "ask.show", {"askId": ask["askId"]})


async def attention(paths: Paths, ask: dict) -> str:
    rows = (await call(paths, "session.list"))["sessions"]
    return next(r for r in rows if r["sessionId"] == ask["sessionId"])["attention"]


async def test_yes_at_claudes_dialog_ends_the_ask_and_lets_the_shim_go(
    paths, adapter, settings
) -> None:
    """S4. The shim gets no decision and exits."""
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_1")
        assert (await shown(paths, ask))["toolCallId"] == "toolu_1"
        await call(
            paths,
            "hook.permission",
            hook("PostToolUse", tool_use_id="toolu_1", tool_response={"stdout": ""}),
        )
        released = await asyncio.wait_for(parked, 2)
        assert released["stdout"] is None
        ended = await shown(paths, ask)
        assert (ended["state"], ended["endedBy"], ended["result"]) == (
            "ended-elsewhere",
            "dialog",
            "ran",
        )
        assert ended["answeredBy"] is None
        assert "PostToolUse" in ended["note"]
        assert await attention(paths, ask) != "blocked-on-you"
        assert (await call(paths, "ask.pending"))["asks"] == []


async def test_the_bind_holds_when_pre_tool_use_comes_second(paths, adapter, settings) -> None:
    """The observing hooks are async, so their order against the ask is not fixed."""
    async with daemon(paths, adapter):
        parked = asyncio.create_task(call(paths, "hook.permission", hook("PermissionRequest")))
        for _ in range(400):
            if asks := (await call(paths, "ask.pending"))["asks"]:
                break
            await asyncio.sleep(0.01)
        await call(paths, "hook.permission", hook("PreToolUse", tool_use_id="toolu_9"))
        await call(paths, "hook.permission", hook("PostToolUse", tool_use_id="toolu_9"))
        assert (await asyncio.wait_for(parked, 2))["stdout"] is None
        assert (await shown(paths, asks[0]))["state"] == "ended-elsewhere"


async def test_no_with_feedback_ends_the_ask_as_not_run(paths, adapter, settings) -> None:
    """S6. The rejection reaches hage only as the batch's result text."""
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_2")
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolBatch",
                tool_calls=[
                    {
                        "tool_name": "Bash",
                        "tool_input": {"command": "rm -rf /tmp/x"},
                        "tool_use_id": "toolu_2",
                        "tool_response": REJECTED,
                    }
                ],
            ),
        )
        await asyncio.wait_for(parked, 2)
        ended = await shown(paths, ask)
        assert (ended["state"], ended["endedBy"], ended["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )
        assert "use a dry run" in ended["note"]


async def test_auto_mode_denial_is_policy(paths, adapter, settings) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_3")
        await call(
            paths,
            "hook.permission",
            hook("PermissionDenied", tool_use_id="toolu_3", reason="destructive command"),
        )
        await asyncio.wait_for(parked, 2)
        ended = await shown(paths, ask)
        assert (ended["endedBy"], ended["result"]) == ("policy", "not-run")
        assert "destructive command" in ended["note"]


async def test_a_failed_tool_still_ran(paths, adapter, settings) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asyncio.wait_for(asked(paths, "toolu_4"), 5)
        await call(
            paths,
            "hook.permission",
            hook("PostToolUseFailure", tool_use_id="toolu_4", error="exit 1", is_interrupt=False),
        )
        await asyncio.wait_for(parked, 2)
        assert (await shown(paths, ask))["result"] == "ran"


async def test_the_same_command_twice_closes_only_the_one_answered(
    paths, adapter, settings
) -> None:
    """S12: tool and input match both; only the id tells them apart."""
    async with daemon(paths, adapter):
        first_parked, first = await asked(paths, "toolu_a")
        second_parked, second = await asked(paths, "toolu_b")
        await call(paths, "hook.permission", hook("PostToolUse", tool_use_id="toolu_a"))
        await asyncio.wait_for(first_parked, 2)
        assert (await shown(paths, first))["state"] == "ended-elsewhere"
        assert (await shown(paths, second))["state"] == "pending"
        await call(paths, "ask.answer", {"askId": second["askId"], "kind": "allow_once"})
        assert (await asyncio.wait_for(second_parked, 2))["stdout"] is not None


async def test_a_plan_closes_by_id_though_its_input_differs(paths, adapter, settings) -> None:
    """S10: `ExitPlanMode` input is the plan in the hook and `{}` elsewhere."""
    plan = {"plan": "1. do it"}
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_p", tool_name="ExitPlanMode", tool_input=plan)
        await call(
            paths,
            "hook.permission",
            hook("PostToolUse", tool_name="ExitPlanMode", tool_input={}, tool_use_id="toolu_p"),
        )
        await asyncio.wait_for(parked, 2)
        assert (await shown(paths, ask))["state"] == "ended-elsewhere"


async def test_a_late_answer_is_refused_and_names_where_it_ended(paths, adapter, settings) -> None:
    """S17: nothing is sent and nothing is recorded as a hage decision."""
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_5")
        await call(paths, "hook.permission", hook("PostToolUse", tool_use_id="toolu_5"))
        await asyncio.wait_for(parked, 2)
        with pytest.raises(RemoteError) as caught:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        message = str(caught.value)
        assert "claude's own dialog" in message and "the tool ran" in message
        assert "not sent" in message
        after = await shown(paths, ask)
        assert (after["state"], after["chosenKind"], after["answeredBy"]) == (
            "ended-elsewhere",
            None,
            None,
        )


async def test_a_hage_answer_is_ended_by_hage_and_learns_its_result(
    paths, adapter, settings
) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_6")
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await asyncio.wait_for(parked, 2)
        await call(paths, "hook.permission", hook("PostToolUse", tool_use_id="toolu_6"))
        after = await shown(paths, ask)
        assert (after["state"], after["endedBy"], after["result"]) == ("answered", "hage", "ran")


async def test_a_hage_deny_read_back_in_the_batch_did_not_run(paths, adapter, settings) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_d")
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await asyncio.wait_for(parked, 2)
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolBatch",
                tool_calls=[
                    {
                        "tool_name": "Bash",
                        "tool_input": {"command": "rm -rf /tmp/x"},
                        "tool_use_id": "toolu_d",
                        "tool_response": claude_hook.DENIED,
                    }
                ],
            ),
        )
        after = await shown(paths, ask)
        assert (after["state"], after["chosenKind"], after["result"]) == (
            "answered",
            "reject_once",
            "not-run",
        )


async def test_a_hage_deny_the_dialog_beat_is_no_hage_decision(paths, adapter, settings) -> None:
    """S18: claude takes the dialog's Yes and drops the hook's later deny."""
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_r")
        await call(
            paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once", "answeredBy": "cli"}
        )
        await asyncio.wait_for(parked, 2)
        await call(paths, "hook.permission", hook("PostToolUse", tool_use_id="toolu_r"))
        after = await shown(paths, ask)
        assert (after["state"], after["endedBy"], after["result"]) == (
            "ended-elsewhere",
            "dialog",
            "ran",
        )
        assert (after["chosenKind"], after["answeredBy"]) == (None, None)
        assert "reject_once by cli" in after["note"] and "not used" in after["note"]
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolBatch",
                tool_calls=[
                    {
                        "tool_name": "Bash",
                        "tool_input": {"command": "rm -rf /tmp/x"},
                        "tool_use_id": "toolu_r",
                        "tool_response": "ok",
                    }
                ],
            ),
        )
        assert (await shown(paths, ask))["note"] == after["note"]


async def test_a_hage_allow_the_dialog_rejected_is_no_hage_decision(
    paths, adapter, settings
) -> None:
    """S17 in a race: the record must not say the opposite of what happened."""
    async with daemon(paths, adapter):
        parked, ask = await asked(paths, "toolu_n")
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await asyncio.wait_for(parked, 2)
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolBatch",
                tool_calls=[
                    {
                        "tool_name": "Bash",
                        "tool_input": {"command": "rm -rf /tmp/x"},
                        "tool_use_id": "toolu_n",
                        "tool_response": REJECTED,
                    }
                ],
            ),
        )
        after = await shown(paths, ask)
        assert (after["state"], after["endedBy"], after["result"], after["chosenKind"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
            None,
        )
        assert "use a dry run" in after["note"] and "allow_once" in after["note"]


QUESTIONS = {
    "questions": [
        {
            "question": "Which shape?",
            "header": "Shape",
            "multiSelect": False,
            "options": [
                {"label": "Circle", "description": ""},
                {"label": "Square", "description": ""},
            ],
        },
    ]
}


@pytest.mark.parametrize(
    ("used", "state"),
    [
        ({"Which shape?": "Circle"}, "answered"),
        ({"Which shape?": "Square"}, "ended-elsewhere"),
    ],
)
async def test_a_question_counts_as_hage_s_only_with_hage_s_answers(
    paths, adapter, settings, used, state
) -> None:
    async with daemon(paths, adapter):
        parked, ask = await asked(
            paths, "toolu_q", tool_name="AskUserQuestion", tool_input=QUESTIONS
        )
        await call(
            paths,
            "ask.answer",
            {"askId": ask["askId"], "kind": "answer", "answers": {"Which shape?": "Circle"}},
        )
        await asyncio.wait_for(parked, 2)
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolUse",
                tool_name="AskUserQuestion",
                tool_use_id="toolu_q",
                tool_input={**QUESTIONS, "answers": used},
            ),
        )
        after = await shown(paths, ask)
        assert (after["state"], after["result"]) == (state, "ran")


async def test_a_question_batch_without_answers_does_not_hide_the_dialogs_answers(
    paths, adapter, settings
) -> None:
    """Measured on 2.1.285: the batch's `tool_input` has no `answers`; only
    `PostToolUse` says which answers claude used."""
    async with daemon(paths, adapter):
        parked, ask = await asked(
            paths, "toolu_qb", tool_name="AskUserQuestion", tool_input=QUESTIONS
        )
        await call(
            paths,
            "ask.answer",
            {"askId": ask["askId"], "kind": "answer", "answers": {"Which shape?": "Circle"}},
        )
        await asyncio.wait_for(parked, 2)
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolBatch",
                tool_calls=[
                    {
                        "tool_name": "AskUserQuestion",
                        "tool_input": QUESTIONS,
                        "tool_use_id": "toolu_qb",
                        "tool_response": 'Your questions have been answered: "Which shape?"="Square".',
                    }
                ],
            ),
        )
        assert (await shown(paths, ask))["state"] == "answered"
        await call(
            paths,
            "hook.permission",
            hook(
                "PostToolUse",
                tool_name="AskUserQuestion",
                tool_use_id="toolu_qb",
                tool_input={**QUESTIONS, "answers": {"Which shape?": "Square"}},
            ),
        )
        assert (await shown(paths, ask))["state"] == "ended-elsewhere"


async def dropped(paths: Paths, d, transcript: Path, tool_use_id: str = "toolu_7") -> dict:
    """claude stops its hook: the shim's connection drops with no end event."""
    from hage.cli import Client

    path = {"transcript_path": str(transcript)}
    await call(paths, "hook.permission", hook("PreToolUse", tool_use_id=tool_use_id, **path))
    client = await Client.connect(paths)
    asyncio.ensure_future(client.call("hook.permission", hook("PermissionRequest", **path)))
    for _ in range(400):
        if asks := (await call(paths, "ask.pending"))["asks"]:
            break
        await asyncio.sleep(0.01)
    await client.close()
    return asks[0]


async def ended(paths: Paths, d, ask: dict) -> dict:
    for _ in range(300):
        if d.store.get_ask(ask["askId"]).state != "pending":
            break
        await asyncio.sleep(0.01)
    return await shown(paths, ask)


def rejected(path: Path, tool_use_id: str = "toolu_7") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "type": "user",
        "sessionId": SESSION,
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "is_error": True,
                    "content": claude_hook.REJECTED + ". The tool use was rejected.",
                }
            ],
        },
    }
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")


async def test_no_or_esc_at_claudes_dialog_is_the_dialog_and_not_run(
    paths, adapter, settings, tmp_path
) -> None:
    """S5, S14: No and Esc stop claude's hook; the transcript holds the rejection."""
    transcript = tmp_path / "project" / f"{SESSION}.jsonl"
    rejected(transcript)
    async with daemon(paths, adapter) as d:
        after = await ended(paths, d, await dropped(paths, d, transcript))
        assert (after["state"], after["endedBy"], after["result"]) == (
            "ended-elsewhere",
            "dialog",
            "not-run",
        )
        assert "No or Esc" in after["note"]


async def test_a_rejection_written_after_the_drop_is_still_read(
    paths, adapter, settings, tmp_path
) -> None:
    transcript = tmp_path / "project" / f"{SESSION}.jsonl"
    transcript.parent.mkdir()
    transcript.write_text("")
    async with daemon(paths, adapter) as d:
        ask = await dropped(paths, d, transcript)
        await asyncio.sleep(0.3)
        rejected(transcript)
        after = await ended(paths, d, ask)
        assert (after["state"], after["endedBy"]) == ("ended-elsewhere", "dialog")


async def test_a_subagents_rejection_is_read_from_its_own_transcript(
    paths, adapter, settings, tmp_path
) -> None:
    transcript = tmp_path / "project" / f"{SESSION}.jsonl"
    transcript.parent.mkdir()
    transcript.write_text("")
    rejected(tmp_path / "project" / SESSION / "subagents" / "agent-a1.jsonl")
    async with daemon(paths, adapter) as d:
        after = await ended(paths, d, await dropped(paths, d, transcript))
        assert (after["state"], after["endedBy"]) == ("ended-elsewhere", "dialog")


async def test_a_dropped_hook_with_no_rejection_names_nobody_and_knows_no_result(
    paths, adapter, settings, tmp_path
) -> None:
    """S15: claude exits or is killed; it writes no result for the call."""
    async with daemon(paths, adapter) as d:
        after = await ended(paths, d, await dropped(paths, d, tmp_path / "none.jsonl"))
        assert (after["state"], after["endedBy"], after["result"]) == (
            "unreachable",
            "nobody",
            "unknown",
        )


async def test_observing_events_never_wait_or_adopt(paths, adapter, settings) -> None:
    """Every tool call fires them, so they must cost nothing and decide nothing."""
    async with daemon(paths, adapter) as d:
        for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied"):
            result = await asyncio.wait_for(
                call(
                    paths,
                    "hook.permission",
                    hook(event, tool_use_id="toolu_x", session="claude-unseen"),
                ),
                2,
            )
            assert result["stdout"] is None
        await asyncio.wait_for(
            call(
                paths,
                "hook.permission",
                hook("PostToolBatch", session="claude-unseen", tool_calls=[]),
            ),
            2,
        )
        assert d.store.find_binding("claude", "claude-unseen") is None


# -- installing the observing hooks -----------------------------------------


def test_install_adds_async_observers_beside_the_ask(settings, tmp_path) -> None:
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    hooks = json.loads(settings.read_text())["hooks"]
    for event in claude_hook.OBSERVED_EVENTS:
        [group] = hooks[event]
        [entry] = group["hooks"]
        assert "matcher" not in group
        assert entry["async"] is True and entry["timeout"] <= 30
        assert claude_hook.MARKER in entry["command"]
    assert "async" not in hooks["PermissionRequest"][0]["hooks"][0]
    assert claude_hook.state(tmp_path)["observing"] is True


def test_uninstall_removes_the_observers_and_keeps_others(settings, tmp_path) -> None:
    theirs = {"hooks": [{"type": "command", "command": "their-logger"}]}
    settings.write_text(json.dumps({"hooks": {"PostToolUse": [theirs]}}))
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    result = claude_hook.uninstall(tmp_path)
    assert result["removed"] == 2 + len(claude_hook.OBSERVED_EVENTS) + len(claude_hook.TURN_EVENTS)
    assert json.loads(settings.read_text())["hooks"] == {"PostToolUse": [theirs]}


def test_an_install_without_the_stop_entry_is_stale_and_a_refresh_adds_it(
    settings, tmp_path
) -> None:
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    written = json.loads(settings.read_text())
    del written["hooks"]["Stop"]
    settings.write_text(json.dumps(written))
    before = claude_hook.state(tmp_path)
    claude_hook.ClaudeHook().refresh(tmp_path, Path("/tmp/d.sock"))
    after = claude_hook.state(tmp_path)
    assert (before["turnEnds"], before["stale"]) == (False, True)
    assert (after["turnEnds"], after["stale"]) == (True, False)
    [group] = json.loads(settings.read_text())["hooks"]["Stop"]
    assert group["hooks"][0]["async"] is True


def test_an_install_without_observers_is_partial(settings, tmp_path) -> None:
    """An entry from before #61: asks reach hage, but answers at claude's dialog do not."""
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    written = json.loads(settings.read_text())
    written["hooks"] = {"PermissionRequest": written["hooks"]["PermissionRequest"]}
    settings.write_text(json.dumps(written))
    state = claude_hook.state(tmp_path)
    assert state["available"] is True and state["observing"] is False
    assert state["partial"] is True

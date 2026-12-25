"""The `PermissionRequest` hook path: a foreign `claude` answered from the app.

The premise under test is the one the map amended: foreign sessions are unpromptable
but **not unanswerable**. Every failure here has to land back on the terminal dialog,
never on `allow`.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon
from waits import until

from hage import hook_shim
from hage.cli import RemoteError
from hage.daemon import Daemon
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import Paths
from hage.store import Store


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "settings.json"
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(path))
    monkeypatch.setenv(claude_hook.MANAGED_ENV, str(tmp_path / "managed.json"))
    return path


def raw(**overrides) -> dict:
    """What claude writes on the hook's stdin."""
    base = {
        "session_id": "claude-abc",
        "transcript_path": "/tmp/project.jsonl",
        "cwd": "/tmp/project",
        "permission_mode": "default",
        "hook_event_name": "PermissionRequest",
        "tool_name": "Bash",
        "tool_input": {"command": "rm -rf /tmp/x", "description": "clean"},
        "permission_suggestions": [],
    }
    base.update(overrides)
    return base


def payload(**overrides) -> dict:
    """What the shim sends: the agent's own payload, untouched."""
    return {"agent": "claude", "payload": raw(**overrides)}


def decision(result: dict) -> dict | None:
    stdout = result["stdout"]
    return stdout["hookSpecificOutput"]["decision"] if stdout else None


# -- the contract ------------------------------------------------------------


def test_the_ask_looks_like_an_acp_ask() -> None:
    tool_call, options = claude_hook.render_ask(raw())
    assert tool_call["kind"] == "execute"
    assert tool_call["rawInput"]["command"] == "rm -rf /tmp/x"
    assert [o["kind"] for o in options] == ["allow_once", "reject_once"]
    # No id: the hook payload carries none, and inventing one would claim a
    # correlation with the agent's own tool call that does not exist.
    assert "toolCallId" not in tool_call


def test_a_write_renders_its_own_diff(tmp_path) -> None:
    target = tmp_path / "f.txt"
    target.write_text("before\n")
    tool_call, _ = claude_hook.render_ask(
        raw(tool_name="Write", tool_input={"file_path": str(target), "content": "after\n"})
    )
    diff = tool_call["content"][0]
    assert (diff["oldText"], diff["newText"]) == ("before\n", "after\n")


def test_an_edit_shows_the_strings_the_agent_named_not_a_simulation() -> None:
    tool_call, _ = claude_hook.render_ask(
        raw(
            tool_name="Edit",
            tool_input={"file_path": "/x.py", "old_string": "a = 1", "new_string": "a = 2"},
        )
    )
    assert tool_call["content"] == [
        {"type": "diff", "path": "/x.py", "oldText": "a = 1", "newText": "a = 2"}
    ]


# Measured on claude 2.1.285: `touch` in the project and a Write outside it.
ADD_RULES = {
    "type": "addRules",
    "behavior": "allow",
    "destination": "localSettings",
    "rules": [{"toolName": "Bash", "ruleContent": "python3 -c 'print(31)'"}],
}
SET_MODE = {"type": "setMode", "mode": "acceptEdits", "destination": "session"}
ADD_DIRS = {"type": "addDirectories", "directories": ["/tmp/project"], "destination": "session"}


def test_allow_always_appears_only_with_the_rules_it_would_store() -> None:
    _, options = claude_hook.render_ask(raw(permission_suggestions=[ADD_RULES]))
    always = next(o for o in options if o["kind"] == "allow_always")
    assert "Bash" in always["name"]
    decision = claude_hook.decision_for(always, raw(permission_suggestions=[ADD_RULES]))
    assert decision["updatedPermissions"] == [ADD_RULES]


def test_allow_always_never_carries_a_session_mode_or_directory() -> None:
    """claude's own dialog offered only Yes/No for these, and allowing one `touch`
    always would have switched the whole session to acceptEdits."""
    _, options = claude_hook.render_ask(raw(permission_suggestions=[ADD_DIRS, SET_MODE]))
    assert [o["kind"] for o in options] == ["allow_once", "reject_once"]

    mixed = raw(permission_suggestions=[SET_MODE, ADD_RULES, ADD_DIRS])
    _, options = claude_hook.render_ask(mixed)
    always = next(o for o in options if o["kind"] == "allow_always")
    assert claude_hook.decision_for(always, mixed)["updatedPermissions"] == [ADD_RULES]


def test_denial_stops_the_tool_and_not_the_turn() -> None:
    decision = claude_hook.decision_for({"kind": "reject_once"}, raw())
    assert decision["behavior"] == "deny"
    assert decision["interrupt"] is False


def test_the_deny_message_names_the_user_not_the_transport() -> None:
    """The model repeats it: "Denied in hage by cli" came back as "denied by the CLI"."""
    message = claude_hook.decision_for({"kind": "reject_once"}, raw())["message"]
    assert message == "The user denied this tool call in hage."


PLAN = {"plan": "Run touch s.txt.\n", "planFilePath": "/Users/<user>/.claude/plans/p.md"}


def plan_ask(**overrides) -> dict:
    """Measured 2.1.285: an ExitPlanMode `PermissionRequest` carries no suggestions."""
    return raw(
        tool_name="ExitPlanMode",
        tool_input=PLAN,
        permission_mode="plan",
        permission_suggestions=None,
        **overrides,
    )


def test_a_plan_offers_claudes_own_three_choices_in_its_order() -> None:
    _, options = claude_hook.render_ask(plan_ask())
    assert [(o["kind"], o["label"]) for o in options] == [
        ("allow_always", "Yes, auto-accept edits"),
        ("allow_once", "Yes, manually approve edits"),
        ("reject_once", "No, keep planning"),
    ]


@pytest.mark.parametrize("kind, mode", [("allow_always", "acceptEdits"), ("allow_once", "default")])
def test_each_plan_yes_sets_the_mode_claudes_dialog_sets(kind, mode) -> None:
    """A bare allow leaves `default`, not the mode plan mode was entered from."""
    decision = claude_hook.decision_for({"kind": kind}, plan_ask())
    assert decision == {
        "behavior": "allow",
        "updatedInput": PLAN,
        "updatedPermissions": [{"type": "setMode", "mode": mode, "destination": "session"}],
    }


def test_keep_planning_tells_the_model_and_carries_the_humans_words() -> None:
    plain = claude_hook.decision_for({"kind": "reject_once"}, plan_ask())
    assert plain["message"] == "The user chose to keep planning in hage."
    said = claude_hook.decision_for({"kind": "reject_once"}, plan_ask(), feedback="Add tests.")
    assert said["message"] == "The user chose to keep planning in hage. The user said: Add tests."
    assert said["behavior"] == "deny" and said["interrupt"] is False


def test_every_claude_deny_takes_feedback_and_no_allow_does() -> None:
    for ask in (raw(), plan_ask(), raw(tool_name="AskUserQuestion", tool_input=QUESTIONS)):
        _, options = claude_hook.render_ask(ask)
        assert {o["kind"] for o in options if o.get("takesFeedback")} == {"reject_once"}
    said = claude_hook.decision_for({"kind": "reject_once"}, raw(), feedback="Use rm -i.")
    assert said["message"] == "The user denied this tool call in hage. The user said: Use rm -i."


QUESTIONS = {
    "questions": [
        {
            "question": "Which colors?",
            "header": "Colors",
            "multiSelect": True,
            "options": [{"label": "Red", "description": ""}, {"label": "Green", "description": ""}],
        },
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


def question(**overrides) -> dict:
    return raw(tool_name="AskUserQuestion", tool_input=QUESTIONS, **overrides)


def test_a_question_offers_answers_and_decline_not_allow() -> None:
    """Allowing it answered nothing: claude told the model "The user did not answer"."""
    _, options = claude_hook.render_ask(question(permission_suggestions=[ADD_RULES]))
    assert [o["kind"] for o in options] == ["answer", "reject_once"]
    assert options[0]["questions"] == [
        {
            "question": "Which colors?",
            "header": "Colors",
            "choices": ["Red", "Green"],
            "multiSelect": True,
        },
        {
            "question": "Which shape?",
            "header": "Shape",
            "choices": ["Circle", "Square"],
            "multiSelect": False,
        },
    ]


def test_a_question_answer_goes_back_in_updated_input() -> None:
    answers = {"Which colors?": "Red, Green", "Which shape?": "a triangle"}
    decision = claude_hook.decision_for({"kind": "answer"}, question(), answers)
    assert decision == {"behavior": "allow", "updatedInput": {**QUESTIONS, "answers": answers}}


# -- installing --------------------------------------------------------------


def test_install_writes_no_matcher(settings, tmp_path) -> None:
    """Regression on a silent never-fires: claude compiles a matcher as a regex, so
    `"*"` fails to compile and matches nothing, while an absent matcher matches all."""
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    group = json.loads(settings.read_text())["hooks"]["PermissionRequest"][0]
    assert "matcher" not in group
    assert claude_hook.MARKER in group["hooks"][0]["command"]
    # A kill switch for a hook nobody will ever answer, not a deadline for a human. It
    # must stay well under Node's 2^31-1 ms timer, which would otherwise fire at once.
    assert 3600 <= group["hooks"][0]["timeout"] * 1000 < 2**31 - 1


def test_install_names_the_agent(settings, tmp_path) -> None:
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    for event in ("PermissionRequest", *claude_hook.OBSERVED_EVENTS):
        [group] = json.loads(settings.read_text())["hooks"][event]
        assert " --agent claude " in group["hooks"][0]["command"]


def test_install_backs_up_and_stays_one_entry(settings, tmp_path) -> None:
    settings.write_text(json.dumps({"model": "opus"}))
    first = claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    assert Path(first["backup"]).exists()
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    written = json.loads(settings.read_text())
    assert len(written["hooks"]["PermissionRequest"]) == 1
    assert written["model"] == "opus"


def test_uninstall_removes_exactly_its_own(settings, tmp_path) -> None:
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "PermissionRequest": [
                        {"hooks": [{"type": "command", "command": "somebody-elses-hook"}]}
                    ]
                }
            }
        )
    )
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    result = claude_hook.uninstall(tmp_path)
    assert result["removed"] == 2 + len(claude_hook.OBSERVED_EVENTS) + len(claude_hook.TURN_EVENTS)
    groups = json.loads(settings.read_text())["hooks"]["PermissionRequest"]
    assert [g["hooks"][0]["command"] for g in groups] == ["somebody-elses-hook"]
    assert not claude_hook.shim_path(tmp_path).exists()


def test_prune_removes_only_the_entries_whose_shim_is_gone(settings, tmp_path) -> None:
    live, dead = tmp_path / "live", tmp_path / "dead"
    live.mkdir(), dead.mkdir()
    settings.write_text(
        json.dumps(
            {
                "model": "opus",
                "hooks": {
                    "PermissionRequest": [
                        {"hooks": [{"type": "command", "command": "somebody-elses-hook"}]}
                    ]
                },
            }
        )
    )
    claude_hook.install(live, live / "d.sock")
    claude_hook.install(dead, dead / "d.sock")
    claude_hook.shim_path(dead).unlink()
    assert claude_hook.dead_homes() == [dead]
    result = claude_hook.prune()
    assert result["removed"] == 2 + len(claude_hook.OBSERVED_EVENTS) + len(claude_hook.TURN_EVENTS)
    assert result["homes"] == [str(dead)] and Path(result["backup"]).exists()
    written = json.loads(settings.read_text())
    assert written["model"] == "opus"
    commands = [g["hooks"][0]["command"] for g in written["hooks"]["PermissionRequest"]]
    assert commands[0] == "somebody-elses-hook" and len(commands) == 2
    assert str(live / "d.sock") in commands[1]
    assert claude_hook.state(live)["available"] is True
    assert claude_hook.dead_homes() == []
    again = claude_hook.prune()
    assert again["removed"] == 0 and again["backup"] is None


def test_the_default_home_is_dead_when_its_shim_is_gone(settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    default = tmp_path / ".hage"
    default.mkdir()
    claude_hook.install(default, default / "d.sock")
    assert claude_hook.dead_homes() == []
    claude_hook.shim_path(default).unlink()
    assert claude_hook.dead_homes() == [default]


def test_another_home_sees_and_touches_only_its_own_entry(settings, tmp_path) -> None:
    live, test = tmp_path / "live", tmp_path / "test"
    live.mkdir(), test.mkdir()
    claude_hook.install(live, live / "d.sock")
    assert claude_hook.state(test)["installed"] is False
    claude_hook.install(test, test / "d.sock")
    commands = [
        g["hooks"][0]["command"]
        for g in json.loads(settings.read_text())["hooks"]["PermissionRequest"]
    ]
    assert len(commands) == 2 and any(str(live / "d.sock") in c for c in commands)
    claude_hook.uninstall(test)
    [group] = json.loads(settings.read_text())["hooks"]["PermissionRequest"]
    assert str(live / "d.sock") in group["hooks"][0]["command"]
    assert claude_hook.state(live)["available"] is True


def test_a_switched_off_hook_is_reported_unavailable_not_installed(settings, tmp_path) -> None:
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    assert claude_hook.state(tmp_path)["available"] is True
    settings.write_text(json.dumps({**json.loads(settings.read_text()), "disableAllHooks": True}))
    state = claude_hook.state(tmp_path)
    assert state["installed"] is True and state["available"] is False
    assert "disableAllHooks" in state["disabledBy"]


def test_managed_settings_can_shut_it_off(settings, tmp_path, monkeypatch) -> None:
    claude_hook.install(tmp_path, Path("/tmp/d.sock"))
    Path(os.environ[claude_hook.MANAGED_ENV]).write_text(
        json.dumps({"allowManagedHooksOnly": True})
    )
    assert "allowManagedHooksOnly" in claude_hook.state(tmp_path)["disabledBy"]


# -- the daemon's half -------------------------------------------------------


async def hooked(paths: Paths, adapter: FakeAdapter):
    return running_daemon(paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()})


async def test_a_prompt_from_an_unknown_session_adopts_it_and_waits(
    paths, adapter, settings
) -> None:
    async with await hooked(paths, adapter):
        asking = asyncio.create_task(call(paths, "hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        listed = (await call(paths, "session.list"))["sessions"]
        row = next(s for s in listed if s["sessionId"] == ask["sessionId"])
        assert row["origin"] == "foreign" and row["agent"] == "claude"
        # The whole point of the path, visible without opening anything.
        assert row["attention"] == "blocked-on-you"

        answered = await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert answered["kind"] == "allow_once"
        result = await asking
        assert decision(result)["behavior"] == "allow"
        assert decision(result)["updatedInput"]["command"] == "rm -rf /tmp/x"
        assert result["stdout"]["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"


async def test_a_session_adopted_from_a_prompt_is_filed_under_its_task(
    paths, adapter, settings
) -> None:
    async with await hooked(paths, adapter):
        made = await call(
            paths, "task.new", {"description": "the project", "roots": ["/tmp/project"]}
        )
        asking = asyncio.create_task(call(paths, "hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        row = next(
            s
            for s in (await call(paths, "session.list"))["sessions"]
            if s["sessionId"] == ask["sessionId"]
        )
        assert row["taskId"] == made["taskId"] and row["taskAssignedBy"] == "rule"
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await asking


async def test_a_question_answered_in_hage_reaches_claude_and_the_record(
    paths, adapter, settings
) -> None:
    async with await hooked(paths, adapter):
        asking = asyncio.create_task(
            call(
                paths, "hook.permission", payload(tool_name="AskUserQuestion", tool_input=QUESTIONS)
            )
        )
        ask = await _wait_for_ask(paths)
        with pytest.raises(RemoteError):
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        with pytest.raises(RemoteError, match="not answered"):
            await call(
                paths,
                "ask.answer",
                {"askId": ask["askId"], "kind": "answer", "answers": {"Which colors?": "Red"}},
            )
        answers = {"Which colors?": "Red", "Which shape?": "Circle"}
        await call(
            paths, "ask.answer", {"askId": ask["askId"], "kind": "answer", "answers": answers}
        )
        result = await asking
        assert decision(result)["updatedInput"]["answers"] == answers
        shown = await call(paths, "ask.show", {"askId": ask["askId"]})
        assert (shown["chosenKind"], shown["answers"]) == ("answer", answers)


async def test_denying_comes_back_as_deny(paths, adapter, settings) -> None:
    async with await hooked(paths, adapter):
        asking = asyncio.create_task(call(paths, "hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        result = await asking
        assert decision(result)["behavior"] == "deny"


async def test_feedback_with_a_deny_reaches_claude_and_the_record(paths, adapter, settings) -> None:
    async with await hooked(paths, adapter):
        asking = asyncio.create_task(
            call(paths, "hook.permission", payload(tool_name="ExitPlanMode", tool_input=PLAN))
        )
        ask = await _wait_for_ask(paths)
        with pytest.raises(RemoteError, match="cannot receive text"):
            await call(
                paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "feedback": "go"}
            )
        await call(
            paths,
            "ask.answer",
            {"askId": ask["askId"], "kind": "reject_once", "feedback": "  Split it in two.  "},
        )
        result = await asking
        assert decision(result)["message"].endswith("The user said: Split it in two.")
        shown = await call(paths, "ask.show", {"askId": ask["askId"]})
        assert (shown["chosenKind"], shown["feedback"]) == ("reject_once", "Split it in two.")


async def test_a_plan_allowed_in_hage_sets_the_mode_it_named(paths, adapter, settings) -> None:
    async with await hooked(paths, adapter):
        asking = asyncio.create_task(
            call(paths, "hook.permission", payload(tool_name="ExitPlanMode", tool_input=PLAN))
        )
        ask = await _wait_for_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_always"})
        result = await asking
        assert decision(result)["updatedPermissions"][0]["mode"] == "acceptEdits"


async def test_a_session_hage_drives_is_declined_on_the_spot(paths, adapter, settings) -> None:
    """The app is already being asked over ACP. A second ask here would put the same
    call in front of the human twice and let one answer beat the other."""
    from hage.daemon import LiveSession

    async with await hooked(paths, adapter) as d:
        d.store.create_session(
            session_id="s_owned",
            agent_type="claude",
            origin="created",
            cwd="/tmp",
            mode="default",
            created_at=1.0,
        )
        d.store.bind_agent_session("s_owned", "claude-abc")
        d.live["s_owned"] = LiveSession("s_owned")
        result = await call(paths, "hook.permission", payload())
        assert result["stdout"] is None
        assert "driven by the app" in result["declined"]
        assert d.store.pending_asks() == []


async def test_a_created_session_resumed_in_a_terminal_asks_through_the_hook(
    paths, adapter, settings
) -> None:
    """hage does not drive it now, so nobody asks over ACP: the hook is the only way."""
    async with await hooked(paths, adapter) as d:
        d.store.create_session(
            session_id="s_owned",
            agent_type="claude",
            origin="created",
            cwd="/tmp",
            mode="default",
            created_at=1.0,
        )
        d.store.bind_agent_session("s_owned", "claude-abc")
        asking = asyncio.create_task(call(paths, "hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        assert ask["sessionId"] == "s_owned"
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await asking


async def test_an_ask_lives_as_long_as_the_agent_holds_it_open(paths, adapter, settings) -> None:
    """No clock. The app must not report that a question is over while the agent is
    still sitting at its dialog — that is a claim about a managed agent that nothing
    observed."""
    from hage.cli import Client

    async with await hooked(paths, adapter) as d:
        client = await Client.connect(paths)
        asyncio.ensure_future(client.call("hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await asyncio.sleep(0.5)
        assert d.store.get_ask(ask["askId"]).state == "pending"
        # Still answerable, however long it has been.
        answered = await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert answered["kind"] == "allow_once"
        await client.close()


async def test_a_shim_that_goes_away_does_not_leave_the_ask_answerable(
    paths, adapter, settings
) -> None:
    """The agent's hook can die before the wait ends — claude kills it, or the session
    exits, or the human answers at the dialog. The socket closing is the only signal,
    and after it there is nobody to hand a decision to."""
    from hage.cli import Client

    async with await hooked(paths, adapter) as d:
        client = await Client.connect(paths)
        asyncio.ensure_future(client.call("hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await client.close()

        for _ in range(200):
            if d.store.get_ask(ask["askId"]).state != "pending":
                break
            await asyncio.sleep(0.01)
        resolved = d.store.get_ask(ask["askId"])
        assert resolved.state != "pending", "the ask outlived the shim that was waiting"
        assert "no longer listening" in (resolved.note or "")


async def test_an_answer_that_cannot_be_delivered_is_refused(paths, adapter, settings) -> None:
    """Accepting it would be the worst kind of wrong: the app reports success, the
    record claims a human decided, and the agent sits at its dialog forever."""
    from hage.cli import Client

    async with await hooked(paths, adapter):
        client = await Client.connect(paths)
        asyncio.ensure_future(client.call("hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await client.close()
        await asyncio.sleep(0.2)

        with pytest.raises(RemoteError) as caught:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "no longer listening" in str(caught.value)


async def test_an_unreachable_ask_explains_itself(paths, adapter, settings) -> None:
    """The failure a human walks into having done nothing. A bare state name told them
    nothing about an agent they can see still waiting."""
    from hage.cli import Client

    async with await hooked(paths, adapter):
        client = await Client.connect(paths)
        asyncio.ensure_future(client.call("hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await client.close()
        await _wait_until_closed(paths, ask)
        with pytest.raises(RemoteError) as caught:
            await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert "still be sitting at that dialog" in str(caught.value)


async def test_pending_says_what_it_can_no_longer_reach(paths, adapter, settings) -> None:
    """`nothing waiting on you` is misleading while an agent is visibly still blocked."""
    from hage.cli import Client

    async with await hooked(paths, adapter):
        client = await Client.connect(paths)
        asyncio.ensure_future(client.call("hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await client.close()
        await _wait_until_closed(paths, ask)
        listed = await call(paths, "ask.pending")
        assert listed["asks"] == []
        missed = listed["recentlyResolved"]
        assert [a["state"] for a in missed] == ["unreachable"]
        assert missed[0]["command"] == "rm -rf /tmp/x"


async def test_a_parked_ask_is_never_given_a_deadline(
    paths, adapter, settings, monkeypatch
) -> None:
    """The wait was set three times — 10 s, 600 s, 3600 s — and each time an agent was
    found still waiting after it. The number was never the problem; having one was.

    Checking that no constant is *named* `DEFAULT_WAIT` does not catch this: a wait
    written inline passes that check and strands an agent exactly as before. Nothing in
    `src/` schedules a deadline anywhere, so recording that none is taken while an ask is
    parked states the rule directly — and fails saying which deadline was taken.
    """
    from hage.cli import Client

    deadlines: list[float | None] = []
    real_wait_for = asyncio.wait_for

    async def recording(awaitable, timeout, *a, **kw):
        deadlines.append(timeout)
        return await real_wait_for(awaitable, timeout, *a, **kw)

    monkeypatch.setattr(asyncio, "wait_for", recording)

    async with await hooked(paths, adapter) as d:
        client = await Client.connect(paths)
        asyncio.ensure_future(client.call("hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        assert deadlines == [], f"the parked ask was given a deadline of {deadlines}"
        assert d.store.get_ask(ask["askId"]).state == "pending"

        # Answerable still, which is what staying pending is for.
        answered = await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        assert answered["kind"] == "allow_once"


async def test_a_failing_test_that_leaves_a_client_open_fails_instead_of_hanging(
    paths, adapter, settings
) -> None:
    """The worst case for a teardown: the client holds a parked ask, so it waits on the
    daemon with no deadline, and the test fails before it closes the client."""
    from hage.cli import Client

    async def a_failing_test() -> None:
        async with await hooked(paths, adapter):
            client = await Client.connect(paths)
            asyncio.ensure_future(client.call("hook.permission", payload()))
            await _wait_for_ask(paths)
            raise AssertionError("the test's own failure")

    with pytest.raises(AssertionError, match="own failure"):
        async with asyncio.timeout(5):
            await a_failing_test()


async def test_there_is_no_wait_to_configure(paths, adapter, settings) -> None:
    """The wait was set three times — 10 s, 600 s, 3600 s — and each time an agent was
    found still waiting after it. The number was never the problem; having one was."""
    from hage import daemon as daemon_module
    from hage.extensions.claude import hook as claude_hook

    assert not hasattr(claude_hook, "DEFAULT_WAIT")
    assert not hasattr(daemon_module, "HOOK_WAIT_MAX")
    async with await hooked(paths, adapter):
        installed = await call(paths, "hook.install", {"agent": "claude"})
        entry = json.loads(settings.read_text())["hooks"]["PermissionRequest"][0]["hooks"][0]
        assert "--wait" not in entry["command"]
        assert str(paths.socket) in entry["command"] and installed["shim"] in entry["command"]


async def test_hook_prune_over_the_socket_removes_only_dead_entries(
    paths, adapter, settings, tmp_path
) -> None:
    gone = tmp_path / "gone"
    gone.mkdir()
    claude_hook.install(gone, gone / "d.sock")
    claude_hook.shim_path(gone).unlink()
    async with await hooked(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        pruned = (await call(paths, "hook.prune", {"agent": "claude"}))["pruned"]
        assert pruned["claude"]["homes"] == [str(gone)]
        status = await call(paths, "hook.status")
        assert status["hooks"]["claude"]["available"] is True
        everyone = (await call(paths, "hook.prune"))["pruned"]
        assert everyone["claude"]["removed"] == 0


async def test_a_daemon_that_stops_hands_its_asks_back(paths, adapter, settings) -> None:
    async with await hooked(paths, adapter) as d:
        asking = asyncio.create_task(call(paths, "hook.permission", payload()))
        ask = await _wait_for_ask(paths)
        await d.shutdown()
        with_result = await asking
        assert with_result["stdout"] is None
        ended = d.store.get_ask(ask["askId"])
        assert (ended.state, ended.ended_by, ended.result) == ("unreachable", "nobody", "unknown")


async def test_a_cancelled_daemon_hands_back_an_ask_a_shim_is_holding_open(
    paths, adapter, settings
) -> None:
    """The first SIGINT cancels serve(). The shim waits on us with no deadline, so a
    daemon that waited for the shim to hang up first would never exit."""
    d = Daemon(
        paths, Store.open(paths.db), {"fake": adapter, "claude": ClaudeAdapter()}, scan=lambda: []
    )
    serving = asyncio.create_task(d.serve())
    for _ in range(200):
        if paths.socket.exists():
            break
        await asyncio.sleep(0.01)
    asking = asyncio.create_task(call(paths, "hook.permission", payload()))
    ask = await _wait_for_ask(paths)
    serving.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(serving), timeout=2)
    except asyncio.CancelledError:
        pass
    except TimeoutError:
        serving.cancel()
        asking.cancel()
        pytest.fail("the daemon was still waiting on the shim")
    assert (await asyncio.wait_for(asking, timeout=2))["stdout"] is None
    assert d.store.get_ask(ask["askId"]).state == "unreachable"
    d.store.close()


async def test_install_and_uninstall_over_the_socket(paths, adapter, settings) -> None:
    async with await hooked(paths, adapter):
        installed = await call(paths, "hook.install", {"agent": "claude"})
        assert installed["state"]["available"] is True
        command = json.loads(settings.read_text())["hooks"]["PermissionRequest"][0]["hooks"][0][
            "command"
        ]
        assert str(paths.socket) in command and installed["shim"] in command
        status = await call(paths, "hook.status")
        assert status["hooks"]["claude"]["installed"] is True
        removed = await call(paths, "hook.uninstall", {"agent": "claude"})
        assert (
            removed["removed"]
            == 2 + len(claude_hook.OBSERVED_EVENTS) + len(claude_hook.TURN_EVENTS)
            and removed["state"]["installed"] is False
        )


async def test_a_stale_shim_is_replaced_when_the_daemon_starts(paths, adapter, settings) -> None:
    """The entry in settings.json names the shim's path, not its version, so replacing
    the file is enough: an older shim speaks a message shape this daemon no longer reads."""
    claude_hook.install(paths.home, paths.socket)
    entry = settings.read_text()
    shim = claude_hook.shim_path(paths.home)
    shim.write_text("# shim version 2\n")
    async with await hooked(paths, adapter):
        assert shim.read_text() == Path(hook_shim.__file__).read_text()
        assert (await call(paths, "hook.status"))["hooks"]["claude"]["stale"] is False
    assert settings.read_text() == entry


async def test_an_entry_from_before_the_agent_flag_is_rewritten_when_the_daemon_starts(
    paths, adapter, settings
) -> None:
    """The shim sends no agent of its own: an entry without `--agent` would be declined."""
    claude_hook.install(paths.home, paths.socket)
    settings.write_text(settings.read_text().replace(" --agent claude", ""))
    assert claude_hook.state(paths.home)["stale"] is True
    async with await hooked(paths, adapter):
        assert (await call(paths, "hook.status"))["hooks"]["claude"]["stale"] is False
    commands = [
        g["hooks"][0]["command"]
        for groups in json.loads(settings.read_text())["hooks"].values()
        for g in groups
    ]
    assert commands and all(" --agent claude " in c for c in commands)


async def test_an_entry_without_the_cursor_skip_is_rewritten_when_the_daemon_starts(
    paths, adapter, settings
) -> None:
    """An entry from before the skip would let a Cursor payload through to the daemon."""
    claude_hook.install(paths.home, paths.socket)
    settings.write_text(settings.read_text().replace(f" {claude_hook.SKIP_CURSOR}", ""))
    assert claude_hook.state(paths.home)["stale"] is True
    async with await hooked(paths, adapter):
        assert (await call(paths, "hook.status"))["hooks"]["claude"]["stale"] is False
    assert all(
        claude_hook.SKIP_CURSOR in g["hooks"][0]["command"]
        for groups in json.loads(settings.read_text())["hooks"].values()
        for g in groups
    )


async def test_a_hook_call_that_names_no_agent_is_declined(paths, adapter, settings) -> None:
    async with await hooked(paths, adapter):
        result = await call(paths, "hook.permission", {"payload": raw()})
        assert result["stdout"] is None and "names no agent" in result["declined"]
        assert (await call(paths, "ask.pending"))["asks"] == []


async def test_omp_installs_a_reporter_that_never_decides(
    paths, adapter, settings, tmp_path, monkeypatch
) -> None:
    """omp's tool-call hook is deny-only, fails closed on error, and hangs the session on
    a slow hook, so hage never registers it: the extension only reports omp's own dialog."""
    from hage.extensions.omp import hook as omp_hook
    from hage.extensions.omp.adapter import OmpAdapter

    monkeypatch.setenv(omp_hook.EXTENSIONS_ENV, str(tmp_path / "ext"))
    async with running_daemon(paths, adapter, adapters={"omp": OmpAdapter()}):
        installed = await call(paths, "hook.install", {"agent": "omp"})
        assert installed["state"]["available"] is True
        text = Path(installed["shim"]).read_text()
        assert str(paths.socket) in text and 'pi.on("tool_call"' not in text


# -- the shim itself ---------------------------------------------------------


async def test_the_shim_speaks_to_the_daemon_end_to_end(paths, adapter, settings) -> None:
    """The real binary contract: hook JSON on stdin, claude's decision envelope on
    stdout, run by a bare interpreter that knows nothing about this package."""
    async with await hooked(paths, adapter):
        hook_input = {
            "session_id": "claude-live",
            "transcript_path": "/tmp/t.jsonl",
            "cwd": "/tmp",
            "permission_mode": "default",
            "hook_event_name": "PermissionRequest",
            "tool_name": "Write",
            "tool_input": {"file_path": "/tmp/new.txt", "content": "hi"},
            "permission_suggestions": [],
        }
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            hook_shim.__file__,
            "--agent",
            "claude",
            "--socket",
            str(paths.socket),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env={"PATH": os.environ["PATH"]},
        )
        proc.stdin.write(json.dumps(hook_input).encode())
        proc.stdin.close()
        ask = await _wait_for_ask(paths)
        await call(paths, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        out, _ = await asyncio.wait_for(proc.communicate(), 20)
        assert proc.returncode == 0
        written = json.loads(out)["hookSpecificOutput"]
        assert written["hookEventName"] == "PermissionRequest"
        assert written["decision"]["behavior"] == "allow"


async def test_the_shim_names_the_home_its_agent_runs_under(paths, adapter, settings) -> None:
    """An agent started for another hage home is that home's (#140): this daemon is silent."""
    other = "/tmp/hage-other-home"
    async with await hooked(paths, adapter):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            hook_shim.__file__,
            "--agent",
            "claude",
            "--socket",
            str(paths.socket),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "HAGE_HOME": other},
        )
        out, _ = await asyncio.wait_for(proc.communicate(json.dumps(raw()).encode()), 20)
        assert proc.returncode == 0 and out == b""
        assert (await call(paths, "ask.pending"))["asks"] == []


def test_the_shim_says_nothing_when_no_daemon_is_listening(tmp_path) -> None:
    """Silence is the whole safety property: claude falls through to its own dialog."""
    done = subprocess.run(
        [sys.executable, hook_shim.__file__, "--socket", str(tmp_path / "nope.sock")],
        input=json.dumps({"session_id": "x", "tool_name": "Bash", "tool_input": {}}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0 and done.stdout == ""


CURSOR_EVENTS = [
    ("preToolUse", {"tool_name": "Shell", "tool_input": {"command": "ls"}, "tool_use_id": "t1"}),
    ("postToolUse", {"tool_name": "Shell", "tool_output": "{}", "tool_use_id": "t1"}),
    ("stop", {"status": "completed", "loop_count": 0}),
    ("sessionStart", {"session_id": "conv-1"}),
    ("sessionEnd", {"reason": "completed"}),
]
CURSOR_COMMON = {
    "conversation_id": "conv-1",
    "generation_id": "gen-1",
    "cursor_version": "2026.11.22-e9042b2",
    "workspace_roots": ["/tmp/project"],
    "transcript_path": None,
}
# The events of claude's two entries: the permission ask and the standing text.
CLAUDE_ENTRIES = (claude_hook.HOOK_EVENT, claude_hook.STANDING_EVENT)


@pytest.fixture
def stand_in_socket():
    """A listening socket that records every connection the shim opens to it."""
    directory = tempfile.mkdtemp(dir="/tmp")
    path = os.path.join(directory, "d.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(8)
    server.setblocking(False)
    yield path, server
    server.close()
    shutil.rmtree(directory, ignore_errors=True)


def _run_shim(
    argv: list[str], stdin: str, server: socket.socket, env: dict[str, str] | None = None
) -> tuple[int, str, bool]:
    """Runs the shim; True when it connected to the stand-in. A connection gets EOF at once."""
    proc = subprocess.Popen(
        [sys.executable, hook_shim.__file__, *argv],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={"PATH": os.environ["PATH"], **(env or {})},
    )
    proc.stdin.write(stdin)
    proc.stdin.close()
    connected = False
    deadline = time.monotonic() + 20
    while proc.poll() is None and time.monotonic() < deadline:
        try:
            conn, _ = server.accept()
        except BlockingIOError:
            time.sleep(0.01)
            continue
        connected = True
        conn.close()
    out, _ = proc.communicate(timeout=20)
    return proc.returncode, out, connected


def installed_argv(settings: Path, tmp_path: Path, socket_path: str, event: str) -> list[str]:
    """The arguments after the shim path of claude's entry for `event`, as the install wrote it."""
    claude_hook.install(tmp_path, Path(socket_path))
    command = json.loads(settings.read_text())["hooks"][event][-1]["hooks"][0]["command"]
    return shlex.split(command, comments=True)[1:]


@pytest.mark.parametrize("event", CLAUDE_ENTRIES)
@pytest.mark.parametrize(("event_name", "body"), CURSOR_EVENTS)
def test_the_claude_entries_step_aside_for_a_cursor_payload(
    settings, tmp_path, stand_in_socket, event, event_name, body
) -> None:
    """Cursor runs claude's hook file (#783), so the entries the install writes must leave a
    Cursor payload alone: no call, no text. The guard covers the one pair that reaches: a hook
    file another agent also reads (cursor-hooks §2)."""
    path, server = stand_in_socket
    cursor = {**CURSOR_COMMON, **body, "hook_event_name": event_name}
    argv = installed_argv(settings, tmp_path, path, event)
    code, out, connected = _run_shim(argv, json.dumps(cursor), server)
    assert (code, out, connected) == (0, "", False)


@pytest.mark.parametrize("event", CLAUDE_ENTRIES)
def test_the_claude_entries_still_call_the_daemon_for_a_claude_payload(
    settings, tmp_path, stand_in_socket, event
) -> None:
    """The control: the same entries, with claude's own payload, do reach the daemon."""
    path, server = stand_in_socket
    argv = installed_argv(settings, tmp_path, path, event)
    code, out, connected = _run_shim(argv, json.dumps(raw()), server)
    assert (code, out, connected) == (0, "", True)


def test_a_shim_steps_aside_for_the_key_and_the_event_case_its_install_names(
    stand_in_socket,
) -> None:
    path, server = stand_in_socket
    by_key = ["--agent", "x", "--skip-if-key", "marker", "--socket", path]
    by_case = ["--agent", "x", "--skip-if-event-case", "lower", "--socket", path]
    assert _run_shim(by_key, json.dumps({"marker": 1}), server) == (0, "", False)
    assert _run_shim(by_case, json.dumps({"hook_event_name": "preToolUse"}), server) == (
        0,
        "",
        False,
    )


def test_a_shim_asks_for_a_payload_its_install_does_not_name(stand_in_socket) -> None:
    path, server = stand_in_socket
    argv = ["--agent", "x", "--skip-if-key", "marker", "--socket", path]
    body = json.dumps({"hook_event_name": "preToolUse"})
    assert _run_shim(argv, body, server) == (0, "", True)


def test_the_shim_never_answers_on_garbage(tmp_path) -> None:
    done = subprocess.run(
        [sys.executable, hook_shim.__file__, "--socket", str(tmp_path / "nope.sock")],
        input="not json at all",
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0 and done.stdout == ""


async def _pending_ask(paths: Paths) -> dict | None:
    asks = (await call(paths, "ask.pending"))["asks"]
    return asks[0] if asks else None


async def _wait_for_ask(paths: Paths) -> dict:
    return await until(lambda: _pending_ask(paths), seconds=30, what="an ask")


async def _wait_until_closed(paths: Paths, ask: dict) -> None:
    """A dropped claude ask is pending while hage looks for a rejection in the transcript."""
    for _ in range(300):
        if (await call(paths, "ask.show", {"askId": ask["askId"]}))["state"] != "pending":
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the ask never closed")


def test_the_shim_parses_on_the_python3_of_macos():
    """The agent runs the shim with the first `python3` on its PATH; on macOS that can be the
    system's 3.9, so the shim keeps to 3.9 syntax, whatever the package's own target is."""
    import ast

    ast.parse(Path(hook_shim.__file__).read_text(), feature_version=(3, 9))


@pytest.mark.parametrize("event", ["preToolUse", "postToolUse", "stop"])
def test_an_observer_steps_aside_for_a_session_hage_started(stand_in_socket, event) -> None:
    """Cursor's tool events are observed only where hage did not start the session: the
    process hage starts carries HAGE_STARTED, and the shim sends nothing."""
    path, server = stand_in_socket
    argv = ["--agent", "cursor", "--event", event, "--unless-env", "HAGE_STARTED", "--socket", path]
    body = {**CURSOR_COMMON, "hook_event_name": event}
    code, out, connected = _run_shim(argv, json.dumps(body), server, env={"HAGE_STARTED": "1"})
    assert (code, out, connected) == (0, "", False)


def test_an_observer_reports_a_session_hage_did_not_start(stand_in_socket) -> None:
    path, server = stand_in_socket
    argv = ["--agent", "cursor", "--event", "preToolUse", "--unless-env", "HAGE_STARTED"]
    body = {**CURSOR_COMMON, "hook_event_name": "preToolUse"}
    code, out, connected = _run_shim([*argv, "--socket", path], json.dumps(body), server)
    assert (code, out, connected) == (0, "", True)

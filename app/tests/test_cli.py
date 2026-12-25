"""The CLI as a user runs it, against a real daemon on a real socket."""

from __future__ import annotations

import asyncio
import time

import pytest
from conftest import FAKE_TEMP_ROOT, call

from hage.cli import RemoteError, _main
from hage.daemon import Daemon
from hage.paths import Paths


async def test_ls_prints_the_agents_own_id_beside_the_apps(daemon: Daemon, paths: Paths, capsys):
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    assert await _main(["--home", str(paths.home), "ls"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "NATIVE" in next(line for line in lines if line.startswith("SESSION"))
    row = next(line for line in lines if line.startswith(created["sessionId"]))
    assert created["agentSessionId"] in row.split()


async def test_ls_calls_a_live_session_that_wrote_nothing_for_a_day_silent(
    daemon: Daemon, paths: Paths, capsys
):
    quiet = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    busy = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    daemon.store.set_activity(quiet["sessionId"], time.time() - 2 * 86400)
    daemon.store.set_activity(busy["sessionId"], time.time())
    assert await _main(["--home", str(paths.home), "ls"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "live silent" in next(line for line in lines if line.startswith(quiet["sessionId"]))
    assert "silent" not in next(line for line in lines if line.startswith(busy["sessionId"]))


async def test_ls_hides_temp_folder_sessions_until_asked(daemon: Daemon, paths: Paths, capsys):
    created = await call(paths, "session.new", {"agent": "fake", "cwd": f"{FAKE_TEMP_ROOT}/x"})
    assert await _main(["--home", str(paths.home), "ls"]) == 0
    out = capsys.readouterr()
    assert created["sessionId"] not in out.out
    assert "1 session(s) in temp folders hidden; --temp shows them" in out.err
    assert await _main(["--home", str(paths.home), "ls", "--temp"]) == 0
    assert created["sessionId"] in capsys.readouterr().out


HEREDOC = "cat > notes.md <<'EOF'\n" + "a line of the note\n" * 7 + "EOF"


async def _ask(daemon: Daemon, paths: Paths, adapter, command: str) -> str:
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    asyncio.ensure_future(
        adapter.created[-1].request_permission(
            {
                "toolCallId": "t1",
                "kind": "execute",
                "title": "Bash",
                "rawInput": {"command": command},
            },
            [
                {"optionId": "y", "kind": "allow_once", "name": "Yes"},
                {"optionId": "n", "kind": "reject_once", "name": "No"},
            ],
        )
    )
    for _ in range(200):
        if daemon.store.pending_asks():
            return daemon.store.pending_asks()[0].ask_id
        await asyncio.sleep(0.01)
    raise AssertionError("the fake agent never asked")


async def test_pending_prints_one_line_per_ask_and_counts_the_lines_it_left_out(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    monkeypatch.setenv("COLUMNS", "200")
    ask_id = await _ask(daemon, paths, adapter, HEREDOC)
    assert await _main(["--home", str(paths.home), "pending"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(ask_id)
    assert lines[0].endswith("cat > notes.md <<'EOF' (+8 lines)")
    assert lines[1].split() == ["offers:", "allow_once,", "reject_once"]
    assert len(lines) == 2


async def test_pending_says_where_to_answer_an_ask_hage_only_observes(
    daemon: Daemon, paths: Paths, capsys
):
    daemon.store.create_session(
        session_id="s_q", agent_type="fake", origin="foreign", cwd="/tmp", mode=None, created_at=1.0
    )
    daemon.store.create_ask(
        ask_id="a_q",
        session_id="s_q",
        tool_call_id="5",
        tool_call={"kind": "other", "title": "waits in its terminal"},
        options=[],
        created_at=2.0,
    )
    assert await _main(["--home", str(paths.home), "pending"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].split() == ["answer", "it", "in", "the", "agent's", "own", "terminal"]


async def test_pending_clips_a_long_line_to_the_terminal_and_marks_the_cut(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    monkeypatch.setenv("COLUMNS", "80")
    await _ask(daemon, paths, adapter, "echo " + "x" * 300)
    assert await _main(["--home", str(paths.home), "pending"]) == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert len(first) == 80
    assert first.endswith("x…")


async def test_show_still_prints_the_command_verbatim(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    monkeypatch.setenv("COLUMNS", "80")
    ask_id = await _ask(daemon, paths, adapter, HEREDOC)
    assert await _main(["--home", str(paths.home), "show", ask_id]) == 0
    assert HEREDOC in capsys.readouterr().out


async def test_the_unanswerable_footer_is_one_line_per_ask_too(
    daemon: Daemon, paths: Paths, adapter, capsys, monkeypatch
):
    monkeypatch.setenv("COLUMNS", "200")
    ask_id = await _ask(daemon, paths, adapter, HEREDOC)
    daemon.store.mark_unreachable(ask_id, answered_at=time.time(), reason="hook gone")
    assert await _main(["--home", str(paths.home), "pending"]) == 0
    err = capsys.readouterr().err.splitlines()
    listed = [line for line in err if ask_id in line]
    assert len(listed) == 1
    assert listed[0].endswith("cat > notes.md <<'EOF' (+8 lines)")
    assert "a line of the note" not in "\n".join(err)


QUESTION_OPTIONS = [
    {
        "optionId": "answer",
        "kind": "answer",
        "name": "Answer the questions",
        "questions": [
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
        ],
    },
    {"optionId": "reject_once", "kind": "reject_once", "name": "No, decline to answer"},
]


async def _question(daemon: Daemon, paths: Paths, adapter) -> str:
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    asyncio.ensure_future(
        adapter.created[-1].request_permission(
            {"toolCallId": "q1", "kind": "other", "title": "AskUserQuestion", "rawInput": {}},
            QUESTION_OPTIONS,
        )
    )
    for _ in range(200):
        if daemon.store.pending_asks():
            return daemon.store.pending_asks()[0].ask_id
        await asyncio.sleep(0.01)
    raise AssertionError("the fake agent never asked")


async def test_show_numbers_the_questions_and_names_hage_answer(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    ask_id = await _question(daemon, paths, adapter)
    assert await _main(["--home", str(paths.home), "show", ask_id]) == 0
    out = capsys.readouterr().out
    assert "1. Which colors?  (pick one or more)" in out
    assert "2. Which shape?" in out and "- Square" in out
    assert f"hage answer {ask_id} 1=<choice>" in out


async def _observe_only_ask(daemon: Daemon, paths: Paths, adapter) -> str:
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    asyncio.ensure_future(
        adapter.created[-1].request_permission(
            {"toolCallId": "q1", "kind": "other", "title": "question", "rawInput": {}}, []
        )
    )
    for _ in range(200):
        if daemon.store.pending_asks():
            return daemon.store.pending_asks()[0].ask_id
        await asyncio.sleep(0.01)
    raise AssertionError("the fake agent never asked")


async def test_show_of_an_observe_only_ask_names_no_hage_answer(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    ask_id = await _observe_only_ask(daemon, paths, adapter)
    assert await _main(["--home", str(paths.home), "show", ask_id]) == 0
    out = capsys.readouterr().out
    assert "answer with" not in out
    assert "hage allow" not in out and "hage deny" not in out
    assert "answer it at the agent's own dialog" in out
    assert "options the agent offered" not in out


async def test_show_of_an_ended_observe_only_ask_drops_the_observe_line(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    ask_id = await _observe_only_ask(daemon, paths, adapter)
    daemon.store.mark_unreachable(ask_id, answered_at=time.time(), reason="hook gone")
    assert await _main(["--home", str(paths.home), "show", ask_id]) == 0
    out = capsys.readouterr().out
    assert "hage only observes this ask" not in out
    assert "hage allow" not in out and "hage deny" not in out
    assert "hook gone" in out


async def test_answer_maps_numbers_to_questions_and_keeps_own_words(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    ask_id = await _question(daemon, paths, adapter)
    home = ["--home", str(paths.home)]
    assert await _main([*home, "answer", ask_id, "1=Red,Green", "2=a triangle"]) == 0
    assert daemon.store.get_ask(ask_id).answers == {
        "Which colors?": "Red, Green",
        "Which shape?": "a triangle",
    }


async def test_answer_with_a_question_left_out_sends_nothing(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    ask_id = await _question(daemon, paths, adapter)
    assert await _main(["--home", str(paths.home), "answer", ask_id, "1=Red"]) == 2
    assert "not answered: 2" in capsys.readouterr().err
    assert daemon.store.get_ask(ask_id).state == "pending"


async def test_allow_on_a_question_points_to_hage_answer(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    ask_id = await _question(daemon, paths, adapter)
    assert await _main(["--home", str(paths.home), "allow", ask_id]) == 2
    assert f"hage answer {ask_id}" in capsys.readouterr().err
    assert daemon.store.get_ask(ask_id).state == "pending"


def test_a_home_too_long_for_a_socket_is_one_line_not_a_traceback(tmp_path, monkeypatch, capsys):
    from hage.cli import main

    monkeypatch.setenv("HAGE_HOME", str(tmp_path / ("h" * 120)))
    assert main(["ls"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("hage: ") and "Traceback" not in err and len(err.splitlines()) == 1


async def test_deny_with_feedback_is_kept_only_where_the_agent_can_read_it(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    home = ["--home", str(paths.home)]
    await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    agent = adapter.created[-1]
    asyncio.ensure_future(
        agent.request_permission(
            {"toolCallId": "t1", "kind": "execute", "title": "rm", "rawInput": {}},
            [{"optionId": "no", "kind": "reject_once", "name": "No"}],
        )
    )
    asyncio.ensure_future(
        agent.request_permission(
            {
                "toolCallId": "t2",
                "kind": "other",
                "title": "ExitPlanMode",
                "rawInput": {"plan": "Step one.\nStep two."},
            },
            [
                {
                    "optionId": "no",
                    "kind": "reject_once",
                    "name": "No, keep planning",
                    "takesFeedback": True,
                }
            ],
        )
    )
    for _ in range(200):
        if len(daemon.store.pending_asks()) == 2:
            break
        await asyncio.sleep(0.01)
    plain, plan = sorted(daemon.store.pending_asks(), key=lambda a: a.tool_call_id)

    assert await _main([*home, "show", plan.ask_id]) == 0
    out = capsys.readouterr().out
    assert "plan (verbatim):\nStep one.\nStep two." in out
    assert f"hage deny {plan.ask_id} -m" in out

    with pytest.raises(RemoteError, match="cannot receive text"):
        await _main([*home, "deny", plain.ask_id, "-m", "why"])
    assert daemon.store.get_ask(plain.ask_id).state == "pending"
    assert await _main([*home, "deny", plan.ask_id, "--feedback", "Add tests."]) == 0
    assert daemon.store.get_ask(plan.ask_id).feedback == "Add tests."


async def test_new_spawns_from_a_parent_in_its_directory(daemon: Daemon, paths: Paths, capsys):
    parent = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/repo"})
    argv = [
        "--home",
        str(paths.home),
        "new",
        "--parent",
        parent["sessionId"],
        "--start",
        "blank",
        "--agent",
        "fake",
        "--description",
        "try the other fix",
    ]
    assert await _main(argv) == 0
    out = capsys.readouterr()
    child_id = out.out.strip()
    (child,) = [
        r for r in (await call(paths, "session.list"))["sessions"] if r["sessionId"] == child_id
    ]
    assert (child["parentId"], child["cwd"], child["forked"]) == (
        parent["sessionId"],
        "/work/repo",
        False,
    )
    assert child["description"] == "try the other fix"
    assert f"parent={parent['sessionId']} (blank)" in out.err


async def test_new_without_an_agent_starts_the_default_one(daemon: Daemon, paths: Paths, capsys):
    await call(paths, "settings.set", {"defaultAgent": "fake"})
    assert await _main(["--home", str(paths.home), "new", "--cwd", "/tmp"]) == 0
    assert "agent=fake" in capsys.readouterr().err


async def test_a_prompt_during_a_turn_says_what_it_did_and_returns(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    agent = adapter.created[-1]
    first = agent.hold_turn()
    await call(paths, "session.prompt", {"sessionId": sid, "text": "one", "wait": False})
    second = agent.hold_turn()

    assert await asyncio.wait_for(_main(["--home", str(paths.home), "prompt", sid, "two"]), 2) == 0
    assert f"{sid} queued as the next turn" in capsys.readouterr().err

    async def cancel() -> list[str]:
        return ["two"]

    agent.cancel = cancel
    assert await _main(["--home", str(paths.home), "cancel", sid]) == 0
    assert "not sent: two" in capsys.readouterr().err
    first.set_result("cancelled")
    second.set_result("not_sent")


async def test_watch_says_how_to_send_since_the_view_is_read_only(
    daemon: Daemon, paths: Paths, capsys
):
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    await call(paths, "session.stop", {"sessionId": sid})
    assert await _main(["--home", str(paths.home), "watch", sid]) == 0
    assert f'hage prompt {sid} "…"' in capsys.readouterr().err


async def test_subagents_prints_one_line_each(daemon: Daemon, paths: Paths, adapter, capsys):
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    started = time.time() - 125
    adapter.subagent_list = [
        {
            "id": "a1",
            "type": "general-purpose",
            "description": "Probe",
            "background": True,
            "state": "running",
            "lastStep": "Bash(pytest -q)",
            "startedAt": started,
        },
        {
            "id": "a2",
            "type": "Explore",
            "description": None,
            "background": False,
            "state": "done",
            "lastStep": None,
            "startedAt": started,
            "endedAt": started + 240,
        },
        {
            "id": "a3",
            "type": None,
            "description": "Fresh",
            "background": False,
            "state": "running",
            "lastStep": None,
            "startedAt": None,
        },
    ]
    assert await _main(["--home", str(paths.home), "subagents", created["sessionId"]]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "running  bg        2 m  Probe (general-purpose)  Bash(pytest -q)",
        "done           ran 4 m  Explore (Explore)  —",
        "running              -  Fresh  starting…",
    ]


async def test_subagents_says_when_there_is_no_transcript(
    daemon: Daemon, paths: Paths, adapter, capsys
):
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
    adapter.subagent_list = None
    assert await _main(["--home", str(paths.home), "subagents", created["sessionId"]]) == 0
    assert capsys.readouterr().out == "no transcript yet: subagents not readable\n"

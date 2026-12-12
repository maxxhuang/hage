"""The model driver seam and the condensed transcript it reads."""

from __future__ import annotations

import json

import pytest

from hage.handoff_text import points_only_to_handoff
from hage.inference import REQUEST_SYSTEM, Inference, inference_from_env, render


class FakeDriver:
    def __init__(self, reply: dict | str | None = None) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def _say(text: str) -> dict:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def _compaction(summary: str | None = None) -> dict:
    update = {"sessionUpdate": "compaction"}
    if summary is not None:
        update["content"] = {"type": "text", "text": summary}
    return update


def test_a_compaction_is_rendered_as_one_marker_and_not_as_the_user():
    """claude writes a boundary and then the summary: one compaction, two records."""
    body = render(
        [_say("before"), _compaction(), _compaction("Summary: fix the cache key"), _say("after")]
    )
    assert body.splitlines() == ["agent: before", "agent compacted its context", "agent: after"]
    assert "Summary" not in body


@pytest.mark.parametrize(
    "switch, default_home, on",
    [
        (None, True, True),
        ("off", True, False),
        (None, False, False),
        ("on", False, True),
        ("off", False, False),
    ],
)
def test_only_the_default_home_summarises_unless_told(monkeypatch, switch, default_home, on):
    if switch is None:
        monkeypatch.delenv("HAGE_INFERENCE", raising=False)
    else:
        monkeypatch.setenv("HAGE_INFERENCE", switch)
    assert (inference_from_env(default_home) is not None) is on


def _user(text: str, provenance: str = "human") -> dict:
    return {
        "sessionUpdate": "user_message_chunk",
        "provenance": provenance,
        "content": {"type": "text", "text": text},
    }


def test_the_request_reads_only_the_messages_that_feed_it():
    driver = FakeDriver({"request": "fix the cache key"})
    turn = [
        _user("fix the cache"),
        _say("on it"),
        _user("hook text", "injected"),
        _user("task done", "follow-up"),
        _user("and keep the tests", "steering"),
    ]
    assert Inference(driver).request_and_ask(turn)[0] == "fix the cache key"
    ((_, user),) = driver.calls
    assert "fix the cache" in user and "and keep the tests" in user
    assert "on it" not in user and "hook text" not in user and "task done" not in user


def test_a_turn_with_no_message_for_the_request_makes_no_call():
    driver = FakeDriver({"request": "x"})
    assert Inference(driver).request_and_ask([_user("done", "follow-up"), _say("ok")]) == (
        None,
        None,
        False,
    )
    assert driver.calls == []


def test_the_end_line_reads_agent_text_and_tool_labels_but_no_thinking_or_output():
    driver = FakeDriver({"line": "fixed the cache key in prose.py"})
    turn = [
        _user("fix it"),
        {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": "secret plan"},
        },
        {"sessionUpdate": "tool_call", "title": "Edit", "rawInput": {"file_path": "prose.py"}},
        {
            "sessionUpdate": "tool_call_update",
            "status": "completed",
            "title": "Edit",
            "rawOutput": "OUTPUT BYTES",
        },
        _say("fixed"),
    ]
    assert Inference(driver).turn_line(turn, 48 * 1024) == "fixed the cache key in prose.py"
    ((_, user),) = driver.calls
    assert "prose.py" in user and "fixed" in user and "Edit" in user
    assert "secret plan" not in user and "OUTPUT BYTES" not in user


def test_a_long_turn_is_cut_to_its_head_and_tail_within_the_read_size():
    driver = FakeDriver({"line": "x"})
    turn = [_user("start here")] + [_say(f"step {i:04d} " + "y" * 80) for i in range(2000)]
    Inference(driver).turn_line(turn, 12 * 1024)
    ((_, user),) = driver.calls
    assert len(user.encode()) <= 12 * 1024
    assert "start here" in user and "step 1999" in user and "step 1000" not in user
    assert "records left out" in user


def test_an_end_line_in_a_busy_tense_is_dropped():
    assert (
        Inference(FakeDriver({"line": "is editing fleet.js"})).turn_line(
            [_user("x"), _say("y")], 48 * 1024
        )
        is None
    )


def test_the_claude_driver_turns_off_the_cli_side_call(monkeypatch):
    import subprocess

    from hage.inference import ClaudeCliDriver

    seen = {}

    def run(cmd, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(cmd, 0, stdout='{"result": "ok"}', stderr="")

    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "0")
    monkeypatch.setattr(subprocess, "run", run)
    ClaudeCliDriver().complete("s", "u")
    assert seen["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"


def test_a_call_can_name_its_model_and_the_cli_driver_runs_on_it(monkeypatch):
    from hage import inference

    argvs: list[list[str]] = []

    def fake_run(cmd, **kw):
        argvs.append(cmd)
        out = json.dumps({"result": "ok", "total_cost_usd": 0, "modelUsage": {}})
        return inference.subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(inference.subprocess, "run", fake_run)
    runs = Inference(inference.ClaudeCliDriver("claude-sonnet-5"))
    runs.complete("s", "u")
    runs.complete("s", "u", model="claude-haiku-5-5")
    runs.complete("s", "u", model="claude-haiku-5-5")
    models = [cmd[cmd.index("--model") + 1] for cmd in argvs]
    assert models == ["claude-sonnet-5", "claude-haiku-5-5", "claude-haiku-5-5"]


def test_a_driver_that_cannot_switch_answers_a_named_model_itself():
    driver = FakeDriver("plain")
    assert Inference(driver).complete("s", "u", model="claude-haiku-5-5") == "plain"
    assert driver.calls == [("s", "u")]


def test_the_request_call_also_gives_the_session_ask():
    driver = FakeDriver({"request": "fix the cache key", "session_ask": "fix the cache key"})
    assert Inference(driver).request_and_ask([_user("fix the cache")]) == (
        "fix the cache key",
        "fix the cache key",
        False,
    )
    ((_, user),) = driver.calls
    assert user == "user: fix the cache"


def test_the_request_call_reads_the_session_ask_so_far():
    driver = FakeDriver({"request": "also run the Python tests", "session_ask": "fix the cache"})
    got = Inference(driver).request_and_ask([_user("also run the Python ones")], "fix the cache")
    assert got == ("also run the Python tests", "fix the cache", False)
    ((_, user),) = driver.calls
    assert user.splitlines()[0] == "Session ask so far: fix the cache"
    assert "user: also run the Python ones" in user


def test_a_session_ask_the_model_leaves_out_keeps_the_one_so_far():
    driver = FakeDriver({"request": "no request", "session_ask": "no request"})
    assert Inference(driver).request_and_ask([_user("ok")], "fix the cache") == (
        None,
        "fix the cache",
        False,
    )
    assert Inference(FakeDriver({"request": "x"})).request_and_ask([_user("x")]) == (
        "x",
        None,
        False,
    )


def test_a_session_ask_that_grows_past_the_limit_is_not_taken():
    """A widened ask that turned into a run-on keeps the one so far."""
    long = " ".join(["word"] * 11)
    driver = FakeDriver({"request": "check the DCs", "session_ask": long})
    assert Inference(driver).request_and_ask([_user("x")], "fix the cache") == (
        "check the DCs",
        "fix the cache",
        False,
    )
    assert Inference(driver).request_and_ask([_user("x")]) == ("check the DCs", None, False)
    ten = " ".join(["word"] * 10)
    driver = FakeDriver({"request": "r", "session_ask": ten})
    assert Inference(driver).request_and_ask([_user("x")], "a")[1] == ten


def test_the_request_prompt_asks_for_imperatives_slash_commands_and_a_short_session_ask():
    for rule in (
        "as written",
        "a question",
        "at most 10 words",
        "keep",
        "widen",
        "re-run, check, verify",
        "keep the earlier ask and shorten it",
        "at most one",
        "replace it when the human moves to different work",
        "never replaces it",
        "clean up",
        "/context",
        "only for those",
        "run /implement-spec 397",
        "control message",
        "Aim for 8 words",
        "never replaces it or leaves it",
        "open a PR, handoff)",
        "a handoff file or to earlier work (continue from handoff.md",
        "ask either: it keeps the ask so far",
        "replaced by the concrete work this turn names",
        "write exactly: no request when this turn only points to a handoff",
        "A message from another agent that gives this session its work",
        "is the ask, as if the human had sent it",
        "steer the same work",
    ):
        assert rule in REQUEST_SYSTEM, rule


def test_the_session_ask_of_a_handed_off_session_names_the_work_and_its_source():
    prompt = " ".join(REQUEST_SYSTEM.split())
    for rule in (
        'A turn that only says "read handoff.md and continue" names no work: it keeps the ask so far.',
        '"fix the flaky DB test (from billing-fix\'s handoff)" beats "continue work from handoff.md"',
        '"from billing-fix\'s handoff" beats a bare "from handoff.md"',
    ):
        assert rule in prompt, rule


@pytest.mark.parametrize(
    "request_text",
    [
        "read handoff.md and continue",
        "continue work from handoff.md",
        "read handoff.md from session billing-fix and continue that work",
        "read handoff.md from session s_0123456789ab and continue the work",
        "read the handoff file at the given path and answer",
        "read handoff-test-run.md in full at the given path",
        "read the handoff file at ~/.hage/handoffs/s_abcdef012345/handoff.md and continue",
        "continue prior session's work per handoff.md",
        "read handed-off work and continue",
        "read handoff file s_1234abcd5678 and continue the work",
    ],
)
def test_a_request_that_only_points_to_a_handoff_is_handoff_only(request_text):
    assert points_only_to_handoff(request_text)


@pytest.mark.parametrize(
    "request_text",
    [
        "resume handoff: combined bad-result solution regression test across all shards/DCs",
        "read and act on handoff-test-run.md as test runner",
        "summarize the handoff file's last status before laptop shutdown",
        "read handoff.md and fix the flaky DB test",
        "fix the cache key in prose.py",
        "read handoff.md and continue the session migration",
        "read handoff.md and continue session cleanup",
        "read handoff.md and continue the work on session restore",
        "per handoff, continue the build/deploy",
        "read handoff.md and continue fix/refactor",
        "continue the handoff work on prose.py",
        "read handoff.md then answer in docs/README.md",
        "read handoff.md and continue with v2.1",
        "",
        None,
    ],
)
def test_a_request_that_names_work_is_not_handoff_only(request_text):
    assert not points_only_to_handoff(request_text)


def test_a_turn_with_no_message_for_the_request_keeps_no_session_ask_and_makes_no_call():
    driver = FakeDriver({"request": "x", "session_ask": "y"})
    assert Inference(driver).request_and_ask([_say("ok")], "fix the cache") == (None, None, False)
    assert driver.calls == []


def test_measured_follows_the_driver_a_named_model_used():
    class Switching(FakeDriver):
        model = "a"

        def __init__(self, reply, name="a"):
            super().__init__(reply)
            self.name = name

        def for_model(self, model):
            return Switching(self.reply, model)

        def measured(self):
            return (0.01, 5.0) if self.name == "b" else None

    inference = Inference(Switching("x"))
    inference.complete("s", "u", model="b")
    assert inference.measured() == (0.01, 5.0)


def test_the_request_call_marks_a_control_message_and_a_work_request_is_not_one():
    driver = FakeDriver(
        {"request": "confirm (yes) to proceed", "session_ask": None, "control": True}
    )
    got = Inference(driver).request_and_ask([_user("yes")], "fix the cache")
    assert got == ("confirm (yes) to proceed", "fix the cache", True)
    work = FakeDriver({"request": "fix the cache key", "session_ask": "fix the cache key"})
    assert Inference(work).request_and_ask([_user("fix the cache")])[2] is False


def test_the_request_call_reads_the_handed_off_work_as_the_source_of_its_ask():
    pointer = "read handoff.md from session billing-fix and continue that work"
    driver = FakeDriver(
        {
            "request": "fix the flaky DB test",
            "session_ask": "fix the flaky DB test (from billing-fix's handoff)",
        }
    )
    got = Inference(driver).request_and_ask([_user("fix the flaky DB test")], None, pointer)
    assert got[1] == "fix the flaky DB test (from billing-fix's handoff)"
    ((_, user),) = driver.calls
    assert user.splitlines()[0] == f"Handed-off work: {pointer}"


@pytest.mark.parametrize(
    "suffix", ["(from handoff)", "(from the handoff)", "(from handoff.md)", "(from handoff file)"]
)
def test_a_bare_handoff_suffix_is_dropped(suffix):
    driver = FakeDriver(
        {
            "request": "fix the deploy RPM restart-all bug",
            "session_ask": f"fix the deploy RPM restart-all bug {suffix}",
        }
    )
    got = Inference(driver).request_and_ask(
        [_user("fix the deploy bug")], None, "read handoff.md and continue"
    )
    assert got[1] == "fix the deploy RPM restart-all bug"


def test_a_source_suffix_naming_no_session_the_model_was_given_is_dropped():
    driver = FakeDriver(
        {
            "request": "fix the flaky DB test",
            "session_ask": "fix the flaky DB test (from billing-fix's handoff)",
        }
    )
    got = Inference(driver).request_and_ask(
        [_user("fix the flaky DB test")], None, "read handoff.md and continue"
    )
    assert got[1] == "fix the flaky DB test"


def test_a_source_suffix_the_handed_off_text_names_is_kept():
    driver = FakeDriver(
        {
            "request": "fix the flaky DB test",
            "session_ask": "fix the flaky DB test (from billing-fix's handoff)",
        }
    )
    got = Inference(driver).request_and_ask(
        [_user("fix the flaky DB test")],
        None,
        "read handoff.md from session billing-fix and continue that work",
    )
    assert got[1] == "fix the flaky DB test (from billing-fix's handoff)"


def test_a_source_suffix_already_in_the_session_ask_so_far_is_kept():
    ask = "fix the flaky DB test (from billing-fix's handoff)"
    driver = FakeDriver({"request": "also run the Python tests", "session_ask": ask})
    got = Inference(driver).request_and_ask([_user("also run the Python ones")], ask)
    assert got[1] == ask


def test_the_handed_off_line_is_left_out_once_a_session_ask_is_set():
    driver = FakeDriver({"request": "fix the cache key", "session_ask": "fix the cache"})
    Inference(driver).request_and_ask(
        [_user("fix the cache key")], "fix the cache", "read handoff.md from session billing-fix"
    )
    ((_, user),) = driver.calls
    assert "Handed-off work" not in user


def test_the_request_call_asks_for_the_control_verdict_and_the_handed_off_line():
    prompt = " ".join(REQUEST_SYSTEM.split())
    assert '"control": true|false' in prompt
    assert 'A first line "Handed-off work:' in prompt

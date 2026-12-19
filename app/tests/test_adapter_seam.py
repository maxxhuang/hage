"""The adapter seam: capabilities at two levels, and two typed failures."""

from __future__ import annotations

import pytest
from conftest import FakeAdapter

from hage.adapters.base import (
    AgentAdapter,
    AgentSession,
    Capabilities,
    OperationUnavailable,
    UnsupportedOperation,
    read_only,
)
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp.adapter import ASK_OFF_OVERLAY, GATE_OVERLAY, OmpAdapter
from hage.extensions.omp.adapter import ToolStatus as OmpToolStatus


def test_an_adapter_satisfies_the_seam(adapter: FakeAdapter):
    assert isinstance(adapter, AgentAdapter)
    assert isinstance(ClaudeAdapter(), AgentAdapter)


def test_a_created_session_gets_the_agents_full_capabilities(adapter: FakeAdapter):
    assert adapter.session_capabilities("created") == adapter.static_capabilities


def test_a_foreign_session_is_read_only(adapter: FakeAdapter):
    caps = adapter.session_capabilities("foreign")
    assert not caps.prompt
    assert not caps.cancel
    assert not caps.set_mode


def test_read_only_keeps_load_because_reading_history_is_not_writing():
    caps = read_only(Capabilities(create=True, prompt=True, cancel=True, set_mode=True, load=True))
    assert caps.load
    assert not caps.prompt


def test_requiring_a_capability_the_agent_lacks_is_a_caller_bug():
    with pytest.raises(UnsupportedOperation):
        Capabilities(prompt=False).require("prompt")


async def test_a_session_refuses_operations_outside_its_capabilities(adapter: FakeAdapter):
    session = await adapter.create_session(cwd="/tmp", mode=None, on_update=lambda u: None)
    session._caps = read_only(session.capabilities)
    with pytest.raises(UnsupportedOperation):
        await session.prompt("hello")


async def test_an_environmental_failure_is_distinct_from_an_unsupported_one():
    adapter = FakeAdapter(unavailable="binary missing")
    with pytest.raises(OperationUnavailable) as exc:
        await adapter.create_session(cwd="/tmp", mode=None, on_update=lambda u: None)
    assert exc.value.reason == "binary missing"


async def test_creating_a_session_states_the_mode_rather_than_inheriting_it(adapter: FakeAdapter):
    session = await adapter.create_session(cwd="/tmp", mode=None, on_update=lambda u: None)
    assert session.mode == "bypassPermissions"


def test_a_missing_claude_binary_is_environmental_not_unsupported():
    adapter = ClaudeAdapter(command="/definitely/not/here/claude-agent-acp")
    with pytest.raises(OperationUnavailable):
        adapter.probe()


async def test_a_created_session_satisfies_the_session_seam(adapter: FakeAdapter):
    session = await adapter.create_session(cwd="/tmp", mode=None, on_update=lambda u: None)
    assert isinstance(session, AgentSession)


async def test_resuming_re_states_the_mode_and_config_the_app_recorded(adapter: FakeAdapter):
    """Measured: a re-attached session re-seeds mode, model, effort and fast from the
    host's settings. Whatever the app stated, it states again."""
    session = await adapter.resume_session(
        agent_session_id="agent-9",
        cwd="/tmp",
        mode="plan",
        config={"model": "haiku"},
        on_update=lambda u: None,
    )
    assert session.mode == "plan"
    assert session.config == {"model": "haiku"}


async def test_resuming_does_not_state_config_the_app_never_chose(adapter: FakeAdapter):
    """Inheriting a default the app never picked is fine for effort; the gate is the
    exception, and mode is always stated."""
    session = await adapter.resume_session(
        agent_session_id="agent-9",
        cwd="/tmp",
        mode=None,
        config=None,
        on_update=lambda u: None,
    )
    assert session.config == {}
    assert session.mode is not None


async def test_replayed_history_is_marked_so_it_is_never_read_as_live(adapter: FakeAdapter):
    """The frames arrive on the same channel as live output. Only the adapter knows
    which call it was inside, so only the adapter can say."""
    seen: list[dict] = []
    await adapter.resume_session(
        agent_session_id="agent-9",
        cwd="/tmp",
        mode=None,
        config=None,
        on_update=seen.append,
        replay=True,
    )
    assert seen, "replay was requested and produced nothing"
    assert all(u["replay"] for u in seen)


async def test_a_silent_resume_replays_nothing(adapter: FakeAdapter):
    """session/resume is session/load minus the replay: measured 0 frames against 2."""
    seen: list[dict] = []
    await adapter.resume_session(
        agent_session_id="agent-9",
        cwd="/tmp",
        mode=None,
        config=None,
        on_update=seen.append,
        replay=False,
    )
    assert seen == []


def test_resume_is_a_declared_capability(adapter: FakeAdapter):
    assert adapter.static_capabilities.resume
    assert not adapter.session_capabilities("foreign").resume


TOOL_CALL = {"toolCallId": "t1", "kind": "execute", "rawInput": {"command": "rm -rf ."}}
OPTIONS = [
    {"optionId": "allow-once", "kind": "allow_once", "name": "Yes"},
    {"optionId": "reject", "kind": "reject_once", "name": "No"},
]
OMP_STARTED = {
    "sessionId": "s",
    "update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "status": "pending"},
}


async def test_the_adapter_hands_the_ask_to_the_gate_and_returns_its_choice(
    adapter: FakeAdapter,
):
    """Adapters never decide a permission. They carry the ask out and the answer back."""
    seen: list[tuple] = []

    async def gate(tool_call, options):
        seen.append((tool_call, options))
        return "allow-once"

    session = await adapter.create_session(
        cwd="/tmp", mode="default", on_update=lambda u: None, on_permission=gate
    )
    outcome = await session.request_permission(TOOL_CALL, OPTIONS)
    assert seen[0][0]["rawInput"]["command"] == "rm -rf ."
    assert outcome == {"outcome": "selected", "optionId": "allow-once"}


async def test_a_gate_that_answers_nothing_cancels_rather_than_denies(adapter: FakeAdapter):
    """Rejection is a decision about the tool; cancellation is 'I am not answering'."""

    async def gate(tool_call, options):
        return None

    session = await adapter.create_session(
        cwd="/tmp", mode="default", on_update=lambda u: None, on_permission=gate
    )
    assert await session.request_permission(TOOL_CALL, OPTIONS) == {"outcome": "cancelled"}


async def test_with_no_gate_wired_the_adapter_fails_closed(adapter: FakeAdapter):
    """A gate with nobody behind it must never answer allow."""
    session = await adapter.create_session(cwd="/tmp", mode="default", on_update=lambda u: None)
    assert await session.request_permission(TOOL_CALL, OPTIONS) == {"outcome": "denied"}


# -- the second adapter: omp against the same seam ------------------------------


def test_the_omp_adapter_satisfies_the_same_seam():
    assert isinstance(OmpAdapter(), AgentAdapter)


def test_omps_one_mode_string_drives_two_knobs():
    """omp's gate is argv and its session mode is ACP. hage has one mode field, so the
    mapping between them lives here and nowhere above the seam."""
    omp = OmpAdapter()
    ask_off = f"--config={ASK_OFF_OVERLAY}"
    assert omp._argv(gate_on=False) == ("acp", ask_off, "--approval-mode=yolo")
    assert omp._argv(gate_on=True) == ("acp", ask_off, f"--config={GATE_OVERLAY}")


def test_the_omp_gate_overlay_sets_approval_mode_to_null_not_absent():
    """omp skips its ACP gate when `approvalMode` is configured to `yolo`; an explicit
    null outranks a yolo in omp's own config (#120)."""
    assert GATE_OVERLAY.read_text().splitlines()[-2:] == ["tools:", "  approvalMode: null"]


def test_the_omp_ask_off_overlay_turns_off_omps_own_ask():
    """#932: hage's `ask_user` is the one question tool in a created omp."""
    assert ASK_OFF_OVERLAY.read_text().splitlines()[-2:] == ["ask:", "  enabled: false"]


def test_a_mode_omp_does_not_have_is_environmental_and_says_what_it_offers():
    with pytest.raises(OperationUnavailable) as exc:
        OmpAdapter().gate("acceptEdits")
    assert "auto" in exc.value.reason and "plan" in exc.value.reason


def test_omps_gate_is_partial_and_says_what_it_misses():
    """Measured (#67): only bash, delete and move reach omp's gate; a file write, `eval`
    and every subagent call run with no ask."""
    for mode in ("default", "plan"):
        gate = OmpAdapter().gate(mode)
        assert gate.coverage == "partial"
        for missed in ("file write", "eval", "subagent"):
            assert missed in (gate.note or ""), missed


def test_a_permissive_mode_gates_nothing_on_either_agent():
    assert OmpAdapter().gate("auto").coverage == "none"
    assert ClaudeAdapter().gate("auto").coverage == "none"
    assert ClaudeAdapter().gate(None).coverage == "none"


def test_claudes_gate_has_no_blind_spot():
    assert ClaudeAdapter().gate("default").coverage == "full"
    assert ClaudeAdapter().gate("default").note is None


def test_a_standing_grant_scope_is_declared_not_assumed():
    """omp keys the grant on the tool's name, which is measured. The app does not model
    claude's scope, so it says so rather than inventing one."""
    assert OmpAdapter().gate("default").standing_grant == "per-tool"
    assert ClaudeAdapter().gate("default").standing_grant == "agent-defined"


def test_the_resume_linger_is_a_per_agent_fact_not_a_constant():
    """claude is two processes and the inner one lingers writing the transcript; omp is
    one and does not. Holding this in the daemon taxed every agent with claude's shape."""
    assert ClaudeAdapter().resume_linger > 0
    assert OmpAdapter().resume_linger == 0


@pytest.fixture
def omp_status() -> tuple[OmpToolStatus, list[dict]]:
    seen: list[dict] = []
    return OmpToolStatus(seen.append), seen


def _answers(option_id):
    async def gate(tool_call, options):
        return option_id

    return gate


def test_an_omp_tool_call_is_running_from_its_first_frame(omp_status):
    """A silent tool sends no later frame, so `pending` would last until its end."""
    status, seen = omp_status
    status.sink(OMP_STARTED)
    status.sink(
        {
            "sessionId": "s",
            "update": {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "t1",
                "status": "completed",
            },
        }
    )
    status.sink({"sessionId": "s", "update": {"sessionUpdate": "agent_message_chunk"}})
    assert [u["update"].get("status") for u in seen] == ["in_progress", "completed", None]


@pytest.mark.parametrize(
    "answer, after",
    [
        ("allow-once", ["in_progress", "pending", "in_progress"]),
        ("reject", ["in_progress", "pending"]),
        (None, ["in_progress", "pending"]),
    ],
)
async def test_an_omp_tool_call_waits_while_its_ask_is_open(omp_status, answer, after):
    status, seen = omp_status

    async def gate(tool_call, options):
        assert seen[-1]["update"]["status"] == "pending"
        return answer

    status.sink(OMP_STARTED)
    assert await status.gate(gate)(TOOL_CALL, OPTIONS) == answer
    assert [u["update"]["status"] for u in seen] == after
    assert {u["sessionId"] for u in seen} == {"s"}


async def test_a_frame_that_comes_during_its_ask_still_waits(omp_status):
    status, seen = omp_status

    async def gate(tool_call, options):
        status.sink(OMP_STARTED)
        assert seen[-1]["update"]["status"] == "pending"
        return "allow-once"

    await status.gate(gate)(TOOL_CALL, OPTIONS)
    assert [u["update"]["status"] for u in seen] == ["pending", "in_progress"]


async def test_a_frame_after_its_ask_is_running(omp_status):
    status, seen = omp_status
    await status.gate(_answers("allow-once"))(TOOL_CALL, OPTIONS)
    status.sink(OMP_STARTED)
    assert [u["update"]["status"] for u in seen] == ["in_progress"]


def test_no_gate_stays_no_gate():
    assert OmpToolStatus(lambda u: None).gate(None) is None


def test_a_missing_omp_binary_is_environmental_not_unsupported():
    adapter = OmpAdapter(command="/definitely/not/here/omp")
    with pytest.raises(OperationUnavailable):
        adapter.probe()

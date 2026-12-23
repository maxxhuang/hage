"""What the fleet view can offer a human for a session's terminal, row by row."""

from __future__ import annotations

import pytest

from hage.herdr import HerdrError, PaneAgent, pane_agents
from hage.web.terminal import (
    NAME_POLL,
    NAME_WAIT,
    READY_WAIT,
    SHELL_POLL,
    SHELL_WAIT,
    HerdrCli,
    HerdrError,
    Pane,
    Panes,
    inferred_panes,
    run_herdr,
    terminal_for,
)

PANE = Pane(pane_id="w1:p2", workspace_id="w1", cwd="/work")


def row(**over):
    base = {
        "sessionId": "s-1",
        "agent": "claude",
        "origin": "foreign",
        "cwd": "/work",
        "mode": None,
        "agentSessionId": "abc-123",
        "transcript": "/t/abc-123.jsonl",
        "liveness": "unknown",
        "pid": None,
    }
    return {**base, **over}


def test_a_claude_session_in_a_herdr_pane_is_joined_on_its_native_id():
    t = terminal_for(row(liveness="alive", pid=7), {"abc-123": PANE}, {7: "ttys011"})
    assert t["pane"] == "w1:p2"
    assert t["tty"] is None


def test_an_omp_session_is_joined_on_its_transcript_path():
    panes = {"/t/omp.jsonl": PANE, "omp-id": Pane("w9:p9", "w9", "/work")}
    t = terminal_for(
        row(agent="omp", agentSessionId="omp-id", transcript="/t/omp.jsonl"), panes, {}
    )
    assert t["pane"] == "w1:p2"


def test_a_live_session_outside_herdr_can_only_be_named_by_its_tty():
    t = terminal_for(row(liveness="alive", pid=7), {}, {7: "ttys020"})
    assert t["pane"] is None
    assert t["tty"] == "ttys020"


def test_without_herdr_there_is_no_pane_and_nothing_else_changes():
    with_herdr = terminal_for(row(liveness="alive", pid=7), {}, {7: "ttys020"})
    without = terminal_for(row(liveness="alive", pid=7), None, {7: "ttys020"})
    assert without == with_herdr


def test_a_claude_command_starts_in_the_sessions_cwd_and_states_a_mode():
    t = terminal_for(row(cwd="/my work"), {}, {})
    assert (
        t["resume"]["command"]
        == "cd '/my work' && claude --resume abc-123 --permission-mode default"
    )
    assert t["resume"]["warning"] is None


def test_the_mode_hage_recorded_is_the_mode_the_command_states():
    t = terminal_for(row(origin="created", mode="plan", liveness="exited-clean"), {}, {})
    assert t["resume"]["command"].endswith("--permission-mode plan")


def test_omp_and_pi_each_get_their_own_by_id_flag(tmp_path):
    transcript = tmp_path / "abc-123.jsonl"
    transcript.write_text("{}\n")
    omp = terminal_for(row(agent="omp", transcript=str(transcript)), {}, {})
    pi = terminal_for(row(agent="pi", transcript=str(transcript)), {}, {})
    assert omp["resume"]["command"] == "cd /work && omp --resume abc-123"
    assert pi["resume"]["command"] == "cd /work && pi --session abc-123"


@pytest.mark.parametrize("agent", ["omp", "pi"])
def test_a_session_with_no_file_yet_gets_no_command(tmp_path, agent):
    """omp and pi write the session file at the first reply; until then a reopen by id
    says "not found"."""
    unwritten = tmp_path / "abc-123.jsonl"
    t = terminal_for(row(agent=agent, transcript=str(unwritten), liveness="alive"), {}, {})
    assert t["resume"] is None


def test_a_live_process_puts_a_second_writer_warning_on_the_command():
    foreign = terminal_for(row(liveness="alive", pid=7), {}, {})
    driven = terminal_for(row(liveness="alive", drives=True), {}, {})
    assert "second" in foreign["resume"]["warning"]
    assert "hage drives" in driven["resume"]["warning"]


def test_an_agent_with_no_known_cli_gets_no_command():
    assert terminal_for(row(agent="fake"), {}, {})["resume"] is None


def test_the_command_and_the_pane_come_from_the_adapter(monkeypatch):
    """`None` from the adapter is an explicit "cannot", not a gap to fill with a default."""
    from hage.web import terminal

    class Cannot:
        herdr_join_field = None

        def resume_argv(self, row):
            return None

    monkeypatch.setattr(terminal, "_adapters", lambda: {"new": Cannot()})
    t = terminal_for(row(agent="new"), {"abc-123": PANE}, {})
    assert t["resume"] is None and t["pane"] is None


@pytest.fixture
def web_home(tmp_path):
    """hage web reading an instance whose home is not the default one."""
    from hage.paths import Paths
    from hage.web import terminal

    before = list(terminal._home)
    paths = Paths.resolve(tmp_path / "instance", ledger=tmp_path / "ledger")
    terminal.use_home(paths)
    yield paths
    terminal._home[:] = before
    terminal._adapters.cache_clear()


def test_a_session_in_the_opencode_store_of_the_instance_gets_no_terminal_command(
    web_home, monkeypatch
):
    """hage's own store is not the user's: `opencode -s` finds a session only in the user's.
    hage web decides from the session's path: it never opens a store on its loop."""
    import sqlite3

    from hage.extensions.opencode.home import OpencodeHome

    def opened(*_args, **_kwargs):
        raise AssertionError("hage web opened a store")

    monkeypatch.setattr(sqlite3, "connect", opened)
    ours_path = f"{OpencodeHome.under(web_home.home).store}/ses_ours"
    ours = terminal_for(
        row(agent="opencode", agentSessionId="ses_ours", transcript=ours_path), {}, {}
    )
    theirs = terminal_for(
        row(agent="opencode", agentSessionId="ses_theirs", transcript="/u/opencode.db/ses_theirs"),
        {},
        {},
    )
    assert ours["resume"] is None
    assert theirs["resume"]["command"] == "cd /work && opencode -s ses_theirs"


class FakeRun:
    def __init__(self, agents, server="0.9.3"):
        self.agents = agents
        self.server = server
        self.calls: list[list[str]] = []

    async def __call__(self, argv):
        if argv == ["status", "--json"]:
            return {"server": {"version": self.server}}
        self.calls.append(argv)
        if argv[0:2] == ["agent", "list"]:
            return {"agents": self.agents}
        if argv[0:2] == ["tab", "create"] or argv[0:2] == ["workspace", "create"]:
            return {"root_pane": {"pane_id": "w5:p1"}}
        return {}


async def test_herdr_panes_are_keyed_by_the_agent_session_value():
    run = FakeRun(
        [
            {
                "pane_id": "w1:p2",
                "workspace_id": "w1",
                "cwd": "/work",
                "agent_session": {"kind": "id", "value": "abc-123"},
            },
            {"pane_id": "w1:p3", "workspace_id": "w1", "cwd": "/work"},
        ]
    )
    assert await HerdrCli(run).panes() == {"abc-123": PANE}


async def raised() -> bool:
    return True


async def test_opening_a_command_reuses_a_workspace_already_in_that_cwd():
    run = FakeRun(
        [
            {
                "pane_id": "w1:p2",
                "workspace_id": "w1",
                "cwd": "/work",
                "agent_session": {"kind": "id", "value": "abc-123"},
            }
        ]
    )
    assert await HerdrCli(run, raise_window=raised).open(
        "/work", "claude --resume x", "resume x"
    ) == {"pane": "w5:p1", "raised": True}
    create, typed = run.calls[1:]
    assert create[0:2] == ["tab", "create"] and create[create.index("--workspace") + 1] == "w1"
    assert typed == ["pane", "run", "w5:p1", "claude --resume x"]


async def test_a_pane_can_be_given_environment_for_its_shell():
    run = FakeRun([])
    await HerdrCli(run).new_pane("/w", "claude 1", "t", env={"HAGE_SESSION_ID": "s_1"})
    await HerdrCli(run, raise_window=raised).open(
        "/w", "claude --resume x", "resume x", env={"HAGE_SESSION_ID": "s_2"}
    )
    creates = [c for c in run.calls if c[1] == "create"]
    assert [c[c.index("--env") + 1] for c in creates] == [
        "HAGE_SESSION_ID=s_1",
        "HAGE_SESSION_ID=s_2",
    ]


async def test_a_herdr_without_env_still_opens_the_pane():
    class OldHerdr(FakeRun):
        async def __call__(self, argv):
            if "--env" in argv:
                raise HerdrError("error: unexpected argument '--env' found")
            return await super().__call__(argv)

    run = OldHerdr([])
    assert await HerdrCli(run).new_pane("/w", "c", "t", env={"HAGE_SESSION_ID": "s_1"}) == "w5:p1"
    assert "--env" not in run.calls[-1]


async def test_opening_a_command_elsewhere_makes_a_new_workspace():
    run = FakeRun([])
    await HerdrCli(run, raise_window=raised).open("/elsewhere", "omp --resume x", "resume x")
    create = run.calls[1]
    assert create[0:2] == ["workspace", "create"]
    assert create[create.index("--cwd") + 1] == "/elsewhere"


def test_a_session_in_a_herdr_pane_has_a_live_process_whatever_the_sweep_says():
    t = terminal_for(row(liveness="unknown"), {"abc-123": PANE}, {})
    assert "second" in t["resume"]["warning"]


def fake_herdr(tmp_path, monkeypatch, out: str, code: int) -> None:
    binary = tmp_path / "herdr"
    binary.write_text(f"#!/bin/sh\nprintf '%s' '{out}'\nexit {code}\n")
    binary.chmod(0o755)
    monkeypatch.setattr("hage.herdr.shutil.which", lambda name: str(binary))


async def test_a_herdr_command_that_prints_nothing_succeeded(tmp_path, monkeypatch):
    fake_herdr(tmp_path, monkeypatch, "", 0)
    assert await run_herdr(["pane", "run", "w1:p1", "echo"]) == {}


async def test_a_refusal_herdr_writes_to_stderr_keeps_its_words_and_code(tmp_path, monkeypatch):
    binary = tmp_path / "herdr"
    binary.write_text(
        '#!/bin/sh\nprintf \'%s\' \'{"error":{"code":"agent_not_ready",'
        '"message":"agent x is blocked"}}\' >&2\nexit 1\n'
    )
    binary.chmod(0o755)
    monkeypatch.setattr("hage.herdr.shutil.which", lambda name: str(binary))
    with pytest.raises(HerdrError, match="agent x is blocked") as raised:
        await run_herdr(["agent", "start", "x"])
    assert raised.value.code == "agent_not_ready"


async def test_a_herdr_refusal_comes_back_in_herdrs_words(tmp_path, monkeypatch):
    fake_herdr(tmp_path, monkeypatch, '{"error":{"message":"agent target nope not found"}}', 1)
    with pytest.raises(HerdrError, match="agent target nope not found"):
        await run_herdr(["agent", "focus", "nope"])


def test_an_app_created_session_seen_only_in_a_pane_is_not_said_to_be_driven_by_hage():
    t = terminal_for(row(origin="created", liveness="exited-clean"), {"abc-123": PANE}, {})
    assert "hage drives" not in t["resume"]["warning"]
    assert "second" in t["resume"]["warning"]


def test_an_agent_herdr_was_never_measured_against_is_never_joined_to_a_pane():
    assert (
        terminal_for(row(agent="pi"), {"abc-123": PANE, "/t/abc-123.jsonl": PANE}, {})["pane"]
        is None
    )


async def test_a_malformed_herdr_entry_is_skipped_rather_than_failing_the_list():
    run = FakeRun(
        [
            {"agent_session": {"value": "no-pane-id"}},
            {
                "pane_id": "w1:p2",
                "workspace_id": "w1",
                "cwd": "/work",
                "agent_session": {"kind": "id", "value": "abc-123"},
            },
        ]
    )
    assert await HerdrCli(run).panes() == {"abc-123": PANE}


async def test_focus_raises_the_window_herdr_runs_in_after_herdr_moves():
    run, order = FakeRun([]), []

    async def raise_window():
        order.append(list(run.calls))
        return True

    assert (await HerdrCli(run, raise_window=raise_window).focus("w1:p2"))["raised"] is True
    assert order == [[["agent", "focus", "w1:p2"]]]


async def test_a_window_that_cannot_be_raised_still_leaves_herdr_focused():
    async def cannot():
        return False

    run = FakeRun([])
    assert (await HerdrCli(run, raise_window=cannot).focus("w1:p2"))["raised"] is False
    assert run.calls == [["agent", "focus", "w1:p2"]]


async def test_herdr_before_0_9_1_is_reported_as_not_moving_the_view():
    async def raised():
        return True

    old = await HerdrCli(FakeRun([], server="0.9.0"), raise_window=raised).focus("w1:p2")
    new = await HerdrCli(FakeRun([], server="0.9.1"), raise_window=raised).focus("w1:p2")
    assert old == {"raised": True, "viewMoves": False, "herdrVersion": "0.9.0"}
    assert new["viewMoves"] is True


def test_only_an_attached_herdr_client_counts_as_the_window_to_raise():
    from hage.web.terminal import _is_herdr_client

    clients = [
        ["herdr"],
        ["/opt/homebrew/bin/herdr", "--session", "work"],
        ["herdr", "session", "attach", "w"],
    ]
    others = [["herdr", "server"], ["herdr", "agent", "list"], ["herdrish"], []]
    assert all(_is_herdr_client(c) for c in clients)
    assert not any(_is_herdr_client(o) for o in others)


async def test_a_pane_for_a_spawn_does_not_move_your_view():
    run = FakeRun([])
    assert await HerdrCli(run).new_pane("/elsewhere", "claude 1234", "my-task") == "w5:p1"
    create = run.calls[1]
    assert create[0:2] == ["workspace", "create"] and "--no-focus" in create
    assert create[create.index("--label") + 1] == "my-task"


async def test_agent_start_gives_herdr_the_arguments_and_not_the_program():
    run = FakeRun([])
    await HerdrCli(run).start_agent(
        "w5:p1", "hage-1234", "claude", ["claude", "--session-id", "x", "hi there"]
    )
    assert run.calls[-1][-4:] == ["--", "--session-id", "x", "hi there"]
    assert run.calls[-1][:7] == [
        "agent",
        "start",
        "hage-1234",
        "--kind",
        "claude",
        "--pane",
        "w5:p1",
    ]


class BusyShell(FakeRun):
    """A new pane whose shell reaches its prompt after `busy` refusals."""

    def __init__(self, busy: int):
        super().__init__([])
        self.busy = busy

    async def __call__(self, argv):
        if argv[0:2] == ["agent", "start"]:
            self.calls.append(argv)
            if self.busy:
                self.busy -= 1
                raise HerdrError(
                    "agent target pane w5:p1 is not an available shell", "agent_pane_busy"
                )
            return {"agent_session": {"kind": "id", "value": "x"}}
        return await super().__call__(argv)


async def no_sleep(seconds: float) -> None:
    pass


async def test_agent_start_waits_for_a_new_pane_to_reach_its_shell_prompt():
    run = BusyShell(busy=3)
    started = await HerdrCli(run, sleep=no_sleep).start_agent("w5:p1", "hage-1", "omp", ["omp"])
    assert started["agent_session"]["value"] == "x"
    assert len(run.calls) == 4


async def test_agent_start_gives_up_on_a_pane_that_never_reaches_its_prompt():
    run = BusyShell(busy=10_000)
    with pytest.raises(HerdrError) as refused:
        await HerdrCli(run, sleep=no_sleep).start_agent("w5:p1", "hage-1", "omp", ["omp"])
    assert refused.value.code == "agent_pane_busy"
    assert len(run.calls) == int(SHELL_WAIT / SHELL_POLL) + 1


async def test_a_pane_whose_agent_names_no_session_yet_is_found_by_the_pane_hage_opened():
    run = FakeRun(
        [
            {
                "pane_id": "w5:p1",
                "workspace_id": "w5",
                "cwd": "/work",
                "agent_status": "blocked",
                "agent_session": None,
            }
        ]
    )
    panes = await HerdrCli(run).panes()
    assert panes == {}
    waiting = row(sessionId="s-9", origin="created", runsIn="pane", agentSessionId=None)
    t = terminal_for(waiting, panes, {}, {"s-9": "w5:p1"})
    assert (t["pane"], t["waiting"]) == ("w5:p1", True)
    assert terminal_for(waiting, panes, {}, {})["pane"] is None


def test_a_live_session_in_a_pane_is_not_said_to_be_driven_by_hage():
    t = terminal_for(
        row(origin="created", runsIn="pane", liveness="alive", pid=7), {"abc-123": PANE}, {}
    )
    assert "hage drives" not in t["resume"]["warning"]
    assert "second" in t["resume"]["warning"]


async def test_waiting_for_an_agent_to_be_ready_waits_for_it_to_be_idle_or_done():
    run = FakeRun([])
    await HerdrCli(run).wait_ready("w5:p1")
    assert run.calls == [
        [
            "agent",
            "wait",
            "w5:p1",
            "--until",
            "idle",
            "--until",
            "done",
            "--timeout",
            str(int(READY_WAIT * 1000)),
        ]
    ]


class NamingLater(FakeRun):
    """A pane whose agent lists come one after another; the last one repeats."""

    def __init__(self, lists):
        super().__init__([])
        self.lists = lists

    async def __call__(self, argv):
        if argv[0:2] == ["agent", "list"]:
            self.calls.append(argv)
            return {"agents": self.lists[min(len(self.calls), len(self.lists)) - 1]}
        return await super().__call__(argv)


UNNAMED = [{"pane_id": "w5:p1", "workspace_id": "w5", "cwd": "/w", "agent": "cursor"}]
NAMED = [{**UNNAMED[0], "agent_session": {"kind": "id", "value": "chat-1"}}]


class Clock:
    """Monotonic time that moves only when a test sleeps or a fake Herdr call takes time."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


async def test_waiting_for_a_chat_name_returns_once_the_pane_names_its_session():
    clock = Clock()
    run = NamingLater([UNNAMED, UNNAMED, NAMED])
    await HerdrCli(run, sleep=clock.sleep, clock=clock).wait_for_session("w5:p1")
    assert len(run.calls) == 3


async def test_waiting_for_a_chat_name_gives_up_at_its_deadline():
    clock = Clock()
    run = NamingLater([UNNAMED])
    with pytest.raises(HerdrError):
        await HerdrCli(run, sleep=clock.sleep, clock=clock).wait_for_session("w5:p1")
    assert NAME_WAIT <= clock.now < NAME_WAIT + NAME_POLL


async def test_the_chat_name_wait_counts_the_time_of_each_herdr_call_against_its_deadline():
    clock = Clock()

    class SlowHerdr(NamingLater):
        async def __call__(self, argv):
            clock.now += NAME_WAIT / 2
            return await super().__call__(argv)

    run = SlowHerdr([UNNAMED])
    with pytest.raises(HerdrError):
        await HerdrCli(run, sleep=clock.sleep, clock=clock).wait_for_session("w5:p1")
    assert len(run.calls) <= 3


async def test_herdr_agents_are_read_by_name_with_the_session_they_named():
    run = FakeRun(
        [
            {
                "name": "hage-1234abcd",
                "pane_id": "w5:p1",
                "agent_session": {"kind": "id", "value": "agy-1"},
            },
            {"name": "hage-5678abcd", "pane_id": "w5:p2", "agent_session": None},
            {"pane_id": "w5:p3"},
        ]
    )
    assert await pane_agents(run) == {
        "hage-1234abcd": PaneAgent("w5:p1", "agy-1", "id"),
        "hage-5678abcd": PaneAgent("w5:p2", None, None),
    }


async def test_no_herdr_is_not_no_agents():
    async def refuse(argv):
        raise HerdrError("herdr is not running")

    assert await pane_agents(refuse) is None


def daemon_thread(**over):
    """A codex thread its shared daemon writes: live, and no terminal of its own (#385)."""
    return row(
        **{
            "agent": "codex",
            "liveness": "alive",
            "pid": 40204,
            "noTerminal": True,
            "terminalPid": None,
            **over,
        }
    )


def test_a_thread_with_no_known_terminal_is_never_on_its_writers_tty():
    t = terminal_for(daemon_thread(), {}, {40204: "ttys003"})
    assert (t["pane"], t["tty"], t["inferred"]) == (None, None, False)


def test_a_terminal_that_resumed_the_thread_is_the_exact_link():
    t = terminal_for(
        daemon_thread(noTerminal=False, terminalPid=26652), {}, {40204: "ttys003", 26652: "ttys009"}
    )
    assert (t["tty"], t["inferred"]) == ("ttys009", False)


async def test_one_codex_pane_and_one_daemon_thread_in_a_folder_are_linked_as_inferred():
    run = FakeRun(
        [
            {
                "pane_id": "w7:p1",
                "workspace_id": "w7",
                "cwd": "/work",
                "agent": "codex",
                "agent_session": None,
            },
            {"pane_id": "w7:p2", "workspace_id": "w7", "cwd": "/other", "agent": "codex"},
            {"pane_id": "w7:p3", "workspace_id": "w7", "cwd": "/other", "agent": "codex"},
            {"pane_id": "w7:p4", "workspace_id": "w7", "cwd": "/work", "agent": "claude"},
        ]
    )
    panes = await HerdrCli(run).panes()
    rows = [daemon_thread(sessionId="s-1"), daemon_thread(sessionId="s-2", cwd="/other")]

    inferred = inferred_panes(rows, panes)

    assert inferred == {"s-1": "w7:p1"}
    t = terminal_for(rows[0], panes, {}, inferred=inferred)
    assert (t["pane"], t["inferred"]) == ("w7:p1", True)
    # Two panes in /other: no guess.
    assert terminal_for(rows[1], panes, {}, inferred=inferred)["pane"] is None


def test_two_daemon_threads_in_one_folder_link_to_no_pane():
    panes = Panes({}, {"w7:p1": "idle"}, {"w7:p1": ("codex", Pane("w7:p1", "w7", "/work"))})
    rows = [daemon_thread(sessionId="s-1"), daemon_thread(sessionId="s-2")]
    assert inferred_panes(rows, panes) == {}

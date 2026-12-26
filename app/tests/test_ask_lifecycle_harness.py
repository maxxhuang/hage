"""The ask-lifecycle harness forgets the test rows the live daemon adopts.

Unit checks of the live-daemon forget step. No agent runs and no socket is opened.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import ask_lifecycle
import ask_lifecycle_home as lifecycle_home
import pytest
import test_ask_lifecycle
from ask_lifecycle import forget_test_rows, skip_on_refusal
from conftest import short_root

from hage.cli import Client
from hage.client import RemoteError
from hage.paths import Paths


class FakeClient:
    """The two calls the forget step makes, answered from a list of rows."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    async def call(self, method: str, params: dict | None = None) -> dict:
        self.calls.append((method, params or {}))
        if method == "session.list":
            return {"sessions": self.rows}
        return {}


async def test_the_live_forget_takes_the_rows_of_every_agent_not_isolated_under_a_run_workdir(
    tmp_path: Path,
) -> None:
    run = tmp_path / "hgat-run"
    rows = [
        {"sessionId": "claude-1", "agent": "claude", "cwd": f"{run}/a"},
        {"sessionId": "agy-1", "agent": "agy", "cwd": f"{run}/a"},
        {"sessionId": "omp-1", "agent": "omp", "cwd": f"{run}/a"},
        {"sessionId": "pi-1", "agent": "pi", "cwd": f"{run}/b"},
        {"sessionId": "cursor-1", "agent": "cursor", "cwd": f"{run}/b"},
        {"sessionId": "codex-1", "agent": "codex", "cwd": f"{run}/c"},
        {"sessionId": "opencode-1", "agent": "opencode", "cwd": f"{run}/c"},
        {"sessionId": "omp-outside", "agent": "omp", "cwd": str(tmp_path / "elsewhere")},
    ]
    client = FakeClient(rows)

    forgotten = await forget_test_rows(client, [run])

    assert forgotten == ["claude-1", "agy-1", "omp-1", "pi-1", "cursor-1"]
    assert [p["sessionId"] for m, p in client.calls if m == "session.forget"] == forgotten


class ConnectSpy:
    """Stands in for `Client.connect`; records each live-daemon connect and never succeeds."""

    def __init__(self) -> None:
        self.paths: list[Path] = []

    async def __call__(self, paths: Path) -> None:
        self.paths.append(paths)
        raise OSError("no live daemon in this test")


def live_daemon_here(tmp_path: Path, monkeypatch, agents_run: set[str]) -> ConnectSpy:
    live = short_root()
    (live / "daemon.sock").touch()
    monkeypatch.setattr(ask_lifecycle, "default_home", lambda: live)
    monkeypatch.setattr(ask_lifecycle, "WORKDIRS", [tmp_path / "hgat-run"])
    monkeypatch.setattr(ask_lifecycle, "AGENTS_RUN", agents_run, raising=False)
    spy = ConnectSpy()
    monkeypatch.setattr(Client, "connect", spy)
    return spy


async def test_the_live_daemon_is_not_connected_when_only_isolated_agents_ran(
    tmp_path: Path, monkeypatch
) -> None:
    spy = live_daemon_here(tmp_path, monkeypatch, {"codex", "opencode"})

    assert await ask_lifecycle.forget_in_live_daemon() == []
    assert spy.paths == []


async def test_the_live_daemon_is_connected_when_a_claude_agent_ran(
    tmp_path: Path, monkeypatch
) -> None:
    spy = live_daemon_here(tmp_path, monkeypatch, {"claude"})

    assert await ask_lifecycle.forget_in_live_daemon() == []
    assert len(spy.paths) == 1


async def test_the_live_daemon_is_connected_when_a_non_isolated_agent_ran(
    tmp_path: Path, monkeypatch
) -> None:
    spy = live_daemon_here(tmp_path, monkeypatch, {"codex", "omp"})

    assert await ask_lifecycle.forget_in_live_daemon() == []
    assert len(spy.paths) == 1


@pytest.fixture
def scratch_home(tmp_path: Path, monkeypatch) -> Path:
    """The ask-lifecycle home for this test, and a fake real home that the agents must not see."""
    home = tmp_path / "scratch"
    lifecycle_home.prepare(home)
    real = tmp_path / "real-home"
    real.mkdir()
    monkeypatch.setenv("HOME", str(real))
    monkeypatch.setenv(lifecycle_home.HOME_ENV, str(home))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(real / ".pi" / "agent"))
    monkeypatch.setattr(ask_lifecycle, "ISOLATED_RUN", set())
    monkeypatch.setattr(ask_lifecycle, "NOT_ISOLATED", {})
    return home


def sign_in(home: Path, agent: str) -> None:
    if agent == "pi":
        (home / ".pi" / "agent").mkdir(parents=True)
        (home / ".pi" / "agent" / "auth.json").write_text("{}")  # a fake login file
    lifecycle_home.mark_signed_in(agent, home)


def test_an_agent_signed_in_in_the_home_runs_with_that_home_and_is_isolated(
    scratch_home: Path, monkeypatch
) -> None:
    sign_in(scratch_home, "pi")
    real = Path(os.environ["HOME"])

    with ask_lifecycle.agent_home("pi"):
        assert os.environ["HOME"] == str(scratch_home)
        assert "PI_CODING_AGENT_DIR" not in os.environ

    assert os.environ["HOME"] == str(real)
    assert os.environ["PI_CODING_AGENT_DIR"] == str(real / ".pi" / "agent")
    assert ask_lifecycle.ISOLATED_RUN == {"pi"}


def test_an_agent_with_no_sign_in_runs_on_the_real_home_and_is_reported(scratch_home: Path) -> None:
    real = os.environ["HOME"]

    with ask_lifecycle.agent_home("omp"):
        assert os.environ["HOME"] == real

    assert ask_lifecycle.ISOLATED_RUN == set()
    assert "not isolated: omp (no sign-in in" in ask_lifecycle.isolation_summary()


def test_a_missing_home_is_reported_as_missing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(lifecycle_home.HOME_ENV, str(tmp_path / "absent"))
    monkeypatch.setattr(ask_lifecycle, "ISOLATED_RUN", set())
    monkeypatch.setattr(ask_lifecycle, "NOT_ISOLATED", {})

    with ask_lifecycle.agent_home("claude"):
        pass

    assert "the home" in ask_lifecycle.isolation_summary()
    assert "does not exist" in ask_lifecycle.isolation_summary()


async def test_the_live_daemon_is_not_connected_when_every_agent_that_ran_is_isolated(
    scratch_home: Path, tmp_path: Path, monkeypatch
) -> None:
    spy = live_daemon_here(tmp_path, monkeypatch, {"claude"})
    sign_in(scratch_home, "claude")

    with ask_lifecycle.agent_home("claude"):
        pass

    assert await ask_lifecycle.forget_in_live_daemon() == []
    assert spy.paths == []


def test_a_sign_in_refused_on_the_screen_skips_the_test_with_the_fix(monkeypatch) -> None:
    tmux = ask_lifecycle.Tmux("refused")
    monkeypatch.setattr(tmux, "screen", lambda: "Welcome\nPlease run /login · API Error (401)")

    with pytest.raises(pytest.skip.Exception, match="sign-in is absent or expired"):
        skip_on_refusal(tmux.screen())


def test_an_ordinary_agent_screen_is_not_a_sign_in_refusal() -> None:
    assert ask_lifecycle.sign_in_refused("Do you want to proceed?\n> 1. Yes") is None


async def test_agy_starts_under_the_home_only_when_its_sign_in_is_marked(
    scratch_home: Path, tmp_path: Path, monkeypatch
) -> None:
    """A fake agy records the HOME and token-storage variables it starts with."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "agy"
    fake.write_text(
        '#!/bin/sh\nprintf "HOME=%s STORE=%s\\n" "$HOME" '
        '"$AGY_CLI_FORCE_FILE_TOKEN_STORAGE" > "$FAKE_OUT"\n'
    )
    fake.chmod(0o755)
    out = tmp_path / "out.txt"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_OUT", str(out))
    real = os.environ["HOME"]
    work = tmp_path / "work"
    work.mkdir()
    rig = ask_lifecycle.Rig(
        Paths.resolve(tmp_path / "hage-home", ledger=tmp_path / "ledger").ensure(), work
    )

    async def run_agy() -> str:
        async with test_ask_lifecycle.agy_run(rig, "hi") as run:
            await run.done()
        return out.read_text()

    with ask_lifecycle.agent_home("agy"):
        assert await run_agy() == "HOME=" + real + " STORE=\n"

    lifecycle_home.mark_signed_in("agy", scratch_home)
    with ask_lifecycle.agent_home("agy"):
        assert await run_agy() == f"HOME={scratch_home} STORE=1\n"


class FakeItem:
    def __init__(self, name: str, params: dict | None = None) -> None:
        self.name = name
        self.callspec = (
            type("CallSpec", (), {"params": params or {}})() if params is not None else None
        )


def test_a_lifecycle_test_names_the_agent_it_runs() -> None:
    assert ask_lifecycle.agent_of(FakeItem("test_S42_H_claude_auto_accept")) == "claude"
    assert ask_lifecycle.agent_of(FakeItem("test_S28_P_agy_allow")) == "agy"
    assert ask_lifecycle.agent_of(FakeItem("test_S22_N_pi")) == "pi"
    assert ask_lifecycle.agent_of(FakeItem("test_S26_O_omp_question")) == "omp"


def test_a_parametrized_lifecycle_test_names_the_agent_by_its_name_parameter() -> None:
    item = FakeItem("test_A_allow[S1-A-pi]", {"name": "pi"})

    assert ask_lifecycle.agent_of(item) == "pi"


def test_a_lifecycle_test_with_no_agent_names_none() -> None:
    assert ask_lifecycle.agent_of(FakeItem("test_A_policy_allows")) is None
    assert ask_lifecycle.agent_of(FakeItem("test_pistol_cleanup")) is None


@pytest.fixture
def idle_rig(tmp_path: Path, monkeypatch) -> ask_lifecycle.Rig:
    """A rig with no daemon behind it: no ask ever reaches it."""
    work = tmp_path / "work"
    work.mkdir()
    rig = ask_lifecycle.Rig(
        Paths.resolve(tmp_path / "hage-home", ledger=tmp_path / "ledger").ensure(), work
    )

    async def no_asks() -> list[dict]:
        return []

    monkeypatch.setattr(rig, "pending", no_asks)
    return rig


def reply_of(text: str):
    async def reply() -> str:
        return text

    return reply


async def test_a_quota_reply_skips_an_ask_that_never_arrives(idle_rig) -> None:
    with pytest.raises(pytest.skip.Exception, match="the agent's model refused"):
        await idle_rig.the_ask(limit=0.2, reply=reply_of("API Error: Claude usage limit reached"))


async def test_a_sign_in_refusal_in_the_reply_skips_an_ask_that_never_arrives(idle_rig) -> None:
    with pytest.raises(pytest.skip.Exception, match="sign-in is absent or expired"):
        await idle_rig.the_ask(limit=0.2, reply=reply_of("OAuth token has expired"))


async def test_an_ordinary_reply_with_no_ask_still_fails_and_shows_the_reply(idle_rig) -> None:
    with pytest.raises(pytest.fail.Exception, match=r"no ask reached[\s\S]*Done with the task"):
        await idle_rig.the_ask(limit=0.2, reply=reply_of("Done with the task"))


def fake_agy(tmp_path: Path, monkeypatch, output: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "agy"
    fake.write_text(f"#!/bin/sh\necho '{output}'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


async def test_agy_p_ending_with_an_expired_sign_in_skips_the_test(
    idle_rig, tmp_path: Path, monkeypatch
) -> None:
    fake_agy(tmp_path, monkeypatch, "OAuth token has expired")

    async with test_ask_lifecycle.agy_run(idle_rig, "hi") as run:
        with pytest.raises(pytest.skip.Exception, match="sign-in is absent or expired"):
            await run.done()


async def test_agy_p_quota_reply_skips_an_ask_wait_it_ends_before(
    idle_rig, tmp_path: Path, monkeypatch
) -> None:
    fake_agy(tmp_path, monkeypatch, "Error: usage limit reached")

    async with test_ask_lifecycle.agy_run(idle_rig, "hi") as run:
        await asyncio.to_thread(run.proc.wait, 5)
        with pytest.raises(pytest.skip.Exception, match="the agent's model refused"):
            await idle_rig.the_ask(limit=0.2, reply=run.reply)


async def test_an_acp_reply_is_the_agent_text_and_a_failed_turn_message(
    idle_rig, monkeypatch
) -> None:
    async def rpc(method: str, params: dict | None = None) -> dict:
        return {
            "updates": [
                {"sessionUpdate": "tool_call", "title": "Shell"},
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hi"}},
            ]
        }

    monkeypatch.setattr(idle_rig, "rpc", rpc)
    acp = test_ask_lifecycle.Acp(idle_rig, "claude", None, "s1")

    async def failed_turn() -> None:
        raise RemoteError(-32013, "Failed to authenticate. API Error: 401")

    turn = asyncio.create_task(failed_turn())
    await asyncio.wait({turn})
    acp.turns.append(turn)

    assert await acp.reply() == "Hi\nFailed to authenticate. API Error: 401"


async def test_an_acp_sign_in_refusal_skips_the_ask_wait_without_an_ask(
    idle_rig, monkeypatch
) -> None:
    monkeypatch.setattr(ask_lifecycle, "ASK_LIMIT", 0.2)

    async def rpc(method: str, params: dict | None = None) -> dict:
        if method == "session.prompt":
            raise RemoteError(-32013, "Failed to authenticate. API Error: 401")
        return {"updates": []}

    monkeypatch.setattr(idle_rig, "rpc", rpc)
    acp = test_ask_lifecycle.Acp(idle_rig, "claude", None, "s1")

    with pytest.raises(pytest.skip.Exception, match="sign-in is absent or expired"):
        await acp.ask("touch a1.txt")


async def test_a_refused_daemon_session_turn_skips_an_ask_that_never_arrives(
    idle_rig, monkeypatch
) -> None:
    async def rpc(method: str, params: dict | None = None) -> dict:
        if method == "session.prompt":
            raise RemoteError(-32013, "Failed to authenticate. API Error: 401")
        raise RemoteError(-32000, "no transcript yet")

    monkeypatch.setattr(idle_rig, "rpc", rpc)
    turn = asyncio.create_task(idle_rig.rpc("session.prompt", {"sessionId": "s49", "text": "hi"}))
    await asyncio.wait({turn})

    with pytest.raises(pytest.skip.Exception, match="sign-in is absent or expired"):
        await idle_rig.the_ask(
            limit=0.2,
            reply=lambda: test_ask_lifecycle.session_reply(idle_rig, "s49", [turn]),
        )


def test_a_failed_agy_start_leaves_no_output_file(idle_rig, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(OSError):
        test_ask_lifecycle.AgyRun(idle_rig, "hi")
    assert list(idle_rig.paths.home.iterdir()) == []


async def test_an_acp_turn_that_ends_with_an_error_ends_the_ask_wait_at_once(
    idle_rig, monkeypatch
) -> None:
    monkeypatch.setattr(ask_lifecycle, "ASK_LIMIT", 3.0)

    async def rpc(method: str, params: dict | None = None) -> dict:
        if method == "session.prompt":
            raise RemoteError(-32000, "the agent crashed")
        return {"updates": []}

    monkeypatch.setattr(idle_rig, "rpc", rpc)
    acp = test_ask_lifecycle.Acp(idle_rig, "claude", None, "s1")
    started = time.monotonic()

    with pytest.raises(pytest.fail.Exception, match="the agent crashed"):
        await acp.ask("touch a1.txt")
    assert time.monotonic() - started < 1.5


async def returns_at_once() -> None:
    """A turn that ends normally with no ask."""


async def test_a_turn_that_returns_with_no_ask_ends_the_wait_at_once(idle_rig, monkeypatch) -> None:
    monkeypatch.setattr(ask_lifecycle, "ASK_LIMIT", 10.0)
    turn = asyncio.ensure_future(returns_at_once())
    started = time.monotonic()

    with pytest.raises(pytest.fail.Exception, match="ended with no ask"):
        await idle_rig.the_ask(turn=turn)
    assert time.monotonic() - started < 2.0


async def test_an_agy_run_that_exits_with_no_ask_ends_the_wait_at_once(
    idle_rig, monkeypatch
) -> None:
    monkeypatch.setattr(ask_lifecycle, "ASK_LIMIT", 10.0)
    started = time.monotonic()

    with pytest.raises(pytest.fail.Exception, match="ended with no ask"):
        await idle_rig.the_ask(ended=lambda: True)
    assert time.monotonic() - started < 2.0


async def test_a_turn_that_returns_with_no_ask_skips_on_a_quota_reply(
    idle_rig, monkeypatch
) -> None:
    monkeypatch.setattr(ask_lifecycle, "ASK_LIMIT", 10.0)
    turn = asyncio.ensure_future(returns_at_once())
    started = time.monotonic()

    with pytest.raises(pytest.skip.Exception, match="the agent's model refused"):
        await idle_rig.the_ask(turn=turn, reply=reply_of("API Error: Claude usage limit reached"))
    assert time.monotonic() - started < 2.0


async def test_an_ask_that_lands_as_the_turn_ends_is_still_shown(idle_rig, monkeypatch) -> None:
    turn: asyncio.Future = asyncio.get_running_loop().create_future()
    queries = []

    async def pending() -> list[dict]:
        queries.append(None)
        if len(queries) == 1:
            # The ask lands and the turn ends while the first query is in flight.
            turn.set_result(None)
            return []
        return [{"askId": "a1"}]

    async def show(method: str, params: dict | None = None) -> dict:
        return {"askId": "a1", "state": "pending"}

    monkeypatch.setattr(idle_rig, "pending", pending)
    monkeypatch.setattr(idle_rig, "rpc", show)

    assert (await idle_rig.the_ask(turn=turn))["askId"] == "a1"

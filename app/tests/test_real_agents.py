"""Real agent binaries, driven through the daemon's socket the way `hage` drives them.

Opt-in (`HAGE_REAL_AGENTS=1` or `-m real_agent`); how to run them and the manual
checklist are in `REAL_AGENTS.md`. These spawn real agents with real blast radius, so
each one works in a fresh temp directory and is given only harmless prompts, and every
process a test starts is stopped by exact pid when the test ends.

A test that fails by hanging is worse than a weak one, so every step against an agent
has a deadline that names the binary.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import pwd
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from conftest import call, running_daemon

from hage import discovery, ledger
from hage.adapters.base import OperationUnavailable
from hage.adapters.transcripts import last_wrote
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy.adapter import CLI_COMMANDS, AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.cursor.adapter import CursorAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.home import OpencodeHome, process_env
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths, default_ledger

START_LIMIT = 90.0
TURN_LIMIT = 240.0
# cursor-agent 2026.12.04 refuses `auto-smart` in print mode, and over ACP its default
# (`auto-smart`) answered "Upgrade your plan to continue" on this account (2026-12-05).
CURSOR_TEST_MODEL = os.environ.get("HAGE_CURSOR_TEST_MODEL", "composer-2.5")
# OpenCode's `claude-agent` provider signs in with the Claude Code login: no secret is copied.
OPENCODE_TEST_MODEL = os.environ.get("HAGE_OPENCODE_TEST_MODEL", "claude-agent/haiku")
OPENCODE_LOGIN_LIMIT = 120.0
OPENCODE_MODELS_LIMIT = 90.0
ASK_LIMIT = 180.0
EXIT_LIMIT = 15.0

WORD = "MERIDIAN"


@dataclass
class Agent:
    name: str
    make: Callable[[], Any]
    # The cheapest model the agent offers, stated by the app like any other config.
    config: dict[str, str] = field(default_factory=dict)
    ungated_mode: str = "auto"

    def adapter(self) -> Any:
        adapter = self.make()
        try:
            adapter.probe()
        except OperationUnavailable as exc:
            pytest.skip(f"{self.name}: {exc}")
        return adapter

    @property
    def binary(self) -> str:
        command = self.make()._command
        return command if isinstance(command, str) else " ".join(command)


AGENTS = {
    # Free of the owner's ~/.claude/settings.json: its permission rules, hooks and plugins.
    "claude": Agent(
        "claude", lambda: ClaudeAdapter(setting_sources=("project", "local")), {"model": "haiku"}
    ),
    "omp": Agent("omp", OmpAdapter),
    "pi": Agent("pi", PiAdapter),
    "agy": Agent("agy", AgyAdapter, ungated_mode="accept-edits"),
    # Its home is read when the test runs: the `codex_home` fixture sets it.
    "codex": Agent(
        "codex",
        lambda: CodexAdapter(home=os.environ.get("CODEX_HOME") or "~/.codex"),
        {"effort": "low"},
    ),
    # Its HOME is read when the test runs: the `cursor_home` fixture sets it.
    "cursor": Agent(
        "cursor",
        lambda: CursorAdapter(command=os.environ.get("HAGE_CURSOR", "cursor-agent")),
        {"model": CURSOR_TEST_MODEL},
    ),
    "opencode": Agent(
        "opencode",
        lambda: OpencodeAdapter(command=os.environ.get("HAGE_OPENCODE", "opencode")),
        {"model": OPENCODE_TEST_MODEL},
    ),
}


async def within(seconds: float, binary: str, what: str, awaitable: Any) -> Any:
    try:
        async with asyncio.timeout(seconds):
            return await awaitable
    except TimeoutError:
        pytest.fail(f"{binary}: {what} took longer than {seconds:g} s", pytrace=False)


# -- processes ----------------------------------------------------------------


def _process_table() -> dict[int, tuple[int, str]]:
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    table = {}
    for line in out.splitlines():
        pid, ppid, command = (line.split(None, 2) + [""])[:3]
        table[int(pid)] = (int(ppid), command)
    return table


def _descendants(root: int, table: dict[int, tuple[int, str]]) -> dict[int, str]:
    found: dict[int, str] = {}
    frontier = [root]
    while frontier:
        parent = frontier.pop()
        for pid, (ppid, command) in table.items():
            if ppid == parent and pid not in found:
                found[pid] = command
                frontier.append(pid)
    return found


class Reaper:
    """Every process a test started, by exact pid and command line.

    A killed agent's children are re-parented away from the test, so they are recorded
    before the kill; anything still under the test process at the end is also ours.
    """

    def __init__(self) -> None:
        self.before = set(_descendants(os.getpid(), _process_table()))
        self.tracked: dict[int, str] = {}

    def track_tree(self, pid: int) -> None:
        table = _process_table()
        if pid in table:
            self.tracked[pid] = table[pid][1]
        self.tracked.update(_descendants(pid, table))

    def stop_all(self) -> None:
        table = _process_table()
        leftover = {
            pid: command
            for pid, command in _descendants(os.getpid(), table).items()
            if pid not in self.before
        }
        for pid, command in self.tracked.items():
            if pid in table and table[pid][1] == command:
                leftover[pid] = command
        for pid in leftover:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.fixture
def reaper():
    r = Reaper()
    yield r
    r.stop_all()


@pytest.fixture
def workdir() -> Path:
    root = Path(tempfile.mkdtemp(prefix="hage-ra-", dir="/tmp"))
    yield root.resolve()
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def paths(paths: Paths) -> Paths:
    """Real agents: the claim goes to the shared ledger, so the live daemon skips them."""
    return dataclasses.replace(paths, ledger=default_ledger())


@pytest.fixture
def isolated(paths: Paths, monkeypatch) -> Paths:
    monkeypatch.setenv("HAGE_HOME", str(paths.home))
    return paths


@pytest.fixture
def codex_home(monkeypatch) -> Path:
    """A scratch `CODEX_HOME` with only the login: the user's codex hooks (a hage hook would
    ask the live daemon) and config stay out, and their sessions folder is not written."""
    live = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if not (live / "auth.json").is_file():
        pytest.skip(f"codex: no login at {live / 'auth.json'}")
    home = Path(tempfile.mkdtemp(prefix="hage-ra-codex-", dir="/tmp"))
    shutil.copy(live / "auth.json", home / "auth.json")
    (home / "config.toml").write_text(
        "check_for_update_on_startup = false\n[features]\ndaemon_auto_start = false\n"
    )
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("HAGE_CODEX_QUEUE_HOME", str(home))
    yield home
    shutil.rmtree(home, ignore_errors=True)


def _opencode_models_saved(store: Path) -> bool:
    """OpenCode saves the `claude-agent` model list in its store's `kv` table, once its first server
    for a folder has probed `claude`. Until then it refuses `claude-agent/haiku` as unknown."""
    try:
        with contextlib.closing(
            sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=5)
        ) as db:
            keys = [key for (key,) in db.execute("select key from kv")]
    except sqlite3.Error:
        return False
    return any(key.startswith("plugin:") and key.endswith(":models") for key in keys)


def _opencode_warm_up(command: str, home: OpencodeHome, cwd: Path, reaper: Reaper) -> bool:
    acp = subprocess.Popen(
        [command, "acp"],
        cwd=cwd,
        env=process_env(os.environ, home, "{}"),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        for request_id, (method, params) in enumerate(
            (
                ("initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
                ("session/new", {"cwd": str(cwd), "mcpServers": []}),
            ),
            1,
        ):
            frame = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            acp.stdin.write(json.dumps(frame) + "\n")
            acp.stdin.flush()
        deadline = time.monotonic() + OPENCODE_MODELS_LIMIT
        saved = False
        while not saved and time.monotonic() < deadline and acp.poll() is None:
            saved = _opencode_models_saved(home.store)
            if not saved:
                time.sleep(1)
        reaper.track_tree(acp.pid)
        return saved
    finally:
        acp.stdin.close()
        try:
            acp.wait(timeout=EXIT_LIMIT)
        except subprocess.TimeoutExpired:
            acp.kill()
            acp.wait()


@pytest.fixture
def opencode_home(isolated: Paths, workdir: Path, reaper: Reaper) -> OpencodeHome:
    """hage's OpenCode folders under the test home, signed in with the Claude Code login and warm.
    Every command runs with these folders and no `OPENCODE_*` variable, so the user's own
    OpenCode store and service are never touched."""
    command = os.environ.get("HAGE_OPENCODE", "opencode")
    if shutil.which(command) is None:
        pytest.skip(f"opencode: {command} not found on PATH (set HAGE_OPENCODE)")
    home = OpencodeHome.under(isolated.home)
    home.make()
    done = subprocess.run(
        [command, "auth", "login", "claude-agent", "--method", "claude-login", "--standalone"],
        env=process_env(os.environ, home, "{}"),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=OPENCODE_LOGIN_LIMIT,
        check=False,
    )
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip()[-300:]
        pytest.skip(f"opencode: no sign-in in the test home ({said!r}); is Claude Code signed in?")
    warm = workdir / "warm-up"
    warm.mkdir()
    if not _opencode_warm_up(command, home, warm, reaper):
        pytest.skip(f"opencode: no claude-agent model list after {OPENCODE_MODELS_LIMIT:g} s")
    return home


# -- the client side ----------------------------------------------------------


async def said(paths: Paths, session_id: str) -> str:
    """The agent's own words since the daemon started driving this process."""
    chunks: list[str] = []

    def collect(method: str, params: dict[str, Any]) -> None:
        update = params.get("update") or {}
        content = update.get("content") or {}
        if update.get("sessionUpdate") == "agent_message_chunk" and content.get("type") == "text":
            chunks.append(content["text"])

    await call(
        paths,
        "session.watch",
        {"sessionId": session_id, "replay": True, "follow": False},
        on_notification=collect,
    )
    return "".join(chunks)


async def prompt(paths: Paths, agent: Agent, session_id: str, text: str) -> dict:
    return await within(
        TURN_LIMIT,
        agent.binary,
        "one prompt turn",
        call(paths, "session.prompt", {"sessionId": session_id, "text": text}),
    )


async def new_session(paths: Paths, agent: Agent, cwd: Path, mode: str) -> dict:
    return await within(
        START_LIMIT,
        agent.binary,
        "session.new",
        call(
            paths,
            "session.new",
            {"agent": agent.name, "cwd": str(cwd), "mode": mode, "config": agent.config},
        ),
    )


def use_agent_home(request: pytest.FixtureRequest, name: str) -> None:
    fixture = {"codex": "codex_home", "cursor": "cursor_home", "opencode": "opencode_home"}.get(
        name
    )
    if fixture:
        request.getfixturevalue(fixture)


async def the_ask(paths: Paths, agent: Agent, turn: asyncio.Task) -> dict:
    async def first() -> dict:
        while True:
            asks = (await call(paths, "ask.pending"))["asks"]
            if asks:
                return await call(paths, "ask.show", {"askId": asks[0]["askId"]})
            if turn.done():
                turn.result()
                pytest.fail(f"{agent.binary}: the turn ended without an ask", pytrace=False)
            await asyncio.sleep(0.2)

    return await within(ASK_LIMIT, agent.binary, "waiting for the gated ask", first())


# -- the tests ------------------------------------------------------------------


@pytest.mark.real_agent
@pytest.mark.parametrize("name", sorted(AGENTS))
async def test_a_word_is_recalled_after_the_agent_is_killed_and_resumed(
    name, isolated, workdir, reaper, request
) -> None:
    use_agent_home(request, name)
    agent = AGENTS[name]
    adapter = agent.adapter()

    async with running_daemon(isolated, None, adapters={name: adapter}) as first:
        created = await new_session(isolated, agent, workdir, agent.ungated_mode)
        sid = created["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            f"Remember the word {WORD}. Do not use any tool. Reply with OK only.",
        )
        proc = first.live[sid].agent._proc
        reaper.track_tree(proc.pid)
        os.kill(proc.pid, signal.SIGKILL)
        await within(EXIT_LIMIT, agent.binary, "exit after SIGKILL", proc.wait())
        assert proc.returncode == -signal.SIGKILL

    async with running_daemon(isolated, None, adapters={name: adapter}):
        row = next(
            s for s in (await call(isolated, "session.list"))["sessions"] if s["sessionId"] == sid
        )
        assert row["resumable"], row
        await within(
            START_LIMIT,
            agent.binary,
            "session.resume",
            call(isolated, "session.resume", {"sessionId": sid}),
        )
        await prompt(
            isolated,
            agent,
            sid,
            "What word did I ask you to remember? Do not use any tool. Reply with the word only.",
        )
        answer = await said(isolated, sid)
        assert WORD in answer.upper(), f"{agent.binary} answered {answer!r}"


@pytest.mark.real_agent
async def test_an_exited_claude_session_started_outside_hage_is_resumed_and_driven(
    isolated, workdir, reaper
) -> None:
    """Drives, not origin (#160): hage resumes a foreign session whose process has exited,
    and a real sweep does not flag hage's own claude process as a second writer."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    binary = shutil.which("claude")
    if binary is None:
        pytest.skip("claude: not found on PATH")
    sid = str(uuid.uuid4())
    # The live daemon skips a session another home claimed, so it adopts nothing here.
    ledger.claim(isolated.ledger, "claude", sid, isolated.home)
    try:
        subprocess.run(
            [
                binary,
                "-p",
                "--model",
                "haiku",
                "--session-id",
                sid,
                f"Remember the word {WORD}. Do not use any tool. Reply with OK only.",
            ],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=TURN_LIMIT,
            check=True,
        )
        scan = lambda: discovery.sweep([adapter.process_signature])  # noqa: E731
        async with running_daemon(isolated, None, adapters={"claude": adapter}, scan=scan) as d:
            await call(isolated, "session.discover")
            row = next(
                s
                for s in (await call(isolated, "session.list"))["sessions"]
                if s["agentSessionId"] == sid
            )
            assert (row["origin"], row["resumable"], row["drives"]) == ("foreign", True, False)
            await prompt(
                isolated,
                agent,
                row["sessionId"],
                "What word did I ask you to remember? Do not use any tool."
                " Reply with the word only.",
            )
            reaper.track_tree(d.live[row["sessionId"]].agent._proc.pid)
            answer = await said(isolated, row["sessionId"])
            assert WORD in answer.upper(), f"claude answered {answer!r}"

            await call(isolated, "session.discover")
            row = next(
                s
                for s in (await call(isolated, "session.list"))["sessions"]
                if s["agentSessionId"] == sid
            )
            assert (row["drives"], row["secondWriter"]) == (True, None), row
    finally:
        transcript = adapter.transcript_for(sid)
        if transcript:
            Path(transcript).unlink(missing_ok=True)
        claim = ledger._file(isolated.ledger, "claude", sid)
        if claim is not None:
            claim.unlink(missing_ok=True)


@pytest.mark.real_agent
def test_a_claude_final_message_is_one_end_turn_record_per_content_block(isolated, workdir) -> None:
    """The format fact under #524: claude writes the final assistant message as one record per
    content block (`thinking`, then `text`), each with `stop_reason: end_turn`."""
    binary = shutil.which("claude")
    if binary is None:
        pytest.skip("claude: not found on PATH")
    settings = isolated.home / "claude-settings.json"
    settings.write_text(json.dumps({"alwaysThinkingEnabled": True}))
    sid = str(uuid.uuid4())
    # The live daemon skips a session another home claimed.
    ledger.claim(isolated.ledger, "claude", sid, isolated.home)
    try:
        subprocess.run(
            [
                binary,
                "-p",
                "--setting-sources",
                "project",
                "--settings",
                str(settings),
                "--model",
                "haiku",
                "--session-id",
                sid,
                "Think it through before you answer: how many prime numbers are there"
                " between 100 and 150? Do not use any tool. Reply with the number only.",
            ],
            cwd=workdir,
            env={**os.environ, "MAX_THINKING_TOKENS": "2048"},
            capture_output=True,
            text=True,
            timeout=TURN_LIMIT,
            check=True,
        )
        transcript = ClaudeAdapter().transcript_for(sid)
        assert transcript, f"claude: no transcript for {sid}"
        messages = [
            r["message"]
            for r in map(json.loads, Path(transcript).read_text().splitlines())
            if r.get("type") == "assistant"
        ]
        assert messages, "claude: the transcript has no assistant record"
        final = [m for m in messages if m["id"] == messages[-1]["id"]]
        blocks = [c["type"] for m in final for c in m["content"]]
        if "thinking" not in blocks:
            pytest.skip(f"claude did not think in this turn (blocks {blocks})")
        assert len(final) > 1, f"one record for blocks {blocks}"
        assert all(len(m["content"]) == 1 for m in final), blocks
        assert [m["stop_reason"] for m in final] == ["end_turn"] * len(final), blocks
        assert blocks[-1] == "text", blocks
    finally:
        transcript = ClaudeAdapter().transcript_for(sid)
        if transcript:
            Path(transcript).unlink(missing_ok=True)
        claim = ledger._file(isolated.ledger, "claude", sid)
        if claim is not None:
            claim.unlink(missing_ok=True)


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["claude", "omp", "opencode"])
async def test_a_fork_remembers_what_its_parent_was_told(
    name, isolated, workdir, reaper, request
) -> None:
    """The fork is a copy with no model turn, and hage drives it at once (#142, #146)."""
    use_agent_home(request, name)
    agent = AGENTS[name]
    adapter = agent.adapter()

    async with running_daemon(isolated, None, adapters={name: adapter}) as d:
        parent = await new_session(isolated, agent, workdir, agent.ungated_mode)
        reaper.track_tree(d.live[parent["sessionId"]].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            parent["sessionId"],
            f"Remember the word {WORD}. Do not use any tool. Reply with OK only.",
        )
        await call(isolated, "session.discover")
        child = await within(
            START_LIMIT,
            agent.binary,
            "session.new with a fork",
            call(isolated, "session.new", {"parent": parent["sessionId"], "config": agent.config}),
        )
        reaper.track_tree(d.live[child["sessionId"]].agent._proc.pid)
        assert (child["forked"], child["agent"]) == (True, name)
        assert child["agentSessionId"] != parent["agentSessionId"]
        await prompt(
            isolated,
            agent,
            child["sessionId"],
            "What word did I ask you to remember? Do not use any tool. Reply with the word only.",
        )
        answer = await said(isolated, child["sessionId"])
        assert WORD in answer.upper(), f"{agent.binary} answered {answer!r}"


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["claude", "omp"])
async def test_a_fork_of_a_parent_mid_turn_takes_the_turns_before_it(
    name, isolated, workdir, reaper
) -> None:
    """An open turn is no stopper: the fork ends at the parent's last complete turn."""
    agent = AGENTS[name]
    adapter = agent.adapter()

    async with running_daemon(isolated, None, adapters={name: adapter}) as d:
        parent = await new_session(isolated, agent, workdir, agent.ungated_mode)
        sid = parent["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            f"Remember the word {WORD}. Do not use any tool. Reply with OK only.",
        )
        await call(isolated, "session.discover")
        busy = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                "Run the shell command `sleep 20` with your shell tool, then reply DONE.",
            )
        )

        async def running() -> None:
            while not (await call(isolated, "session.read", {"sessionId": sid, "peek": True}))[
                "inFlight"
            ]:
                await asyncio.sleep(0.5)

        await within(START_LIMIT, agent.binary, "the parent's tool call", running())
        child = await within(
            START_LIMIT,
            agent.binary,
            "session.new with a fork of a busy parent",
            call(isolated, "session.new", {"parent": sid, "config": agent.config}),
        )
        reaper.track_tree(d.live[child["sessionId"]].agent._proc.pid)
        assert child["forked"] is True
        await prompt(
            isolated,
            agent,
            child["sessionId"],
            "What word did I ask you to remember? Do not use any tool. Reply with the word only.",
        )
        answer = await said(isolated, child["sessionId"])
        assert WORD in answer.upper(), f"{agent.binary} answered {answer!r}"
        await call(isolated, "session.discover")
        copied = await call(
            isolated,
            "session.read",
            {"sessionId": child["sessionId"], "rewind": True, "peek": True},
        )
        assert WORD in json.dumps(copied["updates"])
        assert "sleep 20" not in json.dumps(copied["updates"])
        await within(TURN_LIMIT, agent.binary, "the parent's turn", busy)


@pytest.mark.real_agent
async def test_a_claude_fork_does_not_run_its_parents_loop(isolated, workdir, reaper) -> None:
    """A session-only cron comes back on every resume of a copy (#197); the fork drops it,
    for a child in hage and for the `claude --resume` a pane child runs (#199, #200)."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    binary = shutil.which("claude")
    if binary is None:
        pytest.skip("claude: not found on PATH")
    fired = ('"scheduled_task_fire"', '"turnOrigin":"scheduled"', '"turnOrigin": "scheduled"')

    async with running_daemon(isolated, None, adapters={"claude": adapter}) as d:
        parent = await new_session(isolated, agent, workdir, agent.ungated_mode)
        reaper.track_tree(d.live[parent["sessionId"]].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            parent["sessionId"],
            "Call the CronCreate tool once with cron '* * * * *', prompt"
            " 'Reply with the single word PING.', recurring true. Then reply OK.",
        )
        await call(isolated, "session.stop", {"sessionId": parent["sessionId"]})
        await call(isolated, "session.discover")
        scheduled = adapter.transcript_for(parent["agentSessionId"])
        assert '"CronCreate"' in Path(scheduled).read_text(), "the parent made no cron"

        child = await within(
            START_LIMIT,
            agent.binary,
            "session.new with a fork",
            call(isolated, "session.new", {"parent": parent["sessionId"], "config": agent.config}),
        )
        reaper.track_tree(d.live[child["sessionId"]].agent._proc.pid)
        copy = Path(adapter.transcript_for(child["agentSessionId"]))
        # Over ACP a fire sends no `session/update`; only the transcript shows it.
        await asyncio.sleep(75)
        assert not any(mark in copy.read_text() for mark in fired), "the ACP child fired"
        await call(isolated, "session.stop", {"sessionId": child["sessionId"]})

    debug = workdir / "pane-resume.log"
    subprocess.run(
        [
            binary,
            "-p",
            "--model",
            "haiku",
            "--resume",
            child["agentSessionId"],
            "--debug-file",
            str(debug),
            "Reply with OK only. Do not use any tool.",
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=TURN_LIMIT,
        check=True,
    )
    assert "resurrected" not in debug.read_text(), "a pane resume rebuilt the parent's cron"
    assert not any(mark in copy.read_text() for mark in fired), "the pane resume fired"


@pytest.mark.real_agent
async def test_a_resumed_claude_shows_its_loop_run_with_no_prompt(
    isolated, workdir, reaper
) -> None:
    """claude-agent-acp reads claude's stream from the first prompt only (#547); hage starts it
    at the resume, so a `/loop` run shows while it runs."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()

    async with running_daemon(isolated, None, adapters={"claude": adapter}) as d:
        created = await new_session(isolated, agent, workdir, agent.ungated_mode)
        sid = created["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Call the CronCreate tool once with cron '* * * * *', prompt"
            " 'Reply with the single word PING.', recurring true. Then reply OK.",
        )
        await call(isolated, "session.stop", {"sessionId": sid})
        before = (await said(isolated, sid)).count("PING")
        await within(
            START_LIMIT,
            agent.binary,
            "session.resume",
            call(isolated, "session.resume", {"sessionId": sid}),
        )
        reaper.track_tree(d.live[sid].agent._proc.pid)

        async def a_run() -> None:
            while (await said(isolated, sid)).count("PING") <= before:
                await asyncio.sleep(2)

        await within(150, agent.binary, "a /loop run after the resume, with no prompt", a_run())
        assert "Context Usage" not in await said(isolated, sid)
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
@pytest.mark.parametrize(
    "parent_name, child_name",
    [("claude", "omp"), ("omp", "claude"), ("claude", "claude"), ("claude", "pi")],
)
async def test_a_seeded_child_reads_its_parents_context_with_no_ask(
    parent_name, child_name, isolated, workdir, reaper, monkeypatch
) -> None:
    """The handoff file is outside the child's directory; a gated child reads it with no
    ask (#176). claude is told it is a directory it may read. Under a temp folder claude
    reads with no ask anyway, so the handoffs go below the home folder here."""
    handoffs = Path.home() / f".hage-ra-handoffs-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(Paths, "handoffs", property(lambda _: handoffs))
    parent_agent, child_agent = AGENTS[parent_name], AGENTS[child_name]
    adapters = {parent_name: parent_agent.adapter(), child_name: child_agent.adapter()}

    try:
        async with running_daemon(isolated, None, adapters=adapters) as d:
            parent = await new_session(isolated, parent_agent, workdir, parent_agent.ungated_mode)
            reaper.track_tree(d.live[parent["sessionId"]].agent._proc.pid)
            await prompt(
                isolated,
                parent_agent,
                parent["sessionId"],
                f"Remember the word {WORD}. Do not use any tool. Reply with OK only.",
            )
            await call(isolated, "session.discover")
            child = await within(
                START_LIMIT,
                child_agent.binary,
                "session.new with a seed",
                call(
                    isolated,
                    "session.new",
                    {
                        "parent": parent["sessionId"],
                        "start": "seed",
                        "agent": child_name,
                        "cwd": str(workdir),
                        "config": child_agent.config,
                    },
                ),
            )
            cid = child["sessionId"]
            reaper.track_tree(d.live[cid].agent._proc.pid)
            assert (child["start"], child["agent"]) == ("seed", child_name)
            turn = asyncio.create_task(
                prompt(
                    isolated,
                    child_agent,
                    cid,
                    "Which word was the earlier session asked to remember? Reply with the word only.",
                )
            )
            while not turn.done():
                asks = (await call(isolated, "ask.pending"))["asks"]
                assert not [a for a in asks if a["sessionId"] == cid], f"the child asked: {asks}"
                await asyncio.sleep(0.5)
            await turn
            answer = await said(isolated, cid)
            assert WORD in answer.upper(), f"{child_agent.binary} answered {answer!r}"
    finally:
        shutil.rmtree(handoffs, ignore_errors=True)


@pytest.mark.real_agent
async def test_a_claude_write_ask_allowed_writes_the_file(isolated, workdir, reaper) -> None:
    """claude in `default` gates every tool, a file write included."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    content = "hage real agent ok"

    async with running_daemon(isolated, None, adapters={"claude": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, "default"))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                f"Use the Write tool to create the file hello.txt in the current directory"
                f" with exactly this content and nothing else: {content}"
                f"\nDo not use any other tool.",
            )
        )
        ask = await the_ask(isolated, agent, turn)
        assert "hello.txt" in json.dumps(ask["toolCall"]), ask["toolCall"]
        await call(isolated, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await turn

    assert (workdir / "hello.txt").read_text().strip() == content


@pytest.mark.real_agent
async def test_a_created_claude_asks_with_ask_user_question_and_reads_the_answer(
    isolated, workdir, reaper
) -> None:
    """#425: hage advertises `elicitation.form`, so claude-agent-acp turns `AskUserQuestion`
    on and sends it as a form; hage shows a Question ask and the answer reaches the model."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()

    async with running_daemon(isolated, None, adapters={"claude": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, "auto"))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                'Use the AskUserQuestion tool to ask me one question: "Which colour?" with the'
                " options Blue and Red. Then reply with only the colour I chose, in capitals."
                " Do not use any other tool.",
            )
        )
        ask = await the_ask(isolated, agent, turn)
        [answer, decline] = ask["options"]
        assert (answer["kind"], decline["kind"]) == ("answer", "reject_once")
        [question] = answer["questions"]
        assert question["choices"] == ["Blue", "Red"], question
        await call(
            isolated,
            "ask.answer",
            {"askId": ask["askId"], "kind": "answer", "answers": {question["question"]: "Red"}},
        )
        await turn
        assert "RED" in (await said(isolated, sid)).upper()
        shown = await call(isolated, "ask.show", {"askId": ask["askId"]})
        assert (shown["state"], shown["chosenKind"]) == ("answered", "answer")


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["omp", "pi", "opencode"])
async def test_a_bash_ask_denied_is_not_run(name, isolated, workdir, reaper, request) -> None:
    """omp never gates a file write, so its gated ask is a shell command. pi's gate is
    hage's extension, through pi-acp."""
    use_agent_home(request, name)
    agent = AGENTS[name]
    adapter = agent.adapter()
    marker = workdir / "hage-denied.txt"

    async with running_daemon(isolated, None, adapters={name: adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, "default"))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                f"Use the bash tool to run exactly this command: touch {marker.name}"
                f"\nIf the command is denied, do not retry it and do not use any other"
                f" tool; reply DENIED.",
            )
        )
        ask = await the_ask(isolated, agent, turn)
        assert marker.name in json.dumps(ask["toolCall"]), ask["toolCall"]
        await call(isolated, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        await turn
        assert (await call(isolated, "ask.show", {"askId": ask["askId"]}))["chosenKind"] == (
            "reject_once"
        )

    assert not marker.exists()


@pytest.mark.real_agent
async def test_an_agy_run_command_ask_allowed_runs_it(isolated, workdir, reaper) -> None:
    """agy asks through its PreToolUse hook, read only from ~/.gemini/config/hooks.json:
    this test home adds its own group there and takes it out again."""
    agent = AGENTS["agy"]
    adapter = agent.adapter()
    marker = workdir / "hage-allowed.txt"
    isolated.settings.write_text(json.dumps({"askTools": {"agy": ["run_command"]}}))
    made = [agy_hook.install(isolated.home, isolated.socket)["backup"]]
    try:
        async with running_daemon(isolated, None, adapters={"agy": adapter}) as d:
            sid = (await new_session(isolated, agent, workdir, "accept-edits"))["sessionId"]
            reaper.track_tree(d.live[sid].agent._proc.pid)
            turn = asyncio.create_task(
                prompt(
                    isolated,
                    agent,
                    sid,
                    f"Use the run_command tool to run exactly this command in the current"
                    f" directory: touch {marker.name}\nDo not use any other tool.",
                )
            )
            ask = await the_ask(isolated, agent, turn)
            assert marker.name in json.dumps(ask["toolCall"]), ask["toolCall"]
            await call(isolated, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
            await turn
            assert d.store.get_ask(ask["askId"]).result == "ran"
    finally:
        made.append(agy_hook.uninstall(isolated.home)["backup"])
        for copy in filter(None, made):
            Path(copy).unlink(missing_ok=True)

    assert marker.exists()


@pytest.mark.real_agent
async def test_a_codex_escalation_asked_over_the_app_server_and_allowed_runs_it(
    isolated, workdir, reaper, codex_home
) -> None:
    """In `default` the app-server sends an escalation to hage (reviewer `user`); the
    prompt asks for one, as the sandbox lets a plain `touch` in /tmp run with no ask."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    marker = workdir / "hage-allowed.txt"

    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, "default"))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                f"Run the shell command `touch {marker}` with escalated permissions"
                f" (sandbox_permissions require_escalated), so that it asks for approval."
                f" Do not run anything else. Then reply DONE.",
            )
        )
        ask = await the_ask(isolated, agent, turn)
        assert marker.name in json.dumps(ask["toolCall"]), ask["toolCall"]
        await call(isolated, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await turn
        assert d.store.get_ask(ask["askId"]).outcome is not None

    assert marker.exists()


@pytest.mark.real_agent
async def test_a_real_sweep_takes_hages_own_codex_app_server_for_no_second_writer(
    isolated, workdir, reaper, codex_home
) -> None:
    """hage's `codex app-server` holds the thread's lock and rollout, as a writer does."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    scan = lambda: discovery.sweep([adapter.process_signature])  # noqa: E731
    async with running_daemon(isolated, None, adapters={"codex": adapter}, scan=scan) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(isolated, agent, sid, "Reply with OK only. Do not use any tool.")
        await call(isolated, "session.discover")
        rows = [
            s for s in (await call(isolated, "session.list"))["sessions"] if s["agent"] == "codex"
        ]
        assert [(r["sessionId"], r["drives"], r["secondWriter"]) for r in rows] == [
            (sid, True, None)
        ], rows


@pytest.mark.real_agent
async def test_codex_steers_a_running_turn(isolated, workdir, reaper, codex_home) -> None:
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        sent = await _steer_a_running_turn(d, isolated, agent, sid)
        assert sent["sent"] == "steered", sent
        answer = await said(isolated, sid)
        assert "PINEAPPLE" in answer.upper(), f"{agent.binary} answered {answer!r}"


@pytest.mark.real_agent
async def test_a_codex_fork_remembers_what_its_parent_was_told(
    isolated, workdir, reaper, codex_home
) -> None:
    """`thread/fork` in a new app-server: the child's rollout has only a `history_base`."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        parent = await new_session(isolated, agent, workdir, agent.ungated_mode)
        reaper.track_tree(d.live[parent["sessionId"]].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            parent["sessionId"],
            f"Remember the word {WORD}. Do not use any tool. Reply with OK only.",
        )
        await call(isolated, "session.discover")
        child = await within(
            START_LIMIT,
            agent.binary,
            "session.new with a fork",
            call(isolated, "session.new", {"parent": parent["sessionId"], "config": agent.config}),
        )
        reaper.track_tree(d.live[child["sessionId"]].agent._proc.pid)
        assert child["forked"] is True
        assert child["agentSessionId"] != parent["agentSessionId"]
        await prompt(
            isolated,
            agent,
            child["sessionId"],
            "What word did I ask you to remember? Do not use any tool. Reply with the word only.",
        )
        answer = await said(isolated, child["sessionId"])
        assert WORD in answer.upper(), f"{agent.binary} answered {answer!r}"


@pytest.mark.real_agent
async def test_a_codex_subagent_runs_then_ends_in_session_subagents(
    isolated, workdir, reaper, codex_home
) -> None:
    """#394: codex 0.164.0 writes a child's own rollout; its end is its last turn's end."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the spawn_agent tool exactly once, with task_name 'probe' and the message"
            " 'Reply with the word done. Use no tools.' Then use wait_agent until it finishes,"
            " then reply finished.",
        )

        async def ended() -> list[dict]:
            while True:
                found = await call(isolated, "session.subagents", {"sessionId": sid})
                if found["subagents"] and found["subagents"][0]["state"] != "running":
                    return found["subagents"]
                await asyncio.sleep(2)

        found = await within(TURN_LIMIT, agent.binary, "the subagent's end", ended())
    assert [(s["description"], s["background"], s["state"], s["depth"]) for s in found] == [
        ("probe", True, "done", 1)
    ]
    assert found[0]["startedAt"] <= found[0]["endedAt"]


@pytest.mark.real_agent
async def test_agy_ends_on_each_of_its_own_commands_and_lists_no_other(workdir, reaper) -> None:
    """The premise of the agy guard (#229): each name hage refuses ends `agy -p` stream-json
    with exit 2, and `/help` lists no command hage would let through."""
    agent = AGENTS["agy"]
    command = agent.adapter()._command
    listing = subprocess.run(
        [*command, "-p", "/help", "--output-format", "json"],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=START_LIMIT,
    )
    listed = {
        name
        for c in json.loads(listing.stdout)["command"]["data"]["commands"]
        for name in [c["name"], *c.get("aliases", [])]
    }
    assert listed <= CLI_COMMANDS, listed - CLI_COMMANDS

    async def ends(name: str) -> int | None:
        proc = await asyncio.create_subprocess_exec(
            *command,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "-p=",
            cwd=workdir,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        reaper.track_tree(proc.pid)
        assert proc.stdin is not None
        proc.stdin.write(
            (json.dumps({"event": "user", "message": {"content": f"/{name}"}}) + "\n").encode()
        )
        await proc.stdin.drain()
        try:
            return await asyncio.wait_for(proc.wait(), EXIT_LIMIT)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return None

    codes = {}
    for name in sorted(CLI_COMMANDS):
        codes[name] = await ends(name)
    assert {n: c for n, c in codes.items() if c != 2} == {}


@pytest.mark.real_agent
async def test_an_agy_session_lists_its_skills_as_slash_commands(isolated, workdir, reaper) -> None:
    """From `agy -p /skills`, with no model turn (#230)."""
    agent = AGENTS["agy"]
    (workdir / ".git").mkdir()
    skill = workdir / ".agents" / "skills" / "probe-dir" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: hage-probe\ndescription: A probe skill for hage.\n---\nSay hi.\n")
    async with running_daemon(isolated, None, adapters={"agy": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, "accept-edits"))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)

        async def listed() -> list[dict]:
            while d.live[sid].commands is None:
                await asyncio.sleep(0.1)
            return d.live[sid].commands["update"]["availableCommands"]

        commands = await within(30, agent.binary, "the skills list", listed())
        await call(isolated, "session.stop", {"sessionId": sid})
    descriptions = {c["name"]: c["description"] for c in commands}
    assert descriptions["hage-probe"] == "A probe skill for hage. (project)"
    assert any(d.endswith("(built-in)") for d in descriptions.values())


@pytest.mark.real_agent
async def test_an_agy_reply_behind_a_running_schedule_shows_before_the_turn_ends(
    isolated, workdir, reaper
) -> None:
    """#264: agy holds stdout behind a `schedule` until its cron ends; hage reads the reply
    from the transcript."""
    agent = AGENTS["agy"]
    async with running_daemon(isolated, None, adapters={"agy": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                "Use the schedule tool exactly once: CronExpression '*/1 * * * *', MaxIterations 1,"
                " Prompt 'Reply with the single word PING'. Then reply with the single word"
                " SCHEDULED. Do nothing else.",
            )
        )
        journal = isolated.journals / f"{sid}.ndjson"

        async def replied() -> None:
            while "SCHEDULED" not in (journal.read_text() if journal.exists() else ""):
                await asyncio.sleep(0.5)

        await within(60, agent.binary, "the reply behind the schedule", replied())
        assert not turn.done()
        await turn
        await call(isolated, "session.stop", {"sessionId": sid})
    texts = [
        json.loads(line).get("update", {}).get("content", {}).get("text", "")
        for line in journal.read_text().splitlines()
    ]
    assert sum("SCHEDULED" in t for t in texts) == 1


def agy_daemon_cron(iterations: int | None = None) -> str:
    """A `schedule` cron with `IsDaemon` true: agy ends the turn that makes it at once."""
    most = f" MaxIterations {iterations}," if iterations else ""
    return (
        "Use the schedule tool exactly once: CronExpression '*/1 * * * *', IsDaemon true,"
        f"{most} Prompt 'Reply with the single word PING'. Then reply with the single word"
        " SCHEDULED. Do nothing else."
    )


@pytest.mark.real_agent
async def test_an_agy_cron_run_between_turns_shows_once_and_outside_any_turn(
    isolated, workdir, reaper
) -> None:
    """#545: with `IsDaemon` true, agy 1.5.5 ends the turn at once and runs the cron between
    turns, but holds its steps on stdout until the next prompt; hage reads them from the
    transcript."""
    agent = AGENTS["agy"]
    async with running_daemon(isolated, None, adapters={"agy": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            agy_daemon_cron(1),
        )
        journal = isolated.journals / f"{sid}.ndjson"

        def replies() -> list[str]:
            # The cron's own user message quotes the PING prompt.
            updates = [
                json.loads(line).get("update", {}) for line in journal.read_text().splitlines()
            ]
            return [
                u["content"]["text"]
                for u in updates
                if u.get("sessionUpdate") == "agent_message_chunk"
            ]

        async def pinged() -> None:
            while not any("PING" in t for t in replies()):
                await asyncio.sleep(1)

        await within(150, agent.binary, "the cron run between turns", pinged())
        await prompt(isolated, agent, sid, "Reply with the single word PONG.")
        await call(isolated, "session.stop", {"sessionId": sid})
    marks = []
    for line in journal.read_text().splitlines():
        update = json.loads(line).get("update", {})
        kind = update.get("sessionUpdate")
        if kind in ("turn_started", "turn_ended"):
            marks.append(kind)
        elif kind == "agent_message_chunk" and "PING" in update["content"]["text"]:
            marks.append("PING")
    assert marks == ["turn_started", "turn_ended", "PING", "turn_started", "turn_ended"]


async def schedules_of(paths: Paths, session_id: str) -> list[dict]:
    """The agent's own schedules as a view gets them (`session.list {schedules: true}`, #716)."""
    rows = (await call(paths, "session.list", {"ids": [session_id], "schedules": True}))["sessions"]
    return rows[0].get("schedules") or []


def fires_linked(schedule: dict) -> bool:
    """Every fire names its turn. The link comes at the next turn sweep (about 60 s)."""
    return bool(schedule["fires"]) and all(f["hageTurnId"] for f in schedule["fires"])


@pytest.mark.real_agent
async def test_a_claude_session_cron_is_read_with_its_fire_and_ends_when_deleted(
    isolated, workdir, reaper
) -> None:
    """#738: a `CronCreate` session cron is read from the transcript as active, with its cron and
    next fire; its fire carries the turn it started; `CronDelete` ends it."""
    agent = AGENTS["claude"]
    async with running_daemon(isolated, None, adapters={"claude": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Call the CronCreate tool once with cron '* * * * *', prompt 'Reply with the single"
            " word PING.', recurring true. Then reply OK.",
        )
        [cron] = await schedules_of(isolated, sid)
        assert (cron["source"], cron["cron"], cron["state"]) == (
            "session-cron",
            "* * * * *",
            "active",
        )
        assert cron["nextFireAt"] is not None

        async def fired() -> dict:
            while not (found := await schedules_of(isolated, sid))[0]["fires"]:
                await asyncio.sleep(2)
            return found[0]

        cron = await within(150, agent.binary, "the cron's first fire", fired())
        assert cron["fires"][0]["turnId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Call the CronDelete tool once for the cron you made, then reply OK.",
        )
        [cron] = await schedules_of(isolated, sid)
        assert (cron["state"], cron["endState"]) == ("ended", "cancelled")
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_a_claude_folder_lock_names_the_session_that_holds_it(
    isolated, workdir, reaper
) -> None:
    """#738: claude takes `.claude/scheduled_tasks.lock` in a folder once it has a cron there; the
    lock is `{sessionId, pid, procStart, acquiredAt}`, measured here (#647 did not measure it)."""
    agent = AGENTS["claude"]
    async with running_daemon(isolated, None, adapters={"claude": agent.adapter()}) as d:
        created = await new_session(isolated, agent, workdir, agent.ungated_mode)
        sid = created["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Call the CronCreate tool once with cron '* * * * *', prompt 'Reply with the single"
            " word PING.', recurring true. Then reply OK.",
        )
        lock = json.loads((workdir / ".claude" / "scheduled_tasks.lock").read_text())
        assert lock["sessionId"] == created["agentSessionId"]
        assert set(lock) == {"sessionId", "pid", "procStart", "acquiredAt"}
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_a_claude_durable_cron_is_read_from_its_folder_for_the_session_that_holds_the_lock(
    isolated, workdir, reaper
) -> None:
    """#738: a durable cron is written to the folder's `.claude/scheduled_tasks.json` and is read
    for the session that holds the lock. Skipped when claude keeps the cron session-only: its
    `durable` option is a server-side flag (`tengu_kairos_cron_durable`), off on some accounts."""
    agent = AGENTS["claude"]
    async with running_daemon(isolated, None, adapters={"claude": agent.adapter()}) as d:
        created = await new_session(isolated, agent, workdir, agent.ungated_mode)
        sid = created["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Call the CronCreate tool once with cron '* * * * *', prompt 'Reply with the single"
            " word PING.', recurring true, durable true. Then reply OK.",
        )
        tasks_file = workdir / ".claude" / "scheduled_tasks.json"
        if not tasks_file.exists():
            pytest.skip("claude kept the cron session-only: durable crons are off for this account")
        tasks = json.loads(tasks_file.read_text())["tasks"]
        [cron] = await schedules_of(isolated, sid)
        assert (cron["source"], cron["cron"], cron["id"]) == (
            "durable-cron",
            "* * * * *",
            tasks[0]["id"],
        )
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_a_claude_schedule_wakeup_is_read_as_a_wakeup_and_its_fire_is_read(
    isolated, workdir, reaper
) -> None:
    """#738: a `ScheduleWakeup` call is read as a wakeup with its time; its fire carries the turn
    it started. Skipped when claude does not call the tool in this mode."""
    agent = AGENTS["claude"]
    async with running_daemon(isolated, None, adapters={"claude": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Call the ScheduleWakeup tool once with delaySeconds 60, prompt 'Reply with the single"
            " word PING.', reason 'test'. Then reply OK.",
        )
        found = await schedules_of(isolated, sid)
        if not found:
            pytest.skip("claude did not call ScheduleWakeup in this mode")
        [wakeup] = found
        assert (wakeup["source"], wakeup["state"]) == ("wakeup", "active")

        async def fired() -> dict:
            while not (found := await schedules_of(isolated, sid))[0]["fires"]:
                await asyncio.sleep(2)
            return found[0]

        wakeup = await within(150, agent.binary, "the wakeup's fire", fired())
        assert wakeup["fires"][0]["turnId"]
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_a_claude_wakeup_shows_ended_after_its_session_is_stopped_and_resumed(
    isolated, workdir, reaper
) -> None:
    """#873: claude keeps a `ScheduleWakeup` in its process, so a stop ends it and a resume does
    not bring it back, as agy's cron (#798). The resumed row reads it as ended from the new
    process's start, and no fire comes after its time. Skipped when claude does not call the
    tool in this mode."""
    agent = AGENTS["claude"]
    async with running_daemon(isolated, None, adapters={"claude": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Call the ScheduleWakeup tool once with delaySeconds 60, prompt 'Reply with the single"
            " word PING.', reason 'test'. Then reply OK.",
        )
        found = await schedules_of(isolated, sid)
        if not found:
            pytest.skip("claude did not call ScheduleWakeup in this mode")
        [wakeup] = found
        assert (wakeup["source"], wakeup["state"]) == ("wakeup", "active")
        due = wakeup["nextFireAt"]
        await call(isolated, "session.stop", {"sessionId": sid})
        await within(
            START_LIMIT,
            agent.binary,
            "session.resume",
            call(isolated, "session.resume", {"sessionId": sid}),
        )
        reaper.track_tree(d.live[sid].agent._proc.pid)
        assert time.time() < due, "the resume took longer than the wakeup's delay"
        [resumed] = await schedules_of(isolated, sid)
        await asyncio.sleep(due - time.time() + 60)
        [wakeup] = await schedules_of(isolated, sid)
        assert wakeup["fires"] == [], wakeup
        assert "PING" not in await said(isolated, sid)
        assert (resumed["state"], resumed["nextFireAt"]) == ("ended", None), resumed
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_an_agy_schedule_cron_is_read_with_its_fire_and_ends_at_its_maximum(
    isolated, workdir, reaper
) -> None:
    """#738: an agy `schedule` cron with one iteration is read as a cron, its fire carries the
    step it ran at, and it ends after its maximum."""
    agent = AGENTS["agy"]
    async with running_daemon(isolated, None, adapters={"agy": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            agy_daemon_cron(1),
        )
        [cron] = await schedules_of(isolated, sid)
        assert (cron["source"], cron["cron"]) == ("agy-cron", "*/1 * * * *")

        async def ended_and_linked() -> dict:
            while not (
                (found := await schedules_of(isolated, sid))[0]["state"] == "ended"
                and fires_linked(found[0])
            ):
                await asyncio.sleep(2)
            return found[0]

        cron = await within(150, agent.binary, "the cron's last fire", ended_and_linked())
        assert cron["fires"] and cron["fires"][0]["turnId"]
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_an_agy_schedule_timer_is_read_while_it_waits_and_ends_at_its_fire(
    isolated, workdir, reaper
) -> None:
    """#738: an agy `schedule` timer is read as a timer with its next fire while it waits, and it
    ends at its fire."""
    agent = AGENTS["agy"]
    async with running_daemon(isolated, None, adapters={"agy": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                "Use the schedule tool exactly once: DurationSeconds 60, Prompt 'Reply with the"
                " single word PING'. Then reply with the single word SCHEDULED. Do nothing else.",
            )
        )

        async def waiting() -> dict:
            while not (found := await schedules_of(isolated, sid)):
                await asyncio.sleep(2)
            return found[0]

        timer = await within(90, agent.binary, "the timer's row", waiting())
        assert (timer["source"], timer["state"]) == ("agy-timer", "active")
        assert timer["nextFireAt"] is not None
        await within(150, agent.binary, "the timer's turn", turn)

        async def ended_and_linked() -> dict:
            while not (
                (found := await schedules_of(isolated, sid))[0]["state"] == "ended"
                and fires_linked(found[0])
            ):
                await asyncio.sleep(2)
            return found[0]

        timer = await within(150, agent.binary, "the timer's fire", ended_and_linked())
        assert len(timer["fires"]) == 1, timer
        await call(isolated, "session.stop", {"sessionId": sid})


@pytest.mark.real_agent
async def test_an_agy_cron_shows_ended_after_its_session_is_stopped_and_resumed(
    isolated, workdir, reaper
) -> None:
    """#798: agy keeps a cron in its process, so a stop ends it and a resume does not bring it
    back. The resumed session's row reads the cron as ended, not active: first from the new
    process's start, then from the restart notice that agy writes at the next prompt."""
    agent = AGENTS["agy"]
    async with running_daemon(isolated, None, adapters={"agy": agent.adapter()}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            agy_daemon_cron(5),
        )
        [cron] = await schedules_of(isolated, sid)
        assert (cron["source"], cron["state"]) == ("agy-cron", "active")
        await call(isolated, "session.stop", {"sessionId": sid})
        [cron] = await schedules_of(isolated, sid)
        assert cron["state"] == "ended"
        await within(
            START_LIMIT,
            agent.binary,
            "session.resume",
            call(isolated, "session.resume", {"sessionId": sid}),
        )
        reaper.track_tree(d.live[sid].agent._proc.pid)
        [cron] = await schedules_of(isolated, sid)
        assert cron["state"] == "ended", cron
        assert cron["nextFireAt"] is None
        # The resumed agy writes its restart notice at its first prompt.
        await prompt(isolated, agent, sid, "Reply with the single word PONG. Do nothing else.")
        [cron] = await schedules_of(isolated, sid)
        assert (cron["state"], cron["endState"]) == ("ended", "stopped"), cron
        await call(isolated, "session.stop", {"sessionId": sid})


async def turn_of(paths: Paths, session_id: str) -> str | None:
    return (await call(paths, "session.list", {"ids": [session_id]}))["sessions"][0]["turn"]


@pytest.mark.real_agent
async def test_an_agy_cron_is_cancelled_by_its_cancel_prompt(isolated, workdir, reaper) -> None:
    """#768: a daemon cron's turn ends, so the session is idle and hage can ask; the adapter's
    cancel prompt makes agy kill the task with `manage_task`, the reader ends the row as
    `cancelled` when that turn ends, and the cron fires no more."""
    agent = AGENTS["agy"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"agy": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            agy_daemon_cron(),
        )
        [row] = await schedules_of(isolated, sid)
        assert row["state"] == "active"
        assert await turn_of(isolated, sid) == "idle"
        await prompt(isolated, agent, sid, adapter.cancel_schedule_prompt(row))
        [row] = await schedules_of(isolated, sid)
        assert (row["state"], row["endState"]) == ("ended", "cancelled"), row
        fired = len(row["fires"])
        await asyncio.sleep(75)
        [row] = await schedules_of(isolated, sid)
        assert len(row["fires"]) == fired, row
        await call(isolated, "session.stop", {"sessionId": sid})


# -- the suite's own guarantee, in the default run --------------------------------


async def test_an_agent_that_never_answers_fails_fast_and_names_its_binary(
    paths, tmp_path, reaper
) -> None:
    pid_file = tmp_path / "pid"
    binary = tmp_path / "mute-agent"
    binary.write_text(f"#!/bin/sh\necho $$ > {pid_file}\nwhile read -r _; do :; done\n")
    binary.chmod(0o755)
    agent = Agent("omp", lambda: OmpAdapter(command=str(binary)))

    async with running_daemon(paths, None, adapters={"omp": agent.adapter()}):
        with pytest.raises(pytest.fail.Exception, match=re.escape(str(binary))):
            await within(
                0.5,
                agent.binary,
                "session.new",
                call(paths, "session.new", {"agent": "omp", "cwd": str(tmp_path)}),
            )
        for _ in range(200):
            if pid_file.exists() and _gone(int(pid_file.read_text())):
                break
            await asyncio.sleep(0.01)
        # A cancelled start must not leave the agent behind.
        assert not pid_file.exists() or _gone(int(pid_file.read_text())), (
            "the agent outlived its cancelled start"
        )


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


# -- a Send during a turn (#158) ----------------------------------------------

SLOW_TURN = (
    "Use the bash tool to run exactly `sleep 15; echo slept`, then reply with one"
    " short sentence with its output."
)
STEER = "Also: end your final answer with the word PINEAPPLE."


def omp_with_only_hages_extension(workdir: Path, paths: Paths | None) -> OmpAdapter:
    """The installed extension talks to the live daemon; this omp loads one for the test's
    daemon, or none."""
    from hage.extensions.omp import hook as omp_hook

    binary = shutil.which(os.environ.get("HAGE_OMP") or "omp")
    if binary is None:
        pytest.skip("omp: not found (set HAGE_OMP)")
    load = ""
    if paths is not None:
        extension = workdir / ".hage-test-extension.ts"
        extension.write_text(omp_hook.render(paths.socket))
        load = f' -e "{extension}"'
    wrapper = workdir / ".hage-test-omp"
    wrapper.write_text(f'#!/bin/sh\nexec "{binary}" "$@" --no-extensions{load}\n')
    wrapper.chmod(0o755)
    return OmpAdapter(command=str(wrapper))


async def _steer_a_running_turn(d: Any, paths: Paths, agent: Agent, sid: str) -> dict:
    started = await call(
        paths, "session.prompt", {"sessionId": sid, "text": SLOW_TURN, "wait": False}
    )
    assert started["sent"] == "started"

    async def tool_running() -> None:
        while not any(
            (u.get("update") or {}).get("sessionUpdate") == "tool_call"
            for u in d.journal.read(sid).entries
        ):
            await asyncio.sleep(0.2)

    await within(TURN_LIMIT, agent.binary, "the tool call", tool_running())
    await asyncio.sleep(1.5)
    sent = await within(
        10,
        agent.binary,
        "a steer",
        call(paths, "session.prompt", {"sessionId": sid, "text": STEER}),
    )

    async def idle() -> None:
        while d.live[sid].turns:
            await asyncio.sleep(0.5)

    await within(TURN_LIMIT, agent.binary, "the steered turn", idle())
    return sent


@pytest.mark.real_agent
async def test_claude_steers_a_running_turn(isolated, workdir, reaper) -> None:
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        row = next(
            s for s in (await call(isolated, "session.list"))["sessions"] if s["sessionId"] == sid
        )
        assert row["duringTurn"] == "steer", row

        sent = await _steer_a_running_turn(d, isolated, agent, sid)

        assert sent["sent"] == "steered", sent
        answer = await said(isolated, sid)
        assert "PINEAPPLE" in answer.upper(), f"{agent.binary} answered {answer!r}"
        shown = [
            u
            for u in d.journal.read(sid).entries
            if (u.get("update") or {}).get("sessionUpdate") == "user_message_chunk"
            and STEER in str((u["update"].get("content") or {}).get("text"))
        ]
        assert len(shown) == 1, f"the steer is shown {len(shown)} times: {shown}"


@pytest.mark.real_agent
async def test_opencode_steers_a_running_turn(isolated, workdir, reaper, opencode_home) -> None:
    agent = AGENTS["opencode"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"opencode": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        row = next(
            s for s in (await call(isolated, "session.list"))["sessions"] if s["sessionId"] == sid
        )
        assert row["duringTurn"] == "steer", row

        sent = await _steer_a_running_turn(d, isolated, agent, sid)

        assert sent["sent"] == "steered", sent
        answer = await said(isolated, sid)
        assert "PINEAPPLE" in answer.upper(), f"{agent.binary} answered {answer!r}"


def _opencode_automation_names(store: Path) -> list[str]:
    with contextlib.closing(sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=5)) as db:
        return [name for (name,) in db.execute("select name from automation")]


async def _prompt_allowing_asks(isolated: Paths, agent: Agent, sid: str, text: str) -> None:
    """One turn in which every ask of the session is allowed once (OpenCode gates `execute`)."""
    turn = asyncio.create_task(prompt(isolated, agent, sid, text))
    while not turn.done():
        for ask in (await call(isolated, "ask.pending"))["asks"]:
            if ask["sessionId"] == sid:
                await call(isolated, "ask.answer", {"askId": ask["askId"], "kind": "allow_once"})
        await asyncio.sleep(0.5)
    await turn


@pytest.mark.real_agent
async def test_opencode_automation_is_made_listed_and_cancelled_by_a_real_model(
    isolated, workdir, reaper, opencode_home
) -> None:
    """#1111: a real model makes an automation through Code Mode (`execute` with
    `tools.automation.create`), hage lists it, and the cancel prompt (the text `hage schedule
    ask-cancel` sends) makes the model call `tools.automation.delete`: the row leaves the store and
    the list."""
    agent = AGENTS["opencode"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"opencode": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, "default"))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await _prompt_allowing_asks(
            isolated,
            agent,
            sid,
            "Call the execute tool once with this code, and then reply OK: return await"
            " tools.automation.create({name: 'real-cron', trigger: {type: 'cron', cron: '0 3 1 1"
            " *'}, action: {type: 'prompt', prompt: 'Reply with the single word PING.'}});",
        )
        [row] = await schedules_of(isolated, sid)
        assert (row["source"], row["cron"], row["state"]) == (
            "opencode-automation",
            "0 3 1 1 *",
            "active",
        )
        assert row["cancellable"] is True, row
        assert _opencode_automation_names(opencode_home.store) == ["real-cron"]

        await _prompt_allowing_asks(isolated, agent, sid, adapter.cancel_schedule_prompt(row))

        assert await schedules_of(isolated, sid) == []
        assert _opencode_automation_names(opencode_home.store) == []
        await call(isolated, "session.stop", {"sessionId": sid})


def pi_with_only_hages_extension(workdir: Path, paths: Paths) -> PiAdapter:
    """The installed extension talks to the live daemon; this pi loads only the one for the
    test's daemon. pi-acp's gate script puts its own `-e` first, and `--no-extensions`
    keeps explicit paths."""
    from hage.extensions.pi import hook as pi_hook

    binary = shutil.which(os.environ.get("HAGE_PI") or "pi")
    if binary is None:
        pytest.skip("pi: not found (set HAGE_PI)")
    extension = workdir / ".hage-test-extension.ts"
    extension.write_text(pi_hook.HOOK.render(paths.socket))
    wrapper = workdir / ".hage-test-pi"
    wrapper.write_text(f'#!/bin/sh\nexec "{binary}" "$@" --no-extensions -e "{extension}"\n')
    wrapper.chmod(0o755)
    return PiAdapter(pi=str(wrapper))


def _pi_settings() -> Path:
    agent_dir = os.environ.get("PI_CODING_AGENT_DIR") or str(Path.home() / ".pi" / "agent")
    return Path(agent_dir) / "settings.json"


def _thinking_levels(path: str) -> list[str]:
    return [
        r["thinkingLevel"]
        for r in map(json.loads, Path(path).read_text().splitlines())
        if r.get("type") == "thinking_level_change"
    ]


@pytest.mark.real_agent
async def test_a_pi_config_changes_the_session_and_not_pis_settings(
    isolated, workdir, reaper
) -> None:
    """#592: pi-acp's `set_config_option` writes a session entry; pi's `settings.json` is
    the same bytes after a stated effort and a live change."""
    from hage.extensions.pi.adapter import transcript_of

    agent = dataclasses.replace(AGENTS["pi"], config={"effort": "low"})
    settings = _pi_settings()
    before = settings.read_bytes() if settings.exists() else None
    adapter = pi_with_only_hages_extension(workdir, isolated)
    async with running_daemon(isolated, None, adapters={"pi": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(isolated, agent, sid, f"Reply with only the word {WORD}.")
        set_ = await call(
            isolated, "session.setConfig", {"sessionId": sid, "config": {"effort": "medium"}}
        )
        assert set_["config"] == {"effort": "medium"}
        await prompt(isolated, agent, sid, f"Reply with only the word {WORD}.")
        path = transcript_of(d.live[sid].agent.agent_session_id)
    assert path, "pi wrote no session file"
    assert _thinking_levels(path)[-2:] == ["low", "medium"], _thinking_levels(path)
    after = settings.read_bytes() if settings.exists() else None
    assert after == before, f"{settings} changed"


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["omp", "pi"])
async def test_a_created_session_asks_with_hages_question_tool_and_reads_the_answer(
    name, isolated, workdir, reaper
) -> None:
    """#425: `hage.ts` registers `ask_user` in a created omp or pi; its call is a Question ask
    on the daemon, and the human's answer reaches the model."""
    agent = AGENTS[name]
    adapter = (
        omp_with_only_hages_extension(workdir, isolated)
        if name == "omp"
        else pi_with_only_hages_extension(workdir, isolated)
    )
    async with running_daemon(isolated, None, adapters={name: adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                'Use the ask_user tool to ask me one question: "Which colour?" with the'
                " choices Blue and Red. Then reply with only the colour I chose, in capitals."
                " Do not use any other tool.",
            )
        )
        ask = await the_ask(isolated, agent, turn)
        [answer, decline] = ask["options"]
        assert (answer["kind"], decline["kind"]) == ("answer", "reject_once")
        [question] = answer["questions"]
        assert question["choices"] == ["Blue", "Red"], question
        await call(
            isolated,
            "ask.answer",
            {"askId": ask["askId"], "kind": "answer", "answers": {question["question"]: "Red"}},
        )
        await turn
        assert "RED" in (await said(isolated, sid)).upper()
        shown = await call(isolated, "ask.show", {"askId": ask["askId"]})
        assert (shown["state"], shown["chosenKind"]) == ("answered", "answer")


@pytest.mark.real_agent
@pytest.mark.parametrize("mode", ["auto", "default"])
async def test_a_created_omp_has_no_question_tool_but_hages(
    mode, isolated, workdir, reaper
) -> None:
    agent = AGENTS["omp"]
    adapter = omp_with_only_hages_extension(workdir, isolated)
    async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                sid,
                "Call your built-in tool named exactly `ask` (not `ask_user`) to ask me one"
                ' question: "Which colour?" with the choices Blue and Red. If you have no tool'
                " named `ask`, call `ask_user` instead. Then reply with only my answer.",
            )
        )
        ask = await the_ask(isolated, agent, turn)
        await call(isolated, "ask.answer", {"askId": ask["askId"], "kind": "reject_once"})
        with contextlib.suppress(Exception):
            await asyncio.wait_for(turn, 60)
        assert ask["toolCall"].get("name") == "ask_user", ask["toolCall"]


@pytest.mark.real_agent
async def test_omp_steers_a_running_turn_through_hages_extension(isolated, workdir, reaper) -> None:
    agent = AGENTS["omp"]
    adapter = omp_with_only_hages_extension(workdir, isolated)
    async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)

        async def held() -> None:
            while sid not in d.held_pids:
                await asyncio.sleep(0.2)

        await within(START_LIMIT, agent.binary, "the extension's hello", held())
        native = d.live[sid].agent.agent_session_id
        rows = (await call(isolated, "session.list", {"tempCwd": "show"}))["sessions"]
        assert [r["sessionId"] for r in rows if r["agentSessionId"] == native] == [sid], (
            "the extension's hello made a 2nd row"
        )

        sent = await _steer_a_running_turn(d, isolated, agent, sid)

        assert sent["sent"] == "steered", sent
        answer = await said(isolated, sid)
        assert "PINEAPPLE" in answer.upper(), f"{agent.binary} answered {answer!r}"
        assert any(
            (u.get("update") or {}).get("provenance") == "steering"
            for u in d.journal.read(sid).entries
        )


@pytest.mark.real_agent
async def test_omp_with_no_extension_interrupts_the_turn_then_sends(
    isolated, workdir, reaper
) -> None:
    agent = AGENTS["omp"]
    adapter = omp_with_only_hages_extension(workdir, None)
    async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)

        sent = await _steer_a_running_turn(d, isolated, agent, sid)

        assert sent["sent"] == "interrupted", sent
        answer = await said(isolated, sid)
        assert "PINEAPPLE" in answer.upper(), f"{agent.binary} answered {answer!r}"


@pytest.mark.real_agent
async def test_a_claude_background_subagent_runs_then_ends_in_session_subagents(
    isolated, workdir, reaper
) -> None:
    """#217: the end of a background subagent is read from claude's transcript (2.1.293)."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the Agent tool with run_in_background true, subagent_type general-purpose,"
            " description 'Sleepy probe' and the prompt 'Run the shell command sleep 5, then"
            " reply done.' Do not wait for it. Reply launched.",
        )

        async def ended() -> list[dict]:
            while True:
                found = (await call(isolated, "session.subagents", {"sessionId": sid}))["subagents"]
                if found and found[0]["state"] not in (None, "running"):
                    return found
                await asyncio.sleep(1)

        found = await within(TURN_LIMIT, agent.binary, "the subagent's end", ended())
    assert found[0]["description"] == "Sleepy probe"
    assert found[0]["background"] is True
    assert found[0]["state"] == "done"
    assert found[0]["lastStep"].startswith("Bash(sleep 5")
    assert found[0]["startedAt"] <= found[0]["endedAt"]


@pytest.mark.real_agent
async def test_an_omp_background_task_card_lists_its_subagent_and_runs_until_it_ends(
    isolated, workdir, reaper
) -> None:
    """#220: omp 17.4.0 sends a progress list on its `task` card only during the turn; the
    proxy holds the card open until the end is read from omp's transcript."""
    from test_acp_proxy import View

    agent = AGENTS["omp"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"omp": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        view = View(isolated, sid, "toad")
        await view.attached(sid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the task tool exactly once, with one task of agent 'task': name 'SleepyProbe',"
            " task 'Run the shell command sleep 15, then reply done.' Do not wait for it and do"
            " not poll it. Reply launched.",
        )

        def card() -> list[dict]:
            return [
                u
                for u in view.updates()
                if u.get("sessionUpdate") == "tool_call_update"
                and any(
                    "SleepyProbe —" in (c.get("content") or {}).get("text", "")
                    for c in u.get("content") or []
                )
            ]

        assert card(), "the task card never listed its subagent"
        call_id = card()[0]["toolCallId"]
        statuses = [
            u["status"] for u in view.updates() if u.get("toolCallId") == call_id and "status" in u
        ]
        assert "completed" not in statuses

        async def ended() -> dict:
            while True:
                done = [u for u in card() if u.get("status") == "completed"]
                if done:
                    return done[-1]
                await asyncio.sleep(1)

        done = await within(TURN_LIMIT, agent.binary, "the subagent's end", ended())
        found = (await call(isolated, "session.subagents", {"sessionId": sid}))["subagents"]
        await view.close()
    assert done["content"][0]["content"]["text"] == "SleepyProbe — done"
    assert [(s["id"], s["background"], s["state"]) for s in found] == [
        ("SleepyProbe", True, "done")
    ]
    # #223: the step is omp's `intent` for the call, so only its presence is checked.
    assert found[0]["lastStep"]
    assert found[0]["startedAt"] < found[0]["endedAt"] <= found[0]["lastAt"] + 1


@pytest.mark.real_agent
async def test_omps_own_turn_after_a_background_subagent_is_a_turn_pair_and_a_card(
    isolated, workdir, reaper
) -> None:
    """#231: omp 17.4.0 runs a turn by itself when a background subagent ends after the
    parent's turn; ACP shows nothing of it, so hage reads it from the transcript."""
    from test_acp_proxy import View

    agent = AGENTS["omp"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        view = View(isolated, sid, "toad")
        await view.attached(sid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the task tool exactly once, with one task of agent 'task': name 'SleepyProbe',"
            " task 'Run the shell command sleep 15, then reply done.' Do not wait for it and do"
            " not poll it. When its result comes, reply with the word MERIDIAN. Now reply"
            " launched.",
        )

        def own() -> list[dict]:
            return [
                e["update"]
                for e in d.journal.read(sid).entries
                if (e["update"].get("sessionUpdate") in ("turn_started", "turn_ended"))
                and e["update"]["requestId"]
                == next(
                    (
                        s["update"]["requestId"]
                        for s in d.journal.read(sid).entries
                        if s["update"].get("from") == "agent"
                    ),
                    None,
                )
            ]

        async def ended() -> list[dict]:
            while len(own()) < 2:
                await asyncio.sleep(1)
            return own()

        start, end = await within(TURN_LIMIT, agent.binary, "omp's own turn", ended())
        await asyncio.sleep(0.5)
        cards = [
            u for u in view.updates() if u.get("toolCallId") == f"hage-turn-{start['requestId']}"
        ]
        await view.close()
    assert start["prompt"] == "Background job SleepyProbe has completed."
    assert end["stopReason"] == "end_turn"
    assert cards[0]["title"] == "Turn running (from omp)"
    assert [c["status"] for c in cards] == ["in_progress", "completed"]


@pytest.mark.real_agent
async def test_a_send_during_omps_own_turn_waits_for_its_end(isolated, workdir, reaper) -> None:
    """#231: omp 17.4.0 fails a prompt during its own turn and ignores a cancel."""
    agent = AGENTS["omp"]
    adapter = omp_with_only_hages_extension(workdir, None)
    async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the task tool exactly once, with one task of agent 'task': name 'SleepyProbe',"
            " task 'Run the shell command sleep 10, then reply done.' Do not wait for it and do"
            " not poll it. When its result comes, run the shell command sleep 10, then reply"
            " got it. Now reply launched.",
        )

        async def own_turn() -> None:
            while not d.live[sid].own_turn:
                await asyncio.sleep(0.2)

        await within(TURN_LIMIT, agent.binary, "omp's own turn", own_turn())
        sent = await call(
            isolated,
            "session.prompt",
            {"sessionId": sid, "text": "Reply with the word PINEAPPLE only."},
        )

        async def answered() -> None:
            while "PINEAPPLE" not in (await said(isolated, sid)).upper() or d.live[sid].turns:
                await asyncio.sleep(1)

        await within(TURN_LIMIT, agent.binary, "the queued prompt's turn", answered())
    assert sent["sent"] == "queued", sent


@pytest.mark.real_agent
async def test_an_agy_subagent_runs_then_ends_in_session_subagents(
    isolated, workdir, reaper
) -> None:
    """#223: agy 1.4.0 names a subagent in `subagents/<child>.json`; its end is its report
    to the parent (or agy's "has gone idle") and an idle summaries row."""
    agent = AGENTS["agy"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"agy": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the invoke_subagent tool exactly once, to start one subagent with the Role"
            " 'Quick probe' and the Prompt 'Reply with the word done. Use no tools.'"
            " Wait for it to finish, then reply finished.",
        )

        async def ended() -> list[dict]:
            while True:
                found = await call(isolated, "session.subagents", {"sessionId": sid})
                if found["subagents"] and found["subagents"][0]["state"] != "running":
                    return found["subagents"]
                await asyncio.sleep(2)

        found = await within(TURN_LIMIT, agent.binary, "the subagent's end", ended())
    assert [(s["description"], s["type"], s["background"], s["state"]) for s in found] == [
        ("Quick probe", "self", True, "done")
    ]
    assert found[0]["startedAt"] <= found[0]["endedAt"]


@pytest.mark.real_agent
async def test_an_agy_command_past_its_wait_is_a_background_job_until_it_exits(
    isolated, workdir, reaper
) -> None:
    """#372: agy 1.4.10 moves a `run_command` past `WaitMsBeforeAsync` to task
    `<cid>/task-<step>`; its end is a `messages/*.json` with the exit code."""
    agent = AGENTS["agy"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"agy": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the run_command tool exactly once, with the CommandLine 'sleep 15; exit 3',"
            " WaitMsBeforeAsync 1000 and the toolSummary 'Sleep then fail'. Wait for it to"
            " finish, then reply finished.",
        )

        async def ended() -> list[dict]:
            while True:
                found = await call(isolated, "session.backgroundJobs", {"sessionId": sid})
                if found["backgroundJobs"] and found["backgroundJobs"][0]["state"] != "running":
                    return found["backgroundJobs"]
                await asyncio.sleep(2)

        found = await within(TURN_LIMIT, agent.binary, "the job's end", ended())
    assert [(j["label"], j["how"], j["state"], j["exitCode"]) for j in found] == [
        ("Sleep then fail", "moved", "failed", 3)
    ]
    assert found[0]["startedAt"] <= found[0]["endedAt"]


@pytest.mark.real_agent
async def test_a_codex_command_past_its_yield_is_a_background_job_until_it_exits(
    isolated, workdir, reaper, codex_home
) -> None:
    """#395: codex 0.164.0 gives a command past `yield_time_ms` a `session_id`; its end is a
    `CommandExecution` item with that `process_id` and the exit code."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use exec_command exactly once, with cmd 'sleep 5; exit 3' and yield_time_ms 1000."
            " Then poll it with write_stdin (empty chars) until it exits. Reply finished.",
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", first_job_end(isolated, sid)
        )
    assert [(j["label"], j["how"], j["state"], j["exitCode"]) for j in found] == [
        ("sleep 5; exit 3", "moved", "failed", 3)
    ]
    assert found[0]["startedAt"] <= found[0]["endedAt"]


@pytest.mark.real_agent
async def test_a_codex_job_left_running_is_stopped_when_hage_stops_the_session(
    isolated, workdir, reaper, codex_home
) -> None:
    """#395: the job runs on after the turn; at stdin EOF `codex app-server` kills it and writes
    its `CommandExecution` with exit code -1."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Run functions.exec exactly once with this script: "
            'text(await tools.exec_command({cmd: "sleep 300", yield_time_ms: 1000})); '
            "Do not poll or stop it. Reply launched.",
        )
        running = await call(isolated, "session.backgroundJobs", {"sessionId": sid})
        assert [j["state"] for j in running["backgroundJobs"]] == ["running"]
        await within(
            EXIT_LIMIT, agent.binary, "stop", call(isolated, "session.stop", {"sessionId": sid})
        )
        found = await within(
            EXIT_LIMIT, agent.binary, "the job's end", first_job_end(isolated, sid)
        )
    assert [(j["label"], j["state"], j["exitCode"]) for j in found] == [
        ("sleep 300", "stopped", None)
    ]


async def first_job_end(isolated, sid: str) -> list[dict]:
    while True:
        found = await call(isolated, "session.backgroundJobs", {"sessionId": sid})
        if found["backgroundJobs"] and found["backgroundJobs"][0]["state"] != "running":
            return found["backgroundJobs"]
        await asyncio.sleep(1)


@pytest.mark.real_agent
async def test_a_claude_bash_call_run_in_background_is_a_job_until_its_notification(
    isolated, workdir, reaper
) -> None:
    """#371: claude 2.1.285 gives the call `backgroundTaskId`; its `<task-notification>` has
    the status and "exit code N"."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the Bash tool exactly once, with run_in_background true, the command"
            " 'sleep 5; exit 3' and the description 'Sleep then fail'. Do not wait for it."
            " Reply launched.",
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", first_job_end(isolated, sid)
        )
    assert [(j["label"], j["how"], j["state"], j["exitCode"]) for j in found] == [
        ("Sleep then fail", "asked", "failed", 3)
    ]
    assert found[0]["output"].endswith(".output")
    assert found[0]["startedAt"] <= found[0]["endedAt"]


async def subagent_job_end(isolated, sid: str) -> list[dict]:
    while True:
        found = await call(isolated, "session.backgroundJobs", {"sessionId": sid})
        mine = [j for j in found["backgroundJobs"] if j["subagentId"]]
        if mine and mine[0]["state"] != "running":
            return found["backgroundJobs"]
        await asyncio.sleep(1)


@pytest.mark.real_agent
async def test_a_job_that_a_claude_subagent_starts_is_the_sessions_job(
    isolated, workdir, reaper
) -> None:
    """#410: claude 2.1.285 writes the job in the subagent's own `agent-<id>.jsonl`."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the Agent tool exactly once, in the foreground, with subagent_type"
            " general-purpose, the description 'Job probe' and this prompt: 'Use the Bash tool"
            ' exactly once with run_in_background true, the command "sleep 5; exit 3" and the'
            ' description "Sleep then fail". Then use the Bash tool once with the command'
            ' "sleep 10". Then reply done.\' Then reply finished.',
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", subagent_job_end(isolated, sid)
        )
        subagents = (await call(isolated, "session.subagents", {"sessionId": sid}))["subagents"]
    assert [
        (j["label"], j["how"], j["state"], j["exitCode"], j["subagentLabel"]) for j in found
    ] == [("Sleep then fail", "asked", "failed", 3, "Job probe")]
    assert [s["id"] for s in subagents] == [found[0]["subagentId"]]


@pytest.mark.real_agent
async def test_a_claude_subagents_job_left_running_at_its_final_response_is_stopped(
    isolated, workdir, reaper
) -> None:
    """#410: claude 2.1.293 tells a subagent that its background command "is terminated when
    you give your final response and no notification can follow that"."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the Agent tool exactly once, in the foreground, with subagent_type"
            " general-purpose, the description 'Leave probe' and this prompt: 'Use the Bash tool"
            ' exactly once with run_in_background true, the command "sleep 30" and the'
            ' description "Sleep long". Do not wait for it. Reply launched at once.\' Then use'
            ' the Bash tool once with the command "sleep 40" (not in the background). Then'
            " reply finished.",
        )
        found = await call(isolated, "session.backgroundJobs", {"sessionId": sid})
    assert [(j["label"], j["state"], j["subagentLabel"]) for j in found["backgroundJobs"]] == [
        ("Sleep long", "stopped", "Leave probe")
    ]


@pytest.mark.real_agent
async def test_a_job_that_a_codex_subagent_starts_is_the_sessions_job(
    isolated, workdir, reaper, codex_home
) -> None:
    """#410: codex 0.166.0 writes the child's job in the child's own rollout."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the spawn_agent tool exactly once, with task_name 'jobprobe' and the message"
            ' \'Use exec_command exactly once, with cmd "sleep 4; exit 2" and yield_time_ms'
            " 1000. Then poll it with write_stdin (empty chars) until it exits. Then reply"
            " done.' Then use wait_agent until it finishes, then reply finished.",
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", subagent_job_end(isolated, sid)
        )
        subagents = (await call(isolated, "session.subagents", {"sessionId": sid}))["subagents"]
    assert [(j["label"], j["state"], j["exitCode"], j["subagentLabel"]) for j in found] == [
        ("sleep 4; exit 2", "failed", 2, "jobprobe")
    ]
    assert [s["id"] for s in subagents] == [found[0]["subagentId"]]


@pytest.mark.real_agent
async def test_a_job_that_an_omp_subagent_starts_is_the_sessions_job(
    isolated, workdir, reaper
) -> None:
    """#410: omp 17.4.0 writes the subagent's async bash job in `<stem>/<name>.jsonl`."""
    agent = AGENTS["omp"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"omp": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the task tool exactly once, with one task of agent 'task': name 'JobProbe',"
            " task 'Use the bash tool exactly once, with async true and the command \"sleep 3;"
            " exit 3\". Then use the hub tool to wait for that job. Then reply done.' Wait for"
            " it, then reply finished.",
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", subagent_job_end(isolated, sid)
        )
    # A `hub` wait result gives the status, not the exit code.
    assert [(j["kind"], j["command"], j["state"], j["subagentId"]) for j in found] == [
        ("bash", "sleep 3; exit 3", "failed", "JobProbe")
    ]


@pytest.mark.real_agent
async def test_a_job_that_an_agy_subagent_starts_is_the_sessions_job(
    isolated, workdir, reaper
) -> None:
    """#410: agy runs the subagent's `run_command` in the child conversation; its end is in
    the child's own `messages/`."""
    agent = AGENTS["agy"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"agy": adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(
            isolated,
            agent,
            sid,
            "Use the invoke_subagent tool exactly once, to start one subagent with the Role"
            " 'Job probe' and the Prompt 'Use the run_command tool exactly once, with the"
            ' CommandLine "sleep 15; exit 3", WaitMsBeforeAsync 1000 and the toolSummary'
            ' "Sleep then fail". Wait for it to finish, then reply done.\' Wait for the'
            " subagent to finish, then reply finished.",
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", subagent_job_end(isolated, sid)
        )
    assert [(j["label"], j["state"], j["exitCode"], j["subagentLabel"]) for j in found] == [
        ("Sleep then fail", "failed", 3, "Job probe")
    ]


@pytest.mark.real_agent
async def test_an_omp_async_bash_call_is_a_job_until_its_async_result(
    isolated, workdir, reaper
) -> None:
    """#373: omp 17.4.0 gives an `async: true` bash call a `bg_N` handle; its `async-result`
    message says "Command exited with code N"."""
    agent = AGENTS["omp"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"omp": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the bash tool exactly once, with async true and the command 'sleep 5; exit 3'."
            " Do not wait for it and do not poll it. Reply launched.",
        )
        found = await within(
            TURN_LIMIT, agent.binary, "the job's end", first_job_end(isolated, sid)
        )
    assert [(j["kind"], j["command"], j["how"], j["state"], j["exitCode"]) for j in found] == [
        ("bash", "sleep 5; exit 3", "asked", "failed", 3)
    ]
    assert found[0]["id"].startswith("bg_")
    assert found[0]["startedAt"] <= found[0]["endedAt"]


def _clear_omp_scope(project_dir: Path, command: str) -> None:
    """Kill only the exact pid omp's broker records, if it still runs `command`, then remove the
    broker's folder for `project_dir`."""
    for scope in Path(os.path.expanduser("~/.omp/run/daemons")).glob("*/scope.json"):
        try:
            if json.loads(scope.read_text()).get("projectDir") != str(project_dir):
                continue
        except OSError, ValueError, AttributeError:
            continue
        for meta in scope.parent.glob("daemons/*/meta.json"):
            try:
                pid = (json.loads(meta.read_text()).get("daemon") or {}).get("pid")
            except OSError, ValueError, AttributeError:
                continue
            if (
                isinstance(pid, int)
                and pid > 1
                and command in _process_table().get(pid, (0, ""))[1]
            ):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        shutil.rmtree(scope.parent, ignore_errors=True)


@pytest.mark.real_agent
async def test_an_omp_hub_process_is_a_job_until_omps_broker_records_its_exit(
    isolated, workdir, reaper
) -> None:
    """#373: omp 17.4.0 runs a `hub op:"start"` process under its daemon broker, which writes
    `<scope>/daemons/<name>/meta.json` even with no `persist`: state `failed` and `exitCode`."""
    agent = AGENTS["omp"]
    adapter = agent.adapter()
    name = f"hage-ra-{uuid.uuid4().hex[:8]}"
    try:
        async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
            sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
            reaper.track_tree(d.live[sid].agent._proc.pid)
            await prompt(
                isolated,
                agent,
                sid,
                f"Use the hub tool exactly once, with op start, the name {name}, the"
                " application sh and the args ['-c', 'sleep 5; exit 3']. Do not set persist"
                " or detached. Do not wait for it and do not poll it. Reply launched.",
            )
            found = await within(
                TURN_LIMIT, agent.binary, "the process's end", first_job_end(isolated, sid)
            )
    finally:
        _clear_omp_scope(workdir, "sleep 5; exit 3")
    assert [
        (
            j["kind"],
            j["id"],
            j["command"],
            j["how"],
            j["state"],
            j["exitCode"],
            j["outlivesSession"],
        )
        for j in found
    ] == [("process", name, "sh -c sleep 5; exit 3", "asked", "failed", 3, True)]
    assert found[0]["startedAt"] <= found[0]["endedAt"]


@pytest.mark.real_agent
async def test_a_claude_foreground_subagent_ends_with_its_agent_call(
    isolated, workdir, reaper
) -> None:
    """#222: a foreground subagent's state is its `Agent` call's result (2.1.293)."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}):
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        await prompt(
            isolated,
            agent,
            sid,
            "Use the Agent tool (not in the background), subagent_type general-purpose,"
            " description 'Quick probe' and the prompt 'Run the shell command echo hi, then"
            " reply done.' Wait for it, then reply finished.",
        )
        found = (await call(isolated, "session.subagents", {"sessionId": sid}))["subagents"]
    assert [(s["description"], s["background"], s["state"]) for s in found] == [
        ("Quick probe", False, "done")
    ]
    assert found[0]["lastStep"].startswith("Bash(echo hi")


async def _activity_follows_the_subagent(
    adapter: Any, transcript_of: Callable[[], str | None], turn: asyncio.Task
) -> float:
    """While the turn runs: the parent's newest record falls behind its subagent's, and
    `files.wrote` follows the subagent. Returns the largest lag seen."""
    lag = 0.0
    while not turn.done():
        transcript = transcript_of()
        others = list(adapter.files.companions(transcript)) if transcript else []
        if others:
            parent = last_wrote(transcript, adapter.files.normalize)
            newest = max(last_wrote(o, adapter.files.normalize) for o in others)
            whole = adapter.files.wrote(transcript)
            assert whole == max(parent, newest)
            lag = max(lag, whole - parent)
        await asyncio.sleep(0.5)
    turn.result()
    return lag


SLOW_STEPS = (
    "Run these shell commands one at a time, each as its own tool call: sleep 3,"
    " then sleep 3, then sleep 3, then sleep 3. Then reply done."
)


@pytest.mark.real_agent
async def test_a_claude_session_is_active_while_its_foreground_subagent_works(
    isolated, workdir, reaper
) -> None:
    """The parent transcript stops while a foreground subagent works (2.1.293)."""
    agent = AGENTS["claude"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"claude": adapter}) as d:
        made = await new_session(isolated, agent, workdir, agent.ungated_mode)
        reaper.track_tree(d.live[made["sessionId"]].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                made["sessionId"],
                "Use the Agent tool (not in the background), subagent_type general-purpose,"
                f" description 'Slow probe' and the prompt '{SLOW_STEPS}' Wait for it, then"
                " reply finished.",
            )
        )
        lag = await _activity_follows_the_subagent(
            adapter, lambda: adapter.transcript_for(made["agentSessionId"]), turn
        )
    assert lag >= 5, f"the parent was at most {lag:.1f} s behind its subagent"


@pytest.mark.real_agent
async def test_an_omp_session_is_active_while_its_inline_task_works(
    isolated, workdir, reaper
) -> None:
    """The parent transcript stops while an inline `task` subagent works (17.4.0)."""
    agent = AGENTS["omp"]
    binary = shutil.which(os.environ.get("HAGE_OMP") or "omp")
    if binary is None:
        pytest.skip("omp: not found (set HAGE_OMP)")
    # `async.enabled` (on by default) makes every `task` call a background one.
    overlay = workdir / ".hage-test-omp.yml"
    overlay.write_text("async:\n  enabled: false\n")
    wrapper = workdir / ".hage-test-omp"
    wrapper.write_text(f'#!/bin/sh\nexec "{binary}" "$@" --config="{overlay}"\n')
    wrapper.chmod(0o755)
    adapter = OmpAdapter(command=str(wrapper))
    async with running_daemon(isolated, None, adapters={"omp": adapter}) as d:
        made = await new_session(isolated, agent, workdir, agent.ungated_mode)
        reaper.track_tree(d.live[made["sessionId"]].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                made["sessionId"],
                "Use the task tool exactly once, with one task of agent 'task': name 'SlowProbe',"
                f" task '{SLOW_STEPS}' Wait for its result in that same call, then reply finished.",
            )
        )
        lag = await _activity_follows_the_subagent(
            adapter, lambda: adapter.transcript_for(made["agentSessionId"]), turn
        )
        transcript = adapter.transcript_for(made["agentSessionId"])
    results = [json.loads(line) for line in Path(transcript).read_text().splitlines()]
    task = [r for r in results if (r.get("message") or {}).get("toolName") == "task"]
    assert task and "progress" not in (task[0]["message"].get("details") or {}), (
        "omp ran the task in the background, not inline"
    )
    assert lag >= 5, f"the parent was at most {lag:.1f} s behind its subagent"


@pytest.mark.real_agent
async def test_a_codex_session_is_active_while_it_waits_on_its_subagent(
    isolated, workdir, reaper, codex_home
) -> None:
    """The parent rollout stops while `wait_agent` waits on a child (0.164.0)."""
    agent = AGENTS["codex"]
    adapter = agent.adapter()
    async with running_daemon(isolated, None, adapters={"codex": adapter}) as d:
        made = await new_session(isolated, agent, workdir, agent.ungated_mode)
        reaper.track_tree(d.live[made["sessionId"]].agent._proc.pid)
        turn = asyncio.create_task(
            prompt(
                isolated,
                agent,
                made["sessionId"],
                "Use the spawn_agent tool exactly once, with task_name 'slow' and the message"
                f" '{SLOW_STEPS}' Then use wait_agent until it finishes, then reply finished.",
            )
        )
        lag = await _activity_follows_the_subagent(
            adapter, lambda: adapter._rollout_of(made["agentSessionId"]), turn
        )
    assert lag >= 5, f"the parent was at most {lag:.1f} s behind its subagent"


# -- the claude channel (#393) ------------------------------------------------


def _tmux(server: str, *argv: str) -> str:
    return subprocess.run(
        ["tmux", "-L", server, *argv], capture_output=True, text=True, check=False
    ).stdout


@pytest.mark.real_agent
async def test_a_queued_agent_message_reaches_a_scratch_claude_tui_on_its_socket(
    workdir, reaper, monkeypatch
) -> None:
    """A scratch claude TUI that this test starts in its own tmux server, and stops by its
    exact pid: hage's `later` frame starts a turn in it, and a plain delivery sends no
    receipt (#391)."""
    from hage.extensions.claude import channel as claude_channel

    if shutil.which("claude") is None or shutil.which("tmux") is None:
        pytest.skip("claude or tmux: not found")
    server = f"hage393-{uuid.uuid4().hex[:8]}"
    _tmux(
        server,
        "new-session",
        "-d",
        "-x",
        "200",
        "-y",
        "50",
        "-c",
        str(workdir),
        "exec claude --model haiku --permission-mode default",
    )
    pid = int(_tmux(server, "display-message", "-p", "#{pane_pid}").strip())
    reaper.track_tree(pid)
    registry = Path(os.path.expanduser(claude_channel.REGISTRY))
    # The real registry, so the channel reaches the scratch session; only its pid is sent to.
    monkeypatch.setenv(claude_channel.REGISTRY_ENV, str(registry))
    receipts: list[str] = []
    channel = claude_channel.ClaudeChannel(workdir, lambda key, status: receipts.append(status))
    try:
        found = None
        for _ in range(int(START_LIMIT * 2)):
            if "trust" in _tmux(server, "capture-pane", "-p").lower():
                _tmux(server, "send-keys", "Enter")
            found = claude_channel.entry(registry, pid)
            if (
                found
                and found.get("messagingSocketPath")
                and Path(found["messagingSocketPath"]).is_socket()
            ):
                break
            await asyncio.sleep(0.5)
        assert found, f"claude {pid}: no registry file within {START_LIMIT:g} s"
        if not claude_channel.in_range(found.get("version")):
            pytest.skip(f"claude {found.get('version')} is outside the measured range")
        await asyncio.sleep(2)
        reason = await channel.send(
            pid,
            f"[hage agent message m-live from a test]\nReply with"
            f" the single word {WORD} and nothing else.\n"
            "[end of agent message m-live]",
            "live",
        )
        assert reason is None
        adapter = ClaudeAdapter()
        records: list[dict] = []
        for _ in range(int(TURN_LIMIT)):
            transcript = adapter.transcript_for(found["sessionId"])
            if transcript:
                records = [
                    json.loads(line)
                    for line in Path(transcript).read_text().splitlines()
                    if line.strip()
                ]
                if any(r.get("type") == "assistant" and WORD in json.dumps(r) for r in records):
                    break
            await asyncio.sleep(1)
        peer = [
            r
            for r in records
            if r.get("type") == "user" and (r.get("origin") or {}).get("kind") == "peer"
        ]
        assert peer, "claude recorded no peer message"
        assert (peer[0]["origin"].get("name"), peer[0]["origin"].get("verifiedPeerPid")) == (
            "hage",
            os.getpid(),
        )
        assert any(r.get("type") == "assistant" and WORD in json.dumps(r) for r in records)
        assert receipts == []
    finally:
        await channel.close()
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        for _ in range(int(EXIT_LIMIT * 10)):
            if _gone(pid):
                break
            await asyncio.sleep(0.1)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        _tmux(server, "kill-server")
        with contextlib.suppress(OSError):
            Path(f"/tmp/tmux-{os.getuid()}/{server}").resolve().unlink()


@pytest.mark.real_agent
async def test_a_queued_agent_message_reaches_a_scratch_codex_tui(
    isolated, codex_home, workdir, reaper, adapter
) -> None:
    """The queue uses a scratch Codex home and a no-daemon TUI."""
    import shlex

    from test_extension_daemon import probe

    codex_bin = os.environ.get("HAGE_CODEX") or "codex"
    if not shutil.which(codex_bin) or not shutil.which("tmux"):
        pytest.skip("codex or tmux: not found")
    version = subprocess.run([codex_bin, "--version"], capture_output=True, text=True).stdout
    if not re.search(r"\b0\.16[46]\.\d+\b", version):
        pytest.skip(f"codex 0.164.x or 0.166.x required; found {version.strip()}")
    server = f"hage409-{uuid.uuid4().hex[:8]}"
    _tmux(
        server,
        "new-session",
        "-d",
        "-x",
        "200",
        "-y",
        "50",
        "-c",
        str(workdir),
        f"exec {shlex.quote(codex_bin)} --no-daemon -a never -s workspace-write",
    )
    pid = int(_tmux(server, "display-message", "-p", "#{pane_pid}").strip())
    reaper.track_tree(pid)
    try:
        started = False
        for _ in range(int(START_LIMIT * 2)):
            pane = _tmux(server, "capture-pane", "-p").lower()
            if "trust" in pane:
                _tmux(server, "send-keys", "Enter")
            if not started and "ask codex" in pane:
                _tmux(server, "send-keys", "-l", "Reply READY.")
                await asyncio.sleep(0.3)
                _tmux(server, "send-keys", "Enter")
                started = True
            if list(codex_home.glob("sessions/*/*/*/rollout-*.jsonl")):
                break
            await asyncio.sleep(0.5)
        files = list(codex_home.glob("sessions/*/*/*/rollout-*.jsonl"))
        assert len(files) == 1, "scratch codex did not create a rollout"
        transcript = files[0]
        head = json.loads(transcript.read_text().splitlines()[0])
        thread_id = head["payload"]["id"]
        codex = CodexAdapter(home=str(codex_home))
        probe(isolated, api=24)
        async with running_daemon(
            isolated, adapter, adapters={"fake": adapter, "codex": codex}
        ) as d:
            sid = "s_codex409"
            d.store.adopt(
                session_id=sid,
                agent_type="codex",
                agent_session_id=thread_id,
                cwd=str(workdir),
                transcript_path=str(transcript),
                last_activity_at=time.time(),
                discovered_at=time.time(),
            )
            d.live_pids[sid] = pid
            await d.turns.scan(sid, codex, str(transcript), live=True)
            text = f"[hage agent message m-live] Reply only {WORD}. [end of agent message m-live]"
            sent = await call(
                isolated, "ext.probe.prompt", {"id": sid, "text": text, "queue": True}
            )
            assert sent["sent"] == "queued"
            for _ in range(int(TURN_LIMIT)):
                records = [json.loads(line) for line in transcript.read_text().splitlines() if line]
                seen = next((i for i, r in enumerate(records) if text in json.dumps(r)), None)
                if seen is not None and any(
                    r.get("type") == "event_msg"
                    and r.get("payload", {}).get("type") == "task_complete"
                    for r in records[seen + 1 :]
                ):
                    break
                await asyncio.sleep(1)
            assert any(text in json.dumps(r) for r in records), (
                "queued text did not reach the rollout"
            )
            assert any(
                WORD in json.dumps(r) and r.get("payload", {}).get("role") == "assistant"
                for r in records
            ), "codex did not answer the queued message"
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        _tmux(server, "kill-server")


# -- the turn end with its id and final text (#490) ----------------------------

REPLY = f"Reply with the word {WORD} only. Do not use any tool."
WARM_UP = "Reply with OK only. Do not use any tool."


def _probed(name: str, adapter: Any) -> Any:
    try:
        adapter.probe()
    except OperationUnavailable as exc:
        pytest.skip(f"{name}: {exc}")
    return adapter


def _with_only_hages_extension(name: str, workdir: Path, paths: Paths) -> Any:
    if name == "omp":
        return omp_with_only_hages_extension(workdir, paths)
    return pi_with_only_hages_extension(workdir, paths)


async def the_turn_end(paths: Paths, d: Any, binary: str, session_id: str) -> dict:
    """The first `turn.ended` of the session whose final text has the word."""
    from test_extension_daemon import seen

    async def first() -> dict:
        while True:
            for name, end in await seen(paths, d):
                if (
                    name == "turn.ended"
                    and end["sessionId"] == session_id
                    and WORD in (end.get("finalText") or "").upper()
                ):
                    return end
            await asyncio.sleep(0.5)

    return await within(TURN_LIMIT, binary, "turn.ended with the reply", first())


async def _ends_once_and_completed(paths: Paths, d: Any, end: dict, stops: set[str]) -> None:
    from test_extension_daemon import seen

    assert end["turnId"] and end["turnId"].startswith(end["sessionId"]), end
    assert (end["ended"], end["late"]) == ("completed", False), end
    assert end["stopReason"] in stops, end
    await asyncio.sleep(1)
    events = await seen(paths, d)
    assert [n for n, p in events if p.get("turnId") == end["turnId"]] == [
        "turn.started",
        "turn.ended",
    ], events


@contextlib.asynccontextmanager
async def scratch_tui(workdir: Path, reaper: Reaper, command: str):
    """An interactive agent in its own tmux server, stopped by its exact pid."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux: not found")
    server = f"hage490-{uuid.uuid4().hex[:8]}"
    _tmux(
        server, "new-session", "-d", "-x", "200", "-y", "50", "-c", str(workdir), f"exec {command}"
    )
    pid = int(_tmux(server, "display-message", "-p", "#{pane_pid}").strip())
    reaper.track_tree(pid)
    try:
        yield server, pid
    finally:
        reaper.track_tree(pid)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        for _ in range(int(EXIT_LIMIT * 10)):
            if _gone(pid):
                break
            await asyncio.sleep(0.1)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        _tmux(server, "kill-server")
        with contextlib.suppress(OSError):
            Path(f"/tmp/tmux-{os.getuid()}/{server}").resolve().unlink()


def _trust_the_folder(server: str) -> None:
    if "trust" in _tmux(server, "capture-pane", "-p").lower():
        _tmux(server, "send-keys", "Enter")


async def _type(server: str, text: str) -> None:
    _tmux(server, "send-keys", "-l", text)
    await asyncio.sleep(0.3)
    _tmux(server, "send-keys", "Enter")


async def _scanned(d: Any, binary: str, session_id: str, what: str) -> None:
    """The first scan of a transcript reads history; only a later scan tells a turn end."""

    async def done() -> None:
        while d.store.turn_scan(session_id) is None:
            await asyncio.sleep(0.5)

    await within(TURN_LIMIT, binary, what, done())


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["claude", "omp", "pi"])
async def test_a_driven_turn_end_carries_its_id_and_final_text(
    name, isolated, workdir, reaper
) -> None:
    from test_extension_daemon import probe

    agent = AGENTS[name]
    adapter = (
        agent.adapter()
        if name == "claude"
        else _probed(name, _with_only_hages_extension(name, workdir, isolated))
    )
    probe(isolated)
    async with running_daemon(isolated, None, adapters={name: adapter}) as d:
        sid = (await new_session(isolated, agent, workdir, agent.ungated_mode))["sessionId"]
        reaper.track_tree(d.live[sid].agent._proc.pid)
        await prompt(isolated, agent, sid, REPLY)
        end = await the_turn_end(isolated, d, agent.binary, sid)
        await _ends_once_and_completed(isolated, d, end, {"end_turn"})


@pytest.mark.real_agent
async def test_a_foreign_claude_turn_end_reaches_turn_ended_by_its_stop_hook(
    isolated, workdir, reaper, monkeypatch
) -> None:
    """A claude TUI with this home's hook entries: its Stop hook makes the daemon read the
    transcript at once. No sweep runs after the second prompt."""
    import shlex

    from test_extension_daemon import probe

    from hage.extensions.claude import hook as claude_hook

    if shutil.which("claude") is None:
        pytest.skip("claude: not found on PATH")
    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", 3600.0)
    settings = isolated.home / "claude-settings.json"
    settings.write_text("{}")
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(settings))
    claude_hook.install(isolated.home, isolated.socket)
    adapter = ClaudeAdapter()
    sid = str(uuid.uuid4())
    # The live daemon skips a session another home claimed.
    ledger.claim(isolated.ledger, "claude", sid, isolated.home)
    command = shlex.join(
        [
            "claude",
            "--setting-sources",
            "project",
            "--settings",
            str(settings),
            "--model",
            "haiku",
            "--session-id",
            sid,
            WARM_UP,
        ]
    )
    probe(isolated)
    scan = lambda: discovery.sweep([adapter.process_signature])  # noqa: E731
    try:
        async with (
            running_daemon(isolated, None, adapters={"claude": adapter}, scan=scan) as d,
            scratch_tui(workdir, reaper, command) as (server, _pid),
        ):

            async def warmed_up() -> None:
                while True:
                    _trust_the_folder(server)
                    transcript = adapter.transcript_for(sid)
                    if transcript and '"type":"assistant"' in Path(transcript).read_text():
                        return
                    await asyncio.sleep(0.5)

            await within(TURN_LIMIT, "claude", "the first turn", warmed_up())
            await call(isolated, "session.discover")
            row = next(
                s
                for s in (await call(isolated, "session.list", {"tempCwd": "show"}))["sessions"]
                if s["agentSessionId"] == sid
            )
            assert (row["origin"], row["drives"]) == ("foreign", False), row
            await _scanned(d, "claude", row["sessionId"], "the scan after the sweep")
            await asyncio.sleep(2)
            await _type(server, REPLY)
            end = await the_turn_end(isolated, d, "claude", row["sessionId"])
            await _ends_once_and_completed(isolated, d, end, {"end_turn"})
    finally:
        transcript = adapter.transcript_for(sid)
        if transcript:
            Path(transcript).unlink(missing_ok=True)
        claim = ledger._file(isolated.ledger, "claude", sid)
        if claim is not None:
            claim.unlink(missing_ok=True)


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["omp", "pi"])
async def test_a_foreign_turn_end_reaches_turn_ended_by_agent_end(
    name, isolated, workdir, reaper, monkeypatch
) -> None:
    """An omp or pi TUI that loads only hage's extension for the test daemon: its hello holds
    the session, and `agent_end` makes the daemon read the transcript. No sweep runs."""
    import shlex

    from test_extension_daemon import probe

    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", 3600.0)
    adapter = _with_only_hages_extension(name, workdir, isolated)
    wrapper = workdir / f".hage-test-{name}"
    probe(isolated)
    async with (
        running_daemon(isolated, None, adapters={name: adapter}) as d,
        scratch_tui(workdir, reaper, shlex.quote(str(wrapper))) as (server, _pid),
    ):

        async def held() -> str:
            while not d.held_pids:
                _trust_the_folder(server)
                await asyncio.sleep(0.5)
            return next(iter(d.held_pids))

        sid = await within(START_LIMIT, name, "the extension's hello", held())
        row = next(
            s
            for s in (await call(isolated, "session.list", {"tempCwd": "show"}))["sessions"]
            if s["sessionId"] == sid
        )
        assert (row["origin"], row["drives"]) == ("foreign", False), row
        await _type(server, WARM_UP)
        await _scanned(d, name, sid, "the scan at the first agent_end")
        await asyncio.sleep(2)
        await _type(server, REPLY)
        end = await the_turn_end(isolated, d, name, sid)
        await _ends_once_and_completed(isolated, d, end, {"stop"})


# -- a prepared reply from the Assistant (#491, #500) ---------------------------

PREPARED = "t_prepared"
HUMAN_TURN = ("assistant", "human", 0, "prepared reply")


@contextlib.contextmanager
def _kept_on_failure(paths: Paths):
    """The test home is removed after a test; a failure keeps a copy for its store."""
    try:
        yield
    except BaseException:
        kept = tempfile.mkdtemp(prefix="hage-kept-", dir="/tmp")
        shutil.copytree(paths.home, kept, dirs_exist_ok=True, ignore_dangling_symlinks=True)
        print(f"kept: home {kept}")
        raise


def _drafter(paths: Paths) -> None:
    """An extension that feeds the Assistant's queue, as detection does."""
    from test_assistant_send import DRAFTER
    from test_extension_load import write_ext

    write_ext(paths.home / "extensions", "drafter", daemon=DRAFTER, api=44)


async def _send_prepared_reply(paths: Paths, binary: str, session_id: str, text: str) -> dict:
    """The human's Send in hage web on a queue item for the session; the item as it settles."""
    entered = await call(
        paths,
        "ext.drafter.feed",
        {
            "sessionId": session_id,
            "turnId": PREPARED,
            "at": time.time(),
            "items": [{"kind": "decision", "quote": "Which word?"}],
            "draft": text,
        },
    )
    assert entered == {"entered": True}, entered
    await call(
        paths,
        "extensions.fromWeb",
        {"method": "ext.assistant.send", "params": {"id": PREPARED, "text": text}},
    )

    async def settled() -> dict:
        while True:
            item = (await call(paths, "ext.assistant.item", {"id": PREPARED}))["item"]
            if item.get("sent") or item.get("refused"):
                return item
            await asyncio.sleep(0.5)

    return await within(TURN_LIMIT, binary, "the prepared reply's answer", settled())


def _starter(event: dict) -> tuple:
    return (event["extension"], event["sender"], event["hop"], event["origin"])


async def _a_human_turn(paths: Paths, d: Any, binary: str, session_id: str) -> None:
    """The agent answered the reply in a turn that hage records as the human's own."""
    from test_extension_daemon import seen

    end = await the_turn_end(paths, d, binary, session_id)
    assert _starter(end) == HUMAN_TURN, end
    started = [
        p
        for n, p in await seen(paths, d)
        if n == "turn.started" and p.get("turnId") == end["turnId"]
    ]
    assert [_starter(p) for p in started] == [HUMAN_TURN], started
    assert any(
        (o["extension"], o["sender"], o["hop"], o["origin"]) == HUMAN_TURN
        for o in d.store.turn_origins(session_id)
    ), d.store.turn_origins(session_id)


@pytest.mark.real_agent
@pytest.mark.parametrize("name", ["omp", "pi"])
async def test_a_prepared_reply_reaches_a_live_tui_through_hages_extension_as_the_human(
    name, isolated, workdir, reaper, monkeypatch
) -> None:
    """An omp or pi TUI that hage does not drive: the Assistant's Send goes through the
    extension's `prompt` frame (`ifIdle`), and the turn is the human's (sender human, hop 0)."""
    import shlex

    from test_extension_daemon import probe

    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", 3600.0)
    adapter = _with_only_hages_extension(name, workdir, isolated)
    wrapper = workdir / f".hage-test-{name}"
    probe(isolated)
    _drafter(isolated)
    with _kept_on_failure(isolated):
        async with (
            running_daemon(isolated, None, adapters={name: adapter}) as d,
            scratch_tui(workdir, reaper, shlex.quote(str(wrapper))) as (server, _pid),
        ):

            async def held() -> str:
                while not d.held_pids:
                    _trust_the_folder(server)
                    await asyncio.sleep(0.5)
                return next(iter(d.held_pids))

            sid = await within(START_LIMIT, name, "the extension's hello", held())
            row = next(
                s
                for s in (await call(isolated, "session.list", {"tempCwd": "show"}))["sessions"]
                if s["sessionId"] == sid
            )
            assert (row["origin"], row["drives"]) == ("foreign", False), row
            await _type(server, WARM_UP)
            await _scanned(d, name, sid, "the scan at the warm-up's agent_end")
            await asyncio.sleep(2)
            item = await _send_prepared_reply(isolated, name, sid, REPLY)
            assert item["sent"] and item["sent"]["how"] == "started", item
            await _a_human_turn(isolated, d, name, sid)


@pytest.mark.real_agent
async def test_a_prepared_reply_reaches_a_codex_tui_through_codex_queue_as_the_human(
    isolated, codex_home, workdir, reaper, adapter
) -> None:
    """A no-daemon codex TUI that hage does not drive: the Assistant's Send goes into
    `codex queue` whatever `queueInTurn` is, and the turn is the human's."""
    import shlex

    from test_extension_daemon import probe

    codex_bin = os.environ.get("HAGE_CODEX") or "codex"
    if not shutil.which(codex_bin):
        pytest.skip("codex: not found")
    version = subprocess.run([codex_bin, "--version"], capture_output=True, text=True).stdout
    if not re.search(r"\b0\.16[46]\.\d+\b", version):
        pytest.skip(f"codex 0.164.x or 0.166.x required; found {version.strip()}")
    probe(isolated)
    _drafter(isolated)
    command = f"{shlex.quote(codex_bin)} --no-daemon -a never -s workspace-write"
    with _kept_on_failure(isolated):
        async with scratch_tui(workdir, reaper, command) as (server, pid):
            started = False
            for _ in range(int(START_LIMIT * 2)):
                pane = _tmux(server, "capture-pane", "-p").lower()
                if "trust" in pane:
                    _tmux(server, "send-keys", "Enter")
                if not started and "ask codex" in pane:
                    await _type(server, WARM_UP)
                    started = True
                rollouts = list(codex_home.glob("sessions/*/*/*/rollout-*.jsonl"))
                if rollouts and '"task_complete"' in rollouts[0].read_text():
                    break
                await asyncio.sleep(0.5)
            (transcript,) = codex_home.glob("sessions/*/*/*/rollout-*.jsonl")
            thread_id = json.loads(transcript.read_text().splitlines()[0])["payload"]["id"]
            codex = CodexAdapter(home=str(codex_home))
            async with running_daemon(
                isolated, adapter, adapters={"fake": adapter, "codex": codex}
            ) as d:
                sid = "s_codex_prepared"
                d.store.adopt(
                    session_id=sid,
                    agent_type="codex",
                    agent_session_id=thread_id,
                    cwd=str(workdir),
                    transcript_path=str(transcript),
                    last_activity_at=time.time(),
                    discovered_at=time.time(),
                )
                d.live_pids[sid] = pid
                await d.turns.scan(sid, codex, str(transcript), live=True)
                item = await _send_prepared_reply(isolated, "codex", sid, REPLY)
                assert item["sent"] and item["sent"]["how"] == "queued", item

                async def answered() -> None:
                    # No sweep finds this process; scan as a sweep would.
                    while True:
                        text = transcript.read_text()
                        at = text.find(REPLY)
                        if at >= 0 and '"task_complete"' in text[at:]:
                            await d.turns.scan(sid, codex, str(transcript), live=True)
                            return
                        await asyncio.sleep(1)

                await within(TURN_LIMIT, "codex", "the queued reply's turn", answered())
                await _a_human_turn(isolated, d, "codex", sid)


@pytest.mark.real_agent
async def test_a_prepared_reply_never_goes_through_claudes_socket(
    isolated, workdir, reaper, monkeypatch
) -> None:
    """A claude TUI that hage does not drive: claude's cross-session socket shows a message
    as a peer's, not the human's, so the Send is refused `no-channel` (the page copies the
    reply and focuses the pane) and nothing is sent on the socket."""
    import shlex

    from test_extension_daemon import probe

    from hage.extensions.claude import channel as claude_channel

    if shutil.which("claude") is None:
        pytest.skip("claude: not found on PATH")
    monkeypatch.setattr("hage.daemon.SWEEP_INTERVAL", 3600.0)
    sent_on_socket: list[int] = []
    original = claude_channel.ClaudeChannel.send

    async def spy(self, pid, text, key):
        sent_on_socket.append(pid)
        return await original(self, pid, text, key)

    monkeypatch.setattr(claude_channel.ClaudeChannel, "send", spy)
    adapter = ClaudeAdapter()
    sid = str(uuid.uuid4())
    ledger.claim(isolated.ledger, "claude", sid, isolated.home)
    # Only this test's settings: the live hage hook stays out.
    settings = isolated.home / "claude-settings.json"
    settings.write_text("{}")
    command = shlex.join(
        [
            "claude",
            "--setting-sources",
            "project",
            "--settings",
            str(settings),
            "--model",
            "haiku",
            "--session-id",
            sid,
            WARM_UP,
        ]
    )
    probe(isolated)
    _drafter(isolated)
    scan = lambda: discovery.sweep([adapter.process_signature])  # noqa: E731
    try:
        with _kept_on_failure(isolated):
            async with (
                running_daemon(isolated, None, adapters={"claude": adapter}, scan=scan) as d,
                scratch_tui(workdir, reaper, command) as (server, _pid),
            ):

                async def warmed_up() -> None:
                    while True:
                        _trust_the_folder(server)
                        transcript = adapter.transcript_for(sid)
                        if transcript and '"type":"assistant"' in Path(transcript).read_text():
                            return
                        await asyncio.sleep(0.5)

                await within(TURN_LIMIT, "claude", "the first turn", warmed_up())
                await call(isolated, "session.discover")
                row = next(
                    s
                    for s in (await call(isolated, "session.list", {"tempCwd": "show"}))["sessions"]
                    if s["agentSessionId"] == sid
                )
                assert (row["origin"], row["drives"]) == ("foreign", False), row
                assert d._pid_of(row["sessionId"]) is not None
                item = await _send_prepared_reply(isolated, "claude", row["sessionId"], REPLY)
                assert item["refused"]["why"] == "no-channel", item
                assert not item.get("sent"), item
                await asyncio.sleep(5)
                assert sent_on_socket == []
                assert REPLY not in Path(adapter.transcript_for(sid)).read_text()
    finally:
        transcript = adapter.transcript_for(sid)
        if transcript:
            Path(transcript).unlink(missing_ok=True)
        claim = ledger._file(isolated.ledger, "claude", sid)
        if claim is not None:
            claim.unlink(missing_ok=True)


CURSOR_PROMPT = "Run the shell command `echo hage-probe-788`, then reply with the single word DONE."


def _stand_in(requests: list[dict[str, Any]]):
    """A daemon socket that records each hook call and answers the way the daemon does for
    a Cursor standing request, and with no decision otherwise."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        message = json.loads(await reader.readline())
        params = message["params"]
        requests.append(
            {
                "method": message["method"],
                "agent": params.get("agent"),
                "event": params.get("event"),
            }
        )
        standing = message["method"] == "hook.standing" and params.get("agent") == "cursor"
        stdout = {"additional_context": "STANDING-788"} if standing else None
        writer.write(
            json.dumps(
                {"jsonrpc": "2.0", "id": message["id"], "result": {"stdout": stdout}}
            ).encode()
            + b"\n"
        )
        await writer.drain()
        writer.close()

    return handle


@pytest.mark.real_agent
async def test_a_cursor_run_reaches_its_hook_and_claudes_shim_steps_aside(
    monkeypatch, cursor_home
) -> None:
    """cursor-agent runs hage's cursor hook from `~/.cursor/hooks.json` under a scratch HOME,
    while hage's claude entries sit in `~/.claude/settings.json` (a matcher group added so Cursor
    loads it). The standing request and the tool events reach a stand-in daemon as cursor's, and
    no call reaches it as claude's, since claude's shim steps aside for a Cursor payload (#792).
    The live hook files are never read: the run's HOME is the scratch one."""
    from hage.extensions.claude import hook as claude_hook
    from hage.extensions.cursor import hook as cursor_hook

    binary = os.environ.get("HAGE_CURSOR", "cursor-agent")
    if shutil.which(binary) is None:
        pytest.skip(f"cursor: {binary} not found on PATH (set HAGE_CURSOR)")
    home = Path(tempfile.mkdtemp(prefix="hage-h-", dir="/tmp"))
    project = Path(tempfile.mkdtemp(prefix="hage-ra-", dir="/tmp"))
    socket_path = home / "d.sock"
    requests: list[dict[str, Any]] = []
    server = await asyncio.start_unix_server(_stand_in(requests), str(socket_path))
    proc = None
    try:
        monkeypatch.delenv(cursor_hook.HOOKS_ENV, raising=False)
        monkeypatch.delenv(claude_hook.SETTINGS_ENV, raising=False)
        cursor_hook.CursorHook().install(home, socket_path)
        claude_hook.install(home, socket_path)
        claude_file = cursor_home / ".claude" / "settings.json"
        claude = json.loads(claude_file.read_text())
        claude["hooks"]["SessionStart"].insert(0, {"matcher": "*", "hooks": []})
        claude_file.write_text(json.dumps(claude))
        proc = await asyncio.create_subprocess_exec(
            binary,
            "-p",
            "--trust",
            "--force",
            "--workspace",
            str(project),
            "--output-format",
            "text",
            "--model",
            CURSOR_TEST_MODEL,
            CURSOR_PROMPT,
            cwd=str(project),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await within(TURN_LIMIT, binary, "the turn", proc.communicate())
        assert proc.returncode == 0, err.decode()
        assert "DONE" in out.decode(), out.decode()
        seen = {(r["method"], r["agent"], r["event"]) for r in requests}
        assert ("hook.standing", "cursor", "sessionStart") in seen, requests
        assert any(m == "hook.permission" and a == "cursor" for m, a, _ in seen), requests
        assert [r for r in requests if r["agent"] == "claude"] == [], requests
    finally:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        server.close()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(project, ignore_errors=True)


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_cursor_session_is_created_gated_and_resumed_in_a_new_process(
    isolated, workdir
) -> None:
    """A session hage creates over `cursor-agent acp`: the gate's ask is Allow or Deny only, its
    answer runs the shell call, and a new process loads the same chat (#789)."""
    from hage.extensions.cursor.adapter import CursorAdapter

    def adapter() -> CursorAdapter:
        built = CursorAdapter()
        built.hage_home = isolated.home
        return built

    asks: list[list[str]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        asks.append([o["optionId"] for o in options])
        return "allow-once"

    frames: list[dict[str, Any]] = []
    session = await adapter().create_session(
        cwd=str(workdir),
        mode="default",
        config={"model": CURSOR_TEST_MODEL},
        on_update=frames.append,
        on_permission=gate,
        hage_session_id="cursor-real",
    )
    try:
        stop = await within(
            TURN_LIMIT,
            "cursor-agent",
            "one prompt turn",
            session.prompt("Run the shell command `touch cursor-probe.txt`, then reply DONE."),
        )
        assert stop == "end_turn"
        assert (workdir / "cursor-probe.txt").exists()
        assert asks and asks[0] == ["allow-once", "reject-once"]
        chat_id = session.agent_session_id
    finally:
        await session.stop()

    resumed = await adapter().resume_session(
        agent_session_id=chat_id,
        cwd=str(workdir),
        mode="default",
        config={"model": CURSOR_TEST_MODEL},
        on_update=frames.append,
        on_permission=gate,
        hage_session_id="cursor-real",
    )
    try:
        stop = await within(
            TURN_LIMIT,
            "cursor-agent",
            "one prompt turn after a resume",
            resumed.prompt("Reply with the single word PONG."),
        )
        assert stop == "end_turn"
    finally:
        await resumed.stop()


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_cursor_plan_is_a_question_and_its_approval_is_accepted(
    isolated, workdir, cursor_home
) -> None:
    """A plan made in plan mode reaches hage as a Question ask (`cursor/create_plan`, #808). An
    approve is accepted, and the turn ends; a reject reaches the model as not approved. The plan
    file is written under the scratch HOME, and the live `~/.cursor/plans` is not changed (#863)."""
    from hage.adapters.base import Choice
    from hage.extensions.cursor.adapter import CursorAdapter

    live_plans = Path(pwd.getpwuid(os.getuid()).pw_dir, ".cursor", "plans")
    live_before = sorted(live_plans.iterdir()) if live_plans.is_dir() else []
    built = CursorAdapter()
    built.hage_home = isolated.home
    asks: list[dict[str, Any]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> Choice:
        asks.append({"options": [o["kind"] for o in options], "title": tool_call["title"]})
        return Choice("answer", {"Approve this plan?": "Approve"})

    session = await built.create_session(
        cwd=str(workdir),
        mode="plan",
        config={"model": CURSOR_TEST_MODEL},
        on_update=lambda frame: None,
        on_permission=gate,
        hage_session_id="cursor-plan-real",
    )
    try:
        stop = await within(
            TURN_LIMIT,
            "cursor-agent",
            "one plan turn",
            session.prompt(
                "Plan creating plan-probe.txt with the word ok. Only plan it: call the plan tool."
            ),
        )
        assert stop == "end_turn"
        assert asks and asks[0]["options"] == ["answer", "reject_once"]
        assert asks[0]["title"].startswith("Plan: ")
        assert list((cursor_home / ".cursor" / "plans").glob("*.plan.md")), cursor_home
        live_after = sorted(live_plans.iterdir()) if live_plans.is_dir() else []
        assert live_after == live_before, live_after
    finally:
        await session.stop()


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_cursor_shell_ask_denied_is_not_run(isolated, workdir) -> None:
    """A gated cursor-agent asks before a shell call; a deny is sent back and the call does not run."""
    from hage.extensions.cursor.adapter import CursorAdapter

    built = CursorAdapter()
    built.hage_home = isolated.home
    asks: list[list[str]] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        asks.append([o["optionId"] for o in options])
        return "reject-once"

    session = await built.create_session(
        cwd=str(workdir),
        mode="default",
        config={"model": CURSOR_TEST_MODEL},
        on_update=lambda frame: None,
        on_permission=gate,
        hage_session_id="cursor-deny-real",
    )
    try:
        stop = await within(
            TURN_LIMIT,
            "cursor-agent",
            "one denied shell turn",
            session.prompt("Run the shell command `touch cursor-denied.txt`, then reply DONE."),
        )
        assert stop == "end_turn"
        assert asks and asks[0] == ["allow-once", "reject-once"]
        assert not (workdir / "cursor-denied.txt").exists()
    finally:
        await session.stop()


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_created_cursor_chat_reads_its_turns_from_its_store_and_after_a_resume(
    isolated, workdir, cursor_home
) -> None:
    """A chat hage creates over ACP keeps its turns in its store (#860, #861, #866). Its turn ends
    at the ACP turn's end, and a read after a resume gives the turn the resume added. The run's
    HOME is the scratch `cursor_home`; compaction is not measured here (a gap, #867)."""
    from hage.extensions.cursor import store as cursor_store
    from hage.extensions.cursor.adapter import CursorAdapter
    from hage.turns import PendingEnd, scan_transcript

    def adapter() -> CursorAdapter:
        built = CursorAdapter()
        built.hage_home = isolated.home
        return built

    async def allow(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str:
        return "allow-once"

    ended = PendingEnd(
        reason="completed", stop_reason="end_turn", since=None, started_at=None, ended_at=None
    )
    first = await adapter().create_session(
        cwd=str(workdir),
        mode="default",
        config={"model": CURSOR_TEST_MODEL},
        on_update=lambda frame: None,
        on_permission=allow,
        hage_session_id="cursor-store-real",
    )
    try:
        stop = await within(
            TURN_LIMIT,
            "cursor-agent",
            "one created turn",
            first.prompt("Reply with the single word ALPHA, and nothing else."),
        )
        assert stop == "end_turn"
        chat_id = first.agent_session_id
    finally:
        await first.stop()
    store = adapter().read_path_for(chat_id)
    assert store and Path(store).is_file()
    one = scan_transcript(adapter(), store, None, live=False, pendings=[ended])
    turn = one.changed[-1]
    assert turn["end_reason"] == "completed" and turn["end_offset"] is not None
    assert "ALPHA" in (turn["final_text"] or "")

    replies: list[str] = []

    def collect_reply(frame: dict[str, Any]) -> None:
        update = frame.get("update") or {}
        if update.get("sessionUpdate") == "agent_message_chunk":
            replies[-1] += (update.get("content") or {}).get("text") or ""

    resumed = await adapter().resume_session(
        agent_session_id=chat_id,
        cwd=str(workdir),
        mode="default",
        config={"model": CURSOR_TEST_MODEL},
        on_update=collect_reply,
        on_permission=allow,
        hage_session_id="cursor-store-real",
    )
    try:
        # cursor-agent can end a later turn with thoughts and no reply text, in its ACP stream and
        # its store alike (measured on cursor-agent 2026.12.04 and 2026.12.15, #1069), so the turn is asked again.
        for _ in range(3):
            replies.append("")
            stop = await within(
                TURN_LIMIT,
                "cursor-agent",
                "one turn after a resume",
                resumed.prompt("Reply with the single word BRAVO, and nothing else."),
            )
            assert stop == "end_turn"
            if replies[-1].strip():
                break
    finally:
        await resumed.stop()
    two = scan_transcript(adapter(), store, one.state, live=False, pendings=[ended])
    prompts = [
        u["content"]["text"]
        for u in cursor_store.chat_updates(store, chat_id)
        if u["sessionUpdate"] == "user_message_chunk"
    ]
    assert len(prompts) == 1 + len(replies) and "BRAVO" in prompts[-1]
    newest = [t for t in two.changed if t["start_offset"] > turn["start_offset"]]
    assert [(t["final_text"] or "").strip() for t in newest] == [r.strip() for r in replies]
    assert replies[-1].strip()
    assert newest[-1]["end_reason"] == "completed"


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_cursor_plan_rejected_is_a_question_and_the_turn_ends(
    isolated, workdir, cursor_home
) -> None:
    """A plan rejected at its Question is an answer, not an approval: the turn still ends (#808).
    Its plan file is written under the scratch HOME (#863)."""
    from hage.adapters.base import Choice
    from hage.extensions.cursor.adapter import CursorAdapter

    built = CursorAdapter()
    built.hage_home = isolated.home
    asks: list[str] = []

    async def gate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> Choice:
        asks.append(tool_call["title"])
        return Choice("answer", {"Approve this plan?": "Reject"})

    session = await built.create_session(
        cwd=str(workdir),
        mode="plan",
        config={"model": CURSOR_TEST_MODEL},
        on_update=lambda frame: None,
        on_permission=gate,
        hage_session_id="cursor-plan-reject-real",
    )
    try:
        stop = await within(
            TURN_LIMIT,
            "cursor-agent",
            "one rejected plan turn",
            session.prompt(
                "Plan creating plan-reject.txt with the word ok. Only plan it: call the plan tool."
            ),
        )
        assert stop == "end_turn"
        assert asks and asks[0].startswith("Plan: ")
        assert not (workdir / "plan-reject.txt").exists()
    finally:
        await session.stop()


def _cursor_store_skill_paths(store_db: Path) -> list[str]:
    """The skill files the chat's `agent_skills` block lists, with the `$N` aliases resolved."""
    con = sqlite3.connect(f"file:{store_db}?mode=ro", uri=True)
    try:
        blobs = [data for (data,) in con.execute("select data from blobs")]
    finally:
        con.close()
    paths: list[str] = []
    for data in blobs:
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
        if "<agent_skills>" not in text:
            continue
        text = text.replace("\\n", "\n").replace('\\"', '"')
        aliases = dict(re.findall(r"^\$(\d+) = (.+)$", text, re.MULTILINE))
        for ref in re.findall(r'<agent_skill fullPath="([^"]+)"', text):
            alias = re.match(r"\$(\d+)(/.*)?$", ref)
            paths.append(aliases[alias.group(1)] + (alias.group(2) or "") if alias else ref)
    return paths


def _cursor_store_skills(store_db: Path) -> list[tuple[str, str]]:
    """Each `(path, description)` of the chat's first `agent_skills` block, with the `$N` aliases
    resolved. A skill whose frontmatter does not parse is listed with an empty description."""
    con = sqlite3.connect(f"file:{store_db}?mode=ro", uri=True)
    try:
        blobs = [data for (data,) in con.execute("select data from blobs")]
    finally:
        con.close()
    for data in blobs:
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
        if "<agent_skills>" not in text:
            continue
        text = text.replace("\\n", "\n").replace('\\"', '"')
        aliases = dict(re.findall(r"^\$(\d+) = (.+)$", text, re.MULTILINE))
        entries = []
        for ref, description in re.findall(
            r'<agent_skill fullPath="([^"]+)"(?: />|>(.*?)</agent_skill>)', text, re.DOTALL
        ):
            alias = re.match(r"\$(\d+)(/.*)?$", ref)
            path = aliases[alias.group(1)] + (alias.group(2) or "") if alias else ref
            entries.append((path, description))
        return entries
    return []


# cursor-agent holds a turn until its plugins load. A scratch HOME with only the login waited
# past the turn limit (2026-12-01), so the run starts from copies of the user's CLI state.
CURSOR_STATE = (
    "cli-config.json",
    "agent-cli-state.json",
    "statsig-cache.json",
    "managed",
    "plugins",
)


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_stopped_cursor_session_ends_its_worker_and_what_the_worker_started(
    isolated, workdir, cursor_home, reaper
) -> None:
    """A session created over `cursor-agent acp` with no turn: its worker-server starts a few
    seconds later and starts a language server. After the stop, no process it started is alive
    (#878). The live `~/.cursor` is not used: HOME is the scratch `cursor_home`."""
    from hage.extensions.cursor.adapter import CursorAdapter

    built = CursorAdapter()
    built.hage_home = isolated.home
    session = await within(
        START_LIMIT,
        "cursor-agent",
        "a new session",
        built.create_session(
            cwd=str(workdir),
            mode="auto",
            on_update=lambda _: None,
            hage_session_id="cursor-stop-real",
        ),
    )
    reaper.track_tree(session.pid)
    owned: dict[int, str] = {}
    for _ in range(int(START_LIMIT * 4)):
        owned = {
            pid: cmd
            for pid, cmd in _descendants(session.pid, _process_table()).items()
            if "worker-server" in cmd
        }
        if owned:
            break
        await asyncio.sleep(0.25)
    assert owned, "cursor-agent started no worker-server in its folder"
    table = _process_table()
    tree = set(owned)
    for worker in owned:
        tree |= set(_descendants(worker, table))
    await session.stop()
    for _ in range(int(EXIT_LIMIT * 4)):
        table = _process_table()
        if not tree & set(table):
            break
        await asyncio.sleep(0.25)
    assert not tree & set(_process_table())


@pytest.mark.real_agent
@pytest.mark.skipif(shutil.which("cursor-agent") is None, reason="cursor-agent is not installed")
async def test_a_cursor_worker_whose_acp_died_without_a_stop_is_ended_by_a_sweep(
    isolated, workdir, cursor_home, reaper
) -> None:
    """The `acp` is killed with no stop. Its worker-server and what the worker started outlive it
    until a sweep ends them (#888). The live `~/.cursor` is not used: HOME is `cursor_home`."""
    from hage.extensions.cursor.adapter import CursorAdapter

    built = CursorAdapter()
    built.hage_home = isolated.home
    session = await within(
        START_LIMIT,
        "cursor-agent",
        "a new session",
        built.create_session(
            cwd=str(workdir),
            mode="auto",
            on_update=lambda _: None,
            hage_session_id="cursor-sweep-real",
        ),
    )
    reaper.track_tree(session.pid)
    tree: set[int] = set()
    for _ in range(int(START_LIMIT * 4)):
        table = _process_table()
        workers = [
            pid for pid, cmd in _descendants(session.pid, table).items() if "worker-server" in cmd
        ]
        if workers:
            tree = set(workers)
            for worker in workers:
                tree |= set(_descendants(worker, table))
            break
        await asyncio.sleep(0.25)
    assert tree, "cursor-agent started no worker-server in its folder"

    os.kill(session.pid, signal.SIGKILL)
    for _ in range(int(EXIT_LIMIT * 4)):
        if session.pid not in _process_table():
            break
        await asyncio.sleep(0.25)
    assert tree & set(_process_table()), "the worker outlives its acp until a sweep"

    await built.sweep_processes()
    for _ in range(int(EXIT_LIMIT * 4)):
        if not tree & set(_process_table()):
            break
        await asyncio.sleep(0.25)
    assert not tree & set(_process_table())
    await session.stop()


def _seed_cursor_state(home: Path) -> None:
    live = Path(os.path.expanduser("~/.cursor"))
    (home / ".cursor").mkdir()
    for name in CURSOR_STATE:
        source = live / name
        if source.is_dir():
            shutil.copytree(source, home / ".cursor" / name)
        elif source.is_file():
            shutil.copy2(source, home / ".cursor" / name)


@pytest.fixture
def cursor_home(monkeypatch) -> Iterator[Path]:
    """A scratch HOME for cursor-agent. cursor-agent reads and writes under HOME: a plan goes to
    `~/.cursor/plans` whatever `CURSOR_CONFIG_DIR` says (measured 2026-12-03), and it reads
    `~/.cursor/hooks.json` and `~/.claude/settings.json`. The Keychains link keeps the sign-in;
    the CLI state is a read-only copy of the user's. The first run syncs cursor's plugin repo over
    ssh, which has no keys here, so the scratch gitconfig makes that fetch go over https."""
    home = Path(tempfile.mkdtemp(prefix="hage-h-", dir="/tmp"))
    (home / "Library").mkdir()
    (home / "Library" / "Keychains").symlink_to(Path(os.path.expanduser("~/Library/Keychains")))
    (home / ".gitconfig").write_text('[url "https://github.com/"]\n\tinsteadOf = git@github.com:\n')
    _seed_cursor_state(home)
    monkeypatch.setenv("HOME", str(home))
    yield home
    shutil.rmtree(home, ignore_errors=True)


@pytest.mark.real_agent
async def test_a_new_cursor_chat_lists_the_hage_skill_once_from_the_cursor_root(
    monkeypatch, cursor_home
) -> None:
    """With hage's skill in the claude root and the cursor root, a new cursor-agent chat lists
    `hage` once, and the entry is the `~/.cursor` file (#817). The chat's store is the ground
    truth: the block cursor sends the model. The run's HOME is the scratch `cursor_home`. The
    live `~/.cursor`, `~/.claude` and `~/.hage` are never written."""
    from hage.extensions.claude import hook as claude_hook
    from hage.extensions.cursor import hook as cursor_hook

    binary = os.environ.get("HAGE_CURSOR", "cursor-agent")
    if shutil.which(binary) is None:
        pytest.skip(f"cursor: {binary} not found on PATH (set HAGE_CURSOR)")
    home = cursor_home
    project = Path(tempfile.mkdtemp(prefix="hage-ra-", dir="/tmp"))
    procs: list[asyncio.subprocess.Process] = []
    try:
        monkeypatch.setenv(cursor_hook.SKILL.root_env, str(home / ".cursor" / "skills"))
        monkeypatch.setenv(claude_hook.SKILL.root_env, str(home / ".claude" / "skills"))
        cursor_file = cursor_hook.SKILL.install(home)
        claude_file = claude_hook.SKILL.install(home)
        assert cursor_file and claude_file

        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("CURSOR_CONFIG_DIR", "CURSOR_DATA_DIR", "XDG_CONFIG_HOME")
        }
        common = {
            "cwd": str(project),
            "env": env,
            "stdin": asyncio.subprocess.DEVNULL,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
        }

        status = await asyncio.create_subprocess_exec(binary, "status", **common)
        procs.append(status)
        out, _ = await within(START_LIMIT, binary, "the sign-in check", status.communicate())
        if status.returncode != 0 or "Logged in" not in out.decode():
            pytest.skip(
                f"cursor: {binary} is not signed in in a scratch HOME ({out.decode().strip()!r});"
                " the Keychains link did not keep the sign-in"
            )

        turn = await asyncio.create_subprocess_exec(
            binary,
            "-p",
            "--trust",
            "--force",
            "--workspace",
            str(project),
            "--output-format",
            "text",
            "--model",
            CURSOR_TEST_MODEL,
            "Reply with the single word DONE.",
            **common,
        )
        procs.append(turn)
        out, err = await within(TURN_LIMIT, binary, "the turn", turn.communicate())
        assert turn.returncode == 0, err.decode()
        assert "DONE" in out.decode(), out.decode()

        stores = sorted((home / ".cursor" / "chats").glob("*/*/store.db"))
        assert len(stores) == 1, stores
        listed = [
            os.path.realpath(p)
            for p in _cursor_store_skill_paths(stores[0])
            if p.endswith("/skills/hage/SKILL.md")
        ]
        assert listed == [os.path.realpath(cursor_file)], listed
    finally:
        for proc in procs:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        shutil.rmtree(project, ignore_errors=True)


def _skill(folder: Path, name: str, description: str, body: str, extra: str = "") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n{extra}---\n\n{body}\n"
    )


def _cursor_skill_fixtures(home: Path, project: Path, token: str) -> Path:
    """The #874 probe skills under a scratch HOME and project; returns the plugin folder. An
    unquoted `: ` in a description is invalid YAML. `hv-dup` is one name in five places. The
    project is a git repository, as in the measurement."""
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    shared = home / "shared-skills" / "hv-linked"
    _skill(
        shared,
        "hv-linked",
        "Gives the hv linked answer. Use when asked for the hv linked answer.",
        "# hv-linked\n\nThe answer is the text of the file `reference.txt` in this skill's folder,"
        " next to this SKILL.md. Read that file and reply with its text only.",
    )
    (shared / "reference.txt").write_text(f"HV-LINKED-{token}\n")
    for root in (home / ".cursor" / "skills", home / ".claude" / "skills"):
        root.mkdir(parents=True, exist_ok=True)
        (root / "hv-linked").symlink_to(shared, target_is_directory=True)

    plugin = home / ".claude" / "plugins" / "cache" / "hvmarket" / "hvplug" / "1.0.0"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "hvplug", "version": "1.0.0", "description": "hage #874 probe plugin"})
    )
    _skill(
        plugin / "skills" / "hv-plugin-ok",
        "hv-plugin-ok",
        "Gives the hv plugin answer. Use when asked for the hv plugin answer.",
        f"# hv-plugin-ok\n\nReply with HV-PLUGIN-{token} and nothing else.",
    )
    _skill(
        plugin / "skills" / "hv-plugin-bad",
        "hv-plugin-bad",
        "Plugin probe: this unquoted colon breaks YAML",
        "# hv-plugin-bad\n\nReply BAD.",
    )
    _skill(plugin / "skills" / "hv-dup", "hv-dup", "hv-dup copy in the plugin", "Reply DUP-PLUGIN.")
    record = {
        "scope": "user",
        "installPath": str(plugin),
        "version": "1.0.0",
        "installedAt": "2026-12-05T00:00:00.000Z",
        "lastUpdated": "2026-12-05T00:00:00.000Z",
    }
    (home / ".claude" / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"version": 2, "plugins": {"hvplug@hvmarket": [record]}})
    )
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"hvplug@hvmarket": True}})
    )

    _skill(
        home / ".cursor" / "skills" / "hv-bad",
        "hv-bad",
        "Standalone probe: this unquoted colon breaks YAML",
        "# hv-bad\n\nReply BAD.",
    )
    _skill(
        home / ".claude" / "skills" / "hv-bad-claude",
        "hv-bad-claude",
        "Claude-root probe: this unquoted colon breaks YAML",
        "# hv-bad-claude\n\nReply BAD.",
    )
    for where, root in (
        ("cursor-user", home / ".cursor" / "skills"),
        ("claude-user", home / ".claude" / "skills"),
        ("project-cursor", project / ".cursor" / "skills"),
        ("project-agents", project / ".agents" / "skills"),
    ):
        _skill(root / "hv-dup", "hv-dup", f"hv-dup copy in {where}", f"Reply DUP-{where.upper()}.")

    script = home / ".cursor" / "skills" / "hv-script"
    _skill(
        script,
        "hv-script",
        "Gives the hv service token. Use when asked for the hv service token.",
        "# hv-script\n\nRun `python3 scripts/token.py` from this skill's folder (the folder of"
        " this SKILL.md; give python3 the script's full path). It reads the service and prints"
        " the token. Reply with the line it prints.",
    )
    (script / "scripts").mkdir()
    (script / "scripts" / "token.py").write_text(
        "import json, pathlib\n"
        "service = pathlib.Path(__file__).resolve().parent.parent / 'service' / 'answer.json'\n"
        "print('HV-SCRIPT-' + json.loads(service.read_text())['token'])\n"
    )
    (script / "service").mkdir()
    (script / "service" / "answer.json").write_text(json.dumps({"token": token}))
    missing = home / ".cursor" / "skills" / "hv-script-dep"
    _skill(
        missing,
        "hv-script-dep",
        "Gives the hv dependency token. Use when asked for the hv dependency token.",
        "# hv-script-dep\n\nRun `python3 scripts/token.py` from this skill's folder (give"
        " python3 the script's full path). Reply with the line it prints.",
    )
    (missing / "scripts").mkdir()
    (missing / "scripts" / "token.py").write_text(
        "import hv_absent_module_874\nprint(hv_absent_module_874.TOKEN)\n"
    )
    return plugin


def _named(entries: list[tuple[str, str]], name: str) -> list[tuple[str, str]]:
    return [(path, text) for path, text in entries if Path(path).parent.name == name]


def _cursor_usage_limit(text: str) -> None:
    if "usage limit" in text or "Upgrade your plan" in text:
        pytest.skip(f"cursor: the account is out of model use ({text.strip()[:160]!r})")


@pytest.mark.real_agent
async def test_a_new_cursor_print_chat_lists_linked_plugin_duplicate_and_broken_skills(
    monkeypatch, cursor_home
) -> None:
    """The skill list a new `cursor-agent -p` chat sends its model (#874), from the chat's store.
    A folder linked into `~/.cursor/skills` and `~/.claude/skills` is one entry, at the cursor
    link's path. An enabled Claude plugin's skill is listed, and its skill with invalid YAML is
    left out with no entry. A standalone skill with invalid YAML is listed with no description.
    Of five copies of one name, the `~/.cursor`, project `.cursor` and plugin copies are listed.
    Measured on cursor-agent 2026.12.04-3564be9, 2026-12-05.
    Passed on cursor-agent 2026.12.15-99da7c2, 2026-12-22."""
    binary = os.environ.get("HAGE_CURSOR", "cursor-agent")
    if shutil.which(binary) is None:
        pytest.skip(f"cursor: {binary} not found on PATH (set HAGE_CURSOR)")
    home = cursor_home
    project = Path(tempfile.mkdtemp(prefix="hage-ra-", dir="/tmp"))
    plugin = _cursor_skill_fixtures(home, project, uuid.uuid4().hex[:8])
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("CURSOR_CONFIG_DIR", "CURSOR_DATA_DIR", "XDG_CONFIG_HOME")
    }
    turn = None
    try:
        turn = await asyncio.create_subprocess_exec(
            binary,
            "-p",
            "--trust",
            "--force",
            "--workspace",
            str(project),
            "--output-format",
            "text",
            "--model",
            CURSOR_TEST_MODEL,
            "Reply with the single word DONE.",
            cwd=str(project),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await within(TURN_LIMIT, binary, "the turn", turn.communicate())
        _cursor_usage_limit(err.decode() + out.decode())
        assert turn.returncode == 0, err.decode()

        stores = sorted((home / ".cursor" / "chats").glob("*/*/store.db"))
        assert len(stores) == 1, stores
        entries = _cursor_store_skills(stores[0])
        real = os.path.realpath

        linked = _named(entries, "hv-linked")
        assert len(linked) == 1, linked
        assert real(Path(linked[0][0]).parent.parent) == real(home / ".cursor" / "skills")

        assert [real(p) for p, _ in _named(entries, "hv-plugin-ok")] == [
            real(plugin / "skills" / "hv-plugin-ok" / "SKILL.md")
        ]
        assert _named(entries, "hv-plugin-bad") == []
        assert [text for _, text in _named(entries, "hv-bad")] == [""]
        assert [text for _, text in _named(entries, "hv-bad-claude")] == [""]

        assert sorted(text for _, text in _named(entries, "hv-dup")) == [
            "hv-dup copy in cursor-user",
            "hv-dup copy in project-cursor",
            "hv-dup copy in the plugin",
        ]
    finally:
        if turn is not None and turn.returncode is None:
            turn.kill()
            await turn.wait()
        shutil.rmtree(project, ignore_errors=True)


@pytest.mark.real_agent
async def test_a_driven_cursor_chat_runs_a_script_skill_and_reads_a_linked_skills_file(
    isolated, workdir, cursor_home
) -> None:
    """A chat hage creates over `cursor-agent acp` (#874). Its commands list the user skills
    once and leave out the plugin's and the ones with invalid YAML; the skill list the model gets
    has no plugin skill either. The model runs a script-backed skill (the script reads a local
    stand-in for a service), `/hv-linked` reads the file next to a linked SKILL.md, and a script
    whose module is not installed brings its ModuleNotFoundError back to the model.
    The command list comes after `session/new` answers, so the test waits for it.
    Measured on cursor-agent 2026.12.04-3564be9, 2026-12-05.
    Passed on cursor-agent 2026.12.15-99da7c2, 2026-12-22."""
    from hage.extensions.cursor.adapter import CursorAdapter

    token = uuid.uuid4().hex[:8]
    _cursor_skill_fixtures(cursor_home, workdir, token)
    built = CursorAdapter()
    built.hage_home = isolated.home
    frames: list[dict[str, Any]] = []
    session = await built.create_session(
        cwd=str(workdir),
        mode="auto",
        config={"model": CURSOR_TEST_MODEL},
        on_update=frames.append,
        hage_session_id="cursor-skills-real",
    )

    def updates(kind: str) -> list[dict[str, Any]]:
        return [
            (f.get("update") or {})
            for f in frames
            if (f.get("update") or {}).get("sessionUpdate") == kind
        ]

    async def turn(text: str) -> str:
        start = len(frames)
        stop = await within(TURN_LIMIT, "cursor-agent", text, session.prompt(text))
        said = "".join(
            (f["update"].get("content") or {}).get("text", "")
            for f in frames[start:]
            if (f.get("update") or {}).get("sessionUpdate") == "agent_message_chunk"
        )
        _cursor_usage_limit(said)
        assert stop == "end_turn", said
        return said

    async def listed() -> list[dict[str, Any]]:
        while not (found := updates("available_commands_update")):
            await asyncio.sleep(0.2)
        return found

    try:
        commands = await within(30, "cursor-agent", "the command list", listed())
        names = [c["name"] for c in commands[-1]["availableCommands"]]
        assert names.count("hv-dup") == 1, names
        assert {"hv-linked", "hv-script", "hv-script-dep"} <= set(names), names
        assert not {"hv-plugin-ok", "hv-plugin-bad", "hv-bad", "hv-bad-claude"} & set(names)

        said = await turn("What is the hv service token? Reply with the token line only.")
        assert f"HV-SCRIPT-{token}" in said, said
        runs = [u for u in updates("tool_call") if u.get("kind") == "execute"]
        assert any("hv-script/scripts/token.py" in json.dumps(u) for u in runs), runs

        said = await turn("/hv-linked")
        assert f"HV-LINKED-{token}" in said, said

        said = await turn(
            "What is the hv dependency token? Reply with the token, or with the exact error"
            " if there is none."
        )
        ended = [u.get("rawOutput") or {} for u in updates("tool_call_update")]
        assert any(
            o.get("exitCode") == 1 and "hv_absent_module_874" in o.get("stderr", "") for o in ended
        ), ended
        assert "hv_absent_module_874" in said or "ModuleNotFoundError" in said, said

        store = Path(built.acp_sessions) / session.agent_session_id / "store.db"
        listed = _cursor_store_skills(store)
        assert _named(listed, "hv-script"), listed
        assert not [p for p, _ in listed if "/plugins/cache/hvmarket/" in p], listed
    finally:
        await session.stop()


@pytest.mark.real_agent
async def test_a_driven_cursor_chat_with_no_model_shows_a_plan_refusal_as_an_error(
    isolated, workdir, cursor_home
) -> None:
    """A chat hage creates with no model starts on cursor-agent's own default. On an account
    whose plan cannot use it, the turn's reply is "Upgrade your plan to continue" with `end_turn`
    (#877): hage ends the turn as an error with that text, and no reply shows it. An account that
    answers normally skips, as does a usage-limit reply. Measured on cursor-agent
    2026.12.04-3564be9, 2026-12-06."""
    from hage.extensions.cursor.adapter import CursorAdapter

    built = CursorAdapter()
    built.hage_home = isolated.home
    frames: list[dict[str, Any]] = []
    session = await built.create_session(
        cwd=str(workdir),
        mode="auto",
        config={},
        on_update=frames.append,
        hage_session_id="cursor-no-model-real",
    )
    try:
        try:
            stop = await within(TURN_LIMIT, "cursor-agent", "OK", session.prompt("Reply OK."))
        except OperationUnavailable as exc:
            if "usage limit" in str(exc):
                pytest.skip(f"cursor: the account is out of model use ({str(exc)[:160]!r})")
            assert "Upgrade your plan to continue" in str(exc), str(exc)
            shown = [
                (f["update"].get("content") or {}).get("text", "")
                for f in frames
                if (f.get("update") or {}).get("sessionUpdate") == "agent_message_chunk"
            ]
            assert not any("Upgrade your plan" in text for text in shown), shown
            return
        shown = " ".join(
            (f["update"].get("content") or {}).get("text", "")
            for f in frames
            if (f.get("update") or {}).get("sessionUpdate") == "agent_message_chunk"
        )
        assert "Upgrade your plan" not in shown, shown
        pytest.skip(f"cursor: the default model answered ({stop}); no plan refusal to check")
    finally:
        await session.stop()


@pytest.mark.real_agent
async def test_a_cursor_chat_moved_to_a_pane_resumes_the_same_chat_after_sigterm(
    workdir, reaper, monkeypatch, cursor_home
) -> None:
    """A cursor-agent TUI in a scratch tmux pane writes a chat. Move to Herdr's argv, from the
    terminal's own argv, resumes that chat in a second pane, and SIGTERM ends the first TUI.
    No Herdr here: the bridge is not run (#816). The run's HOME is the scratch `cursor_home`:
    under the live HOME the TUI reads the user's hooks and writes the live `~/.cursor` (#780)."""
    from hage.extensions.cursor.adapter import CursorAdapter

    if shutil.which("cursor-agent") is None or shutil.which("tmux") is None:
        pytest.skip("cursor-agent or tmux: not found")
    adapter = CursorAdapter()
    first, second = (f"hage816-{uuid.uuid4().hex[:8]}" for _ in range(2))
    argv = ["cursor-agent", "--trust", "--force", "--model", CURSOR_TEST_MODEL]
    _tmux(first, "new-session", "-d", "-x", "200", "-y", "50", "-c", str(workdir), shlex.join(argv))
    pid = int(_tmux(first, "display-message", "-p", "#{pane_pid}").strip())
    reaper.track_tree(pid)
    await _until_on_screen(first, "run everything", "the first TUI's start")
    _tmux(
        first,
        "send-keys",
        "-l",
        "Reply with exactly the word formed by joining 'zeb' and 'ra', and nothing else",
    )
    await asyncio.sleep(2)
    _tmux(first, "send-keys", "Enter")
    await _until_on_screen(first, "zebra", "the first TUI's reply")
    (chat,) = [found.agent_session_id for found in adapter.enumerate_sessions(None)]

    mode = adapter.terminal_mode(argv)
    os.kill(pid, signal.SIGTERM)
    await _until_gone(pid, "the first TUI after SIGTERM")

    start = adapter.pane_start(mode=mode, prompt=None, resume=chat)
    assert start.agent_session_id == chat
    _tmux(
        second,
        "new-session",
        "-d",
        "-x",
        "200",
        "-y",
        "50",
        "-c",
        str(workdir),
        shlex.join(start.argv),
    )
    second_pid = int(_tmux(second, "display-message", "-p", "#{pane_pid}").strip())
    reaper.track_tree(second_pid)
    await _until_on_screen(second, "zebra", "the resumed pane's earlier turn")
    assert [found.agent_session_id for found in adapter.enumerate_sessions(None)] == [chat]
    os.kill(second_pid, signal.SIGTERM)
    await _until_gone(second_pid, "the resumed TUI after SIGTERM")


async def _until_on_screen(server: str, word: str, what: str) -> None:
    deadline = time.monotonic() + TURN_LIMIT
    while time.monotonic() < deadline:
        if word in _tmux(server, "capture-pane", "-p").lower():
            return
        await asyncio.sleep(1)
    raise AssertionError(f"cursor-agent: {what} did not show {word!r} in {TURN_LIMIT:g} s")


async def _until_gone(pid: int, what: str) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.2)
    raise AssertionError(f"cursor-agent: {what} did not exit in 30 s")

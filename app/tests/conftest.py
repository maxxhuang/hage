from __future__ import annotations

import asyncio
import contextlib
import fcntl
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
import tested_with
import tested_with_plugin
from opencode_rig import Rig, make_rig
from tested_with import every_adapter

from hage.adapters import elicitation
from hage.adapters.base import (
    AgentAdapter,
    AskSurface,
    Capabilities,
    Cursor,
    Discovered,
    ForkSource,
    Gate,
    OperationUnavailable,
    Origin,
    PaneStart,
    ProcessHandle,
    ProcessSignature,
    ReadResult,
    UpdateSink,
    config_flags,
    read_only,
)
from hage.adapters.transcripts import read_records
from hage.agent_api import process_table
from hage.client import AUTOSTART_ENV, SUPERVISOR_ENV
from hage.daemon import Daemon
from hage.discovery import stop_process
from hage.extension_host import BUILTINS
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.claude.transcripts import claude_updates
from hage.paths import Paths
from hage.store import Store

REAL_AGENTS_ENV = "HAGE_REAL_AGENTS"
ASK_LIFECYCLE_ENV = "HAGE_ASK_LIFECYCLE"
REAL_LAUNCHD_ENV = "HAGE_REAL_LAUNCHD"
OPT_IN = {
    "real_agent": REAL_AGENTS_ENV,
    "ask_lifecycle": ASK_LIFECYCLE_ENV,
    "real_launchd": REAL_LAUNCHD_ENV,
}

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
CONCERN_SCRIPTS = (
    "concern_diff.py",
    "concern_lint.py",
    "concerns.py",
    "doc_map.py",
    "headed_list.py",
)


def load_script(name: str):
    """A module from scripts/, loaded once. Its folder is on sys.path only while it loads."""
    if name in sys.modules:
        return sys.modules[name]
    folder = str(SCRIPTS)
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    added = folder not in sys.path
    if added:
        sys.path.insert(0, folder)
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    finally:
        if added:
            sys.path.remove(folder)
    return module


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


def commit(repo: Path, files: dict[str, str], message: str = "change") -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    identity = ("-c", "user.name=test", "-c", "user.email=test@example.com")
    git(repo, *identity, "commit", "-q", "--no-verify", "-m", message)


def make_repo(root: Path, files: dict[str, str], branch: str = "main") -> Path:
    """A git repo whose one commit holds files, on branch."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", branch)
    commit(root, files, "init")
    return root


def script_files() -> dict[str, str]:
    """The concern scripts, the concern list and the doc map, to commit into a scratch repo."""
    files = {f"scripts/{name}": (SCRIPTS / name).read_text() for name in CONCERN_SCRIPTS}
    for doc in ("docs/agents/cross-cutting-concerns.md", "docs/agents/doc-map.md"):
        files[doc] = (SCRIPTS.parent / doc).read_text()
    return files


def run_script(repo: Path, name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repo / name), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def pytest_collection_modifyitems(config, items):
    """Real-agent tests spawn real agents, which cost time and model usage. The default
    run never selects them."""
    for marker, env in OPT_IN.items():
        if os.environ.get(env) == "1" or marker in (config.option.markexpr or ""):
            continue
        real = [item for item in items if item.get_closest_marker(marker)]
        if real:
            config.hook.pytest_deselected(items=real)
            items[:] = [item for item in items if not item.get_closest_marker(marker)]


# -- the tested-with hooks (tests/tested_with_plugin.py) ------------------------


def pytest_configure(config):
    config.pluginmanager.register(tested_with_plugin, "tested-with-hooks")


# -- the ask-lifecycle results file (tests/ask_lifecycle.py) -------------------


def builtin(id_: str) -> Any:
    """A built-in extension's daemon half, imported apart from any daemon's copy."""
    spec = importlib.util.spec_from_file_location(f"{id_}_under_test", BUILTINS / id_ / "daemon.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def agents_present(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give every built-in agent a data folder under `root`: doctor then reports each missing
    binary, not "not installed" (#672). Returns the user's HOME."""
    user = root / "agents-home"
    for folder in (
        ".claude/projects",
        ".omp/agent/sessions",
        ".pi/agent/sessions",
        ".gemini/antigravity-cli",
    ):
        (user / folder).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(user))
    (root / "codex" / "sessions").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CODEX_HOME", str(root / "codex"))
    (root / "cursor" / "projects").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CURSOR_DATA_DIR", str(root / "cursor"))
    (root / "opencode.db").touch()
    monkeypatch.setenv("OPENCODE_DB", str(root / "opencode.db"))
    return user


@pytest.fixture
def present_agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return agents_present(tmp_path / "present", monkeypatch)


@pytest.fixture
def record(request) -> dict[str, Any]:
    """What an ask-lifecycle test saw, for the results file: `ask`, `delay`, `notes`."""
    request.node.ask_record = {"notes": []}
    return request.node.ask_record


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not item.get_closest_marker("ask_lifecycle"):
        return
    if report.when == "call" or (report.when == "setup" and not report.passed):
        from ask_lifecycle import RESULTS

        row = {
            "id": (
                item.callspec.id
                if hasattr(item, "callspec")
                else item.name.removeprefix("test_").replace("_", "-")
            ),
            **getattr(item, "ask_record", {}),
        }
        if hasattr(report, "wasxfail"):
            row["verdict"] = "FAIL (known)" if report.skipped else "XPASS"
            row["reason"] = report.wasxfail
        elif report.skipped:
            row["verdict"] = "NOT RUN"
            row["reason"] = str(report.longrepr[2]) if isinstance(report.longrepr, tuple) else ""
        else:
            row["verdict"] = "PASS" if report.passed else "FAIL"
            if report.failed:
                row["reason"] = str(report.longrepr).strip().splitlines()[-1][:300]
                item.ask_failed = True
                row["kept"] = getattr(item, "ask_kept", None)
        RESULTS.append(row)


def pytest_sessionfinish(session, exitstatus):
    import sys

    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    for line in tested_with.finish(session.config, exitstatus, every_adapter):
        if reporter is not None:
            reporter.write_line(line)
    module = sys.modules.get("ask_lifecycle")
    if module is None or not module.RESULTS:
        return
    forgotten = asyncio.run(module.forget_in_live_daemon())
    path = module.results_path()
    isolation = module.isolation_summary()
    module.write_results(path, module.RESULTS, module.agent_versions(), isolation)
    if reporter is not None:
        if isolation:
            reporter.write_line(isolation)
        reporter.write_line(f"ask-lifecycle results: {path}")
        if forgotten:
            reporter.write_line(f"forgotten in the live daemon: {', '.join(forgotten)}")


# -- the ask-lifecycle agents' home (tests/ask_lifecycle_home.py) ---------------


@pytest.fixture(autouse=True)
def ask_lifecycle_agent_home(request):
    """An ask-lifecycle test runs its agent under the scratch home when that agent is signed in
    there. The claim ledger is computed from the real HOME, so the `paths` fixture is set up first."""
    if not request.node.get_closest_marker("ask_lifecycle"):
        yield
        return
    from ask_lifecycle import agent_home, agent_of

    agent = agent_of(request.node)
    if agent is not None and "paths" in request.fixturenames:
        request.getfixturevalue("paths")
    with agent_home(agent):
        yield


class FakeAgentSession:
    """A stand-in agent. Its existence is what makes the adapter seam real."""

    def __init__(
        self, agent_session_id: str, caps: Capabilities, on_update: UpdateSink, on_permission=None
    ) -> None:
        self._on_permission = on_permission
        self._agent_session_id = agent_session_id
        self._caps = caps
        self._on_update = on_update
        self.stopped = False
        self.cancelled = False
        self.prompts: list[str] = []
        # Futures for turns held open by `hold_turn`, resolved with a stop reason.
        self.held: list[asyncio.Future[str]] = []
        self.mode: str | None = None
        self.config: dict[str, str] = {}
        self.pid: int | None = None
        self.process_started_at: float | None = None

    @property
    def agent_session_id(self) -> str:
        return self._agent_session_id

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    async def prompt(self, text: str) -> str:
        self._caps.require("prompt")
        self.prompts.append(text)
        self._on_update(
            {
                "sessionId": self._agent_session_id,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"echo:{text}"},
                },
            }
        )
        if self.held:
            return await self.held.pop(0)
        return "end_turn"

    def hold_turn(self) -> asyncio.Future[str]:
        """The next prompt stays open until the returned future gets a stop reason."""
        turn: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self.held.append(turn)
        return turn

    def emit(self, update: dict) -> None:
        self._on_update({"sessionId": self._agent_session_id, "update": update})

    async def cancel(self) -> None:
        self._caps.require("cancel")
        self.cancelled = True

    async def set_mode(self, mode: str) -> None:
        self._caps.require("set_mode")
        self.mode = mode

    async def set_config_option(self, key: str, value: str | None) -> None:
        self._caps.require("set_config")
        if value is None:
            self.config.pop(key, None)
        else:
            self.config[key] = value

    async def request_permission(self, tool_call: dict, options: list[dict]) -> dict:
        """Stands in for the agent asking. The fake decides nothing itself."""
        if self._on_permission is None:
            return {"outcome": "denied"}
        option_id = await self._on_permission(tool_call, options)
        if option_id is None:
            return {"outcome": "cancelled"}
        return {"outcome": "selected", "optionId": option_id}

    async def elicit(self, message: str, schema: dict, tool_call_id: str = "form-1") -> dict:
        """Stands in for the agent's form `elicitation/create` (#425), through the same gate
        the real ACP client uses."""
        if self._on_permission is None:
            return {"action": "cancel"}
        reply = await elicitation.ask_form(self._on_permission, message, tool_call_id, schema)
        return reply.model_dump(by_alias=True, exclude_none=True, mode="json")

    async def stop(self) -> None:
        self.stopped = True


class FakeAdapter(AgentAdapter):
    agent_type = "fake"
    hook = None
    send_during_turn = "queue"
    process_signature = ProcessSignature(names=("fake",))
    herdr_join_field = None
    session_env = "FAKE_SESSION_ID"
    standing_route = "system-prompt"

    def question_tool(self, origin: Origin) -> str | None:
        return "fake_ask" if origin == "created" else None

    def resume_argv(self, row: dict) -> list[str] | None:
        return None

    def has_conversation(self, agent_session_id: str, transcript_path: str | None) -> bool:
        return agent_session_id not in self.no_conversation

    default_mode = "bypassPermissions"
    modes = ("bypassPermissions", "default", "plan")

    def terminal_mode(self, argv) -> str | None:
        if self.terminal_says:
            return self.terminal_says
        return next((argv[i + 1] for i, w in enumerate(argv[:-1]) if w == "--mode"), None)

    def pane_start(
        self,
        *,
        mode: str | None,
        prompt: str | None,
        resume: str | None = None,
        read_dirs: Sequence[str] = (),
        config: Mapping[str, str] | None = None,
    ) -> PaneStart | None:
        if not self.pane:
            return None
        mode_given = mode
        mode = mode or self.pane_default or "bypassPermissions"
        self.pane_modes.append(mode_given)
        known = resume or ("pane-1" if self.pane_known_id else None)
        head = (
            ["fake", "--resume", resume]
            if resume
            else ["fake", "--session-id", known]
            if known
            else ["fake"]
        )
        added = [arg for d in read_dirs for arg in ("--add-dir", d)]
        flags = config_flags("fake", config, {"model": ("--model", ""), "effort": ("--effort", "")})
        return PaneStart(
            argv=[*head, "--mode", mode, *added, *flags, *([prompt] if prompt else [])],
            agent_session_id=known,
            mode=mode,
            env=self.pane_env,
        )

    def __init__(self, unavailable: str | None = None, gate: Gate | None = None) -> None:
        self.unavailable = unavailable
        self.created: list[FakeAgentSession] = []
        self.resumed: list[FakeAgentSession] = []
        self._counter = 0
        self._gate = gate or Gate(coverage="full")
        self.processes: dict[int, Discovered] = {}
        self.held: dict[int, list[Discovered]] = {}
        self.on_disk: list[Discovered] = []
        self.records: dict[str, list[dict]] = {}
        self.head_hash = "h0"
        self.activity_at = 1000.0
        self.tail_reads = 0
        self.forks: list[ForkSource] = []
        # The agent session ids with nothing on disk to resume, as a claude session never prompted.
        self.no_conversation: set[str] = set()
        # The directories each create or resume was told to let the agent read.
        self.read_dirs: list[list[str]] = []
        # The standing text each create, fork or resume was given.
        self.standing: list[str] = []
        self.can_fork = True
        # Like omp: a parent that is mid-turn cannot be cut at a complete turn.
        self.refuses_busy = False
        self.pane = True
        # What a pane start with no mode runs in, the env it asks for, and the modes it was given.
        self.pane_default: str | None = None
        self.pane_env: dict[str, str] | None = None
        self.pane_modes: list[str | None] = []
        # A `terminal_mode` that states a mode even for an empty argv.
        self.terminal_says: str | None = None
        # claude chooses its id at start; agy and omp make theirs and hage learns it.
        self.pane_known_id = True
        # The first turn of the next created session stays open until this gets a stop reason.
        self.first_turn: asyncio.Future[str] | None = None
        self.subagent_list: list[dict] | None = []
        self.job_list: list[dict] | None = []
        self.skill_list: list[dict] | None = []
        self.schedule_list: list[dict] | None = []
        self.plan_found: dict | None = None
        # Like claude-agent-acp: the slash commands, sent once the session is set up.
        self.commands: list[dict] | None = None

    def subagents(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict] | None:
        return self.subagent_list

    def background_jobs(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict] | None:
        return self.job_list

    def skills(
        self, transcript_path: str | None, agent_session_id: str | None = None
    ) -> list[dict] | None:
        return self.skill_list

    def schedules(
        self,
        transcript_path: str | None,
        agent_session_id: str | None = None,
        cwd: str | None = None,
    ) -> list[dict] | None:
        return self.schedule_list

    def plan(self, transcript_path: str | None, agent_session_id: str | None = None) -> dict | None:
        return self.plan_found

    @property
    def resume_linger(self) -> float:
        return 0.0

    def gate(self, mode: str | None) -> Gate:
        return self._gate

    ask_surfaces = (AskSurface("A", "created", "the fake's permission reply"),)

    # -- discovery: the fake stands in for a filesystem as well as an agent ----

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        return self.processes.get(handle.pid)

    def recognize_processes(self, handle: ProcessHandle) -> list[Discovered]:
        """Like codex's shared daemon, one process can hold many sessions."""
        if handle.pid in self.held:
            return self.held[handle.pid]
        found = self.processes.get(handle.pid)
        return [found] if found else []

    def enumerate_sessions(self, since: float | None):
        return [d for d in self.on_disk if since is None or d.last_activity_at >= since]

    def read_session(self, path: str, cursor: Cursor | None, budget: int | None = None):
        import time

        records = self.records.get(path, [])
        start = cursor.offset if cursor else 0
        reset = bool(cursor and cursor.head_hash and cursor.head_hash != self.head_hash)
        if reset:
            start = 0
        # As the real reader: whole records, until their JSON reaches the budget.
        end, consumed = start, 0
        while end < len(records) and not (budget and consumed >= budget):
            consumed += len(json.dumps(records[end]))
            end += 1
        return ReadResult(
            updates=records[start:end],
            cursor=Cursor(offset=end, inode=1, size=len(records), head_hash=self.head_hash),
            read_at=time.time(),
            activity_at=self.activity_at,
            reset=reset,
            truncated=end < len(records),
        )

    def read_tail(self, path: str, budget: int | None = None):
        import time

        self.tail_reads += 1
        records = self.records.get(path, [])
        return ReadResult(
            updates=records,
            cursor=Cursor(
                offset=len(records), inode=1, size=len(records), head_hash=self.head_hash
            ),
            read_at=time.time(),
            activity_at=self.activity_at,
        )

    def read_records(self, path: str) -> list[dict]:
        """A real file, in claude's format."""
        return read_records(path, claude_updates)

    @property
    def static_capabilities(self) -> Capabilities:
        return Capabilities(
            create=True,
            prompt=True,
            cancel=True,
            set_mode=True,
            load=True,
            resume=True,
            set_config=True,
            fork=self.can_fork,
        )

    async def fork_session(
        self,
        *,
        parent: ForkSource,
        mode: str | None,
        on_update: UpdateSink,
        config: dict[str, str] | None = None,
        on_permission=None,
        standing: str | None = None,
    ) -> FakeAgentSession:
        if parent.busy and self.refuses_busy:
            raise OperationUnavailable("busy: the parent is mid-turn")
        self._stand(standing)
        self.forks.append(parent)
        session = FakeAgentSession(
            f"fork-of-{parent.agent_session_id}",
            self.session_capabilities("created"),
            on_update,
            on_permission,
        )
        await session.set_mode(mode or "bypassPermissions")
        self.created.append(session)
        return session

    def session_capabilities(self, origin: Origin) -> Capabilities:
        if origin == "foreign":
            return read_only(self.static_capabilities)
        return self.static_capabilities

    async def create_session(
        self,
        *,
        cwd: str,
        mode: str | None,
        on_update: UpdateSink,
        config: dict[str, str] | None = None,
        on_permission=None,
        read_dirs: Sequence[str] = (),
        standing: str | None = None,
    ) -> FakeAgentSession:
        if self.unavailable:
            raise OperationUnavailable(self.unavailable)
        self._stand(standing)
        self.read_dirs.append(list(read_dirs))
        self._counter += 1
        session = FakeAgentSession(
            f"agent-{self._counter}",
            self.session_capabilities("created"),
            on_update,
            on_permission,
        )
        if self.first_turn is not None:
            session.held.append(self.first_turn)
            self.first_turn = None
        await session.set_mode(mode or "bypassPermissions")
        for key, value in (config or {}).items():
            await session.set_config_option(key, value)
        self._send_commands(session)
        self.created.append(session)
        return session

    async def resume_session(
        self,
        *,
        agent_session_id: str,
        cwd: str,
        mode: str | None,
        config: dict[str, str] | None,
        on_update: UpdateSink,
        replay: bool = False,
        not_before: float | None = None,
        on_permission=None,
        read_dirs: Sequence[str] = (),
        standing: str | None = None,
    ) -> FakeAgentSession:
        if self.unavailable:
            raise OperationUnavailable(self.unavailable)
        self._stand(standing)
        self.read_dirs.append(list(read_dirs))
        session = FakeAgentSession(
            agent_session_id, self.session_capabilities("created"), on_update, on_permission
        )
        if replay:
            on_update(
                {
                    "sessionId": agent_session_id,
                    "replay": True,
                    "update": {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": "history"},
                    },
                }
            )
        await session.set_mode(mode or "bypassPermissions")
        for key, value in (config or {}).items():
            await session.set_config_option(key, value)
        self._send_commands(session)
        self.resumed.append(session)
        return session

    def _stand(self, standing: str | None) -> None:
        if standing is not None:
            self.standing.append(standing)

    def _send_commands(self, session: FakeAgentSession) -> None:
        if self.commands is not None:
            session.emit(
                {"sessionUpdate": "available_commands_update", "availableCommands": self.commands}
            )


class LoopingAdapter(FakeAdapter):
    """Like claude-agent-acp: a turn hage did not prompt streams with no prompt and ends at a
    `usage_update` with a cost; a scheduled prompt's record is in the transcript (#300)."""

    scheduled_prompt = staticmethod(ClaudeAdapter.scheduled_prompt)
    unprompted_turn_end = staticmethod(ClaudeAdapter.unprompted_turn_end)

    def __init__(self, transcript: Path | None = None, send_during_turn: str = "queue") -> None:
        super().__init__()
        self.transcript = transcript
        self.send_during_turn = send_during_turn

    def transcript_for(self, agent_session_id: str) -> str | None:
        return str(self.transcript) if self.transcript else None


# Every test works in a real temp folder, which hage hides by default. Tests mark a
# fake root as temporary instead; test_tempcwd.py checks the real roots.
FAKE_TEMP_ROOT = "/hage-fake-tmp"


@pytest.fixture(autouse=True)
def fake_temp_root(request, monkeypatch):
    if request.module.__name__.endswith("test_tempcwd"):
        return
    monkeypatch.setattr("hage.tempcwd.temp_roots", lambda: [Path(FAKE_TEMP_ROOT)])


# claude's ask rules are read from the user's real settings files; a test reads only its own.
@pytest.fixture(autouse=True)
def no_real_claude_rules(tmp_path_factory, monkeypatch):
    from hage.extensions.claude import rules as claude_rules

    monkeypatch.setenv(
        claude_rules.REMOTE_ENV, str(tmp_path_factory.mktemp("claude") / "remote.json")
    )


# agy's policy is read from the user's real files; a test without a real agent gets
# `always-proceed` (hage's offer as before #173) unless it writes its own.
@pytest.fixture(autouse=True)
def agy_policy_files(request, tmp_path_factory, monkeypatch):
    from hage.extensions.agy import policy as agy_policy

    if any(request.node.get_closest_marker(m) for m in OPT_IN):
        return None
    root = tmp_path_factory.mktemp("agy-policy")
    settings = root / "settings.json"
    settings.write_text(json.dumps({agy_policy.KEY: agy_policy.OPEN}))
    monkeypatch.setenv(agy_policy.ADMIN_ENV, str(root / "admin.json"))
    monkeypatch.setenv(agy_policy.SETTINGS_ENV, str(settings))
    return root


# agy's dialog log is found on a real process's fd 1; a test without a real agent has none.
@pytest.fixture(autouse=True)
def no_agy_dialog_log(request, monkeypatch):
    from hage.extensions.agy import dialog as agy_dialog

    if not any(request.node.get_closest_marker(m) for m in OPT_IN):
        monkeypatch.setattr(agy_dialog, "_fd1", lambda pid: None)


# codex's hook tables and its reviewer live in the user's config.toml; a test reads its own.
@pytest.fixture(autouse=True)
def no_real_codex_config(request, tmp_path_factory, monkeypatch):
    from hage.extensions.codex import hook as codex_hook

    if not any(request.node.get_closest_marker(m) for m in OPT_IN):
        monkeypatch.setenv(
            codex_hook.CONFIG_ENV, str(tmp_path_factory.mktemp("codex") / "config.toml")
        )


# `hage hook install` writes claude's settings and agy's hooks.json; a test writes its own.
@pytest.fixture(autouse=True)
def no_real_hook_files(request, tmp_path_factory, monkeypatch):
    from hage.extensions.agy import hook as agy_hook
    from hage.extensions.claude import hook as claude_hook

    if not any(request.node.get_closest_marker(m) for m in OPT_IN):
        root = tmp_path_factory.mktemp("hook-files")
        monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(root / "claude-settings.json"))
        monkeypatch.setenv(claude_hook.MANAGED_ENV, str(root / "claude-managed.json"))
        monkeypatch.setenv(agy_hook.HOOKS_ENV, str(root / "agy-hooks.json"))


def _hage_hook_homes(user_home: str) -> dict[str, set[str]]:
    """Each real hook file's hage entries for a home other than the default, keyed by home."""
    from hage.extensions.agy import hook as agy_hook
    from hage.extensions.claude import hook as claude_hook
    from hage.extensions.cursor import hook as cursor_hook

    def real(path: str) -> str:
        return user_home + path.removeprefix("~")

    def read(path: str) -> dict[str, Any]:
        try:
            return json.loads(Path(real(path)).read_text())
        except OSError, ValueError:
            return {}

    claude: set[str] = set()
    for groups in (read(claude_hook.USER_SETTINGS).get("hooks") or {}).values():
        for group in groups:
            for hook in group.get("hooks") or []:
                command = hook.get("command") or ""
                if claude_hook.MARKER in command:
                    shim = command.split(" ", 1)[0]
                    if shim.endswith(claude_hook.SHIM_NAME):
                        claude.add(str(Path(shim).parent))
    prefix = f"{agy_hook.GROUP} "
    agy = {k.removeprefix(prefix) for k in read(agy_hook.HOOKS) if k.startswith(prefix)}
    cursor = {str(h) for h in cursor_hook.homes(read(cursor_hook.HOOKS).get("hooks") or {})}
    return {
        real(claude_hook.USER_SETTINGS): claude,
        real(agy_hook.HOOKS): agy,
        real(cursor_hook.HOOKS): cursor,
    }


# A test that installs a hook without its own files writes the user's real claude settings or
# agy hooks.json, and its home is gone when the test ends: the entry runs for ever. Another
# run or the live daemon may add entries at the same time, so only a home this process made counts.
@pytest.fixture(scope="session", autouse=True)
def no_hook_entry_in_real_files(request):
    from hage.extensions.agy import hook as agy_hook
    from hage.extensions.claude import hook as claude_hook
    from hage.extensions.cursor import hook as cursor_hook

    if any(item.get_closest_marker(m) for item in request.session.items for m in OPT_IN):
        yield
        return
    user_home = os.path.expanduser("~")
    made: set[str] = set()
    ensure, claude_install, agy_install = Paths.ensure, claude_hook.install, agy_hook.install
    cursor_install = cursor_hook.install

    def ensured(self):
        made.add(str(self.home))
        return ensure(self)

    def recording(install):
        def wrapped(home, *args, **kwargs):
            made.add(str(home))
            return install(home, *args, **kwargs)

        return wrapped

    patch = pytest.MonkeyPatch()
    patch.setattr(Paths, "ensure", ensured)
    patch.setattr(claude_hook, "install", recording(claude_install))
    patch.setattr(agy_hook, "install", recording(agy_install))
    patch.setattr(cursor_hook, "install", recording(cursor_install))
    try:
        yield
    finally:
        patch.undo()
    leaked = {
        file: sorted(homes & made)
        for file, homes in _hage_hook_homes(user_home).items()
        if homes & made
    }
    if leaked:
        lines = [f"  {file}: {home}" for file, homes in leaked.items() for home in homes]
        pytest.fail(
            "a test wrote hage hook entries for its test home into the real file; the entry "
            "outlives the home and runs in every agent session. Set the file's env var "
            "(HAGE_CLAUDE_SETTINGS, HAGE_AGY_HOOKS, HAGE_CURSOR_HOOKS) in the test:\n"
            + "\n".join(lines),
            pytrace=False,
        )


# Any agent's config under ~ that no fixture above names, such as a new adapter's, lands in a
# scratch HOME. Real agents need the user's HOME, so a run that selects one keeps it.
@pytest.fixture(scope="session", autouse=True)
def scratch_home(request, no_hook_entry_in_real_files, tmp_path_factory):
    if any(item.get_closest_marker(m) for item in request.session.items for m in OPT_IN):
        yield
        return
    patch = pytest.MonkeyPatch()
    patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    try:
        yield
    finally:
        patch.undo()


# The artifacts finder asks Jev when a key is set; a test never sends to it.
@pytest.fixture(autouse=True)
def no_real_jev(monkeypatch):
    for name in ("JEV_API_KEY", "TYPESAFE_API_KEY"):
        monkeypatch.delenv(name, raising=False)


# The session node's + PR / CI asks GitHub through gh; a test never calls the real one.
@pytest.fixture(autouse=True)
def no_real_gh(monkeypatch):
    monkeypatch.setenv("HAGE_GH", "/nonexistent/hage-test-gh")


# A suite run inside a hage session must not take that session for the CLI's own, nor send
# its home or started marker from a spawned hook, which makes the test daemon decline it.
@pytest.fixture(autouse=True)
def no_own_session(monkeypatch):
    for name in ("HAGE_SESSION_ID", "HAGE_HOME", "HAGE_STARTED"):
        monkeypatch.delenv(name, raising=False)


# `hage daemon install` writes a LaunchAgent and `launchctl` loads it; a test writes its own
# plist folder, runs a fake `launchctl` that records each call, and is on macOS and the default home.
@pytest.fixture(autouse=True)
def fake_launch_agent(tmp_path_factory, monkeypatch):
    from types import SimpleNamespace

    from hage import launch_agent

    root = tmp_path_factory.mktemp("launch-agent")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    calls = root / "launchctl.calls"
    exit_code = root / "launchctl.exit"
    linger = root / "launchctl.linger"
    left = root / "launchctl.left"
    gone = root / "launchctl.gone"
    exit_code.write_text("0")
    # After a bootout that exits 0, `print` reports the job loaded for `linger` calls, then exits 113.
    # With `gone(code)`, launchd has no job: a bootout exits `code` and `print` exits 113.
    script = bin_dir / "launchctl"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{calls}"\n'
        'case "$1" in\n'
        f'  bootout) if [ -f "{gone}" ]; then echo "Boot-out failed: $(cat "{gone}")" >&2;'
        f' exit "$(cat "{gone}")"; fi;'
        f' [ "$(cat "{exit_code}")" = 0 ] && echo "$(cat "{linger}" 2>/dev/null || echo 0)" > "{left}" ;;\n'
        f'  bootstrap) rm -f "{left}" ;;\n'
        f'  print) if [ -f "{gone}" ]; then exit 113; fi; if [ -f "{left}" ]; then n=$(cat "{left}");'
        f' if [ "$n" -gt 0 ]; then echo $((n - 1)) > "{left}"; exit 0; fi; exit 113; fi ;;\n'
        "esac\n"
        f'[ -f "{root}/launchctl.$1.exit" ] && exit "$(cat "{root}/launchctl.$1.exit")"\n'
        f'exit "$(cat "{exit_code}")"\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv(launch_agent.AGENTS_DIR_ENV, str(root / "LaunchAgents"))
    monkeypatch.setattr(launch_agent, "supported", lambda: True)
    monkeypatch.setattr(launch_agent, "serves", lambda home: True)
    return SimpleNamespace(
        calls=lambda: calls.read_text().splitlines() if calls.exists() else [],
        exit=lambda code: exit_code.write_text(str(code)),
        exit_for=lambda verb, code: (root / f"launchctl.{verb}.exit").write_text(str(code)),
        linger=lambda polls: linger.write_text(str(polls)),
        gone=lambda code=3: gone.write_text(str(code)),
        reset=lambda: calls.unlink(missing_ok=True),
        folder=root / "LaunchAgents",
    )


@pytest.fixture
def shell_agent_homes(tmp_path, monkeypatch):
    """A shell that moves each agent home folder hage reads, and also sets variables that a
    LaunchAgent must not carry. Returns the home variables that an install carries."""
    homes = {
        "CODEX_HOME": str(tmp_path / "codex"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"),
        "CURSOR_CONFIG_DIR": str(tmp_path / "cursor-config"),
        "CURSOR_DATA_DIR": str(tmp_path / "cursor-data"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "OPENCODE_DB": str(tmp_path / "opencode.db"),
    }
    not_carried = {
        "OPENAI_API_KEY": "sk-not-a-key",
        "PI_CODING_AGENT_DIR": str(tmp_path / "pi"),
        "CODEX_SQLITE_HOME": str(tmp_path / "codex-sqlite"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }
    for name, value in {**homes, **not_carried}.items():
        monkeypatch.setenv(name, value)
    return homes


# `hage daemon` and `hage web` under a systemd user unit call `systemctl --user`. The CI runner is
# a systemd job and a Mac has no systemctl, so every test runs a fake that records each call.
@pytest.fixture(autouse=True)
def fake_systemctl(tmp_path_factory, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path_factory.mktemp("systemctl")
    bin_dir = root / "bin"
    bin_dir.mkdir()
    calls = root / "systemctl.calls"
    exit_code = root / "systemctl.exit"
    exit_code.write_text("0")
    script = bin_dir / "systemctl"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\nexit "$(cat "{exit_code}")"\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return SimpleNamespace(
        calls=lambda: calls.read_text().splitlines() if calls.exists() else [],
        exit=lambda code: exit_code.write_text(str(code)),
    )


# The CI runner is a systemd job; an in-process test daemon must not take it for its supervisor.
@pytest.fixture(autouse=True)
def no_supervisor(monkeypatch):
    for name in SUPERVISOR_ENV:
        monkeypatch.delenv(name, raising=False)


# `dependencies.start_problem` reads the tool venv's distributions and the install channel. A test
# that starts a daemon or `hage web` through the CLI sees no host state (concern 29); the tests of
# `start_problem` itself restore it (test_dependencies.py).
@pytest.fixture(autouse=True)
def no_host_dependencies(monkeypatch):
    from hage import dependencies

    monkeypatch.setattr(dependencies, "start_problem", lambda command: None)


# A shell with the open trace on must not turn it on in a test's hage web, Toad or proxy.
@pytest.fixture(autouse=True)
def no_open_trace(monkeypatch):
    for name in ("HAGE_TRACE_OPENS", "HAGE_TRACE_DIR", "HAGE_TRACE_OPEN", "HAGE_TRACE_CLAIM"):
        monkeypatch.delenv(name, raising=False)


# A test starts a spare Toad only when it asks for one (#745), never a real one by default.
@pytest.fixture(autouse=True)
def no_spare_toad(monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SPARE", "0")


# A test's hage web must not end the Toad servers of the machine it runs on (#841).
@pytest.fixture(autouse=True)
def no_orphan_sweep(monkeypatch):
    monkeypatch.setenv("HAGE_CONV_SWEEP", "0")


# A shell's memory limit must not change the limit a test's hage web reads (#747).
@pytest.fixture(autouse=True)
def no_conv_memory_env(monkeypatch):
    monkeypatch.delenv("HAGE_CONV_PRESSURE_MB", raising=False)


# The Assistant shows OS banners; a test never shows a real one.
@pytest.fixture(autouse=True)
def no_real_banners(monkeypatch):
    monkeypatch.setenv("HAGE_NOTIFY", "off")


# `hage setup` asks on /dev/tty; a test never reads the real one, it sets `setup.open_tty` itself.
@pytest.fixture(autouse=True)
def no_real_tty(monkeypatch):
    from hage import setup

    def none():
        raise OSError("no terminal in a test")

    monkeypatch.setattr(setup, "open_tty", none)


INSTALLERS = frozenset({"npm", "brew", "xcode-select"})
HOMEBREW_URL = "raw.githubusercontent.com/Homebrew/install"


def _real_installer(args: Any, kwargs: dict[str, Any], allowed: tuple[str, ...]) -> str | None:
    if isinstance(args, (str, bytes, os.PathLike)):
        argv = [os.fsdecode(args)]
    else:
        argv = [os.fsdecode(a) for a in args]
    command = " ".join(argv)
    if any(HOMEBREW_URL in a for a in argv):
        return (
            f"a test ran the Homebrew installer: {command}; put a fake installer in tmp_path and"
            " set autofix.HOMEBREW_COMMAND to it"
        )
    program = os.fsdecode(kwargs.get("executable") or argv[0])
    name = os.path.basename(program)
    probe = argv[1:] == ["--version"] or (name == "xcode-select" and argv[1:] == ["-p"])
    if name not in INSTALLERS or probe:
        return None
    path = (kwargs.get("env") or os.environ).get("PATH", os.defpath)
    found = program if os.sep in program else shutil.which(program, path=path)
    if found is None or (os.path.realpath(found) + os.sep).startswith(allowed):
        return None
    return f"a test ran the real {name} ({found}): {command}; put a fake {name} on the test's PATH"


def guard_installers(monkeypatch, *fakes: Path) -> list[str]:
    """Make `subprocess.Popen` fail the test before it runs a real npm, brew or xcode-select (one
    outside `fakes`) or the Homebrew installer; only `--version` and `xcode-select -p` run. The
    failure is a BaseException, so `except Exception` cannot take it for a failed fix. Returns
    what it refused."""
    allowed = tuple(os.path.realpath(p) + os.sep for p in fakes)
    refused: list[str] = []

    class Guarded(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs):
            if problem := _real_installer(args, kwargs, allowed):
                refused.append(problem)
                pytest.fail(problem, pytrace=False)
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Guarded)
    return refused


# No real brew, setup tool or installer runs in a test. The teardown fails the test for a refusal
# that did not end it.
@pytest.fixture(autouse=True)
def no_real_setup_tools(monkeypatch, tmp_path_factory):
    from hage import autofix

    monkeypatch.setenv("HAGE_BREW_PATHS", "/nonexistent/hage-test-brew")
    scratch = (tmp_path_factory.getbasetemp(), Path(tempfile.gettempdir()), Path("/tmp"))
    refused = guard_installers(monkeypatch, *scratch)
    allowed = tuple(os.path.realpath(p) + os.sep for p in scratch)
    run_tool = autofix.run_tool

    def only_fakes(argv, *args, **kwargs):
        found = shutil.which(argv[0])
        if found and not (os.path.realpath(found) + os.sep).startswith(allowed):
            refused.append(
                f"a test ran {argv[0]} ({found}); put a fake {argv[0]} on the test's PATH"
            )
            pytest.fail(refused[-1], pytrace=False)
        return run_tool(argv, *args, **kwargs)

    monkeypatch.setattr(autofix, "run_tool", only_fakes)
    yield
    if refused:
        pytest.fail("\n".join(refused), pytrace=False)


# The daemon's update check asks PyPI or fetches a remote; a test never does.
@pytest.fixture(autouse=True)
def no_update_check(monkeypatch):
    monkeypatch.setenv("HAGE_NO_UPDATE_CHECK", "1")


# The files on disk are a host input: a test's own edits must not read as a stale daemon.
@pytest.fixture(autouse=True)
def hage_code_unchanged(monkeypatch):
    from hage import version_check

    monkeypatch.setattr(version_check, "code_changed_at", lambda: 0.0)


# A daemon's start asks each installed agent for its model catalog; in a test that is a real
# agent's CLI, or a fake that knows no list. Only the catalog tests and real agents ask.
@pytest.fixture(autouse=True)
def no_catalog_refresh_at_start(request, monkeypatch):
    if request.module.__name__.endswith("test_model_catalog") or any(
        request.node.get_closest_marker(m) for m in OPT_IN
    ):
        return
    monkeypatch.setattr("hage.models.ModelCatalogs.refresh_installed", lambda self: None)


# The daemon refreshes stale agent extensions at start; a test must never touch the real ones.
@pytest.fixture(autouse=True)
def no_real_extensions(tmp_path_factory, monkeypatch):
    from hage.extensions.omp import hook as omp_hook
    from hage.extensions.opencode import hook as opencode_hook
    from hage.extensions.pi import hook as pi_hook

    monkeypatch.setenv(omp_hook.EXTENSIONS_ENV, str(tmp_path_factory.mktemp("omp-ext")))
    monkeypatch.setenv(pi_hook.EXTENSIONS_ENV, str(tmp_path_factory.mktemp("pi-ext")))
    monkeypatch.setenv(opencode_hook.PLUGINS_ENV, str(tmp_path_factory.mktemp("opencode-plugins")))


# `hage hook install` writes the hage skill into each agent's skill root; a test writes its own.
@pytest.fixture(autouse=True)
def no_real_skill_roots(tmp_path_factory, monkeypatch):
    from hage.extensions.agy import hook as agy_hook
    from hage.extensions.claude import hook as claude_hook
    from hage.extensions.cursor import hook as cursor_hook
    from hage.extensions.omp import hook as omp_hook
    from hage.extensions.pi import hook as pi_hook

    for module in (claude_hook, omp_hook, pi_hook, agy_hook, cursor_hook):
        skill = module.SKILL
        monkeypatch.setenv(skill.root_env, str(tmp_path_factory.mktemp(f"skills-{skill.agent}")))


# cursor-agent's chats and transcripts: a test reads its own folders, never the live `~/.cursor`.
@pytest.fixture(autouse=True)
def no_real_cursor_roots(tmp_path_factory, monkeypatch):
    from hage.extensions.cursor import hook as cursor_hook

    empty = tmp_path_factory.mktemp("cursor")
    for name in ("CURSOR_CONFIG_DIR", "CURSOR_DATA_DIR", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(empty))
    monkeypatch.setenv(cursor_hook.HOOKS_ENV, str(empty / "hooks.json"))


@pytest.fixture(autouse=True)
def no_real_opencode_store(tmp_path_factory, monkeypatch):
    """The user's store, and hage's own OpenCode folders under the default home, are scratch."""
    scratch = tmp_path_factory.mktemp("opencode")
    monkeypatch.setenv("OPENCODE_DB", str(scratch / "opencode.db"))
    monkeypatch.delenv("OPENCODE_CONFIG_CONTENT", raising=False)
    monkeypatch.setattr("hage.extensions.opencode.home.default_home", lambda: scratch / "hage")


# The claude channel reads claude's registry to find sockets; a test never reaches a real one.
@pytest.fixture(autouse=True)
def no_real_claude_sockets(request, tmp_path_factory, monkeypatch):
    from hage.extensions.claude import channel as claude_channel

    if not any(request.node.get_closest_marker(m) for m in OPT_IN):
        monkeypatch.setenv(
            claude_channel.REGISTRY_ENV, str(tmp_path_factory.mktemp("claude-sessions"))
        )


# A test never reads the real Herdr's agents: unless it says otherwise, there is no Herdr.
@pytest.fixture(autouse=True)
def no_real_herdr(request, monkeypatch):
    async def no_herdr():
        return None

    if not any(request.node.get_closest_marker(m) for m in OPT_IN):
        monkeypatch.setattr("hage.herdr.pane_agents", no_herdr)


# A pane start asks `herdr integration status`; only a test of that answer fakes it itself.
@pytest.fixture(autouse=True)
def no_real_herdr_integration(request, monkeypatch):
    from hage.extensions.cursor.adapter import CursorAdapter
    from hage.extensions.opencode.adapter import OpencodeAdapter

    if (
        any(request.node.get_closest_marker(m) for m in OPT_IN)
        or "herdr" in request.fixturenames
        or request.module.__name__.endswith("test_cursor_herdr")
    ):
        return
    for adapter in (CursorAdapter, OpencodeAdapter):
        monkeypatch.setattr(adapter, "herdr_names_sessions", lambda self: True)


# The opencode doctor row reads XDG_CONFIG_HOME from the user's login shell; a test never starts it.
@pytest.fixture(autouse=True)
def no_login_shell(monkeypatch):
    monkeypatch.setattr("hage.extensions.opencode.adapter.login_shell_config_home", lambda: None)


@pytest.fixture
def store() -> Store:
    s = Store.in_memory()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def no_autostart(monkeypatch) -> None:
    """A test that needs a daemon the CLI starts sets HAGE_AUTOSTART=1 itself."""
    monkeypatch.setenv(AUTOSTART_ENV, "0")


# A process of this machine may hold a port number that a test writes down (the live `hage web`
# holds 8765), so those numbers listen on a free port. A port the OS gave a test stays real.
@pytest.fixture(autouse=True)
def fixed_web_ports_free(monkeypatch) -> None:
    from hage import web_agent

    listen = web_agent.listen

    def listen_elsewhere(port: int):
        return listen(0 if port < 10000 else port)

    monkeypatch.setattr(web_agent, "listen", listen_elsewhere)


@pytest.fixture
def taken_port():
    """A port another process holds: a listening socket of this test, closed after it."""
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    try:
        yield sock.getsockname()[1]
    finally:
        sock.close()


class LeakedDaemon(RuntimeError):
    pass


def stop_leaked_daemon(home: Path) -> int | None:
    """Stop the daemon that holds this home's lock. Returns its pid, or None if none ran.

    Raises LeakedDaemon when the lock names no pid, or the pid still holds it after stop.
    """
    try:
        fd = (home / "daemon.lock").open("a+")
    except FileNotFoundError:
        return None
    with fd:
        try:
            fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fd.seek(0)
            text = fd.read().strip()
            if not text.isdigit() or int(text) == 0:
                raise LeakedDaemon("the daemon lock is held but names no pid") from None
            pid = int(text)
            if pid == os.getpid():
                return pid
            if not stop_process(pid, "daemon"):
                raise LeakedDaemon(f"pid {pid} still holds the lock after stop") from None
            return pid
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
        return None


def short_root() -> Path:
    """A test home's root. Short: a unix socket path is capped around 100 bytes."""
    return Path(tempfile.mkdtemp(prefix="hage-t", dir="/tmp"))


@pytest.fixture
def paths(request) -> Paths:
    root = short_root()
    # Unit tests claim fake sessions; only the real-agent tests write the shared ledger.
    yield Paths.resolve(root, ledger=root / "ledger").ensure()
    try:
        leaked = stop_leaked_daemon(root)
        problem = None if leaked is None else f"a hage daemon (pid {leaked}) ran on the test home"
    except LeakedDaemon as exc:
        problem = str(exc)
    shutil.rmtree(root, ignore_errors=True)
    if problem is not None:
        pytest.fail(
            f"{request.node.nodeid} left a hage daemon: {problem}; the test must stop the daemon"
            " it starts"
        )


def asks_about(paths: Paths, agent: str, *tools: str) -> None:
    """The list a human saves in Settings, written before the daemon starts."""
    paths.settings.write_text(json.dumps({"askTools": {agent: list(tools)}}))


@pytest.fixture
async def live_pid():
    """A process that runs until the test ends: the exit watch drops a made-up pid at once."""
    process = await asyncio.create_subprocess_exec("sleep", "60")
    yield process.pid
    # A test may end it itself (a hand-over).
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()


class PsAnswer:
    """What `ps` answers the process table: its stdout and exit code, or None when it does not run."""

    def __init__(self) -> None:
        self.answer: tuple[str, int] | None = None

    def set(self, stdout: str | None, code: int = 0) -> None:
        self.answer = None if stdout is None else (stdout, code)

    def run(self, argv: list[str], timeout: float) -> subprocess.CompletedProcess[str] | None:
        if argv[0] != "ps":
            return subprocess.CompletedProcess(argv, 0, "")
        if self.answer is None:
            return None
        stdout, code = self.answer
        return subprocess.CompletedProcess(argv, code, stdout)


@pytest.fixture
def ps_answer(monkeypatch):
    """The answer `ps` gives the process table, set by the test."""
    from hage import discovery

    answer = PsAnswer()
    monkeypatch.setattr(discovery, "_run", answer.run)
    return answer


@pytest.fixture
async def opencode_rigs(tmp_path):
    """Makes rigs of the fake `opencode acp`. Each rig stops its sessions at the end of the test,
    and the test fails when a fake process of the rig is left."""
    async with contextlib.AsyncExitStack() as stack:

        def build(*options: str, root: Path | None = None, seen=None) -> Rig:
            made = make_rig(root or tmp_path, *options, seen=seen)
            stack.push_async_callback(made.close)
            return made

        yield build


def path_with_failing_ps(directory: Path) -> str:
    script = directory / "failing" / "ps"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\nexit 1\n")
    script.chmod(0o755)
    return f"{script.parent}{os.pathsep}{os.environ['PATH']}"


@pytest.fixture
async def foreign_process_and_child():
    """A process that is no acp, and its child: a PID the process-record tests can wrongly claim."""
    other = subprocess.Popen(["sh", "-c", "sleep 30 & wait"], start_new_session=True)
    try:
        for _ in range(100):
            children = [proc for proc in process_table() if proc.ppid == other.pid]
            if children:
                break
            await asyncio.sleep(0.05)
        assert children
        yield other.pid, children[0].pid
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(other.pid, signal.SIGKILL)
        other.wait()


@pytest.fixture
def adapter() -> FakeAdapter:
    return FakeAdapter()


@pytest.fixture
async def daemon(paths: Paths, adapter: FakeAdapter):
    async with running_daemon(paths, adapter) as d:
        yield d


# A failing test must fail, not hang: no teardown may wait on a client the test left open.
SHUTDOWN_LIMIT = 10.0


@contextlib.asynccontextmanager
async def running_daemon(
    paths: Paths, adapter: FakeAdapter, scan=None, adapters=None, inference=None
):
    """One daemon lifetime over a persistent store. Leaving the block is the daemon
    dying: the store outlives it, which is the whole point of the durability tests."""
    # The fakes start nothing, so any directory a test names will do.
    d = Daemon(
        paths,
        Store.open(paths.db, migrate=False),
        adapters or {"fake": adapter},
        scan=scan or (lambda: []),
        inference=inference,
        is_directory=lambda _: True,
    )
    task = asyncio.create_task(d.serve())
    # The socket appears before serve's start-up (the hook report, the sweeper) runs.
    for _ in range(200):
        if paths.socket.exists() and d._sweeper is not None:
            break
        await asyncio.sleep(0.01)
    try:
        yield d
    finally:
        try:
            async with asyncio.timeout(SHUTDOWN_LIMIT):
                await d.shutdown()
                d.store.close()
                task.cancel()
                await asyncio.wait({task})
        except TimeoutError:
            pytest.fail(f"the daemon did not stop within {SHUTDOWN_LIMIT} s")


async def call(
    paths: Paths, method: str, params: dict[str, Any] | None = None, on_notification: Any = None
) -> Any:
    from hage.cli import Client

    client = await Client.connect(paths)
    try:
        return await client.call(method, params, on_notification=on_notification)
    finally:
        await client.close()


GATED_CALL = {
    "toolCallId": "t1",
    "kind": "execute",
    "title": "rm -rf .",
    "rawInput": {"command": "rm -rf ."},
}
GATED_OPTIONS = [
    {"optionId": "allow-once", "kind": "allow_once", "name": "Yes"},
    {"optionId": "allow-all", "kind": "allow_always", "name": "Yes to everything"},
    {"optionId": "reject", "kind": "reject_once", "name": "No"},
]


async def gated(
    paths: Paths,
    adapter: FakeAdapter,
    daemon: Daemon,
    *,
    tool_call: dict[str, Any] = GATED_CALL,
    options: list[dict[str, Any]] = GATED_OPTIONS,
    **kw,
):
    """Create a session, then have the fake agent raise an ask, without waiting for it."""
    created = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", **kw})
    agent = adapter.created[-1]
    task = asyncio.create_task(agent.request_permission(tool_call, options))
    for _ in range(200):
        if daemon.store.pending_asks():
            break
        await asyncio.sleep(0.01)
    return created, task

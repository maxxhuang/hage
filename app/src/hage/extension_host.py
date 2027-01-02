"""The daemon's extension host: finds hage extensions, loads their daemon halves in `needs`
order, and keeps what each `register(hage)` recorded.

One load builds a whole new set and swaps it in one step; work in flight finishes on the old
set. The daemon runs the host with a `Core`; `hage doctor` runs it with none, `register` only.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import functools
import importlib.util
import inspect
import itertools
import json
import logging
import re
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Collection, Coroutine
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ValidationError

from . import grants, hops, jsonrpc
from .adapters.base import Cursor
from .adapters.models import ModelCatalog
from .cli import asks_help, core_commands
from .extension_api import (
    ACCESS_LEVEL,
    API_LEVEL,
    CHANNEL_LEVEL,
    CORE_EVENTS,
    FORGET_LEVEL,
    HELP_LEVEL,
    OLDEST_API_LEVEL,
    ORIGIN_ACTING_RULE,
    ORIGIN_PREPARED_REPLY,
    PROMPTED_TURN_END_LEVEL,
    QUEUE_LEVEL,
    QUEUE_ONLY_LEVEL,
    SESSION_DATA,
    SESSION_DATA_LEVEL,
    TONES,
    Call,
    DoctorFeature,
    Hage,
    NotInRegister,
    OnlyInRegister,
    Origin,
    StandingFor,
    _Model,
)
from .feed import NO_TROUBLE
from .paths import Paths
from .preflight import Check, Feature, Fix, Found, hook_of_agent_off
from .preflight import needs as needs_checks

if TYPE_CHECKING:
    from .feed import MessageFeed

log = logging.getLogger(__name__)

BUILTINS = Path(__file__).parent / "extensions"
ID = re.compile(r"^[a-z][a-z0-9-]*$")
EVENT_TIMEOUT = 5.0
RPC_TIMEOUT = 30.0
# The public method core calls at create and resume, and how long a create waits on it.
STANDING = "standing"
STANDING_TIMEOUT = 5.0
# Plain handlers run here, never in the loop's default pool: a stuck one must not take a
# thread the sweep needs.
HANDLER_THREADS = 8
# Level 20 made `name` the session name and moved the derived line to `line`.
SESSION_NAMES_LEVEL = 20
PAGE_EVENTS = ("session.forgotten", "session.archived")
# Hints that arrive within this many seconds go out as one `sessions.changed` (#728).
SESSION_HINT_WINDOW = 0.25
# Core events that change one session's row: the page reads that row again.
SESSION_EVENTS = frozenset(
    {
        "session.found",
        "session.ended",
        "session.archived",
        "session.forgotten",
        "session.changed",
        "turn.started",
        "turn.ended",
        "ask.opened",
        "ask.closed",
    }
)
SETTING_KINDS = ("choice", "number", "switch", "text")
CORE_SETTINGS = (
    "theme",
    "layout",
    "textLength",
    "lineage",
    "subagentsTree",
    "subagentNodes",
    "skillsTree",
    "skillNodes",
    "terminalView",
    "historyStyle",
    "historyCount",
    "assistantActing",
    "agentAccess",
    "maxHops",
)
# The extension whose standing text comes first, whatever the load order (#582).
CORE_STANDING = "hage-for-agents"
STANDING_LIMIT = 4096
# An extension's command may not take a `hage <name>` of the CLI's own parser.
CORE_COMMANDS = frozenset(core_commands())

_imports = itertools.count(1)


class BadManifest(ValueError):
    pass


class _Late(Exception):
    """A handler ran past its timeout."""


class NotInDaemon(RuntimeError):
    """A service used where no daemon runs (`hage doctor` loads with `register` only)."""


class Core(Protocol):
    """What the daemon gives the host. Called on the event loop."""

    async def warm_read_paths(self, ref: str) -> None: ...

    def sessions(self, session_id: str | None) -> list[dict[str, Any]]: ...

    def resolve(self, handle: str) -> dict[str, Any]: ...

    def forgotten(self) -> list[dict[str, Any]]: ...

    def restore(self, handle: str) -> dict[str, Any]: ...

    async def inventory(self, params: dict[str, Any]) -> dict[str, Any]: ...

    async def background_jobs(self, session_id: str) -> dict[str, Any]: ...

    async def stored_turns(self, session_id: str) -> list[dict[str, Any]]: ...

    def adopt_inventory(
        self, inventory_id: str, agent: str, agent_session_id: str
    ) -> dict[str, Any]: ...

    async def adopt_binding(self, agent: str, agent_session_id: str) -> dict[str, Any]: ...

    async def disk_read(
        self, agent: str, agent_session_id: str, cursor: dict[str, Any] | None, budget: int
    ) -> dict[str, Any]: ...

    async def written(self, agent: str, path: str) -> dict[str, Any]: ...

    async def resume(
        self,
        session_id: str,
        model: str | None = None,
        effort: str | None = None,
        caller: str | None = None,
    ) -> dict[str, Any]: ...

    def fold_name(self, text: str, session_id: str | None) -> str | None: ...

    def name_sources(self, session_id: str) -> list[dict[str, str]]: ...

    async def transcript_of(self, session_id: str) -> tuple[Any, str]: ...

    def transcript_held(self, session_id: str) -> tuple[Any, str]: ...

    def model(self, log: Callable[[str, Any], None] | None = None) -> _Model | None: ...

    def log_model_call(self, kind: str, measured: Any) -> None: ...

    def artifacts(self, session_id: str | None, status: Any) -> list[dict[str, Any]]: ...

    def artifact(self, artifact_id: int) -> dict[str, Any] | None: ...

    def describe_artifact(self, artifact_id: int, text: str | None) -> dict[str, Any]: ...

    async def prompt(
        self,
        session_id: str,
        text: str,
        *,
        extension: str,
        sender: str | None,
        hop: int,
        if_idle: bool,
        wake: bool,
        wake_note: str | None,
        channel: bool,
        queue: bool,
        queue_only_channel: bool,
        origin: Origin | None,
        rule: str | None,
    ) -> dict[str, Any]: ...

    async def stop(self, session_id: str, *, extension: str, if_idle: bool) -> dict[str, Any]: ...

    async def cancel(
        self, session_id: str, *, extension: str, request_id: str
    ) -> dict[str, Any]: ...

    def turn(self, session_id: str) -> dict[str, Any] | None: ...

    def turns(self) -> list[dict[str, Any]]: ...

    def session_brief(self, active_since: float | None, ids: list[str]) -> list[dict[str, Any]]: ...

    def ask(self, ask_id: str) -> dict[str, Any] | None: ...

    def pending_asks(self) -> list[dict[str, Any]]: ...

    def task(self, handle: str) -> dict[str, Any] | None: ...

    def tasks(self) -> list[dict[str, Any]]: ...

    def archive(self, session_id: str, archived: bool) -> None: ...

    def forget(self, session_id: str) -> dict[str, Any]: ...

    def act_on_ask(self, ask_id: str, answers: Any, *, rule: str) -> dict[str, Any]: ...

    def agent(self, name: str) -> Any | None: ...

    def agent_names(self) -> list[str]: ...

    def models_seen(self, agent: str, catalog: ModelCatalog) -> None: ...

    async def create(
        self,
        agent: str,
        *,
        extension: str,
        cwd: str | None,
        name: str,
        model: str | None,
        standing: str | None,
        task: str | None,
        fixed_name: bool,
        effort: str | None = None,
        mode: str | None = None,
        prompt: str | None = None,
        sender: str | None = None,
        fork_of: str | None = None,
        started_by: str | None = None,
        indexed: bool = True,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    description: str
    api: int
    daemon: str | None
    page: str | None
    style: str | None
    version: int
    oldest: int
    needs: dict[str, int]
    settings: tuple[dict[str, Any], ...]
    folder: Path
    source: str  # built-in, local
    # `hage <name>` → the method that answers it.
    commands: dict[str, str] = field(default_factory=dict)
    # A soft need: loads after these when they load; nothing is dropped when they do not.
    wants: tuple[str, ...] = ()
    # The coding agents it registers (`hage.agents.register`): an adapter extension.
    agents: tuple[str, ...] = ()
    # Access levels for agent callers (API level 58): command → a level, or verb → level;
    # and RPC method → level. Undeclared is refused for an agent caller.
    access_commands: dict[str, str | dict[str, str]] = field(default_factory=dict)
    access_methods: dict[str, str] = field(default_factory=dict)
    # The `session.list` data it needs while loaded (API level 143): "skills".
    session_data: tuple[str, ...] = ()
    # `<command>` or `<command> <verb>` → the file of its help (API level 144).
    help: dict[str, str] = field(default_factory=dict)


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _entry(folder: Path, value: Any, what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise BadManifest(f"{what} is a file name")
    if not (folder / value).resolve().is_relative_to(folder.resolve()):
        raise BadManifest(f"{what} {value!r} is outside the extension's folder")
    if not (folder / value).is_file():
        raise BadManifest(f"{what} {value!r} is not there")
    return value


def _setting(i: int, raw: Any) -> dict[str, Any]:
    where = f"settings[{i}]"
    if not isinstance(raw, dict) or not isinstance(raw.get("key"), str) or not raw["key"]:
        raise BadManifest(f"{where} has no key")
    for text in ("label", "says"):
        if not isinstance(raw.get(text), str):
            raise BadManifest(f"{where} ({raw['key']}) has no {text}")
    kind = raw.get("kind")
    if kind not in SETTING_KINDS:
        raise BadManifest(f"{where} ({raw['key']}): kind is one of {', '.join(SETTING_KINDS)}")
    if kind == "choice":
        options = raw.get("options")
        if (
            not isinstance(options, list)
            or not options
            or not all(isinstance(o, list) and len(o) == 3 for o in options)
        ):
            raise BadManifest(f"{where} ({raw['key']}): options are [value, label, says] lists")
    elif kind == "number":
        if not all(_number(raw.get(k)) for k in ("min", "max", "default")):
            raise BadManifest(f"{where} ({raw['key']}): a number has min, max and default")
        if not raw["min"] <= raw["default"] <= raw["max"]:
            raise BadManifest(f"{where} ({raw['key']}): default is not within min and max")
        step = raw.get("step")
        if step is not None and not (_number(step) and step > 0):
            raise BadManifest(f"{where} ({raw['key']}): step is a number above 0")
        if step is not None and not _on_step(raw, raw["default"]):
            raise BadManifest(f"{where} ({raw['key']}): default is not on the step from min")
    elif kind == "text":
        default, placeholder = raw.get("default", ""), raw.get("placeholder", "")
        # A placeholder may differ per OS: {"darwin": …, "linux": …, "win32": …}.
        if isinstance(placeholder, dict):
            placeholder = placeholder.get(sys.platform, "")
        if not (isinstance(default, str) and isinstance(placeholder, str)):
            raise BadManifest(
                f"{where} ({raw['key']}): a text setting's default and placeholder are text"
            )
        raw = {**raw, "default": default, "placeholder": placeholder}
    elif not isinstance(raw.get("default"), bool):
        raise BadManifest(f"{where} ({raw['key']}): a switch has a default, true or false")
    if not isinstance(raw.get("hidden", False), bool):
        raise BadManifest(f"{where} ({raw['key']}): hidden is true or false")
    return raw


def _only_pycache(folder: Path) -> bool:
    # A pull that removes an extension leaves its ignored __pycache__ behind.
    if (folder / "extension.json").exists():
        return False
    return all(p.name == "__pycache__" for p in folder.iterdir())


def read_manifest(folder: Path, source: str) -> Manifest:
    if not ID.match(folder.name):
        raise BadManifest(f"bad id {folder.name!r}: lowercase letters, digits and -")
    try:
        raw = json.loads((folder / "extension.json").read_text())
    except FileNotFoundError:
        raise BadManifest("no extension.json") from None
    except OSError as exc:
        raise BadManifest(f"cannot read extension.json: {exc}") from None
    except ValueError as exc:
        raise BadManifest(f"extension.json is not JSON: {exc}") from None
    if not isinstance(raw, dict):
        raise BadManifest("extension.json is not an object")
    if raw.get("id") != folder.name:
        raise BadManifest(f"id {raw.get('id')!r} is not the folder name {folder.name!r}")
    for text in ("name", "description"):
        if not isinstance(raw.get(text), str) or not raw[text]:
            raise BadManifest(f"no {text}")
    if not _whole(raw.get("api")):
        raise BadManifest("api is a whole number, the API level it needs")
    daemon = _entry(folder, raw.get("daemon"), "daemon")
    page = _entry(folder, raw.get("page"), "page")
    if daemon is None and page is None:
        raise BadManifest("no half: give daemon, page or both")
    version, oldest = raw.get("version", 1), raw.get("oldestVersion", 1)
    if not (_whole(version) and _whole(oldest) and 1 <= oldest <= version):
        raise BadManifest("version and oldestVersion are whole numbers, oldestVersion <= version")
    needs = raw.get("needs", {})
    if not isinstance(needs, dict) or not all(
        isinstance(k, str) and _whole(v) for k, v in needs.items()
    ):
        raise BadManifest('needs is {"<id>": <version>, …}')
    wants = raw.get("wants", [])
    if not isinstance(wants, list) or not all(isinstance(w, str) for w in wants):
        raise BadManifest('wants is ["<id>", …]')
    settings = raw.get("settings", [])
    if not isinstance(settings, list):
        raise BadManifest("settings is a list")
    keys = [s.get("key") for s in settings if isinstance(s, dict)]
    if len(keys) != len(set(keys)):
        raise BadManifest("two settings have the same key")
    commands = raw.get("commands", {})
    if not isinstance(commands, dict) or not all(
        isinstance(k, str) and ID.match(k) and isinstance(v, str) and v for k, v in commands.items()
    ):
        raise BadManifest(
            'commands is {"<name>": "<method>", …}; a name is lowercase letters, digits and -'
        )
    if commands and daemon is None:
        raise BadManifest("commands need a daemon half")
    agents = raw.get("agents", [])
    if not isinstance(agents, list) or not all(isinstance(a, str) and ID.match(a) for a in agents):
        raise BadManifest('agents is ["<name>", …]; a name is lowercase letters, digits and -')
    if agents and daemon is None:
        raise BadManifest("agents need a daemon half")
    if "access" in raw and raw["api"] < ACCESS_LEVEL:
        raise BadManifest(f"access needs api {ACCESS_LEVEL} or more")
    access_commands, access_methods = _access(raw.get("access", {}), commands)
    session_data = raw.get("sessionData", [])
    if not isinstance(session_data, list) or not all(d in SESSION_DATA for d in session_data):
        raise BadManifest(f"sessionData is a list of: {', '.join(SESSION_DATA)}")
    if "sessionData" in raw and raw["api"] < SESSION_DATA_LEVEL:
        raise BadManifest(f"sessionData needs api {SESSION_DATA_LEVEL} or more")
    help_files = raw.get("help", {})
    if not isinstance(help_files, dict) or not all(
        isinstance(k, str) and _help_key(k, commands) and isinstance(v, str)
        for k, v in help_files.items()
    ):
        raise BadManifest('help is {"<command>" or "<command> <verb>": "<file>", …}')
    if "help" in raw and raw["api"] < HELP_LEVEL:
        raise BadManifest(f"help needs api {HELP_LEVEL} or more")
    for key, file in help_files.items():
        _entry(folder, file, f"help {key!r}")
    return Manifest(
        id=folder.name,
        name=raw["name"],
        description=raw["description"],
        api=raw["api"],
        daemon=daemon,
        page=page,
        style=_entry(folder, raw.get("style"), "style"),
        version=version,
        oldest=oldest,
        needs=dict(needs),
        settings=tuple(_setting(i, s) for i, s in enumerate(settings)),
        folder=folder,
        source=source,
        commands=dict(commands),
        wants=tuple(wants),
        agents=tuple(agents),
        access_commands=access_commands,
        access_methods=access_methods,
        session_data=tuple(dict.fromkeys(session_data)),
        help=dict(help_files),
    )


def _help_key(key: str, commands: dict[str, str]) -> bool:
    words = key.split(" ")
    return len(words) <= 2 and words[0] in commands and all(words)


def _access(
    raw: Any, commands: dict[str, str]
) -> tuple[dict[str, str | dict[str, str]], dict[str, str]]:
    shape = (
        'access is {"commands": {"<name>": "<level>" or {"<verb>": "<level>", …}},'
        ' "methods": {"<method>": "<level>", …}}; a level is one of ' + ", ".join(grants.LEVELS)
    )
    if not isinstance(raw, dict) or set(raw) - {"commands", "methods"}:
        raise BadManifest(shape)
    cmds, methods = raw.get("commands", {}), raw.get("methods", {})
    if not isinstance(cmds, dict) or not isinstance(methods, dict):
        raise BadManifest(shape)
    for name, decl in cmds.items():
        if name not in commands:
            raise BadManifest(f"access names command {name!r}, which commands does not have")
        levels = list(decl.values()) if isinstance(decl, dict) else [decl]
        if not levels or any(level not in grants.LEVELS for level in levels):
            raise BadManifest(shape)
    if any(level not in grants.LEVELS for level in methods.values()):
        raise BadManifest(shape)
    return (
        {k: dict(v) if isinstance(v, dict) else v for k, v in cmds.items()},
        dict(methods),
    )


def command_access(manifest: Manifest, name: str, argv: list[str]) -> tuple[str | None, str]:
    """The access level of `hage <name> <argv…>` and the operation's name. A command with verbs
    is checked by its first word, or its first two when the map or the methods name them
    (`run now`, method `run-now`); no word, `-h` and `--help` are `help`. A verb with no entry
    takes its method's level; a word that is no verb takes the `*` level, when the map has one."""
    decl = manifest.access_commands.get(name)
    if not isinstance(decl, dict):
        return decl, name

    def named(words: str) -> bool:
        return words in decl or words.replace(" ", "-") in manifest.access_methods

    verb = argv[0] if argv and argv[0] not in ("-h", "--help") else "help"
    if len(argv) > 1 and named(f"{verb} {argv[1]}"):
        verb = f"{verb} {argv[1]}"
    if verb in decl:
        return decl[verb], f"{name} {verb}"
    if "*" in decl:
        return decl["*"], name
    return manifest.access_methods.get(verb.replace(" ", "-")), f"{name} {verb}"


def command_help(manifest: Manifest, name: str, argv: list[str]) -> str | None:
    """The help text that `hage <name> <argv…>` asks for, or None when it asks for none. No word
    asks for it when the command has a help file; a help word asks for the help of the verb
    before it when that verb has a file (`assistant rules -h`), else for the command's. A
    command with no help file gets a line from its manifest."""
    verb = f"{name} {argv[0]}" if argv else None
    if verb in manifest.help and asks_help(argv[1:]):
        key = verb
    elif asks_help(argv) or (not argv and name in manifest.help):
        key = name
    else:
        return None
    if key not in manifest.help:
        return f"hage {name}: a command of the {manifest.name} extension: {manifest.description}"
    return (manifest.folder / manifest.help[key]).read_text()


def _on_step(decl: dict[str, Any], value: float) -> bool:
    step = decl.get("step")
    if step is None:
        return True
    steps = (value - decl["min"]) / step
    return abs(steps - round(steps)) < 1e-9


def setting_default(decl: dict[str, Any]) -> Any:
    return decl["options"][0][0] if decl["kind"] == "choice" else decl["default"]


def setting_error(decl: dict[str, Any], value: Any) -> str | None:
    kind = decl["kind"]
    if kind == "choice" and value not in [o[0] for o in decl["options"]]:
        return f"{decl['key']} is one of {', '.join(repr(o[0]) for o in decl['options'])}"
    if kind == "number" and not (_number(value) and decl["min"] <= value <= decl["max"]):
        return f"{decl['key']} is a number from {decl['min']} to {decl['max']}"
    if kind == "number" and not _on_step(decl, value):
        return (
            f"{decl['key']} is a number from {decl['min']} to {decl['max']},"
            f" in steps of {decl['step']}"
        )
    if kind == "switch" and not isinstance(value, bool):
        return f"{decl['key']} is true or false"
    if kind == "text" and not isinstance(value, str):
        return f"{decl['key']} is text"
    return None


@dataclass
class Rpc:
    fn: Callable[..., Any]
    params: type[BaseModel] | None
    result: type[BaseModel] | None
    web: bool
    public: bool


@dataclass
class Handler:
    ext: str
    # None: a core event; else the extension whose event it is.
    source: str | None
    event: str
    fn: Callable[..., Any]
    order: int
    rank: int
    seq: int


@dataclass(frozen=True)
class RegisteredAgent:
    adapter: Any
    order: int
    # The extension that registered it.
    ext: str


@dataclass
class Loaded:
    manifest: Manifest
    rank: int
    agents: dict[str, RegisteredAgent] = field(default_factory=dict)
    rpcs: dict[str, Rpc] = field(default_factory=dict)
    events: dict[str, tuple[type[BaseModel] | None, bool]] = field(default_factory=dict)
    handlers: list[Handler] = field(default_factory=list)
    fields: dict[str, type[BaseModel] | None] = field(default_factory=dict)
    checks: list[Check] = field(default_factory=list)
    features: list[Feature] = field(default_factory=list)
    timers: list[tuple[float, Callable[[], Any]]] = field(default_factory=list)
    extractors: dict[str, Callable[..., Any]] = field(default_factory=dict)
    stops: list[Callable[[], Any]] = field(default_factory=list)
    module: str | None = None


@dataclass
class Row:
    id: str
    source: str
    manifest: Manifest | None
    status: str | None = None  # loaded, failed, skipped, off, shadowed
    reason: str | None = None
    shadows: bool = False


@dataclass
class LoadedSet:
    rows: list[Row] = field(default_factory=list)
    loaded: dict[str, Loaded] = field(default_factory=dict)
    # `hage doctor` only: what extensions that are off registered, for their features.
    off: dict[str, Loaded] = field(default_factory=dict)

    def handlers(self, source: str | None, event: str) -> list[Handler]:
        found = [
            h
            for x in self.loaded.values()
            for h in x.handlers
            if h.source == source and h.event == event
        ]
        return sorted(found, key=lambda h: (h.order, h.rank, h.seq))


def _after(prefix: str) -> str | None:
    """The first key that does not start with `prefix`; None when every larger key does."""
    head = prefix.rstrip("\U0010ffff")
    if not head:
        return None
    nxt = ord(head[-1]) + 1
    # Surrogates are not in UTF-8 text, so the next key after U+D7FF is U+E000.
    return head[:-1] + chr(0xE000 if nxt == 0xD800 else nxt)


class StateStore:
    """`hage.state`: one JSON key-value namespace per extension in hage.db. Its own
    connection, because plain handlers run in threads."""

    def __init__(self, db: Path) -> None:
        self._conn = sqlite3.connect(str(db), isolation_level=None, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS extension_state (ext TEXT NOT NULL, key TEXT NOT NULL,"
            " value TEXT NOT NULL, PRIMARY KEY (ext, key))"
        )
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get(self, ext: str, key: str, default: Any) -> Any:
        with self._lock:
            r = self._conn.execute(
                "SELECT value FROM extension_state WHERE ext = ? AND key = ?", (ext, key)
            ).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, ext: str, key: str, value: Any) -> None:
        text = json.dumps(value)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO extension_state VALUES (?, ?, ?)", (ext, key, text)
            )

    def delete(self, ext: str, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM extension_state WHERE ext = ? AND key = ?", (ext, key))

    def items(self, ext: str, prefix: str) -> list[tuple[str, Any]]:
        end = _after(prefix)
        with self._lock:
            if end is None:
                rows = self._conn.execute(
                    "SELECT key, value FROM extension_state WHERE ext = ? AND key >= ?"
                    " ORDER BY key",
                    (ext, prefix),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT key, value FROM extension_state WHERE ext = ? AND key >= ? AND key < ?"
                    " ORDER BY key",
                    (ext, prefix, end),
                ).fetchall()
        return [(k, json.loads(v)) for k, v in rows]


class _StateView:
    def __init__(self, store: StateStore, ext: str) -> None:
        self._store, self._ext = store, ext

    def get(self, key: str, default: Any = None) -> Any:
        return self._store.get(self._ext, key, default)

    def put(self, key: str, value: Any) -> None:
        self._store.put(self._ext, key, value)

    def delete(self, key: str) -> None:
        self._store.delete(self._ext, key)

    def items(self, prefix: str = "") -> list[tuple[str, Any]]:
        return self._store.items(self._ext, prefix)


class _StatePeek:
    """`hage.state.peek()`: reads only, and never creates hage.db. With no db or no state
    table, every read gives the default."""

    def __init__(self, db: Path, ext: str) -> None:
        self._db, self._ext = db, ext

    def _rows(self, sql: str, args: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        if not self._db.exists():
            return []
        con = sqlite3.connect(f"file:{self._db}?mode=ro", uri=True)
        try:
            if not con.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'extension_state'"
            ).fetchone():
                return []
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def get(self, key: str, default: Any = None) -> Any:
        rows = self._rows(
            "SELECT value FROM extension_state WHERE ext = ? AND key = ?", (self._ext, key)
        )
        return json.loads(rows[0][0]) if rows else default

    def items(self, prefix: str = "") -> list[tuple[str, Any]]:
        rows = self._rows(
            "SELECT key, value FROM extension_state WHERE ext = ? AND substr(key, 1, ?) = ?"
            " ORDER BY key",
            (self._ext, len(prefix), prefix),
        )
        return [(k, json.loads(v)) for k, v in rows]


def session_form_for(api: int, form: dict[str, Any]) -> dict[str, Any]:
    """The session form as an extension of level `api` knows it: before level 20, `name` is
    the derived line and there is no session name."""
    if api >= SESSION_NAMES_LEVEL:
        return form
    old = {k: v for k, v in form.items() if k not in ("name", "line")}
    return {**old, "name": form.get("line")}


class Backend:
    """What one extension's `Hage` object does, for one load."""

    def __init__(self, host: ExtensionHost, reg: Loaded) -> None:
        self.host = host
        self.reg = reg
        self.id = reg.manifest.id
        self.registering = True
        self._seq = itertools.count()

    # -- registration --------------------------------------------------------------

    def _recording(self) -> None:
        if not self.registering:
            raise OnlyInRegister(f"extension {self.id}: register only inside register(hage)")

    def _model(self, model: Any, what: str) -> None:
        if model is not None and not (isinstance(model, type) and issubclass(model, BaseModel)):
            raise TypeError(f"{what} is a pydantic model or None")

    def rpc(self, name: str, fn: Any, params: Any, result: Any, web: bool, public: bool) -> None:
        self._recording()
        if not callable(fn):
            raise TypeError(f"rpc {name!r}: fn is not callable")
        self._model(params, f"rpc {name!r} params")
        self._model(result, f"rpc {name!r} result")
        if name in self.reg.rpcs:
            raise ValueError(f"rpc {name!r} is registered twice")
        self.reg.rpcs[name] = Rpc(fn, params, result, web, public)

    def event(self, name: str, model: Any, public: bool) -> None:
        self._recording()
        self._model(model, f"event {name!r}")
        self.reg.events[name] = (model, public)

    def on(self, source: str | None, event: str, fn: Any, order: int) -> None:
        self._recording()
        if not callable(fn):
            raise TypeError(f"on {event!r}: fn is not callable")
        self.reg.handlers.append(
            Handler(self.id, source, event, fn, order, self.reg.rank, next(self._seq))
        )

    def on_stop(self, fn: Any) -> None:
        self._recording()
        if not callable(fn):
            raise TypeError("on_stop: fn is not callable")
        self.reg.stops.append(fn)

    def daemon_status(self) -> dict[str, Any] | None:
        from . import update

        self._serving()
        return update.daemon_status(self.host.paths)

    def every(self, seconds: float, fn: Any) -> None:
        self._recording()
        if not callable(fn):
            raise TypeError("every: fn is not callable")
        if not seconds > 0:
            raise ValueError(f"every: seconds must be more than 0, not {seconds!r}")
        self.reg.timers.append((seconds, fn))

    def extractor(self, key: str, fn: Any) -> None:
        self._recording()
        if not isinstance(key, str) or not ID.match(key):
            raise ValueError(f"extractor key {key!r}: lowercase letters, digits and -")
        if not callable(fn):
            raise TypeError(f"extractor {key!r}: handler is not callable")
        if key in self.reg.extractors:
            raise ValueError(f"extractor {key!r} is registered twice")
        self.reg.extractors[key] = fn

    def look_back(self, session_id: str, key: str) -> None:
        self._serving()
        if key not in self.reg.extractors:
            raise LookupError(f"extension {self.id} has no extractor {key!r}")
        if self.host.feed is not None:
            self.host.feed.look_back(session_id, f"{self.id}.{key}")

    def field(self, key: str, model: Any) -> None:
        self._recording()
        self._model(model, f"field {key!r}")
        self.reg.fields[key] = model

    def check(
        self,
        name: str,
        probe: Callable[[], Found],
        fix: str,
        commands: tuple[str, ...],
        kind: str,
        feature: DoctorFeature | None,
        off: Callable[[], str | None] | None = None,
    ) -> None:
        self._recording()
        check_id = f"{self.id}.{name}"

        def look(paths: Paths) -> Found:
            try:
                return probe()
            except Exception as exc:  # noqa: BLE001 - a broken probe is a finding
                return Found("broken", check_id, reason=f"the check failed: {exc}")

        switched = None if off is None else (lambda paths: off())
        self.reg.checks.append(Check(check_id, kind, Fix(fix, tuple(commands)), look, off=switched))
        if feature is not None:
            self.feature(name, feature, (name,))

    def declare(self, checks: tuple[Any, ...], features: tuple[Any, ...]) -> None:
        self._recording()
        if not all(isinstance(c, Check) for c in checks):
            raise TypeError("declare: checks are made with hage.agent_api")
        if not all(isinstance(f, Feature) for f in features):
            raise TypeError("declare: features are made with hage.agent_api")
        self.reg.checks += checks
        self.reg.features += features

    def register_agent(self, adapter: Any, order: int) -> None:
        self._recording()
        name = getattr(adapter, "agent_type", None)
        if not isinstance(name, str) or name not in self.reg.manifest.agents:
            raise ValueError(f"agent {name!r} is not in the agents of extension.json")
        if not _whole(order):
            raise TypeError("register: order is a whole number")
        if name in self.host.core_agents:
            raise ValueError(f"agent {name!r} is one of hage's core agents")
        taken = self.host.agents(self.host._building)
        if name in taken:
            raise ValueError(f"agent {name!r} is registered by the extension {taken[name].ext}")
        hook = getattr(adapter, "unprompted_turn_end", None)
        if hook is not None and self.reg.manifest.api < PROMPTED_TURN_END_LEVEL:
            try:
                adapter.unprompted_turn_end = lambda update, *, prompted=False: hook(update)
            except AttributeError as exc:
                raise ValueError(
                    f"agent {name!r}: hage cannot call its one-argument unprompted_turn_end"
                    f" ({exc}); declare API level {PROMPTED_TURN_END_LEVEL} and take `prompted`"
                ) from exc
        self.reg.agents[name] = RegisteredAgent(adapter, order, self.id)

    def agent(self, name: str) -> Any | None:
        self._serving()
        return self.host.agent(name)

    def agent_names(self) -> list[str]:
        self._serving()
        return self.host.agent_names()

    def models_seen(self, agent: str, catalog: Any) -> None:
        self._serving()
        if agent not in self.reg.manifest.agents:
            raise ValueError(f"agent {agent!r} is not in the agents of extension.json")
        if not isinstance(catalog, ModelCatalog):
            raise TypeError("seen: catalog is a hage.agent_api.ModelCatalog")
        self.host.on_loop(lambda core: core.models_seen(agent, catalog))

    def feature(self, name: str, f: DoctorFeature, needs: tuple[str, ...]) -> None:
        self._recording()
        own = {c.id for c in self.reg.checks}
        ids = tuple(f"{self.id}.{n}" if f"{self.id}.{n}" in own else n for n in needs)
        self.reg.features.append(
            Feature(
                f"{self.id}.{name}",
                f.words,
                f.level,
                f.group or self.id,
                f.impact,
                (needs_checks(*ids),),
            )
        )

    # -- services ------------------------------------------------------------------

    def _serving(self) -> None:
        if self.registering:
            raise NotInRegister(
                f"extension {self.id}: register(hage) only records; use"
                " services in the handlers it records"
            )

    def emit(self, name: str, data: Any) -> None:
        self._serving()
        self.host.emit(self.reg, name, data)

    def set_field(self, session_id: str, key: str, value: Any) -> None:
        self._serving()
        self.host.set_field(self.reg, session_id, key, value)

    def ui(
        self, kind: str, session_id: str | None, key: str, text: str | None, **look: Any
    ) -> None:
        self._serving()
        self.host.set_ui(self.reg, kind, session_id, key, text, look)

    def notice(self, text: str, tone: str) -> None:
        self._serving()
        self.host.notice(self.reg, text, tone)

    def sessions(self, session_id: str | None) -> list[dict[str, Any]]:
        self._serving()
        api = self.reg.manifest.api

        def listed(core: Core) -> list[dict[str, Any]]:
            return core.sessions(session_id)

        if session_id is None:
            found = self.host.on_loop(listed)
        else:
            found = self.host.on_loop_warmed(session_id, listed)
        return [session_form_for(api, f) for f in found]

    def resolve(self, handle: str) -> dict[str, Any]:
        self._serving()
        return session_form_for(
            self.reg.manifest.api,
            self.host.on_loop_warmed(handle, lambda core: core.resolve(handle)),
        )

    def forgotten(self) -> list[dict[str, Any]]:
        self._serving()
        return self.host.on_loop(lambda core: core.forgotten())

    def restore(self, handle: str) -> dict[str, Any]:
        self._serving()
        return self.host.on_loop(lambda core: core.restore(handle))

    def inventory(
        self, scan: bool, inventory_id: str | None, offset: int, limit: int
    ) -> dict[str, Any]:
        self._blocking("sessions.inventory")
        params = {"scan": scan, "inventoryId": inventory_id, "offset": offset, "limit": limit}
        return self.host.on_core_async(lambda core: core.inventory(params))

    def background_jobs(self, session_id: str) -> dict[str, Any]:
        self._blocking("sessions.backgroundJobs")
        return self.host.on_core_async(lambda core: core.background_jobs(session_id))

    def stored_turns(self, session_id: str) -> list[dict[str, Any]]:
        self._blocking("sessions.storedTurns")
        return self.host.on_core_async(lambda core: core.stored_turns(session_id))

    def adopt(self, inventory_id: str, agent: str, agent_session_id: str) -> dict[str, Any]:
        self._serving()
        return self.host.on_loop(
            lambda core: core.adopt_inventory(inventory_id, agent, agent_session_id)
        )

    def adopt_binding(self, agent: str, agent_session_id: str) -> dict[str, Any]:
        self._blocking("sessions.adoptBinding")
        return self.host.on_core_async(lambda core: core.adopt_binding(agent, agent_session_id))

    def resume(
        self,
        session_id: str,
        model: str | None = None,
        effort: str | None = None,
        caller: str | None = None,
    ) -> dict[str, Any]:
        self._blocking("sessions.resume")
        return self.host.on_core_async(lambda core: core.resume(session_id, model, effort, caller))

    def disk_read(
        self, agent: str, agent_session_id: str, cursor: dict[str, Any] | None, budget: int
    ) -> dict[str, Any]:
        self._blocking("transcripts.disk")
        return self.host.on_core_async(
            lambda core: core.disk_read(agent, agent_session_id, cursor, budget)
        )

    def written(self, agent: str, path: str) -> dict[str, Any]:
        self._blocking("transcripts.written")
        return self.host.on_core_async(lambda core: core.written(agent, path))

    def fold_name(self, text: str, session_id: str | None) -> str | None:
        self._serving()
        return self.host.on_loop(lambda core: core.fold_name(text, session_id))

    def name_sources(self, session_id: str) -> list[dict[str, str]]:
        self._serving()
        return self.host.on_loop(lambda core: core.name_sources(session_id))

    def transcript(
        self, session_id: str, cursor: dict[str, Any] | None, budget: int, *, tail: bool
    ) -> dict[str, Any]:
        self._serving()
        adapter, path = self._adapter_and_path(session_id)
        read = (
            adapter.read_tail(path, budget)
            if tail
            else adapter.read_session(path, Cursor(**cursor) if cursor else None, budget)
        )
        return {
            "updates": read.updates,
            "cursor": {k: v for k, v in asdict(read.cursor).items() if k != "journal"},
            "offset": read.cursor.offset,
            "reset": read.reset,
            "truncated": read.truncated,
        }

    def transcript_records(self, session_id: str) -> dict[str, Any]:
        self._serving()
        adapter, path = self._adapter_and_path(session_id)
        return {"agent": adapter.agent_type, "records": adapter.read_records(path)}

    def _adapter_and_path(self, session_id: str) -> tuple[Any, str]:
        """The session's adapter and read path. From a thread the look runs off the loop; on the
        loop (an async handler) only the paths already held answer."""
        if self.host.in_loop_thread():
            return self.host.on_loop(lambda core: core.transcript_held(session_id))
        return self.host.on_core_async(lambda core: core.transcript_of(session_id), RPC_TIMEOUT)

    def model(self) -> _Model | None:
        self._serving()
        if self.host.core is None or self.host.current.loaded.get(self.id) is not self.reg:
            return None
        return self.host.core.model(
            lambda kind, measured: self.host.on_loop(
                lambda core: core.log_model_call(f"{self.id}:{kind}", measured)
            )
        )

    def artifacts(self, session_id: str | None, status: Any) -> list[dict[str, Any]]:
        self._serving()
        return self.host.on_loop(lambda core: core.artifacts(session_id, status))

    def artifact(self, artifact_id: int) -> dict[str, Any] | None:
        self._serving()
        return self.host.on_loop(lambda core: core.artifact(artifact_id))

    def describe_artifact(self, artifact_id: int, text: str | None) -> dict[str, Any]:
        self._serving()
        return self.host.on_loop(lambda core: core.describe_artifact(artifact_id, text))

    def _blocking(self, what: str) -> None:
        self._serving()
        if self.host.in_loop_thread():
            raise RuntimeError(
                f"hage.{what} waits for the daemon: call it from a"
                " plain handler, not an async def one"
            )

    def prompt(
        self,
        session_id: str,
        text: str,
        sender: str | None,
        hop: Any,
        if_idle: bool,
        wake: bool,
        wake_note: str | None,
        queue: bool,
        origin: Origin | None = None,
        rule: str | None = None,
        channel: bool = True,
    ) -> dict[str, Any]:
        self._blocking("sessions.prompt")
        if not isinstance(text, str) or not text:
            raise ValueError("prompt: text must be a non-empty string")
        if not isinstance(hop, int) or isinstance(hop, bool) or hop < 0:
            raise ValueError(f"prompt: hop is a whole number of 0 or more, not {hop!r}")
        if sender is not None and not isinstance(sender, str):
            raise ValueError(f"prompt: sender is a string or None, not {sender!r}")
        if wake_note is not None and not (isinstance(wake_note, str) and wake_note.strip()):
            raise ValueError(f"prompt: wakeNote is a non-empty string or None, not {wake_note!r}")
        if origin not in (None, ORIGIN_PREPARED_REPLY, ORIGIN_ACTING_RULE):
            raise ValueError(
                f"prompt: origin is {ORIGIN_PREPARED_REPLY!r}, {ORIGIN_ACTING_RULE!r} or None,"
                f" not {origin!r}"
            )
        if origin == ORIGIN_ACTING_RULE:
            if not (isinstance(rule, str) and rule.strip()):
                raise ValueError("prompt: an acting rule prompt needs the rule's id")
            if wake:
                raise ValueError("prompt: an acting rule never wakes a session")
        elif rule is not None:
            raise ValueError("prompt: a rule goes only with origin 'acting rule'")
        return self.host.on_core_async(
            lambda core: core.prompt(
                session_id,
                text,
                extension=self.id,
                sender=sender,
                hop=hop,
                if_idle=bool(if_idle),
                wake=bool(wake),
                wake_note=wake_note,
                channel=bool(channel) and self.reg.manifest.api >= CHANNEL_LEVEL,
                queue=bool(queue) and self.reg.manifest.api >= QUEUE_LEVEL,
                queue_only_channel=self.reg.manifest.api >= QUEUE_ONLY_LEVEL,
                origin=origin,
                rule=rule,
            )
        )

    def stop(self, session_id: str, if_idle: bool) -> dict[str, Any]:
        self._blocking("sessions.stop")
        return self.host.on_core_async(
            lambda core: core.stop(session_id, extension=self.id, if_idle=bool(if_idle))
        )

    def cancel(self, session_id: str, request_id: str) -> dict[str, Any]:
        self._blocking("sessions.cancel")
        if not (isinstance(request_id, str) and request_id):
            raise ValueError(f"cancel: requestId is a non-empty string, not {request_id!r}")
        return self.host.on_core_async(
            lambda core: core.cancel(session_id, extension=self.id, request_id=request_id)
        )

    def turn(self, session_id: str) -> dict[str, Any] | None:
        self._serving()
        return self.host.on_loop(lambda core: core.turn(session_id))

    def turns(self) -> list[dict[str, Any]]:
        self._serving()
        return self.host.on_loop(lambda core: core.turns())

    def brief(self, active_since: float | None, ids: list[str]) -> list[dict[str, Any]]:
        self._serving()
        return self.host.on_loop(lambda core: core.session_brief(active_since, ids))

    def ask(self, ask_id: str) -> dict[str, Any] | None:
        self._serving()
        return self.host.on_loop(lambda core: core.ask(ask_id))

    def pending_asks(self) -> list[dict[str, Any]]:
        self._serving()
        return self.host.on_loop(lambda core: core.pending_asks())

    def task(self, handle: str) -> dict[str, Any] | None:
        self._serving()
        return self.host.on_loop(lambda core: core.task(handle))

    def tasks(self) -> list[dict[str, Any]]:
        self._serving()
        return self.host.on_loop(lambda core: core.tasks())

    def archive(self, session_id: str, archived: bool) -> None:
        self._serving()
        self.host.on_loop(lambda core: core.archive(session_id, archived))

    def home(self) -> str:
        return str(self.host.paths.home)

    def attention(self, session_id: str, value: Any) -> None:
        self._serving()
        if value not in ("unseen", None):
            raise ValueError(f"session.attention: the value is 'unseen' or None, not {value!r}")
        self.host.set_unseen(self.reg, session_id, value == "unseen")

    def act_on_ask(self, ask_id: str, answers: Any, rule: Any) -> dict[str, Any]:
        self._blocking("asks.answer")
        if not (isinstance(ask_id, str) and ask_id):
            raise ValueError(f"asks.answer: askId is a non-empty string, not {ask_id!r}")
        if not (isinstance(rule, str) and rule.strip()):
            raise ValueError(f"asks.answer: rule is the acting rule's id, not {rule!r}")
        return self.host.on_loop(lambda core: core.act_on_ask(ask_id, answers, rule=rule.strip()))

    def create(
        self,
        agent: str,
        *,
        cwd: str | None,
        name: str,
        model: str | None,
        standing: str | None,
        task: str | None,
        fixed_name: bool,
        effort: str | None = None,
        mode: str | None = None,
        prompt: str | None = None,
        sender: str | None = None,
        fork_of: str | None = None,
        started_by: str | None = None,
        indexed: bool = True,
    ) -> dict[str, Any]:
        self._blocking("session.create")
        if not indexed and self.reg.manifest.api < FORGET_LEVEL:
            raise ValueError(f"create: indexed=False needs API level {FORGET_LEVEL}")
        required = [("agent", agent), ("name", name)]
        if fork_of is None or cwd is not None:
            required.append(("cwd", cwd))
        for what, value in required:
            if not (isinstance(value, str) and value.strip()):
                raise ValueError(f"create: {what} is a non-empty string, not {value!r}")
        for what, value in (
            ("model", model),
            ("standing", standing),
            ("task", task),
            ("effort", effort),
            ("mode", mode),
            ("prompt", prompt),
            ("sender", sender),
            ("forkOf", fork_of),
            ("startedBy", started_by),
        ):
            if value is not None and not (isinstance(value, str) and value.strip()):
                raise ValueError(f"create: {what} is a non-empty string or None, not {value!r}")
        if not isinstance(fixed_name, bool):
            raise ValueError(f"create: fixedName is True or False, not {fixed_name!r}")
        return self.host.on_core_async(
            lambda core: core.create(
                agent,
                extension=self.id,
                cwd=cwd,
                name=name,
                model=model,
                standing=standing,
                task=task,
                fixed_name=fixed_name,
                effort=effort,
                mode=mode,
                prompt=prompt,
                sender=sender,
                fork_of=fork_of,
                started_by=started_by,
                indexed=bool(indexed),
            )
        )

    def forget(self, session_id: str) -> dict[str, Any]:
        self._blocking("sessions.forget")
        if self.reg.manifest.api < FORGET_LEVEL:
            raise ValueError(f"sessions.forget needs API level {FORGET_LEVEL}")
        return self.host.on_loop(lambda core: core.forget(session_id))

    def state(self) -> _StateView:
        self._serving()
        return _StateView(self.host.state_store(), self.id)

    def state_peek(self) -> _StatePeek:
        self._serving()
        return _StatePeek(self.host.paths.db, self.id)

    def setting(self, key: str) -> Any:
        return self.host.setting(self.reg.manifest, key)

    def core_setting(self, key: str) -> Any:
        return self.host.core_setting(key)

    def meta(self, id_: str, version: int | None) -> dict[str, Any] | None:
        return self.host.meta(id_, version)

    def metas(self) -> list[dict[str, Any]]:
        return self.host.metas()

    def call_other(self, id_: str, method: str, params: Any) -> Any:
        self._serving()
        if self.host.in_loop_thread():
            raise RuntimeError("in an async handler, use await hage.ext(id).acall(...)")
        return self.host.on_loop_async(
            lambda: self.host.call(id_, method, _plain(params), Call("daemon", self.id))
        )

    async def acall_other(self, id_: str, method: str, params: Any) -> Any:
        self._serving()
        return await self.host.call(id_, method, _plain(params), Call("daemon", self.id))


def _plain(value: Any) -> Any:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else value


def _problems(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, e['loc'])) or 'params'}: {e['msg']}" for e in exc.errors()
    )


def _checked(model: type[BaseModel] | None, value: Any, what: str, *, absent: Any = None) -> Any:
    """The model instance, or ValueError naming what is wrong. `absent` stands for None."""
    if model is None:
        if value not in (None, {}):
            raise ValueError(f"{what}: no data is declared")
        return None
    if isinstance(value, model):
        return value
    try:
        return model.model_validate(absent if value is None else value)
    except ValidationError as exc:
        raise ValueError(f"{what}: {_problems(exc)}") from None


def _cycle(start: str, graph: dict[str, list[str]], members: set[str]) -> list[str]:
    path, seen = [start], {start}
    while True:
        nxt = next((n for n in sorted(graph[path[-1]]) if n in members), None)
        if nxt is None:
            return path
        if nxt in seen:
            return path[path.index(nxt) :] + [nxt]
        path.append(nxt)
        seen.add(nxt)


def _cyclic(graph: dict[str, list[str]]) -> dict[str, str]:
    """Each id in a needs cycle, with the cycle in words. Tarjan's strongly connected parts."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: dict[str, str] = {}
    counter = itertools.count()

    def visit(v: str) -> None:
        index[v] = low[v] = next(counter)
        stack.append(v)
        on.add(v)
        for w in graph[v]:
            if w not in graph:
                continue
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            part = set()
            while True:
                w = stack.pop()
                on.discard(w)
                part.add(w)
                if w == v:
                    break
            if len(part) > 1 or v in graph[v]:
                words = " → ".join(_cycle(min(part), graph, part))
                out.update({m: words for m in part})

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return out


def _daemon_settings(paths: Paths) -> dict[str, Any]:
    try:
        loaded = json.loads(paths.settings.read_text())
    except OSError, ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def disabled(paths: Paths) -> list[str]:
    ids = _daemon_settings(paths).get("disabledExtensions")
    return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def find(builtins: Path, local: Path) -> list[Row]:
    """A row for each extension folder, built-ins first; a built-in with a local copy is
    shadowed. Reads only the folders."""
    rows: list[Row] = []
    for source, root in (("built-in", builtins), ("local", local)):
        if not root.is_dir():
            continue
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            if folder.name.startswith((".", "_")) or _only_pycache(folder):
                continue
            try:
                rows.append(Row(folder.name, source, read_manifest(folder, source)))
            except BadManifest as exc:
                rows.append(Row(folder.name, source, None, "failed", str(exc)))
    local_ids = {r.id for r in rows if r.source == "local"}
    for r in rows:
        if r.source == "built-in" and r.id in local_ids:
            r.status, r.reason = "shadowed", "a local copy replaces it"
        elif r.source == "local" and any(b.id == r.id for b in rows if b.source == "built-in"):
            r.shadows = True
    return rows


def offline_commands(paths: Paths) -> dict[str, Manifest]:
    """Each command → the manifest of the extension that gives it, from the extension folders
    and the settings file alone, with no daemon: not shadowed, failed, off, at another API level,
    or with a `needs` that is not there. A daemon can differ only by an extension that failed in
    its load."""
    off = set(disabled(paths))
    ready = {
        r.id: r.manifest
        for r in find(BUILTINS, paths.home / "extensions")
        if r.status is None
        and r.manifest is not None
        and r.id not in off
        and OLDEST_API_LEVEL <= r.manifest.api <= API_LEVEL
    }
    while missing := [i for i, m in ready.items() if not set(m.needs) <= set(ready)]:
        for i in missing:
            del ready[i]
    return {name: m for m in ready.values() for name in m.commands if name not in CORE_COMMANDS}


class ExtensionHost:
    def __init__(
        self, paths: Paths, *, core: Core | None = None, builtins: Path | None = None
    ) -> None:
        self.paths = paths
        self.core = core
        self.builtins = builtins if builtins is not None else BUILTINS
        self.current = LoadedSet()
        self._pages: list[Any] = []
        self._building: LoadedSet | None = None
        self._building_thread: int | None = None
        self._pool = ThreadPoolExecutor(HANDLER_THREADS, thread_name_prefix="hage-ext")
        self._state_lock = threading.Lock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None
        self._state: StateStore | None = None
        # Events reach handlers in the order they happened, one event at a time.
        self._events: asyncio.Queue[tuple[str | None, str, Any, bool]] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._timers: list[asyncio.Task[None]] = []
        self._in_flight: set[concurrent.futures.Future[Any]] = set()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._hint_ids: set[str] = set()
        self._hint_all = False
        self._hint_timer: asyncio.TimerHandle | None = None
        self._fields: dict[str, dict[str, dict[str, Any]]] = {}
        # Session id -> the ids of the extensions that mark it unseen (level 44).
        self._unseen: dict[str, set[str]] = {}
        self._fields_lock = threading.Lock()
        # Extension id -> its last standing text dropped at the limit, for `hage doctor`.
        self.standing_drops: dict[str, dict[str, Any]] = {}
        # Tier-1 UI from daemon halves: (kind, ext, sessionId, key) → entry, in the order set.
        self._ui: dict[tuple[str, str, str | None, str], dict[str, Any]] = {}
        self._ui_hint = False
        self._reloading = asyncio.Lock()
        self.counts: dict[str, dict[str, Any]] = {}
        self.page_failures: dict[str, dict[str, Any]] = {}
        # Set by the daemon only.
        self.feed: MessageFeed | None = None
        # Agent names the core still has as its own adapters: no extension may take one.
        self.core_agents: frozenset[str] = frozenset()
        # Per adapter extension, whether it was loaded and its files, when the daemon took
        # its agents: a change shows "restart needed" (`pin_agents`).
        self._pinned: dict[str, tuple[bool, list[Any]]] | None = None

    @property
    def local(self) -> Path:
        return self.paths.home / "extensions"

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self._loop_thread = threading.get_ident()
        self._worker = loop.create_task(self._work())

    async def close(self) -> None:
        self._stop_timers()
        self._stop_copies(self.current, LoadedSet())
        if self._in_flight:
            # Work in the pool may still call onto the loop: let it end while the loop runs.
            await asyncio.wait(
                [asyncio.wrap_future(f) for f in self._in_flight.copy()], timeout=EVENT_TIMEOUT
            )
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None
        self._pool.shutdown(wait=False, cancel_futures=True)
        if self._state is not None:
            self._state.close()
            self._state = None

    def _stop_copies(self, old: LoadedSet, keep: LoadedSet) -> None:
        """The `on_stop` hooks of each copy of `old` that `keep` does not have, once each, then
        the copy's modules leave `sys.modules`."""
        for id_, reg in old.loaded.items():
            if keep.loaded.get(id_) is reg:
                continue
            stops, reg.stops = reg.stops, []
            for fn in stops:
                try:
                    fn()
                except Exception:  # noqa: BLE001 - one hook must not keep the others from running
                    log.exception("extension %s: a stop hook failed", id_)
            self._unimport_copy(reg)
        for id_, reg in old.off.items():
            if keep.off.get(id_) is not reg:
                self._unimport_copy(reg)

    def _unimport_copy(self, reg: Loaded) -> None:
        if reg.module is not None:
            self._unimport(reg.module)
            reg.module = None

    def _stop_timers(self) -> None:
        for task in self._timers:
            task.cancel()
        self._timers = []

    def _start_timers(self) -> None:
        """The timers of the set now loaded; those of the set before stop."""
        if self.loop is None:
            return
        self._stop_timers()
        for reg in self.current.loaded.values():
            for seconds, fn in reg.timers:
                self._timers.append(self.loop.create_task(self._tick(reg, seconds, fn)))

    async def _tick(self, reg: Loaded, seconds: float, fn: Callable[[], Any]) -> None:
        """Each tick waits for the one before: a slow tick delays the next, never overlaps it."""
        id_ = reg.manifest.id
        while True:
            await asyncio.sleep(seconds)
            if self.current.loaded.get(id_) is not reg:
                return
            try:
                if inspect.iscoroutinefunction(fn):
                    await fn()
                else:
                    await self._in_pool(fn)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - logged and counted, never raised
                error = f"timer: {type(exc).__name__}: {exc}"
                log.exception("extension %s: %s", id_, error)
                self._count(id_, "failures", error)

    async def drain(self) -> None:
        """Wait until every event so far, and every event they caused, is handled."""
        await self._events.join()

    async def _work(self) -> None:
        while True:
            source, name, data, public = await self._events.get()
            try:
                # Taken now, not when queued: an event after a reload goes to the new set.
                if source is None or source in self.current.loaded:
                    handlers = [
                        h
                        for h in self.current.handlers(source, name)
                        if source is None or public or h.ext == source
                    ]
                    await self._handle(
                        handlers, data, name if source is None else f"{source}.{name}"
                    )
            finally:
                self._events.task_done()

    # -- settings files ------------------------------------------------------------

    def disabled(self) -> list[str]:
        return disabled(self.paths)

    def set_disabled(self, id_: str, off: bool) -> None:
        stored = _daemon_settings(self.paths)
        ids = [i for i in self.disabled() if i != id_] + ([id_] if off else [])
        stored["disabledExtensions"] = sorted(ids)
        temp = self.paths.settings.with_name(self.paths.settings.name + ".tmp")
        temp.write_text(json.dumps(stored, indent=2) + "\n")
        temp.replace(self.paths.settings)

    # -- finding and loading -------------------------------------------------------

    def _build(self, register_off: bool) -> LoadedSet:
        rows = find(self.builtins, self.local)
        for r in rows:
            if r.status == "shadowed":
                log.warning("extension %s: local copy shadows built-in", r.id)
        active = {r.id: r for r in rows if r.status != "shadowed"}
        disabled = set(self.disabled())
        for r in active.values():
            if r.status is None and r.id in disabled:
                r.status = "off"
            elif r.status is None and not OLDEST_API_LEVEL <= r.manifest.api <= API_LEVEL:
                r.status = "skipped"
                r.reason = (
                    f"needs API level {r.manifest.api}; hage has {API_LEVEL}"
                    if r.manifest.api > API_LEVEL
                    else f"needs API level {r.manifest.api}; the oldest hage supports is"
                    f" {OLDEST_API_LEVEL}"
                )
        todo = {i: r for i, r in active.items() if r.status is None}
        graph = {i: list(r.manifest.needs) for i, r in todo.items()}
        for i, words in _cyclic(graph).items():
            todo[i].status, todo[i].reason = "skipped", f"in a needs cycle: {words}"
            del todo[i]
        done = LoadedSet(rows=rows)
        self._building, self._building_thread = done, threading.get_ident()
        try:
            for r in self._order(todo):
                r.status, r.reason = self._needs_met(r, active)
                if r.status is None:
                    self._load_one(r, done, len(done.loaded))
        finally:
            self._building = None
        if register_off:
            for r in active.values():
                if r.status == "off" and r.manifest.daemon:
                    off = Loaded(r.manifest, -1)
                    if self._register(r, off) is None:
                        done.off[r.id] = off
        return done

    def _order(self, todo: dict[str, Row]) -> list[Row]:
        """A topological sort of `needs`, then of `wants` where it has no cycle; built-ins
        first, then local, each by id."""
        key = {i: (r.source != "built-in", i) for i, r in todo.items()}
        waiting = {i: {n for n in r.manifest.needs if n in todo} for i, r in todo.items()}
        wanting = {i: {n for n in r.manifest.wants if n in todo} for i, r in todo.items()}
        out: list[Row] = []
        while waiting:
            free = [i for i, w in waiting.items() if not w]
            ready = min([i for i in free if not wanting[i]] or free, key=key.__getitem__)
            out.append(todo[ready])
            del waiting[ready]
            for w in (*waiting.values(), *wanting.values()):
                w.discard(ready)
        return out

    def _needs_met(self, r: Row, active: dict[str, Row]) -> tuple[str | None, str | None]:
        for need, wanted in r.manifest.needs.items():
            target = active.get(need)
            if target is None:
                return "skipped", f"needs {need}, which is not found"
            shadow = " (local copy shadows built-in)" if target.shadows else ""
            if target.status == "off":
                return "skipped", f"needs {need}, which is off"
            if target.status == "failed":
                return "skipped", f"needs {need}, which failed{shadow}"
            if target.status != "loaded":
                return "skipped", f"needs {need}, which is {target.status}{shadow}"
            m = target.manifest
            if wanted > m.version:
                return "skipped", f"needs {need} {wanted}, has {m.version}{shadow}"
            if wanted < m.oldest:
                return "skipped", (
                    f"needs {need} {wanted}; the oldest it supports is {m.oldest}{shadow}"
                )
        return None, None

    def _load_one(self, r: Row, done: LoadedSet, rank: int) -> None:
        reg = Loaded(r.manifest, rank)
        error = self._command_clash(r.manifest, done)
        if error is None and r.manifest.daemon:
            error = self._register(r, reg)
        if error is not None:
            r.status, r.reason = "failed", error
            log.error("extension %s failed to load: %s", r.id, error)
            return
        r.status = "loaded"
        done.loaded[r.id] = reg

    @staticmethod
    def _command_clash(m: Manifest, done: LoadedSet) -> str | None:
        for name in m.commands:
            if name in CORE_COMMANDS:
                return f"command {name!r} is a core command"
            other = next((i for i, x in done.loaded.items() if name in x.manifest.commands), None)
            if other is not None:
                return f"command {name!r} is already the command of {other}"
        return None

    def _register(self, r: Row, reg: Loaded) -> str | None:
        m = r.manifest
        name = f"hage.ext.{m.id.replace('-', '_')}_{next(_imports)}"
        spec = importlib.util.spec_from_file_location(
            name, m.folder / m.daemon, submodule_search_locations=[str(m.folder)]
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        # A .pyc keyed on mtime seconds and size can hide an edit made in the same second.
        writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(module)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - its failure stays in it
            self._unimport(name)
            return f"import: {type(exc).__name__}: {exc}"
        finally:
            sys.dont_write_bytecode = writes
        register = getattr(module, "register", None)
        if not callable(register):
            self._unimport(name)
            return f"no register(hage) in {m.daemon}"
        backend = Backend(self, reg)
        try:
            made = register(Hage(backend))
            if inspect.isawaitable(made):
                if inspect.iscoroutine(made):
                    made.close()
                raise TypeError("register(hage) is sync; it only records")
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            self._unimport(name)
            return f"register: {type(exc).__name__}: {exc}"
        finally:
            backend.registering = False
        missing = next(
            (
                f"command {c!r}: no method {fn!r}"
                for c, fn in m.commands.items()
                if fn not in reg.rpcs
            ),
            None,
        )
        if missing is not None:
            self._unimport(name)
        else:
            reg.module = name
        return missing

    @staticmethod
    def _unimport(name: str) -> None:
        for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
            del sys.modules[key]

    def load(self, *, register_off: bool = False) -> dict[str, Any]:
        """Build a new set and swap it in, in one step. Counts and page-half reports
        start again."""
        new = self._build(register_off)
        before, self._pages = self._pages, self._page_fingerprint(new)
        old, self.current = self.current, new
        self.counts = {}
        self.page_failures = {}
        self._start_timers()
        self._stop_copies(old, new)
        if self.feed is not None:
            self.feed.loaded()
        with self._fields_lock:
            for per_session in self._fields.values():
                for gone in set(per_session) - set(new.loaded):
                    del per_session[gone]
            for marks in self._unseen.values():
                marks &= set(new.loaded)
            gone_ui = [k for k in self._ui if k[1] not in new.loaded]
            for k in gone_ui:
                del self._ui[k]
        if gone_ui:
            self._ui_changed()
        result: dict[str, Any] = {"loaded": list(new.loaded), "pageChanged": self._pages != before}
        for status in ("failed", "skipped", "off"):
            result[status] = [
                {"id": r.id, "reason": r.reason} for r in new.rows if r.status == status
            ]
        return result

    async def reload(self, started_by: str | None = None) -> dict[str, Any]:
        """One at a time: a second request waits for the first, then runs."""
        async with self._reloading:
            result = self.load()
        self.hint(
            "extensions.changed", {"pageChanged": result["pageChanged"], "startedBy": started_by}
        )
        return result

    @staticmethod
    def _page_fingerprint(s: LoadedSet) -> list[Any]:
        """What the page loads: every file of a page half but the daemon's Python."""
        out = []
        for id_, x in s.loaded.items():
            if x.manifest.page is None:
                continue
            files = []
            for p in x.manifest.folder.rglob("*"):
                if p.suffix in (".py", ".pyc") or "__pycache__" in p.parts:
                    continue
                with contextlib.suppress(OSError):
                    if p.is_file():
                        st = p.stat()
                        files.append(
                            (str(p.relative_to(x.manifest.folder)), st.st_mtime_ns, st.st_size)
                        )
            out.append((id_, x.manifest.source, x.manifest.page, x.manifest.style, sorted(files)))
        return out

    # -- what is loaded --------------------------------------------------------------

    def rows(self) -> list[dict[str, Any]]:
        order = {i: n for n, i in enumerate(self.current.loaded)}
        rows = sorted(
            self.current.rows,
            key=lambda r: (r.id not in order, order.get(r.id, 0), r.id, r.source != "local"),
        )
        return [self._row(r) for r in rows]

    def _row(self, r: Row) -> dict[str, Any]:
        m = r.manifest
        return {
            "id": r.id,
            "source": r.source,
            "shadows": r.shadows,
            "status": r.status,
            "reason": r.reason,
            "name": m.name if m else None,
            "description": m.description if m else None,
            "version": m.version if m else None,
            "oldestVersion": m.oldest if m else None,
            "api": m.api if m else None,
            "halves": [h for h in ("daemon", "page") if m and getattr(m, h)],
            "folder": str(m.folder) if m else None,
            "page": ({"file": m.page, "style": m.style} if m and m.page else None),
            "needs": dict(m.needs) if m else {},
            "wants": list(m.wants) if m else [],
            "settings": list(m.settings) if m else [],
            "handlerFailures": self.counts.get(r.id) if r.status == "loaded" else None,
            "pageFailure": self.page_failures.get(r.id) if r.status == "loaded" else None,
            "public": self._public(r.id),
            "extractors": self._extractors(r.id),
            "commands": dict(m.commands) if m else {},
            "agents": list(m.agents) if m else [],
            "sessionData": list(m.session_data) if m else [],
            "restartNeeded": self.restart_needed(r),
        }

    def _extractors(self, id_: str) -> list[dict[str, Any]] | None:
        """Each extractor with its failures since the last load and its gaps."""
        x = self.current.loaded.get(id_)
        if x is None:
            return None
        return [
            {
                "key": key,
                "id": f"{id_}.{key}",
                **(
                    self.feed.health(f"{id_}.{key}")
                    if self.feed is not None
                    else {**NO_TROUBLE, "gaps": 0}
                ),
            }
            for key in x.extractors
        ]

    def _public(self, id_: str) -> dict[str, list[str]] | None:
        """What other extensions may use; a page half checks it, the daemon checks its own."""
        x = self.current.loaded.get(id_)
        if x is None:
            return None
        return {
            "methods": [n for n, r in x.rpcs.items() if r.public],
            "events": [n for n, (_, public) in x.events.items() if public],
        }

    def meta(self, id_: str, version: int | None = None) -> dict[str, Any] | None:
        x = self._visible().loaded.get(id_)
        if x is None:
            return None
        m = x.manifest
        if version is not None and not m.oldest <= version <= m.version:
            return None
        return {
            "id": m.id,
            "name": m.name,
            "version": m.version,
            "oldestVersion": m.oldest,
            "source": "builtin" if m.source == "built-in" else "local",
        }

    def metas(self) -> list[dict[str, Any]]:
        return [self.meta(i) for i in self._visible().loaded]

    def _visible(self) -> LoadedSet:
        """Inside `register`, the set being built: what loaded before this extension."""
        building = self._building
        if building is not None and threading.get_ident() == self._building_thread:
            return building
        return self.current

    def contract(self, id_: str) -> dict[str, Any]:
        x = self.current.loaded.get(id_)
        if x is None:
            raise KeyError(id_)

        def schema(model: type[BaseModel] | None) -> Any:
            return model.model_json_schema() if model else None

        return {
            "id": id_,
            "version": x.manifest.version,
            "oldestVersion": x.manifest.oldest,
            "methods": {
                f"ext.{id_}.{n}": {
                    "params": schema(r.params),
                    "result": schema(r.result),
                    "web": r.web,
                    "public": r.public,
                }
                for n, r in x.rpcs.items()
            },
            "events": {
                f"{id_}.{n}": {"data": schema(m), "public": p} for n, (m, p) in x.events.items()
            },
            "fields": {k: schema(m) for k, m in x.fields.items()},
        }

    # -- coding agents ---------------------------------------------------------------

    def agents(self, loaded: LoadedSet | None = None) -> dict[str, RegisteredAgent]:
        """The agents that loaded extensions registered, by `order`."""
        found = [a for x in (loaded or self.current).loaded.values() for a in x.agents.values()]
        return {a.adapter.agent_type: a for a in sorted(found, key=lambda a: a.order)}

    def agent(self, name: str) -> Any | None:
        """An agent that is on: in the daemon, the one it took at its start."""
        if self.core is not None:
            return self.on_loop(lambda core: core.agent(name))
        found = self.agents().get(name)
        return found.adapter if found else None

    def agent_names(self) -> list[str]:
        if self.core is not None:
            return self.on_loop(lambda core: core.agent_names())
        return list(self.agents())

    def pin_agents(self) -> None:
        """The daemon took its agents from this load: a later change to an adapter
        extension needs a restart."""
        self._pinned = {
            r.id: self._adapter_state(r)
            for r in self.current.rows
            if r.manifest and r.manifest.agents and r.status != "shadowed"
        }

    def _adapter_state(self, r: Row) -> tuple[bool, list[Any]]:
        files = []
        for p in r.manifest.folder.rglob("*"):
            if p.suffix == ".pyc" or "__pycache__" in p.parts:
                continue
            with contextlib.suppress(OSError):
                if p.is_file():
                    st = p.stat()
                    files.append(
                        (str(p.relative_to(r.manifest.folder)), st.st_mtime_ns, st.st_size)
                    )
        return r.status == "loaded", sorted(files)

    def restart_needed(self, r: Row) -> bool:
        if self._pinned is None or r.manifest is None or r.status == "shadowed":
            return False
        if r.id not in self._pinned:
            return bool(r.manifest.agents) and r.status == "loaded"
        return self._pinned[r.id] != self._adapter_state(r)

    def off_agent(self, name: str) -> Any | None:
        """The adapter of an agent whose extension is off, from a register-only load of
        that extension: to remove its hook. None when no such extension is off."""
        for r in self.current.rows:
            if r.status == "off" and r.manifest and name in r.manifest.agents:
                reg = Loaded(r.manifest, -1)
                if self._register(r, reg) is None:
                    self._unimport_copy(reg)
                    if name in reg.agents:
                        return reg.agents[name].adapter
        return None

    def as_running(self, running: Collection[str]) -> LoadedSet:
        """The set for `hage doctor` as a running daemon has it: an extension that is off,
        but whose agents the daemon took at its start, stays on until its next start."""
        off = self.current.off
        return LoadedSet(
            self.current.rows,
            {**self.current.loaded, **{id_: off[id_] for id_ in running if id_ in off}},
            {id_: x for id_, x in off.items() if id_ not in running},
        )

    def doctor_declared(self, loaded: LoadedSet | None = None) -> tuple[list[Check], list[Feature]]:
        """The checks and features extensions registered: a third source for `hage doctor`.
        An extension that is off keeps its features, as `off`."""
        loaded = loaded or self.current
        checks: list[Check] = []
        features: list[Feature] = []
        for x in loaded.loaded.values():
            checks += x.checks
            features += x.features
        for id_, x in loaded.off.items():
            checks += x.checks
            why = f"the extension {id_} is off"
            features += [replace(f, off=lambda paths, why=why: why) for f in x.features]
            for name, agent in x.agents.items():
                if agent.adapter.hook is not None:
                    check, feature = hook_of_agent_off(name, agent.adapter.hook.state)
                    checks.append(check)
                    features.append(feature)
        return checks, features

    # -- the loop ------------------------------------------------------------------

    def in_loop_thread(self) -> bool:
        return threading.get_ident() == self._loop_thread

    def on_loop_warmed(self, ref: str, fn: Callable[[Core], Any]) -> Any:
        """`on_loop(fn)`, after the files of the session `ref` names are looked for off the loop."""
        if self.core is None:
            raise NotInDaemon("only in the daemon")
        if not self.in_loop_thread():
            core = self.core
            with contextlib.suppress(TimeoutError):
                self.on_loop_async(lambda: core.warm_read_paths(ref), RPC_TIMEOUT)
        return self.on_loop(fn)

    def on_loop(self, fn: Callable[[Core], Any]) -> Any:
        """Run `fn(core)` on the event loop, where the store lives, and wait for it."""
        if self.core is None or self.loop is None:
            raise NotInDaemon("only in the daemon")
        if self.in_loop_thread():
            return fn(self.core)

        async def run() -> Any:
            return fn(self.core)

        return self._wait_on_loop(run(), RPC_TIMEOUT)

    def on_core_async(self, make: Callable[[Core], Any], timeout: float | None = None) -> Any:
        """Await `make(core)` on the event loop, from a thread, and wait for it."""
        if self.core is None:
            raise NotInDaemon("only in the daemon")
        core = self.core
        return self.on_loop_async(lambda: make(core), timeout)

    def on_loop_async(self, make: Callable[[], Any], timeout: float | None = None) -> Any:
        if self.loop is None:
            raise NotInDaemon("only in the daemon")
        return self._wait_on_loop(make(), timeout)

    def _wait_on_loop(self, made: Coroutine[Any, Any, Any], timeout: float | None) -> Any:
        try:
            future = asyncio.run_coroutine_threadsafe(made, self.loop)
        except RuntimeError:
            # A tick or a handler still running in the pool after the daemon stopped.
            made.close()
            raise NotInDaemon("the daemon has stopped") from None
        return future.result(timeout)

    def _queue(self, source: str | None, name: str, data: Any, public: bool) -> None:
        if self.loop is None:
            return
        if self.in_loop_thread():
            self._events.put_nowait((source, name, data, public))
        else:
            self.loop.call_soon_threadsafe(self._events.put_nowait, (source, name, data, public))

    def _count(self, id_: str, kind: str, error: str) -> None:
        c = self.counts.setdefault(
            id_, {"failures": 0, "timeouts": 0, "last": None, "lastAt": None}
        )
        c[kind] += 1
        c["last"], c["lastAt"] = error, time.time()

    def _in_pool(self, fn: Callable[[], Any]) -> asyncio.Future[Any]:
        running = self._pool.submit(fn)
        self._in_flight.add(running)
        running.add_done_callback(self._in_flight.discard)
        return asyncio.wrap_future(running)

    async def _run(
        self, ext: str, fn: Callable[..., Any], args: tuple[Any, ...], timeout: float
    ) -> Any:
        """`_Late` past the timeout; a TimeoutError the handler raises stays its own."""
        try:
            async with asyncio.timeout(timeout) as limit:
                if inspect.iscoroutinefunction(fn):
                    return await fn(*args)
                made = await self._in_pool(functools.partial(fn, *args))
                return await made if inspect.isawaitable(made) else made
        except TimeoutError:
            if limit.expired():
                raise _Late() from None
            raise

    async def _handle(self, handlers: list[Handler], data: Any, what: str) -> None:
        for h in handlers:
            try:
                await self._run(h.ext, h.fn, (data,), EVENT_TIMEOUT)
            except asyncio.CancelledError:
                raise
            except _Late:
                error = f"{what} handler did not end in {EVENT_TIMEOUT:g} s"
                log.warning("extension %s: %s", h.ext, error)
                self._count(h.ext, "timeouts", error)
            except Exception as exc:  # noqa: BLE001 - logged and counted, never raised
                error = f"{what} handler: {type(exc).__name__}: {exc}"
                log.exception("extension %s: %s", h.ext, error)
                self._count(h.ext, "failures", error)

    # -- core events, extension events, hints ---------------------------------------

    def notify(self, event: str, payload: dict[str, Any]) -> None:
        """A core event, after the core change is complete. The core never waits for it."""
        if event == "session.forgotten":
            self.forget_session(payload["sessionId"])
            if self.feed is not None:
                self.feed.forget(payload["sessionId"])
        if event == "turn.ended" and self.feed is not None:
            self.feed.poke(payload["sessionId"])
        if event in ("artifacts.changed", "messages.lookedBack", *PAGE_EVENTS):
            self.hint(event, payload)
        if event in SESSION_EVENTS:
            self.session_hint(payload["sessionId"])
        elif event == "sweep.done":
            self.session_hint(None)
        if not self.current.handlers(None, event):
            return
        model = CORE_EVENTS.get(event)
        data = model.model_validate(payload) if model else payload
        self._queue(None, event, data, True)

    def emit(self, reg: Loaded, name: str, data: Any) -> None:
        wire = f"{reg.manifest.id}.{name}"
        if name not in reg.events:
            log.warning(
                "extension %s emitted %s, which it did not declare; dropped", reg.manifest.id, wire
            )
            return
        model, public = reg.events[name]
        try:
            checked = _checked(model, _plain(data) if model is None else data, wire)
        except ValueError as exc:
            log.warning("extension %s: bad event payload, dropped: %s", reg.manifest.id, exc)
            return
        plain = checked.model_dump(mode="json") if checked is not None else None
        if self.loop is None:
            return
        if self.in_loop_thread():
            self._publish(reg.manifest.id, name, public, checked, plain)
        else:
            self.loop.call_soon_threadsafe(
                self._publish, reg.manifest.id, name, public, checked, plain
            )

    def _publish(self, id_: str, name: str, public: bool, checked: Any, plain: Any) -> None:
        self.hint(f"{id_}.{name}", plain)
        self._queue(id_, name, checked, public)

    def hint(self, event: str, data: Any) -> None:
        for q in list(self._subscribers):
            q.put_nowait({"event": event, "data": data})

    def session_hint(self, session_id: str | None) -> None:
        """A row changed (`None`: any row may have). Sent as `sessions.changed` after the window."""
        if self.loop is None or not self._subscribers:
            return
        if self.in_loop_thread():
            self._queue_session_hint(session_id)
        else:
            self.loop.call_soon_threadsafe(self._queue_session_hint, session_id)

    def _queue_session_hint(self, session_id: str | None) -> None:
        if session_id is None:
            self._hint_all = True
        else:
            self._hint_ids.add(session_id)
        if self._hint_timer is None and self.loop is not None:
            self._hint_timer = self.loop.call_later(SESSION_HINT_WINDOW, self._flush_session_hints)

    def _flush_session_hints(self) -> None:
        ids, everything = sorted(self._hint_ids), self._hint_all
        self._hint_ids, self._hint_all, self._hint_timer = set(), False, None
        self.hint("sessions.changed", {"ids": ids, "all": everything})

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    # -- RPC ---------------------------------------------------------------------------

    def commands(self) -> dict[str, str]:
        """Each loaded extension's command name → its extension id."""
        return {name: i for i, x in self.current.loaded.items() for name in x.manifest.commands}

    def command_level(self, name: str, argv: list[str]) -> tuple[str | None, str]:
        id_ = self.commands().get(name)
        if id_ is None:
            return None, name
        return command_access(self.current.loaded[id_].manifest, name, argv)

    def method_level(self, id_: str, method: str) -> str | None:
        x = self.current.loaded.get(id_)
        return x.manifest.access_methods.get(method) if x else None

    async def command(
        self,
        name: str,
        argv: list[str],
        caller: dict[str, Any] | None,
        stdin: str | None = None,
        cursor: Any = None,
    ) -> Any:
        id_ = self.commands().get(name)
        if id_ is None:
            raise jsonrpc.RpcError(jsonrpc.METHOD_NOT_FOUND, f"no command {name!r}")
        method = self.current.loaded[id_].manifest.commands[name]
        params = {
            "argv": argv,
            "caller": caller,
            **({"stdin": stdin} if stdin is not None else {}),
            **({"cursor": cursor} if cursor is not None else {}),
        }
        return await self.call(id_, method, params, Call("cli"), command=True)

    async def call(
        self, id_: str, method: str, params: Any, call: Call, *, command: bool = False
    ) -> Any:
        wire = f"ext.{id_}.{method}"
        x = self.current.loaded.get(id_)
        rpc = x.rpcs.get(method) if x else None
        if rpc is None:
            raise jsonrpc.RpcError(jsonrpc.METHOD_NOT_FOUND, f"unknown method {wire!r}")
        named = [n for n, fn in x.manifest.commands.items() if fn == method]
        if named and not command:
            # Only core stamps the caller: a direct call could name any caller.
            raise jsonrpc.RpcError(
                jsonrpc.METHOD_NOT_FOUND, f"{wire} answers a command; run hage {named[0]}"
            )
        if call.via == "web" and not rpc.web:
            raise jsonrpc.RpcError(jsonrpc.METHOD_NOT_FOUND, f"{wire} is not forwarded by hage web")
        if call.via == "daemon" and call.extension != id_ and not rpc.public:
            raise jsonrpc.RpcError(
                jsonrpc.METHOD_NOT_FOUND, f"{wire} is not public; only {id_} calls it"
            )
        try:
            checked = _checked(rpc.params, params, "invalid params", absent={})
        except ValueError as exc:
            raise jsonrpc.RpcError(jsonrpc.INVALID_PARAMS, str(exc)) from None
        try:
            made = await self._run(id_, rpc.fn, (checked, call), RPC_TIMEOUT)
        except asyncio.CancelledError:
            raise
        except _Late:
            error = f"{wire} did not answer in {RPC_TIMEOUT:g} s"
            self._count(id_, "timeouts", error)
            raise jsonrpc.RpcError(jsonrpc.INTERNAL_ERROR, f"extension {id_}: {error}") from None
        except jsonrpc.RpcError, grants.NotGranted:
            raise
        except Exception as exc:  # noqa: BLE001
            error = f"{wire}: {type(exc).__name__}: {exc}"
            log.exception("extension %s: %s", id_, error)
            self._count(id_, "failures", error)
            raise jsonrpc.RpcError(jsonrpc.INTERNAL_ERROR, f"extension {id_}: {error}") from None
        try:
            result = _checked(rpc.result, made, "bad result")
        except ValueError as exc:
            error = f"{wire} returned a {exc}"
            log.error("extension %s: %s", id_, error)
            self._count(id_, "failures", error)
            raise jsonrpc.RpcError(jsonrpc.INTERNAL_ERROR, f"extension {id_}: {error}") from None
        return result.model_dump(mode="json") if result is not None else None

    async def standing(
        self, session: dict[str, Any], agent: str, own: str | None = None
    ) -> str | None:
        """The joined standing text: the core text (`CORE_STANDING`), the session's `own`
        text, then each other loaded extension's public `standing` text in load order. A failed
        or slow one is counted and left out: a create never waits on it. Above
        `STANDING_LIMIT`, whole extension texts drop from the end."""
        texts: list[tuple[str, str]] = []
        for id_, x in list(self.current.loaded.items()):
            rpc = x.rpcs.get(STANDING)
            if rpc is None or not rpc.public:
                continue
            wire = f"ext.{id_}.{STANDING}"
            payload = {"session": session_form_for(x.manifest.api, session), "agent": agent}
            try:
                params = (
                    _checked(rpc.params, payload, "invalid params")
                    if rpc.params
                    else StandingFor.model_validate(payload)
                )
                made = _plain(
                    await self._run(id_, rpc.fn, (params, Call("daemon")), STANDING_TIMEOUT)
                )
                text = made.get("text") if isinstance(made, dict) else made
                if text is not None and not isinstance(text, str):
                    raise TypeError(f"returned {type(text).__name__}, not text")
            except asyncio.CancelledError:
                raise
            except _Late:
                self._count(id_, "timeouts", f"{wire} did not answer in {STANDING_TIMEOUT:g} s")
                continue
            except Exception as exc:  # noqa: BLE001 - counted, never blocks a create
                log.warning("extension %s: %s: %s", id_, wire, exc)
                self._count(id_, "failures", f"{wire}: {type(exc).__name__}: {exc}")
                continue
            if text and text.strip():
                texts.append((id_, text.strip()))
        head = [t for id_, t in texts if id_ == CORE_STANDING]
        if own and own.strip():
            head.append(own.strip())
        rest = [(id_, t) for id_, t in texts if id_ != CORE_STANDING]
        while rest and len("\n\n".join(head + [t for _, t in rest])) > STANDING_LIMIT:
            id_, text = rest.pop()
            self._dropped(id_, len(text))
        return "\n\n".join(head + [t for _, t in rest]) or None

    def _dropped(self, id_: str, chars: int) -> None:
        log.warning(
            "extension %s: its standing text (%d chars) dropped: the joined text is over %d chars",
            id_,
            chars,
            STANDING_LIMIT,
        )
        last = self.standing_drops.get(id_, {"count": 0})
        self.standing_drops[id_] = {
            "extension": id_,
            "chars": chars,
            "count": last["count"] + 1,
            "at": time.time(),
        }

    # -- row fields ----------------------------------------------------------------------

    def set_field(self, reg: Loaded, session_id: str, key: str, value: Any) -> None:
        id_ = reg.manifest.id
        if key not in reg.fields:
            raise KeyError(f"extension {id_}: field {key!r} is not declared")
        plain = None
        if value is not None:
            try:
                checked = _checked(reg.fields[key], value, f"field {key!r}")
            except ValueError as exc:
                raise ValueError(f"extension {id_}: {exc}") from None
            plain = checked.model_dump(mode="json") if checked is not None else None
        with self._fields_lock:
            if self.current.loaded.get(id_) is not reg:
                return
            own = self._fields.setdefault(session_id, {}).setdefault(id_, {})
            before = own.get(key)
            if value is None:
                own.pop(key, None)
            else:
                own[key] = plain
            changed = own.get(key) != before
        if changed:
            self.session_hint(session_id)

    def row_ext(self, session_id: str) -> dict[str, Any]:
        with self._fields_lock:
            return {i: dict(v) for i, v in self._fields.get(session_id, {}).items() if v}

    def set_unseen(self, reg: Loaded, session_id: str, on: bool) -> None:
        id_ = reg.manifest.id
        with self._fields_lock:
            if self.current.loaded.get(id_) is not reg:
                return
            marks = self._unseen.setdefault(session_id, set())
            if on:
                marks.add(id_)
            else:
                marks.discard(id_)
                if not marks:
                    del self._unseen[session_id]

    def unseen(self, session_id: str) -> bool:
        with self._fields_lock:
            return bool(self._unseen.get(session_id))

    def forget_session(self, session_id: str) -> None:
        with self._fields_lock:
            self._fields.pop(session_id, None)
            self._unseen.pop(session_id, None)
            gone = [k for k in self._ui if k[2] == session_id]
            for k in gone:
                del self._ui[k]
        if gone:
            self._ui_changed()

    # -- tier-1 UI: data the page draws in hage's own style -------------------------------

    def set_ui(
        self,
        reg: Loaded,
        kind: str,
        session_id: str | None,
        key: str,
        text: str | None,
        look: dict[str, Any],
    ) -> None:
        id_ = reg.manifest.id
        if not isinstance(key, str) or not key:
            raise ValueError(f"extension {id_}: key is text")
        if text is not None:
            if not isinstance(look.get("title"), (str, type(None))):
                raise ValueError(f"extension {id_}: title is text or None")
            if look.get("tone", "quiet") not in TONES:
                raise ValueError(f"extension {id_}: tone is one of {', '.join(TONES)}")
            icon = look.get("icon")
            if icon is not None:
                folder = reg.manifest.folder.resolve()
                path = (folder / icon).resolve()
                if not (isinstance(icon, str) and path.is_relative_to(folder) and path.is_file()):
                    raise ValueError(
                        f"extension {id_}: icon {icon!r} is not a file in the extension's folder"
                    )
        k = (kind, id_, session_id, key)
        entry = {
            "ext": id_,
            **({} if session_id is None else {"sessionId": session_id}),
            "key": key,
            "text": str(text),
        }
        if kind != "line":
            entry |= {
                "tone": look.get("tone", "quiet"),
                "icon": look.get("icon"),
                "title": look.get("title"),
            }
        with self._fields_lock:
            if self.current.loaded.get(id_) is not reg:
                return
            if text is None:
                if self._ui.pop(k, None) is None:
                    return
            elif self._ui.get(k) == entry:
                return
            else:
                self._ui[k] = entry
        self._ui_changed()

    def ui_snapshot(self) -> dict[str, list[dict[str, Any]]]:
        with self._fields_lock:
            entries = list(self._ui.items())
        return {
            name: [dict(e) for (kind, *_), e in entries if kind == of]
            for name, of in (("badges", "badge"), ("lines", "line"), ("status", "status"))
        }

    def _ui_changed(self) -> None:
        """One `extensions.ui` hint for many changes in a row: the page fetches the snapshot."""
        if self.loop is None:
            return

        def send() -> None:
            self._ui_hint = False
            self.hint("extensions.ui", None)

        def soon() -> None:
            if not self._ui_hint:
                self._ui_hint = True
                self.loop.call_soon(send)

        if self.in_loop_thread():
            soon()
        else:
            self.loop.call_soon_threadsafe(soon)

    def notice(self, reg: Loaded, text: str, tone: str) -> None:
        if tone not in TONES:
            raise ValueError(f"extension {reg.manifest.id}: tone is one of {', '.join(TONES)}")
        data = {"ext": reg.manifest.id, "text": str(text), "tone": tone}
        if self.loop is None:
            return
        if self.in_loop_thread():
            self.hint("extensions.notice", data)
        else:
            self.loop.call_soon_threadsafe(self.hint, "extensions.notice", data)

    # -- settings --------------------------------------------------------------------

    def setting(self, m: Manifest, key: str) -> Any:
        decl = next((s for s in m.settings if s["key"] == key), None)
        if decl is None:
            raise KeyError(f"extension {m.id} declares no setting {key!r}")
        stored = (_daemon_settings(self.paths).get("extensions") or {}).get(m.id) or {}
        value = stored.get(key) if isinstance(stored, dict) else None
        return (
            value
            if value is not None and setting_error(decl, value) is None
            else setting_default(decl)
        )

    def settings_values(self) -> dict[str, dict[str, Any]]:
        return {
            i: {s["key"]: self.setting(x.manifest, s["key"]) for s in x.manifest.settings}
            for i, x in self.current.loaded.items()
            if x.manifest.settings
        }

    def checked_settings(self, changes: Any) -> dict[str, dict[str, Any]]:
        """ValueError for a change the declarations do not allow."""
        if not isinstance(changes, dict):
            raise ValueError('extensions is {"<id>": {"<key>": value}}')
        for id_, values in changes.items():
            x = self.current.loaded.get(id_)
            if x is None:
                raise ValueError(f"no loaded extension {id_!r}")
            if not isinstance(values, dict):
                raise ValueError(f'extensions.{id_} is {{"<key>": value}}')
            decls = {s["key"]: s for s in x.manifest.settings}
            for key, value in values.items():
                if key not in decls:
                    raise ValueError(f"extension {id_} declares no setting {key!r}")
                problem = setting_error(decls[key], value)
                if problem:
                    raise ValueError(f"extensions.{id_}: {problem}")
        return changes

    def core_setting(self, key: str) -> Any:
        if key not in CORE_SETTINGS:
            raise KeyError(
                f"{key!r} is not a core setting an extension reads;"
                f" those are {', '.join(CORE_SETTINGS)}"
            )
        if key == "assistantActing":
            return _daemon_settings(self.paths).get("assistantActing") is True
        if key == "agentAccess":
            return grants.switches(_daemon_settings(self.paths).get("agentAccess"))
        if key == "maxHops":
            return hops.limit(_daemon_settings(self.paths))
        if key == "historyCount":
            from . import history

            return history.settings(_daemon_settings(self.paths).get("history"))["count"]
        from .web import settings as web_settings

        return web_settings.load(self.paths.web_settings)[key]

    def state_store(self) -> StateStore:
        with self._state_lock:
            if self._state is None:
                self._state = StateStore(self.paths.db)
            return self._state

    # -- page halves -----------------------------------------------------------------

    def page_failed(self, id_: str, error: str) -> None:
        if id_ not in self.current.loaded:
            raise KeyError(id_)
        self.page_failures[id_] = {"error": error, "at": time.time()}
        log.warning("extension %s: page half failed in the browser: %s", id_, error)

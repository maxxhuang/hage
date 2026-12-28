"""Guards for the per-agent places in `docs/agents/adding-a-coding-agent.md`.

Each guard loops over the registered adapters and names the doc step to follow, so a new
agent that misses a place fails here rather than showing less in hage.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from conftest import builtin, every_adapter
from test_real_agents import AGENTS as REAL_AGENTS
from tested_with import MATRIX, README, doc_problems

from hage import launch_agent, preflight
from hage.adapters.base import (
    AgentAdapter,
    Capabilities,
    Discovered,
    HookPart,
    Presence,
    ProcessHandle,
    ProcessSignature,
    SpawnedProcess,
    sessions_held,
)
from hage.adapters.files import FileSource, no_companions
from hage.adapters.transcripts import EFFECTS, PROVENANCE, TURN_END_REASONS
from hage.agents import form as agent_form
from hage.extension_host import BUILTINS, ExtensionHost
from hage.inference import _gist
from hage.paths import Paths
from hage.turns import scan_transcript

_first_user_message = builtin("prose")._first_user_message

DOC = "docs/agents/adding-a-coding-agent.md"
FIXTURES = Path(__file__).parent / "fixtures"


def _registered() -> tuple[dict[str, str], tuple[list[Any], list[Any]], dict[str, int]]:
    """The extension and `order` of each agent an adapter extension registers, and what
    extensions declare to `hage doctor`."""
    root = tempfile.mkdtemp(prefix="hage-g", dir="/tmp")
    try:
        host = ExtensionHost(Paths.resolve(root, ledger=Path(root) / "ledger"))
        host.load()
        agents = host.agents()
        return (
            {name: a.ext for name, a in agents.items()},
            host.doctor_declared(),
            {name: a.order for name, a in agents.items()},
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


EXTENSION_OF, EXTENSIONS_DECLARE, ORDER_OF = _registered()


def form_of(key: str, adapter: Any) -> dict[str, Any]:
    return agent_form(key, adapter, EXTENSION_OF.get(key))


# Where each seam member is explained, for the message of a missing one.
SEAM_STEPS = {
    "agent_type": "step 2, 'Write the adapter'",
    "static_capabilities": "step 2, 'Write the adapter'",
    "resume_linger": "step 2, 'Write the adapter'",
    "session_env": "step 2, 'Write the adapter'",
    "session_capabilities": "step 2, 'Write the adapter'",
    "gate": "step 2, 'Write the adapter'",
    "hook": "step 6, 'Answer its approval prompts'",
    "modes": "step 2, 'Write the adapter'",
    "create_session": "step 2, 'Write the adapter'",
    "resume_session": "step 2, 'Write the adapter'",
    "has_conversation": "step 2, 'Write the adapter'",
    "enumerate_sessions": "step 3, 'Read its transcripts'",
    "read_session": "step 3, 'Read its transcripts'",
    "read_tail": "step 3, 'Read its transcripts'",
    "process_signature": "step 4, 'Recognize its live processes'",
    "recognize_process": "step 4, 'Recognize its live processes'",
    "resume_argv": "step 8, 'Let hage web reopen and find its terminal'",
    "herdr_join_field": "step 8, 'Let hage web reopen and find its terminal'",
    "pane_start": "step 8, 'Let hage web reopen and find its terminal'",
    "terminal_mode": "step 8, 'Let hage web reopen and find its terminal'",
}


def follow(step: str) -> str:
    return f"follow {DOC}, {step}"


def seam_problems(adapters: dict[str, Any]) -> list[str]:
    return [
        f"{key}: the adapter has no `{member}`; {follow(step)}"
        for key, adapter in adapters.items()
        for member, step in SEAM_STEPS.items()
        if not hasattr(adapter, member)
    ]


def key_problems(adapters: dict[str, Any]) -> list[str]:
    return [
        f"{key}: registered under {key!r} but its agent_type is "
        f"{getattr(a, 'agent_type', None)!r}; {follow("step 5, 'Register it'")}"
        for key, a in adapters.items()
        if getattr(a, "agent_type", None) != key
    ]


# The fallback transcript of an agent has no record times: its normalizer stamps what it can
# (cursor's user text has a minute), and the store is the read with times (#787).
UNSTAMPED = {
    "cursor": "the JSONL transcript has no time for an assistant text or a call, only the minute of a user message",
}


STORE_ENVS = ("OPENCODE_DB", "XDG_DATA_HOME")


def store_fixtures(key: str) -> list[Path]:
    return sorted((FIXTURES / key / "home").rglob("*.sql"))


def fixture_problems(adapters: dict[str, Any]) -> list[str]:
    step = follow("step 3, 'Read its transcripts'")
    problems = []
    for key, adapter in adapters.items():
        # Below `fixtures/<agent>/`, the fixture mirrors the agent's layout when its identity
        # comes from the path (agy).
        path = next(iter(sorted((FIXTURES / key).rglob("transcript.jsonl"))), None)
        stores = store_fixtures(key)
        if path is None and not stores:
            problems.append(
                f"{key}: no normalizer fixture fixtures/{key}/**/transcript.jsonl, and no store"
                f" fixture fixtures/{key}/home/**/*.sql; hand-write one in the measured format"
                f" and {step}"
            )
            continue
        if path is not None:
            problems += [
                f"{key}: {p}; {step}"
                for p in contract_breaks(adapter, str(path), stamped=key not in UNSTAMPED)
            ]
        for sql in stores:
            problems += [
                f"{key}: {p}; {step}"
                for p in store_breaks(adapter, key, sql, stamped=key not in UNSTAMPED)
            ]
    return problems


@contextlib.contextmanager
def scratch_store(adapter: Any, key: str, sql: Path) -> Iterator[Any]:
    relative = sql.relative_to(FIXTURES / key / "home").with_suffix(".db")
    with tempfile.TemporaryDirectory(prefix="hage-g", dir="/tmp") as home:
        store = Path(home) / relative
        store.parent.mkdir(parents=True)
        connection = sqlite3.connect(store)
        connection.executescript(sql.read_text())
        connection.close()
        with mock.patch.dict(os.environ, {"HOME": home}):
            for name in STORE_ENVS:
                os.environ.pop(name, None)
            yield type(adapter)()


def store_breaks(adapter: Any, key: str, sql: Path, *, stamped: bool = True) -> list[str]:
    with scratch_store(adapter, key, sql) as fresh:
        return _store_session_breaks(fresh, stamped)


def _store_session_breaks(adapter: Any, stamped: bool) -> list[str]:
    found = list(adapter.enumerate_sessions(None))
    if not found:
        return ["the fixture's store lists no session"]
    breaks, updates = [], []
    for session in found:
        path = adapter.read_path_for(session.agent_session_id)
        if path is None:
            breaks.append(f"no read path for the listed session {session.agent_session_id!r}")
            continue
        breaks += contract_breaks(adapter, path, stamped=stamped, store=True)
        updates += adapter.read_session(path, None).updates
    kinds = {u.get("sessionUpdate") for u in updates}
    for kind, what in (("tool_call", "tool call"), ("turn_end", "turn_end")):
        if kind not in kinds:
            breaks.append(f"no session of the fixture has a {what}, so the contract is not checked")
    return breaks


def contract_breaks(
    adapter: Any, path: str, *, stamped: bool = True, store: bool = False
) -> list[str]:
    """What other code assumes of a normalizer's output, checked on one transcript."""
    breaks = []
    if not store:
        session_id, _ = adapter.files.identity(path)
        if not session_id:
            breaks.append("the identity function finds no session id in the fixture's head")
    updates = adapter.read_session(path, None).updates
    calls = [u for u in updates if u.get("sessionUpdate") == "tool_call"]
    ended = {
        u.get("toolCallId")
        for u in updates
        if u.get("sessionUpdate") == "tool_call_update"
        and u.get("status") in ("completed", "failed")
    }
    if store:
        ends = [i for i, u in enumerate(updates) if u.get("sessionUpdate") == "turn_end"]
        closed = {id(u) for u in updates[: ends[-1]]} if ends else set()
    else:
        closed = {id(u) for u in updates}
        if not calls:
            breaks.append("the fixture has no tool call, so the contract is not checked")
    for call in calls:
        if not call.get("toolCallId"):
            breaks.append(f"the tool_call {call.get('title')!r} has no toolCallId")
        elif call["toolCallId"] not in ended and id(call) in closed:
            breaks.append(
                f"the tool_call {call['toolCallId']!r} never gets a tool_call_update "
                "with completed or failed, so in_flight() reports it running"
            )
        if _gist(call.get("rawInput")).startswith("{"):
            breaks.append(
                f"the summarizer shows the {call.get('title')!r} arguments as raw JSON: "
                "add the agent's key to `_gist` in inference.py"
            )
    breaks += feed_breaks(calls, updates)
    # A title record carries no timestamp in claude's measured format, and needs none.
    unstamped = {
        u.get("sessionUpdate")
        for u in updates
        if stamped
        and u.get("sessionUpdate") != "session_info_update"
        and "timestamp" not in (u.get("_meta") or {})
    }
    if unstamped:
        breaks.append(
            f"these updates have no _meta.timestamp: {sorted(unstamped)}, so "
            "last_wrote() falls back to the file mtime"
        )
    breaks += turn_signal_breaks(updates, path, store=store)
    if not scan_transcript(adapter, path, None, live=False).changed:
        breaks.append(
            "the turn scan finds no turn: an update with no _meta.offset is skipped, so the agent"
            " gets no Request, Session ask or trail"
        )
    first = _first_user_message(updates)
    if not first:
        breaks.append("the fixture has no user message")
    elif first.lstrip().startswith("<"):
        breaks.append(
            f"the first user message starts with a harness tag ({first[:30]!r}): "
            "add it to `_HARNESS` in extensions/prose/daemon.py"
        )
    return breaks


def feed_breaks(calls: list[dict], updates: list[dict]) -> list[str]:
    """What the message feed reads: each call's `effect`, and each result's `rawOutput`."""
    breaks = [
        f"the tool_call {c.get('title')!r} has no effect from EFFECTS: map the agent's tool"
        " names in its normalizer"
        for c in calls
        if c.get("effect") not in EFFECTS
    ]
    if calls and all(c.get("effect") == "other" for c in calls):
        breaks.append("every tool_call has the effect 'other': map the agent's tool names")
    breaks += [
        f"the result of {u.get('toolCallId')!r} has no rawOutput text"
        for u in updates
        if u.get("sessionUpdate") == "tool_call_update"
        and u.get("status") in ("completed", "failed")
        and not isinstance(u.get("rawOutput"), str)
    ]
    return breaks


def turn_signal_breaks(updates: list[dict], path: str, *, store: bool = False) -> list[str]:
    """What the turn scan reads: who wrote each user message, where the agent stopped, and
    the byte each update came from."""
    breaks = []
    unsourced = sorted(
        {
            str(u.get("provenance"))
            for u in updates
            if u.get("sessionUpdate") == "user_message_chunk"
            and u.get("provenance") not in PROVENANCE
        }
    )
    if unsourced:
        breaks.append(f"user_message_chunk provenance {unsourced} is not one of PROVENANCE")
    reasons = [u.get("reason") for u in updates if u.get("sessionUpdate") == "turn_end"]
    if not reasons and not store:
        breaks.append("the fixture has no turn_end, so the turn's end is not checked")
    elif not set(reasons) <= set(TURN_END_REASONS):
        breaks.append(f"turn_end reasons {sorted(set(reasons))} are not all TURN_END_REASONS")
    if store:
        found = [
            (u.get("_meta") or {}).get("offset")
            for u in updates
            if u.get("sessionUpdate") != "session_info_update"
        ]
        if None in found or found != sorted(set(found)):
            breaks.append("an update's _meta.offset is missing, or does not increase with the read")
        return breaks
    data = Path(path).read_bytes()
    starts = {0} | {i + 1 for i, b in enumerate(data) if b == ord("\n")}
    if any((u.get("_meta") or {}).get("offset") not in starts for u in updates):
        breaks.append("an update's _meta.offset is not the start byte of its record")
    return breaks


def fallback_problems(adapters: dict[str, Any]) -> list[str]:
    """The glyph and brand of the agent form: what the page draws when the icon fails."""
    step = follow("step 7, 'Give it an icon'")
    return [
        f"{key}: no {field} in its agent form; {step}"
        for field in ("glyph", "brand")
        for key, adapter in adapters.items()
        if not getattr(adapter, field, None)
    ]


def icon_problems(adapters: dict[str, Any]) -> list[str]:
    """An adapter extension's icon is a file in its folder."""
    step = follow("step 7, 'Give it an icon'")
    problems = []
    for key, adapter in adapters.items():
        ext, own = EXTENSION_OF.get(key), getattr(adapter, "icon", None)
        if not (ext and own):
            problems.append(f"{key}: no icon in its adapter extension; {step}")
            continue
        icon = BUILTINS / ext / own
        if not icon.is_file():
            problems.append(f"{key}: no icon {icon.relative_to(icon.parents[2])}; {step}")
        elif "<script" in icon.read_text().lower():
            problems.append(f"{key}: {icon.name} holds a script; {step}")
    return problems


def hook_problems(adapters: dict[str, Any]) -> list[str]:
    """A hook agent's `hook` is a complete `HookPart`: the daemon reads every member of it, and
    `install` writes the one entry that sends the agent's events with `--agent <key>`."""
    step = follow("step 6, 'Answer its approval prompts'")
    problems = []
    for key, adapter in adapters.items():
        part = getattr(adapter, "hook", None)
        if part is None:
            continue
        if not isinstance(part, HookPart):
            problems.append(f"{key}: its hook is not a HookPart; {step}")
        elif missing := sorted(type(part).__abstractmethods__):
            problems.append(f"{key}: a hook without {', '.join(missing)}; {step}")
    return problems


def declared_by(adapters: dict[str, Any]) -> tuple[list, list]:
    """What the extensions declared, and what an adapter with no extension (a test stub)
    would declare from its `checks()`."""
    checks, features = list(EXTENSIONS_DECLARE[0]), list(EXTENSIONS_DECLARE[1])
    for key, adapter in adapters.items():
        if key not in EXTENSION_OF:
            more_checks, more_features = adapter.checks()
            checks += more_checks
            features += more_features
    return checks, features


def preflight_problems(adapters: dict[str, Any]) -> list[str]:
    """An agent hage drives declares, in `checks()`, a required feature in its own group, and
    every requirement names a check that is declared."""
    step = follow("step 2, 'Write the adapter'")
    checks, features = preflight.declared(adapters, declared_by(adapters))
    problems = [
        f"{key}: hage can create {key} sessions but its `checks()` (passed to"
        f" `hage.doctor.declare`) declares no required feature in group {key!r}; {step}"
        for key, adapter in adapters.items()
        if getattr(adapter, "static_capabilities", Capabilities()).create
        and not any(f.group == key and f.level == "required" for f in features)
    ]
    problems += [
        f"{f.group}: feature {f.id!r} needs check {c!r}, which nothing declares; {step}"
        for f in features
        for r in f.requirements
        for c in r.checks
        if c not in checks
    ]
    return problems


def presence_problems(adapters: dict[str, Any]) -> list[str]:
    """Without `presence`, `hage doctor` shows an agent the user does not have as a FAIL row,
    and `hage setup` sets it up (#672)."""
    step = follow("step 2, 'Write the adapter', `presence`")
    checks, _ = preflight.declared(adapters, declared_by(adapters))
    problems = [
        f"{key}: the adapter sets no `presence`, so `hage doctor` cannot say the agent is not"
        f" installed; {step}"
        for key, adapter in adapters.items()
        if getattr(adapter, "presence", None) is None
    ]
    problems += [
        f"{key}: `presence.checks` names {c!r}, which no doctor check declares; {step}"
        for key, adapter in adapters.items()
        if getattr(adapter, "presence", None) is not None
        for c in adapter.presence.checks
        if c not in checks
    ]
    return problems


def send_during_turn_problems(adapters: dict[str, Any]) -> list[str]:
    """Without a declared fact the daemon would send a plain prompt into a running turn,
    which an agent can fold into it (claude)."""
    step = follow("step 2, 'A prompt during a turn'")
    return [
        f"{key}: hage can prompt {key} sessions but `send_during_turn` is"
        f" {getattr(adapter, 'send_during_turn', None)!r}, not 'queue' or 'interrupt'; {step}"
        for key, adapter in adapters.items()
        if getattr(adapter, "static_capabilities", Capabilities()).prompt
        and getattr(adapter, "send_during_turn", None) not in ("queue", "interrupt")
    ]


def config_refusal_problems(adapters: dict[str, Any]) -> list[str]:
    """Without its own rule, a failed prompt of such an agent keeps or puts back the held model
    and effort by the default's answer, which is no (#720)."""
    step = follow("step 1, A resume's model and effort (#705)")
    return [
        f"{key}: `config_at_next_prompt` is set but `config_refusal` is the default; {step}"
        for key, adapter in adapters.items()
        if getattr(adapter, "config_at_next_prompt", False)
        and type(adapter).config_refusal is AgentAdapter.config_refusal
    ]


def handoff_problems(adapters: dict[str, Any]) -> list[str]:
    """Without a reader, a child of this agent's session cannot be seeded (#176)."""
    step = follow("step 3, 'Read its transcripts'")
    problems = []
    for key in adapters:
        reader = getattr(adapters[key], "records_reader", None)
        if reader is None:
            problems.append(f"{key}: no `records_reader` on the adapter; {step}")
            continue
        path = next(iter(sorted((FIXTURES / key).rglob("transcript.jsonl"))), None)
        stores = store_fixtures(key)
        if (path or stores) and not hasattr(adapters[key], "read_records"):
            problems.append(
                f"{key}: the adapter has no read_records, so the handoff cannot"
                f" read its sessions; {step}"
            )
            continue
        if path:
            entries = [(e["record"], e["said"]) for e in adapters[key].read_records(str(path))]
            kinds = {kind for kind, _ in reader(entries)}
            if not {"user", "assistant"} <= kinds:
                problems.append(
                    f"{key}: the handoff reader finds no user and assistant text in its fixture;"
                    f" {step}"
                )
        for sql in stores:
            with scratch_store(adapters[key], key, sql) as fresh:
                entries = [
                    (e["record"], e["said"])
                    for d in fresh.enumerate_sessions(None)
                    for e in fresh.read_records(fresh.read_path_for(d.agent_session_id))
                ]
            if not {"user", "assistant"} <= {kind for kind, _ in reader(entries)}:
                problems.append(
                    f"{key}: the handoff reader finds no user and assistant text in the sessions"
                    f" of its store fixture; {step}"
                )
    return problems


STANDING_ROUTES = ("system-prompt", "before_agent_start", "first-prompt", None)


def standing_problems(adapters: dict[str, Any]) -> list[str]:
    """An agent hage can start states its route for the extensions' standing text, `None`
    included, and `hage doctor` shows it as the feature `<agent>-standing` (#349)."""
    step = follow("Part 2, the row 'Standing text'")
    problems = []
    for key, adapter in adapters.items():
        if not getattr(adapter, "static_capabilities", Capabilities()).create:
            continue
        if not hasattr(adapter, "standing_route"):
            problems.append(f"{key}: the adapter has no `standing_route`; {step}")
        elif adapter.standing_route not in STANDING_ROUTES:
            problems.append(
                f"{key}: `standing_route` {adapter.standing_route!r} is not one of"
                f" {STANDING_ROUTES}; {step}"
            )
        features = preflight.declared(adapters, declared_by(adapters))[1]
        if not any(f.id == f"{key}-standing" for f in features):
            problems.append(f"{key}: its `checks()` declares no feature {key}-standing; {step}")
    return problems


def question_tool_problems(adapters: dict[str, Any]) -> list[str]:
    """An agent hage can start names the question tool that reaches the human in a created
    session, or `None`; a named tool needs a standing route (the text that says to call it)
    and the feature `<agent>-question` in `hage doctor` (#425)."""
    step = follow("Part 2, the row 'Question tool'")
    problems = []
    for key, adapter in adapters.items():
        if not getattr(adapter, "static_capabilities", Capabilities()).create:
            continue
        created, foreign = adapter.question_tool("created"), adapter.question_tool("foreign")
        if not (created is None or (isinstance(created, str) and created)):
            problems.append(
                f"{key}: `question_tool('created')` is {created!r}, not a tool name or None; {step}"
            )
        if foreign is not None:
            problems.append(
                f"{key}: `question_tool('foreign')` is {foreign!r}: a terminal"
                f" session's question stays in its terminal; {step}"
            )
        if created is not None and adapter.standing_route is None:
            problems.append(
                f"{key}: names a question tool but has no `standing_route` to say"
                f" when to call it; {step}"
            )
        features = preflight.declared(adapters, declared_by(adapters))[1]
        if created is not None and not any(f.id == f"{key}-question" for f in features):
            problems.append(f"{key}: its `checks()` declares no feature {key}-question; {step}")
    return problems


# Optional readers: each agent has one, or is named here with why it has nothing to read.
WITHOUT = {
    "subagents": {
        "pi": "pi has no subagents",
    },
    "background_jobs": {
        "pi": "pi's bash has no background mode (#370)",
    },
    "branch": {
        "omp": "omp records no branch (18.20.0, 2026-11-16)",
        "pi": "pi records no branch (1.1.0, 2026-11-16)",
        "agy": "agy: no branch seen, not measured (#575)",
        "opencode": "opencode records no branch in its store (v2.6.6, 2026-12-21)",
    },
    "plan": {
        "pi": "pi has no plan or todo tool",
    },
    "fidelity": {
        "claude": "no store fallback: the transcript is the whole record",
        "omp": "no store fallback: the transcript is the whole record",
        "pi": "no store fallback: the transcript is the whole record",
        "agy": "no store fallback: the transcript is the whole record",
        "codex": "no store fallback: the rollout is the whole record",
        "opencode": "no store fallback: the store is the whole record",
    },
    "schedules": {
        "omp": "omp has a turn-paced /loop and no clock schedule (18.22.2, 2026-11-20)",
        "pi": "pi has no scheduler; the user's own extension is not a hage session (1.1.0, 2026-11-20)",
        "codex": "codex has schedules only in its desktop app, not the CLI (0.169.0, 2026-11-20)",
        "cursor": "cursor's schedules (/loop, goals) are not measured (#781)",
    },
}


def optional_reader_problems(adapters: dict[str, Any]) -> list[str]:
    """An optional reader left out by mistake shows nothing, as an agent with none would."""
    step = follow("step 2, 'Write the adapter'")
    problems = []
    for member, without in WITHOUT.items():
        for key, adapter in adapters.items():
            read = getattr(adapter, member, None)
            if not callable(read):
                if key not in without:
                    problems.append(
                        f"{key}: no `{member}`, and WITHOUT does not say why the"
                        f" agent has none; {step}"
                    )
            elif key in without:
                problems.append(f"{key}: has `{member}`, but WITHOUT says {without[key]!r}; {step}")
            elif read(None, None) is not None:
                problems.append(
                    f"{key}: `{member}(None, None)` is not None (no transcript yet); {step}"
                )
    return problems


# An agent whose schedules can be cancelled from hage has a cancel prompt; one that cannot says why.
NO_CANCEL: dict[str, str] = {}


def cancel_problems(adapters: dict[str, Any]) -> list[str]:
    problems = []
    for key, adapter in adapters.items():
        if not callable(getattr(adapter, "schedules", None)):
            continue
        has = callable(getattr(adapter, "cancel_schedule_prompt", None))
        if not has and key not in NO_CANCEL:
            problems.append(
                f"{key}: no `cancel_schedule_prompt`, and NO_CANCEL does not say why;"
                f" {follow("step 2, 'Write the adapter'")}"
            )
        elif has and key in NO_CANCEL:
            problems.append(
                f"{key}: has `cancel_schedule_prompt`, but NO_CANCEL says {NO_CANCEL[key]!r}"
            )
    return problems


def test_every_agent_with_schedules_has_a_cancel_prompt_or_says_why_not():
    assert cancel_problems(every_adapter()) == []


def test_an_agent_with_schedules_and_no_cancel_prompt_fails_the_cancel_guard():
    class Quiet(Stub):
        def schedules(self, transcript, agent_session_id=None, cwd=None):
            return []

    [problem] = cancel_problems({"quiet": Quiet()})
    assert "no `cancel_schedule_prompt`" in problem and "step 2" in problem


# An agent with schedules whose session sets no `process_started_at` says here why it needs none:
# a schedule that dies with the process reads `ended` only from that start (#798).
PROCESS_START: dict[str, str] = {
    "opencode": "an automation lives in the store and any opencode fires it, so none dies with a process (v2.6.6, 2026-12-25)",
}


def session_classes(key: str) -> list[type]:
    """The agent's driven session classes, as its extension's modules define them."""
    ext = EXTENSION_OF.get(key, key)
    prefixes = (f"hage.extensions.{ext}.", f"hage.ext.{ext}_")
    found, todo = [], list(SpawnedProcess.__subclasses__())
    while todo:
        cls = todo.pop()
        todo += cls.__subclasses__()
        if cls.__module__.startswith(prefixes):
            found.append(cls)
    return found


def sets_process_start(cls: type) -> bool:
    return any(
        "process_started_at" in getattr(getattr(fn, "__code__", None), "co_names", ())
        for klass in cls.__mro__
        for fn in vars(klass).values()
    )


def process_start_problems(adapters: dict[str, Any], sessions=session_classes) -> list[str]:
    step = follow("step 2, 'Write the adapter', Agent schedules")
    problems = []
    for key, adapter in adapters.items():
        if not callable(getattr(adapter, "schedules", None)):
            continue
        sets = any(sets_process_start(cls) for cls in sessions(key))
        if not sets and key not in PROCESS_START:
            problems.append(
                f"{key}: its session sets no `process_started_at`, and PROCESS_START does not"
                f" say why; {step}"
            )
        elif sets and key in PROCESS_START:
            problems.append(
                f"{key}: its session sets `process_started_at`, but PROCESS_START says"
                f" {PROCESS_START[key]!r}"
            )
    return problems


def test_an_agent_with_schedules_and_no_process_start_fails_the_guard():
    class Quiet(Stub):
        def schedules(self, transcript, agent_session_id=None, cwd=None):
            return []

    class QuietSession(SpawnedProcess):
        pass

    [problem] = process_start_problems({"quiet": Quiet()}, lambda key: [QuietSession])
    assert "no `process_started_at`" in problem and "step 2" in problem


# An agent with subagents names their transcripts as companions, or says here why not.
NO_COMPANIONS = {"agy": "each agy subagent is a conversation and a session of its own (#232)"}


def companion_problems(adapters: dict[str, Any]) -> list[str]:
    """Without companions, a session whose parent transcript waits on a subagent shows as idle."""
    step = follow("Part 2, the row 'Activity while a subagent works'")
    problems = []
    for key, adapter in adapters.items():
        if not callable(getattr(adapter, "subagents", None)) or not hasattr(adapter, "files"):
            continue
        named = adapter.files.companions is not no_companions
        if not named and key not in NO_COMPANIONS:
            problems.append(
                f"{key}: `files` names no `companions`, and NO_COMPANIONS does not say why; {step}"
            )
        elif named and key in NO_COMPANIONS:
            problems.append(
                f"{key}: `files` names `companions`, but NO_COMPANIONS says"
                f" {NO_COMPANIONS[key]!r}; {step}"
            )
    return problems


# Not this machine's pid range, so no agent publishes a heartbeat for it.
NO_PID = 99_999_999
FOREIGN_ID = "00000000-0000-4000-8000-000000000419"


def held_elsewhere(adapter: Any, key: str, elsewhere: Path) -> ProcessHandle:
    """A process of this agent that holds its live files under another home (`elsewhere`):
    each file in the agent's own shape, with its normalizer fixture as content."""
    signature = adapter.process_signature
    fixture = next(iter(sorted((FIXTURES / key).rglob("transcript.jsonl"))), None)
    held = []
    for pattern in signature.live_files:
        path = Path(pattern.replace("*", f"{elsewhere}/{FOREIGN_ID}", 1).replace("*", FOREIGN_ID))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(fixture.read_text() if fixture else "")
        held.append(str(path))
    return ProcessHandle(
        pid=NO_PID, argv=(signature.names[0],), open_files=tuple(held), cwd=str(elsewhere)
    )


def foreign_home_problems(adapters: dict[str, Any], elsewhere: Path) -> list[str]:
    """A daemon of one home (a test home, the `verify` instance) must not adopt the live
    sessions of another: those rows can be taken over, moved, or prompted (#419)."""
    step = follow("step 4, 'Recognize its live processes'")
    problems = []
    for key, adapter in adapters.items():
        handle = held_elsewhere(adapter, key, elsewhere / key)
        if sessions_held(adapter, handle):
            problems.append(
                f"{key}: recognizes a process by files under another home"
                f" ({', '.join(handle.open_files)}); {step}"
            )
    return problems


def test_no_agent_recognizes_a_process_by_files_under_another_home(tmp_path):
    assert foreign_home_problems(every_adapter(), tmp_path) == []


def test_an_agent_that_takes_any_held_file_fails_the_home_guard(tmp_path):
    class Greedy(Stub):
        process_signature = ProcessSignature(names=("stub",), live_files=("*/locks/*.lock",))

        def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
            return Discovered(
                agent_session_id=handle.open_files[0],
                path=None,
                cwd="",
                last_activity_at=0.0,
                pid=handle.pid,
            )

    [problem] = foreign_home_problems({"stub": Greedy()}, tmp_path)
    assert problem.startswith("stub:") and DOC in problem and "step 4" in problem


def version_claim_problems(adapters: dict[str, Any]) -> list[str]:
    """Each agent has a `tested.json` that names one of its binary checks, and the README and the
    support matrix show the values in it."""
    step = follow("step 9, 'Test it against the real binary'")
    tested = {key: adapter.tested_with for key, adapter in adapters.items()}
    problems = []
    for key, adapter in adapters.items():
        binaries = {check.id for check in adapter.checks()[0] if check.kind == "binary"}
        if tested[key] is None:
            problems.append(f"{key}: no tested.json beside its adapter; {step}")
        elif tested[key].check not in binaries:
            problems.append(
                f"{key}: tested.json names {tested[key].check!r}, no binary check; {step}"
            )
    docs = doc_problems(tested, README.read_text(), MATRIX.read_text())
    return problems + [f"{problem}; {step}" for problem in docs]


NO_SHARED_REAL_TESTS: dict[str, str] = {}


def real_agent_problems(adapters: dict[str, Any], real: dict[str, Any] = REAL_AGENTS) -> list[str]:
    step = follow("step 9, 'Test it against the real binary'")
    problems = []
    for key, adapter in adapters.items():
        caps = getattr(adapter, "static_capabilities", Capabilities())
        if not (caps.create and caps.resume):
            continue
        if key not in real and key not in NO_SHARED_REAL_TESTS:
            problems.append(
                f"{key}: not a key of `AGENTS` in test_real_agents.py, and NO_SHARED_REAL_TESTS"
                f" does not say why; {step}"
            )
        elif key in real and key in NO_SHARED_REAL_TESTS:
            problems.append(
                f"{key}: a key of `AGENTS`, but NO_SHARED_REAL_TESTS says"
                f" {NO_SHARED_REAL_TESTS[key]!r}; {step}"
            )
    return problems


def binary_overrides(adapter: Any) -> list[Any]:
    return [c for c in adapter.checks()[0] if c.kind == "binary" and c.fix.override]


def binary_env_problems(
    adapters: dict[str, Any], names: tuple[str, ...] = launch_agent.AGENT_BINARIES
) -> list[str]:
    step = follow("'Outside the folder', the core place `AGENT_BINARIES` in `launch_agent.py`")
    return [
        f"{key}: the check {check.id!r} names the override {check.fix.override}, which is not in"
        f" `AGENT_BINARIES`; {step}"
        for key, adapter in adapters.items()
        for check in binary_overrides(adapter)
        if check.fix.override not in names
    ]


def split_cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def part2_row(label: str, text: str) -> dict[str, str]:
    """The cells of the Part 2 row `label`, by agent. Raises `ValueError` naming the row when
    the row or its `| Feature |` header is missing or the cell counts differ."""
    lines = text.splitlines()
    at = next(
        (i for i, ln in enumerate(lines) if ln.startswith((f"| {label} |", f"| {label} ("))), None
    )
    header = None
    if at is not None:
        header = next((ln for ln in reversed(lines[:at]) if ln.startswith("| Feature |")), None)
    if at is None or header is None:
        raise ValueError(f"{DOC}: no row {label!r} under a `| Feature |` header")
    agents, cells = split_cells(header)[1:], split_cells(lines[at])[1:]
    if len(agents) != len(cells):
        raise ValueError(
            f"{DOC}: the row {label!r} has {len(cells)} cells, its header {len(agents)} agents"
        )
    return dict(zip(agents, cells, strict=True))


def sessions_root_problems(adapters: dict[str, Any], doc: str | None = None) -> list[str]:
    step = follow("Part 2, the row 'Sessions root'")
    try:
        cells = part2_row("Sessions root", doc or MATRIX.read_text())
    except ValueError as exc:
        return [f"{exc}; {step}"]
    problems = []
    for key, adapter in adapters.items():
        if not hasattr(adapter, "files"):
            continue
        written = re.search(r"\bdepth (\d+)\b", cells.get(key, ""))
        if written is None:
            problems.append(f"{key}: its 'Sessions root' cell states no `depth N`; {step}")
        elif int(written.group(1)) != adapter.files.depth:
            problems.append(
                f"{key}: its 'Sessions root' cell says depth {written.group(1)}, its `files`"
                f" declares depth {adapter.files.depth}; {step}"
            )
    return problems


def readme_prompt_rows_problems(adapters: dict[str, Any], readme: str | None = None) -> list[str]:
    step = follow("Part 2, the row 'Prompt during a turn (#145)'")
    section = (readme or README.read_text()).partition("\n## Prompt during a turn\n")[2]
    if not section:
        return [f"app/README.md: no section '## Prompt during a turn'; {step}"]
    rows = set(re.findall(r"^\| (\w+) \|", section.partition("\n## ")[0], re.MULTILINE))
    return [
        f"{key}: no row in the table 'Prompt during a turn' of app/README.md; {step}"
        for key in adapters
        if key not in rows
    ]


def roster_problems(
    adapters: dict[str, Any], doc: str | None = None, order: dict[str, int] = ORDER_OF
) -> list[str]:
    step = follow("'The adapter extension', the worked examples and 'Order and default agent'")
    text = doc or MATRIX.read_text()
    examples = set(re.findall(r"^\| `(\w+)/` \|", text, re.MULTILINE))
    bullet = text.partition("- **Order and default agent.**")[2].partition("\n- **")[0]
    if not bullet:
        return [f"{DOC}: no bullet '**Order and default agent.**'; {step}"]
    if not examples:
        return [f"{DOC}: no worked-examples table (rows `| `name/` |`); {step}"]
    named = {name: int(n) for n, name in re.findall(r"(\d+) \((\w+)\)", bullet)}
    problems = [
        f"{key}: no `{key}/` row in the worked-examples table; {step}"
        for key in adapters
        if key not in examples
    ]
    problems += [
        f"{key}: 'Order and default agent' says {named.get(key)}, its registered order is"
        f" {order.get(key)}; {step}"
        for key in adapters
        if named.get(key) != order.get(key)
    ]
    return problems


GUARDS = [
    seam_problems,
    key_problems,
    fixture_problems,
    fallback_problems,
    icon_problems,
    hook_problems,
    preflight_problems,
    presence_problems,
    send_during_turn_problems,
    config_refusal_problems,
    handoff_problems,
    standing_problems,
    question_tool_problems,
    optional_reader_problems,
    companion_problems,
    process_start_problems,
    version_claim_problems,
    real_agent_problems,
    binary_env_problems,
    sessions_root_problems,
    readme_prompt_rows_problems,
    roster_problems,
]


@pytest.mark.parametrize("guard", GUARDS, ids=lambda g: g.__name__)
def test_every_registered_agent_passes_the_guard(guard):
    assert guard(every_adapter()) == []


def test_every_registered_adapter_satisfies_the_seam():
    for adapter in every_adapter().values():
        assert isinstance(adapter, AgentAdapter)


class Stub(AgentAdapter):
    """A new agent with an adapter and nothing else: no fixture, icon or fleet.js entry."""

    agent_type = "stub"
    static_capabilities = Capabilities()


@pytest.mark.parametrize(
    "guard",
    [
        seam_problems,
        fixture_problems,
        fallback_problems,
        icon_problems,
        handoff_problems,
        optional_reader_problems,
        version_claim_problems,
    ],
    ids=lambda g: g.__name__,
)
def test_a_registered_stub_fails_the_guard_with_the_doc_step_to_follow(guard):
    problems = guard({**every_adapter(), "stub": Stub()})
    assert problems
    assert all(p.startswith("stub:") and DOC in p and "step" in p for p in problems)


def test_an_agent_named_without_a_reader_that_has_one_fails_the_guard():
    class Pi:
        def background_jobs(self, transcript_path, agent_session_id=None):
            return None

        def subagents(self, transcript_path, agent_session_id=None):
            return None

        def skills(self, transcript_path, agent_session_id=None):
            return None

    problems = optional_reader_problems({"pi": Pi()})
    assert len(problems) == 2 and all("WITHOUT says" in p for p in problems)


def test_a_stub_registered_under_another_key_fails_the_key_guard():
    [problem] = key_problems({"stubby": Stub()})
    assert DOC in problem and "step 5" in problem


def test_an_agent_that_takes_the_config_at_its_next_prompt_with_no_refusal_rule_fails_the_guard():
    class Late(Stub):
        config_at_next_prompt = True

    [problem] = config_refusal_problems({"late": Late()})
    assert problem.startswith("late:") and DOC in problem and "step 1" in problem


def test_a_hook_agent_with_part_of_the_hook_fails_the_guard():
    class Part:
        def read(self, event: str | None, payload: dict, parent_pid: int | None) -> Any: ...

    class Hooked(Stub):
        hook = Part()

    [problem] = hook_problems({**every_adapter(), "stub": Hooked()})
    assert problem.startswith("stub:") and "HookPart" in problem and "step 6" in problem


def test_an_agent_hage_can_drive_without_a_doctor_feature_fails_the_guard():
    class Driven(Stub):
        static_capabilities = Capabilities(create=True)

    [problem] = preflight_problems({**every_adapter(), "stub": Driven()})
    assert problem.startswith("stub:") and "checks()" in problem and "step 2" in problem


def test_a_driven_agent_with_no_presence_fails_the_guard():
    [problem] = presence_problems({**every_adapter(), "stub": Stub()})
    assert problem.startswith("stub:") and "`presence`" in problem and "step 2" in problem


def test_a_presence_naming_an_undeclared_check_fails_the_guard():
    class Present(Stub):
        presence = Presence(("nowhere",), lambda: [])

    [problem] = presence_problems({**every_adapter(), "stub": Present()})
    assert "'nowhere'" in problem


def test_a_requirement_on_a_check_nobody_declares_fails_the_guard():
    class Doctored(Stub):
        def checks(self):
            return (), (
                preflight.Feature(
                    "stub-x", "x", "optional", "stub", "no x", (preflight.needs("nowhere"),)
                ),
            )

    [problem] = preflight_problems({**every_adapter(), "stub": Doctored()})
    assert problem.startswith("stub:") and "'nowhere'" in problem and "step 2" in problem


def test_a_broken_normalizer_fails_the_contract(tmp_path):
    """An end that never matches its start, a record with no timestamp, a user message with
    no provenance, and no turn end."""
    from hage.adapters.files import FileSource
    from hage.extensions.claude.transcripts import claude_identity, claude_updates

    def broken(record: dict) -> list[dict]:
        return [
            {**u, "toolCallId": "other"}
            if u.get("sessionUpdate") == "tool_call_update"
            else {k: v for k, v in u.items() if k != "provenance"}
            for u in claude_updates(record)
            if u.get("sessionUpdate") != "turn_end"
        ]

    class Broken:
        files = FileSource(root=str(tmp_path), depth=0, identity=claude_identity, normalize=broken)
        steers_by_position = False

        def read_session(self, path: str, cursor: Any, budget: int | None = None) -> Any:
            return self.files.read(path, cursor, budget)

    path = tmp_path / "t.jsonl"
    lines = (FIXTURES / "claude" / "transcript.jsonl").read_text().splitlines()
    lines[-1] = lines[-1].replace('"timestamp":"2026-10-07T10:00:10.000Z",', "")
    path.write_text("\n".join(lines) + "\n")
    breaks = " | ".join(contract_breaks(Broken(), str(path)))
    assert "never gets a tool_call_update" in breaks
    assert "no _meta.timestamp" in breaks
    assert "provenance ['None']" in breaks
    assert "no turn_end" in breaks


def test_a_read_with_no_offsets_fails_the_contract(tmp_path):
    """A source whose updates carry no byte offset or position gives the turn scan nothing (#854)."""
    adapter = every_adapter()["claude"]

    class NoOffsets:
        files = adapter.files
        steers_by_position = False

        def read_session(self, path: str, cursor: Any, budget: int | None = None) -> Any:
            result = adapter.read_session(path, cursor, budget)
            for u in result.updates:
                (u.get("_meta") or {}).pop("offset", None)
            return result

    breaks = " | ".join(contract_breaks(NoOffsets(), str(FIXTURES / "claude" / "transcript.jsonl")))
    assert "the turn scan finds no turn" in breaks


def opencode_store_fixture() -> tuple[Any, Path]:
    return every_adapter()["opencode"], store_fixtures("opencode")[0]


def test_a_store_reader_that_finds_no_turn_fails_the_store_contract():
    adapter, sql = opencode_store_fixture()

    class NoTurns(type(adapter)):
        def read_session(self, path: str, cursor: Any, budget: int | None = None) -> Any:
            result = super().read_session(path, cursor, budget)
            result.updates.clear()
            return result

    breaks = " | ".join(store_breaks(NoTurns(), "opencode", sql))
    assert "the turn scan finds no turn" in breaks
    assert "no session of the fixture has a tool call" in breaks


def test_a_store_reader_that_lists_no_session_fails_the_store_contract():
    adapter, sql = opencode_store_fixture()

    class Lists(type(adapter)):
        def enumerate_sessions(self, since: float | None) -> Any:
            return []

    assert store_breaks(Lists(), "opencode", sql) == ["the fixture's store lists no session"]


def test_a_store_reader_with_offsets_that_do_not_increase_fails_the_store_contract():
    adapter, sql = opencode_store_fixture()

    class Flat(type(adapter)):
        def read_session(self, path: str, cursor: Any, budget: int | None = None) -> Any:
            result = super().read_session(path, cursor, budget)
            for u in result.updates:
                u["_meta"] = {**u["_meta"], "offset": 1}
            return result

    assert "does not increase" in " | ".join(store_breaks(Flat(), "opencode", sql))


def test_a_store_call_that_never_ends_in_a_finished_turn_fails_the_store_contract():
    adapter, sql = opencode_store_fixture()

    class Endless(type(adapter)):
        def read_session(self, path: str, cursor: Any, budget: int | None = None) -> Any:
            result = super().read_session(path, cursor, budget)
            result.updates[:] = [
                u for u in result.updates if u.get("sessionUpdate") != "tool_call_update"
            ]
            return result

    assert "never gets a tool_call_update" in " | ".join(store_breaks(Endless(), "opencode", sql))


def test_a_store_reader_with_no_records_fails_the_handoff_guard():
    adapter, _ = opencode_store_fixture()

    class Silent(type(adapter)):
        def read_records(self, path: str, upto: int | None = None, depth: int = 0) -> Any:
            return []

    [problem] = handoff_problems({"opencode": Silent()})
    assert problem.startswith("opencode:") and "store fixture" in problem


def test_the_signature_is_a_process_signature():
    for key, adapter in every_adapter().items():
        assert isinstance(adapter.process_signature, ProcessSignature), key


class PromptableStub(Stub):
    static_capabilities = Capabilities(create=True, prompt=True)


def test_a_promptable_agent_with_no_send_during_turn_fact_fails_with_the_doc_step():
    problems = send_during_turn_problems({"stub": PromptableStub()})
    assert len(problems) == 1
    assert problems[0].startswith("stub:") and DOC in problems[0]


def test_an_agent_with_subagents_and_no_companions_fails_the_guard():
    class Subagented(Stub):
        files = FileSource(
            root="/x", depth=1, identity=lambda path: (None, None), normalize=lambda record: []
        )

        def subagents(self, transcript_path, agent_session_id=None):
            return None

    [problem] = companion_problems({"stub": Subagented()})
    assert DOC in problem and "Activity while a subagent works" in problem


def test_an_agent_binary_override_missing_from_agent_binaries_fails_the_guard():
    names = tuple(n for n in launch_agent.AGENT_BINARIES if n != "HAGE_CODEX")
    problems = binary_env_problems(every_adapter(), names)
    assert len(problems) == 1 and problems[0].startswith("codex:") and "HAGE_CODEX" in problems[0]
    assert DOC in problems[0]


def test_agent_binaries_is_exactly_the_binary_overrides_of_the_agents():
    overrides = {
        check.fix.override
        for adapter in every_adapter().values()
        for check in binary_overrides(adapter)
    }
    assert overrides == set(launch_agent.AGENT_BINARIES)


def test_an_agent_with_no_real_test_and_no_reason_fails_the_real_agent_guard():
    without_codex = {k: v for k, v in REAL_AGENTS.items() if k != "codex"}
    problems = real_agent_problems(every_adapter(), without_codex)
    assert [p.partition(":")[0] for p in problems] == ["codex"]


def test_an_agent_in_both_the_real_tests_and_the_reasons_fails_the_real_agent_guard(monkeypatch):
    monkeypatch.setitem(NO_SHARED_REAL_TESTS, "codex", "a reason")
    problems = real_agent_problems(every_adapter())
    assert [p.partition(":")[0] for p in problems] == ["codex"]
    assert "NO_SHARED_REAL_TESTS says" in problems[0]


def test_a_stale_depth_in_the_sessions_root_row_fails_the_guard():
    doc = MATRIX.read_text()
    row = next(ln for ln in doc.splitlines() if ln.startswith("| Sessions root |"))
    stale = row.replace("depth 1", "depth 2", 1)
    assert stale != row
    problems = sessions_root_problems(every_adapter(), doc.replace(row, stale))
    assert len(problems) == 1 and "says depth 2" in problems[0]


def test_an_agent_with_no_readme_prompt_row_fails_the_guard():
    head, mark, tail = README.read_text().partition("\n## Prompt during a turn\n")
    readme = head + mark + tail.replace("\n| omp | ", "\n| omx | ", 1)
    problems = readme_prompt_rows_problems(every_adapter(), readme)
    assert [p.partition(":")[0] for p in problems] == ["omp"]


def test_a_wrong_order_in_the_doc_fails_the_roster_guard():
    problems = roster_problems(every_adapter(), order={**ORDER_OF, "pi": 35})
    assert len(problems) == 1 and problems[0].startswith("pi:") and "35" in problems[0]


def test_a_doc_with_no_sessions_root_row_fails_with_the_row_named():
    with pytest.raises(ValueError, match="no row 'Sessions root'"):
        part2_row("Sessions root", "| Feature | claude |\n|---|---|\n")
    with pytest.raises(ValueError, match="row 'Sessions root' has 1 cells, its header 2 agents"):
        part2_row("Sessions root", "| Feature | a | b |\n|---|---|---|\n| Sessions root | x |\n")
    [problem] = sessions_root_problems(every_adapter(), "no table")
    assert "no row 'Sessions root'" in problem


def test_a_readme_with_no_prompt_section_fails_with_one_problem():
    [problem] = readme_prompt_rows_problems(every_adapter(), "# hage\n")
    assert "no section '## Prompt during a turn'" in problem


def test_a_doc_with_no_order_bullet_or_examples_fails_with_one_problem():
    [problem] = roster_problems(every_adapter(), "no bullet")
    assert "no bullet '**Order and default agent.**'" in problem
    doc = "- **Order and default agent.** 10 (claude)\n- **Next.**"
    [problem] = roster_problems(every_adapter(), doc)
    assert "worked-examples table" in problem
    problems = roster_problems(every_adapter(), doc + "\n| `claude/` |", order={})
    assert problems and all(p.split(":")[0] in every_adapter() for p in problems)

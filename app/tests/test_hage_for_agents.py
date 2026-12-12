"""The *hage for agents* standing text (#582): the identity line, one line per access level
that is on, and the joiner's order and cap."""

from __future__ import annotations

import asyncio
import itertools
import shutil

import pytest
from conftest import call, running_daemon
from test_extension_load import write_ext
from test_terminal_standing import session_start

from hage import extension_host, preflight
from hage.extension_host import BUILTINS
from hage.extensions.claude.adapter import ClaudeAdapter

ID = "hage-for-agents"

DEFAULT_TEXT = (
    'You are hage session {id} "worker" in task "ship". hage runs and tracks the'
    " coding-agent sessions on this machine; use its CLI to see and coordinate them."
    " <s> is a session id or name.\n"
    "- See: `hage ls`, `hage read <s>` (new output since your last read),"
    " `hage activity <s>`, `hage pending`, `hage show <ask>`, `hage task ls`,"
    " `hage task show <task>`.\n"
    "- Organise (only your own session and its task): `hage name <s> <name>`,"
    ' `hage assign <s> <task>`, `hage task new "<description>"`,'
    ' `hage task rename <task> <name>`, `hage task set <task> --description "<text>"`.\n'
    "`hage whoami` gives your session and access. Use `hage <cmd> --help` for flags; do not"
    " guess. Add `--json` where offered. hage refuses what your access does not allow; do not"
    " try another way."
)


@pytest.fixture(autouse=True)
def only_these_builtins(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    for id_ in (ID, "agent-messages"):
        shutil.copytree(BUILTINS / id_, builtins / id_)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def new(paths, name=None, task=None) -> dict:
    return await call(
        paths, "session.new", {"agent": "fake", "cwd": "/w", "name": name, "task": task}
    )


def core_part(text: str) -> str:
    return text.split("\n\n")[0]


async def test_a_session_with_the_default_levels_gets_the_whole_core_text(paths, adapter):
    async with running_daemon(paths, adapter):
        await call(paths, "task.new", {"description": "ship it", "name": "ship"})
        made = await new(paths, "worker", "ship")
    text = core_part(adapter.standing[0])
    assert text == DEFAULT_TEXT.format(id=made["sessionId"])
    assert len(text) <= 1000


async def test_the_identity_line_leaves_out_an_empty_name_and_task(paths, adapter):
    async with running_daemon(paths, adapter):
        made = await new(paths)
    assert adapter.standing[0].startswith(f"You are hage session {made['sessionId']}. hage runs")


LINES = {"read": "- See:", "organise": "- Organise", "drive": "- Drive"}


async def test_each_level_that_is_on_has_its_line_and_no_other(paths, adapter):
    combos = list(itertools.product((False, True), repeat=4))
    async with running_daemon(paths, adapter):
        for read, talk, organise, drive in combos:
            on = {"read": read, "talk": talk, "organise": organise, "drive": drive}
            await call(paths, "settings.set", {"agentAccess": on})
            await new(paths)
    assert len(adapter.standing) == len(combos)
    for (read, talk, organise, drive), joined in zip(combos, adapter.standing, strict=True):
        on = {"read": read, "organise": organise, "drive": drive}
        core = core_part(joined)
        for level, start in LINES.items():
            assert (start in core) is on[level], (on, core)
        assert core.startswith("You are hage session ")
        assert core.endswith("do not try another way.")
        assert len(core) <= 1000
        assert ("hage message send" in joined) is talk


async def test_with_every_level_off_the_text_still_names_whoami(paths, adapter):
    async with running_daemon(paths, adapter):
        off = {"read": False, "talk": False, "organise": False, "drive": False}
        await call(paths, "settings.set", {"agentAccess": off})
        await new(paths)
    core = core_part(adapter.standing[0])
    assert "`hage whoami` gives your session and access." in core
    assert "- " not in core


async def test_drive_names_the_real_commands(paths, adapter):
    async with running_daemon(paths, adapter):
        await call(paths, "settings.set", {"agentAccess": {"drive": True}})
        await new(paths)
    assert (
        '- Drive (other sessions only): `hage new --agent <agent>`, `hage prompt <s> "<text>"`,'
        " `hage stop <s>`." in adapter.standing[0]
    )


async def test_a_terminal_session_hage_does_not_know_is_told_to_run_whoami(paths, adapter):
    async with running_daemon(
        paths, adapter, adapters={"fake": adapter, "claude": ClaudeAdapter()}
    ):
        result = await call(paths, "hook.standing", {"agent": "claude", "payload": session_start()})
    context = result["stdout"]["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("Run `hage whoami` to learn your hage session. hage runs")
    assert "- See:" in context


# -- the joiner -----------------------------------------------------------------------

TEXT = """
from hage.extension_api import StandingFor, StandingText


def register(hage):
    hage.rpc("standing", lambda p, call: StandingText(text=%r), params=StandingFor,
             result=StandingText, public=True)
"""


def text_ext(paths, id_: str, text: str) -> None:
    write_ext(paths.home / "extensions", id_, daemon=TEXT % text, api=12)


async def test_the_core_text_comes_first_then_the_own_text_then_the_others(paths, adapter):
    # "a-first" loads before "hage-for-agents"; the core text still comes first.
    text_ext(paths, "a-first", "From a")
    text_ext(paths, "z-last", "From z")
    async with running_daemon(paths, adapter) as daemon:
        await call(paths, "settings.set", {"extensions": {"agent-messages": {"standing": False}}})
        made = await new(paths)
        daemon.store.set_standing(made["sessionId"], "Your own brief")
        await call(paths, "session.stop", {"sessionId": made["sessionId"]})
        await call(paths, "session.resume", {"sessionId": made["sessionId"]})
    parts = adapter.standing[-1].split("\n\n")
    assert parts[0].startswith("You are hage session ")
    assert parts[1:] == ["Your own brief", "From a", "From z"]


async def test_over_the_limit_whole_texts_drop_from_the_end_and_doctor_says_so(
    paths, adapter, caplog
):
    text_ext(paths, "a-big", "A" * 2000)
    text_ext(paths, "b-big", "B" * 2000)
    text_ext(paths, "c-small", "C" * 10)
    async with running_daemon(paths, adapter):
        await new(paths)
        found = (await asyncio.to_thread(preflight.diagnose, paths)).found["standing-cap"]
    joined = adapter.standing[0]
    assert len(joined) <= extension_host.STANDING_LIMIT
    assert "A" * 2000 in joined and "B" * 2000 not in joined and "C" * 10 not in joined
    assert joined.startswith("You are hage session ")
    dropped = [r.getMessage() for r in caplog.records if "dropped" in r.getMessage()]
    assert len(dropped) == 2 and any("b-big" in m for m in dropped)
    assert found.state == "broken"
    assert "b-big" in found.reason and "c-small" in found.reason


async def test_doctor_is_ok_when_no_text_was_dropped(paths, adapter):
    async with running_daemon(paths, adapter):
        await new(paths)
        found = (await asyncio.to_thread(preflight.diagnose, paths)).found["standing-cap"]
    assert found.state == "ok"


def test_doctor_without_a_daemon_has_nothing_to_say(paths):
    assert preflight.diagnose(paths).found["standing-cap"].state == "not applicable"

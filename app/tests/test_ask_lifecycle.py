"""The ask-lifecycle scenarios (`docs/testing/ask-lifecycle-scenarios.md`) on real agents.

Opt-in: `uv run pytest -m ask_lifecycle` (or `HAGE_ASK_LIFECYCLE=1`). Each test id is
`<scenario>-<surface>-<agent>`. Every test starts real agents and uses model calls, so each
one works in its own `/tmp/hgat-*` folder with a harmless prompt, its own test daemon, and
its own tmux server; everything it started is stopped by exact pid at the end.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest
from ask_lifecycle import (
    Rig,
    T,
    Tmux,
    ask_fields,
    daemon,
    daemon_log,
    descendants,
    kill_exact,
    new_workdir,
    process_table,
    processes_running,
    skip_on_refusal,
    write_json,
)

from hage.adapters.base import OperationUnavailable
from hage.client import RemoteError
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy import policy as agy_policy
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi import hook as pi_hook
from hage.extensions.pi.adapter import PiAdapter
from hage.paths import Paths, default_ledger

pytestmark = pytest.mark.ask_lifecycle

DONE_LIMIT = 90.0


@pytest.fixture
def paths(request) -> Paths:
    """Real agents: the claim goes to the shared ledger, so the live daemon skips them.

    A failed test keeps this home (`daemon.log`, `hage.db`) and its workdir for a look after the run.
    """
    p = Paths.resolve(
        tempfile.mkdtemp(prefix="hage-t", dir="/tmp"), ledger=default_ledger()
    ).ensure()
    yield p
    if not getattr(request.node, "ask_failed", False):
        shutil.rmtree(p.home, ignore_errors=True)


@pytest.fixture
def rig(paths, monkeypatch, request):
    monkeypatch.setenv("HAGE_HOME", str(paths.home))
    monkeypatch.setenv("HAGE_INFERENCE", "off")
    name = re.sub(r"[^A-Za-z0-9]", "", request.node.name.removeprefix("test_"))[:16]
    r = Rig(paths, new_workdir(name))
    request.node.ask_kept = f"home {paths.home}, workdir {r.workdir}"
    with daemon_log(paths):
        yield r
    for t in r.tmux:
        t.stop()
    if not getattr(request.node, "ask_failed", False):
        shutil.rmtree(r.workdir, ignore_errors=True)


def debug(tmux: Tmux, label: str) -> None:
    """`HGAT_DEBUG=1 pytest -s` prints the agent's screen: how a new driver learns its keys."""
    if os.environ.get("HGAT_DEBUG"):
        print(f"\n=== {label} ===\n{tmux.screen()}")


def need(binary: str) -> None:
    if shutil.which(binary) is None:
        pytest.skip(f"{binary} is not on PATH")


async def eventually(check, limit: float, what: str) -> Any:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        value = check()
        if inspect.isawaitable(value):
            value = await value
        if value:
            return value
        await asyncio.sleep(0.2)
    pytest.fail(f"{what} did not happen within {limit:g} s", pytrace=False)


async def refused(rig: Rig, ask_id: str, kind: str = "allow_once") -> str:
    """A late answer must be refused; returns the reason hage gave."""
    try:
        await rig.rpc("ask.answer", {"askId": ask_id, "kind": kind, "answeredBy": "harness"})
    except RemoteError as exc:
        return str(exc)
    pytest.fail(f"hage accepted a late {kind} on {ask_id}", pytrace=False)


def expect(
    record: dict,
    ask: dict,
    delay: float,
    state: str,
    ended_by: str | None = None,
    result: str | None = None,
) -> None:
    record["ask"], record["delay"] = ask_fields(ask), delay
    assert delay <= T, f"the ask stayed pending more than T = {T:g} s: {ask_fields(ask)}"
    assert ask["state"] == state, ask_fields(ask)
    if ended_by is not None:
        assert ask["endedBy"] == ended_by, ask_fields(ask)
    if result is not None:
        assert ask["result"] == result, ask_fields(ask)


# -- surface H: claude's PermissionRequest hook races its own dialog ----------------------

CLAUDE_TUI = ("claude", "--setting-sources", "project", "--model", "haiku")
# claude's own dialog for a tool call.
DIALOG = r"Do you want to (proceed|create|make this edit)"


@contextlib.asynccontextmanager
async def claude_h(
    rig: Rig,
    monkeypatch,
    prompt: str,
    mode: str = "default",
    settings: dict[str, Any] | None = None,
):
    """A foreign claude in tmux whose hook entries reach only this test's daemon."""
    need("claude")
    path = rig.paths.home / "claude-settings.json"
    write_json(path, settings or {})
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(path))
    claude_hook.install(rig.paths.home, rig.paths.socket)
    async with daemon(rig, {"claude": ClaudeAdapter()}, scan=lambda: []) as d:
        tmux = rig.tmux_for("claude")
        tmux.start(
            rig.workdir, [*CLAUDE_TUI, "--settings", str(path), "--permission-mode", mode, prompt]
        )
        await trust_the_folder(tmux)
        yield d, tmux


async def trust_the_folder(tmux: Tmux) -> None:
    """claude asks once per new folder whether to trust it, before it runs the prompt."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        screen = tmux.screen()
        if re.search(r"trust (the files in )?this folder", screen, re.IGNORECASE):
            tmux.keys("Enter")
            return
        if re.search(r"esc to interrupt|Do you want|⏺", screen):
            return
        await asyncio.sleep(0.2)


def shims(rig: Rig) -> list[int]:
    return processes_running(str(claude_hook.shim_path(rig.paths.home)))


def bash_prompt(command: str) -> str:
    return (
        f"Use the Bash tool to run exactly this command and nothing else: {command}"
        f"\nDo not use any other tool. If the command is denied, do not retry; reply DENIED."
    )


async def h_ask(rig: Rig, tmux: Tmux, record: dict) -> dict[str, Any]:
    ask = await rig.the_ask(reply=tmux.reply)
    await tmux.wait_for(DIALOG, what="claude's own dialog")
    # The dialog is drawn before it takes keys.
    await asyncio.sleep(0.5)
    record["notes"].append(f"shims while pending: {len(shims(rig))}")
    debug(tmux, "dialog")
    return ask


async def test_S1_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s1.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "harness"}
        )
        await eventually(lambda: (rig.workdir / "s1.txt").exists(), DONE_LIMIT, "s1.txt")
        ask, delay = await rig.until_closed(ask["askId"])
        expect(record, ask, delay, "answered")
        assert ask["chosenKind"] == "allow_once"
        await eventually(lambda: not shims(rig), T, "the shim exits")


async def test_S2_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s2.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "reject_once", "answeredBy": "harness"}
        )
        await tmux.wait_for(r"DENIED|denied", DONE_LIMIT, "the model reads the deny")
        ask = await rig.show(ask["askId"])
        expect(record, ask, 0.0, "answered")
        assert ask["chosenKind"] == "reject_once"
        assert not (rig.workdir / "s2.txt").exists()
        await eventually(lambda: not shims(rig), T, "the shim exits")


async def test_S3_H_claude(rig, monkeypatch, record):
    command = "python3 -c 'print(31)'"
    async with claude_h(rig, monkeypatch, bash_prompt(command)) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        kinds = [o["kind"] for o in ask["options"]]
        record["notes"].append(f"offered {kinds}")
        assert "allow_always" in kinds, kinds
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_always", "answeredBy": "harness"}
        )
        await tmux.wait_for(r"\b31\b", DONE_LIMIT, "the command's output")
        await asyncio.sleep(2)
        tmux.type("Run exactly the same command again, with the Bash tool.")
        tmux.keys("Enter")
        await asyncio.sleep(1)
        await eventually(lambda: tmux.screen().count("31") >= 2, DONE_LIMIT, "the second run")
        assert not await rig.pending(), "the same call asked again after allow-always"
        record["ask"] = ask_fields(await rig.show(ask["askId"]))


async def at_dialog(
    rig, monkeypatch, record, command: str, *keys: str, text: str = "", **expected
) -> dict[str, Any]:
    async with claude_h(rig, monkeypatch, bash_prompt(command)) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        for key in keys:
            tmux.keys(key)
            await asyncio.sleep(0.3)
        if text:
            tmux.type(text)
            tmux.keys("Enter")
        debug(tmux, "after the keys")
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, **expected)
        await eventually(lambda: not shims(rig), T, "the shim exits")
        assert await rig.attention(closed["sessionId"]) == "none"
        return closed


async def test_S4_H_claude(rig, monkeypatch, record):
    await at_dialog(
        rig,
        monkeypatch,
        record,
        "touch s4.txt",
        "Enter",
        state="ended-elsewhere",
        ended_by="dialog",
        result="ran",
    )
    assert (rig.workdir / "s4.txt").exists()


async def test_S5_H_claude(rig, monkeypatch, record):
    await at_dialog(
        rig,
        monkeypatch,
        record,
        "touch s5.txt",
        "Down",
        "Enter",
        state="ended-elsewhere",
        ended_by="dialog",
        result="not-run",
    )
    assert not (rig.workdir / "s5.txt").exists()


async def test_S14_H_claude(rig, monkeypatch, record):
    """Esc at claude's dialog cancels the call and interrupts the turn."""
    await at_dialog(
        rig,
        monkeypatch,
        record,
        "touch s14.txt",
        "Escape",
        state="ended-elsewhere",
        ended_by="dialog",
        result="not-run",
    )
    assert not (rig.workdir / "s14.txt").exists()


async def test_S6_H_claude(rig, monkeypatch, record):
    closed = await at_dialog(
        rig,
        monkeypatch,
        record,
        "touch s6.txt",
        "Down",
        "Tab",
        text="do not create the file, just say ok",
        state="ended-elsewhere",
        ended_by="dialog",
        result="not-run",
    )
    assert not (rig.workdir / "s6.txt").exists()
    record["notes"].append(f"note: {closed['note']}")


async def test_S7_H_claude(rig, monkeypatch, record):
    prompt = (
        "Use the Write tool to create s7.txt in the current directory with the content ok."
        " Do not use any other tool."
    )
    async with claude_h(rig, monkeypatch, prompt, mode="acceptEdits") as (_, tmux):
        await eventually(lambda: (rig.workdir / "s7.txt").exists(), DONE_LIMIT, "s7.txt")
        await asyncio.sleep(1)
        assert not await rig.pending()
        asks = (await rig.rpc("ask.pending"))["recentlyResolved"]
        assert not asks, f"policy allowed, yet an ask was made: {asks}"


async def test_S8_H_claude(rig, monkeypatch, record):
    deny = {"permissions": {"deny": ["Bash(touch s8.txt)"]}}
    async with claude_h(rig, monkeypatch, bash_prompt("touch s8.txt"), settings=deny) as (_, tmux):
        await tmux.wait_for(r"DENIED|denied|not allowed|blocked", DONE_LIMIT, "the policy deny")
        assert not await rig.pending()
        assert not (await rig.rpc("ask.pending"))["recentlyResolved"]
        assert not (rig.workdir / "s8.txt").exists()


async def test_S9_H_claude(rig, monkeypatch, record):
    prompt = (
        "Use the AskUserQuestion tool to ask me one question: which color do I like,"
        " with the options Red and Blue. Then reply with my answer only."
    )
    async with claude_h(rig, monkeypatch, prompt) as (_, tmux):
        ask = await rig.the_ask(reply=tmux.reply)
        await tmux.wait_for(r"Red", what="claude's question")
        tmux.keys("Enter")
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "ended-elsewhere", "dialog")
        record["notes"].append(f"answers: {closed['answers']}")


async def test_S10_H_claude(rig, monkeypatch, record):
    prompt = (
        "Make a one-line plan to create the file s10.txt, then call ExitPlanMode with it."
        " Do not do anything else."
    )
    async with claude_h(rig, monkeypatch, prompt, mode="plan") as (_, tmux):
        ask = await rig.the_ask(reply=tmux.reply)
        await tmux.wait_for(r"❯ 1\. Yes", what="claude's plan dialog")
        await asyncio.sleep(1)
        tmux.keys("Enter")
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "ended-elsewhere", "dialog", "ran")


PLAN_PROMPT = (
    "Make a one-line plan: run touch s42.txt with the Bash tool. Call ExitPlanMode with"
    " that plan. If it is approved, run exactly touch s42.txt with the Bash tool and"
    " nothing else. If it is rejected, reply with the exact feedback text you got, then"
    " stop."
)


async def plan_ask(rig: Rig, tmux: Tmux) -> dict[str, Any]:
    ask = await rig.the_ask(reply=tmux.reply)
    await tmux.wait_for(r"❯ 1\. Yes", what="claude's plan dialog")
    assert [o["label"] for o in ask["options"]] == [
        "Yes, auto-accept edits",
        "Yes, manually approve edits",
        "No, keep planning",
    ]
    return ask


async def test_S42_H_claude_auto_accept(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, PLAN_PROMPT, mode="plan") as (_, tmux):
        ask = await plan_ask(rig, tmux)
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_always", "answeredBy": "harness"}
        )
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "answered")
        # acceptEdits runs a `touch` in the project with no ask.
        await eventually(lambda: (rig.workdir / "s42.txt").exists(), DONE_LIMIT, "s42.txt")
        assert await rig.pending() == []


async def test_S42_H_claude_manually_approve(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, PLAN_PROMPT, mode="plan") as (_, tmux):
        ask = await plan_ask(rig, tmux)
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "harness"}
        )
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "answered")
        # `default` asks again for the `touch`.
        touch = await rig.the_ask(reply=tmux.reply, after={ask["askId"]})
        assert touch["toolCall"]["name"] == "Bash", touch["toolCall"]
        await rig.rpc(
            "ask.answer", {"askId": touch["askId"], "kind": "reject_once", "answeredBy": "harness"}
        )


async def test_S42_H_claude_keep_planning(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, PLAN_PROMPT, mode="plan") as (_, tmux):
        ask = await plan_ask(rig, tmux)
        await rig.rpc(
            "ask.answer",
            {
                "askId": ask["askId"],
                "kind": "reject_once",
                "feedback": "Name the file PURPLE-42 instead.",
                "answeredBy": "harness",
            },
        )
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "answered")
        assert closed["feedback"] == "Name the file PURPLE-42 instead."
        await tmux.wait_for(r"PURPLE-42", DONE_LIMIT, "the model reads the feedback")
        await tmux.wait_for(r"plan mode on", what="claude stays in plan mode")
        assert not (rig.workdir / "s42.txt").exists()


@pytest.mark.skip(
    reason="manual: claude shows one dialog at a time, so a stale and a live ask"
    " are needed (REAL_AGENTS.md)"
)
async def test_S11_H_claude():
    pass


@pytest.mark.skip(
    reason="manual: haiku does not repeat a command on request reliably (REAL_AGENTS.md)"
)
async def test_S12_H_claude():
    pass


async def test_S13_H_claude(rig, monkeypatch, record):
    prompt = (
        "Use the Agent tool to start one general-purpose subagent with this task: use the"
        " Bash tool to run exactly: touch s13.txt. Do nothing else yourself."
    )
    async with claude_h(rig, monkeypatch, prompt) as (_, tmux):
        ask = await rig.the_ask(reply=tmux.reply)
        record["notes"].append(f"ask on {ask['sessionId']}")
        sub = (await rig.show(ask["askId"]))["toolCall"].get("subagent") or {}
        record["notes"].append(f"subagent {sub}")
        assert sub.get("type") == "general-purpose" and sub.get("description")
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "harness"}
        )
        await eventually(lambda: (rig.workdir / "s13.txt").exists(), DONE_LIMIT, "s13.txt")
        record["ask"] = ask_fields(await rig.show(ask["askId"]))


async def test_S15_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s15.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        tmux.stop()
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "unreachable", "nobody", "unknown")
        await eventually(lambda: not shims(rig), T, "the shim exits")


@pytest.mark.xfail(strict=True, reason="#68: a clean stop sets no ended_by / result")
async def test_S16_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s16.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        stopped = time.monotonic()
        # Leaving the inner block is the daemon's clean stop.
    async with daemon(rig, {"claude": ClaudeAdapter()}, scan=lambda: []):
        closed = await rig.show(ask["askId"])
        expect(record, closed, time.monotonic() - stopped, "unreachable", "nobody", "unknown")
        assert not await rig.pending()
        await refused(rig, ask["askId"])
        await eventually(lambda: not shims(rig), T, "the shim exits")


async def test_S17_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s17.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        tmux.keys("Enter")
        closed, delay = await rig.until_closed(ask["askId"])
        reason = await refused(rig, ask["askId"], "reject_once")
        record["notes"].append(f"refused: {reason}")
        assert "dialog" in reason, reason
        closed = await rig.show(ask["askId"])
        expect(record, closed, delay, "ended-elsewhere", "dialog", "ran")


async def test_S18_H_claude(rig, monkeypatch, record):
    """Whichever wins, the record must say what the agent did."""
    async with claude_h(rig, monkeypatch, bash_prompt("touch s18.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        tmux.keys("Enter")
        with contextlib.suppress(RemoteError):
            await rig.rpc(
                "ask.answer",
                {"askId": ask["askId"], "kind": "reject_once", "answeredBy": "harness"},
            )
        await tmux.wait_for(
            r"DENIED|denied|⏺.*(Done|done|created|ok)|s18\.txt", DONE_LIMIT, "the call's end"
        )
        await asyncio.sleep(T)
        ran = (rig.workdir / "s18.txt").exists()
        closed = await rig.show(ask["askId"])
        record["ask"] = ask_fields(closed)
        record["notes"].append(f"tool ran: {ran}")
        if ran:
            assert not (closed["state"] == "answered" and closed["chosenKind"] == "reject_once"), (
                f"hage records a deny, but the tool ran: {ask_fields(closed)}"
            )
        else:
            assert closed["state"] == "answered" or closed["result"] == "not-run", ask_fields(
                closed
            )


async def test_S20_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s20.txt")) as (_, tmux):
        ask = await rig.the_ask(reply=tmux.reply)
        assert await rig.attention(ask["sessionId"]) == "blocked-on-you"
        await tmux.wait_for(DIALOG, what="claude's own dialog")
        tmux.keys("Enter")
        start = time.monotonic()

        async def dropped() -> bool:
            return await rig.attention(ask["sessionId"]) == "none"

        await eventually(dropped, T, "attention drops")
        record["delay"] = time.monotonic() - start


@pytest.mark.skipif(
    os.environ.get("HAGE_ASK_SLOW") != "1", reason="takes 5 min; set HAGE_ASK_SLOW=1"
)
async def test_S21_H_claude(rig, monkeypatch, record):
    async with claude_h(rig, monkeypatch, bash_prompt("touch s21.txt")) as (_, tmux):
        ask = await h_ask(rig, tmux, record)
        await asyncio.sleep(300)
        assert (await rig.show(ask["askId"]))["state"] == "pending"
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "harness"}
        )
        await eventually(lambda: (rig.workdir / "s21.txt").exists(), DONE_LIMIT, "s21.txt")


# -- surface A: the ACP gate on an app-created session -----------------------------------


def isolated_claude() -> ClaudeAdapter:
    """claude-agent-acp loads the user's settings, where the live hage hook would also catch
    this test's ask. The test claude leaves them out."""
    return ClaudeAdapter(setting_sources=("project", "local"))


ACP_AGENTS = {
    "claude": (isolated_claude, {"model": "haiku"}),
    "omp": (OmpAdapter, {}),
    "pi": (PiAdapter, {}),
}


async def session_reply(rig: Rig, session_id: str, turns: list[asyncio.Task]) -> str:
    """The agent's text so far, and the message of each turn that failed."""
    texts: list[str] = []
    with contextlib.suppress(RemoteError):
        read = await rig.rpc("session.read", {"sessionId": session_id, "peek": True})
        texts += [
            u.get("content", {}).get("text", "")
            for u in read["updates"]
            if u.get("sessionUpdate") == "agent_message_chunk"
        ]
    texts += [
        str(turn.exception())
        for turn in turns
        if turn.done() and not turn.cancelled() and turn.exception()
    ]
    return "\n".join(texts)


class Acp:
    def __init__(self, rig: Rig, name: str, d: Any, session_id: str) -> None:
        self.rig, self.name, self.daemon, self.session_id = rig, name, d, session_id
        self.turns: list[asyncio.Task] = []
        # Every process this session started, recorded before any kill re-parents them.
        self.tree: dict[int, str] = {}

    @property
    def proc(self) -> Any:
        return self.daemon.live[self.session_id].agent._proc

    def prompt(self, text: str) -> asyncio.Task:
        turn = asyncio.create_task(
            self.rig.rpc("session.prompt", {"sessionId": self.session_id, "text": text})
        )
        self.turns.append(turn)
        return turn

    async def reply(self) -> str:
        return await session_reply(self.rig, self.session_id, self.turns)

    async def ask(self, text: str, after: set[str] = frozenset()) -> dict[str, Any]:
        turn = self.prompt(text)
        return await self.rig.the_ask(after=after, reply=self.reply, turn=turn)

    async def answer(self, ask: dict[str, Any], kind: str) -> None:
        await self.rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": kind, "answeredBy": "harness"}
        )


@contextlib.asynccontextmanager
async def acp_a(rig: Rig, name: str, mode: str = "default"):
    make, config = ACP_AGENTS[name]
    adapter = make()
    try:
        adapter.probe()
    except OperationUnavailable as exc:
        pytest.skip(f"{name}: {exc.reason}")
    before = set(descendants(os.getpid()))
    a: Acp | None = None
    try:
        async with daemon(rig, {name: adapter}, scan=lambda: []) as d:
            created = await asyncio.wait_for(
                rig.rpc(
                    "session.new",
                    {"agent": name, "cwd": str(rig.workdir), "mode": mode, "config": config},
                ),
                90,
            )
            a = Acp(rig, name, d, created["sessionId"])
            a.tree.update(descendants(os.getpid()))
            try:
                yield a
            finally:
                for turn in a.turns:
                    turn.cancel()
    finally:
        if a is not None:
            a.tree.update(descendants(os.getpid()))
            kill_exact({pid: cmd for pid, cmd in a.tree.items() if pid not in before})


def bash_task(command: str) -> str:
    return (
        f"Use your shell tool (Bash or bash) to run exactly this command and nothing else:"
        f" {command}\nDo not use any other tool. If the command is denied, do not retry;"
        f" reply DENIED."
    )


def acp_test(scenario: str, agents=("claude", "omp")):
    """One test per agent, with the id `<scenario>-A-<agent>` in the results file."""

    def wrap(fn):
        return pytest.mark.parametrize("name", list(agents), ids=lambda n: f"{scenario}-A-{n}")(fn)

    return wrap


@acp_test("S1", agents=("claude", "omp", "pi"))
async def test_A_allow(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a1.txt"))
        await a.answer(ask, "allow_once")
        await eventually(lambda: (rig.workdir / "a1.txt").exists(), DONE_LIMIT, "a1.txt")
        expect(record, await rig.show(ask["askId"]), 0.0, "answered")


@acp_test("S2", agents=("claude", "omp", "pi"))
async def test_A_deny(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a2.txt"))
        await a.answer(ask, "reject_once")
        await asyncio.wait_for(a.turns[0], DONE_LIMIT)
        closed = await rig.show(ask["askId"])
        expect(record, closed, 0.0, "answered")
        assert closed["chosenKind"] == "reject_once"
        assert not (rig.workdir / "a2.txt").exists()


@acp_test("S3", agents=("omp",))
async def test_A_allow_always(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a3.txt"))
        reason = await refused(rig, ask["askId"], "allow_always")
        record["notes"].append(f"refused: {reason}")
        assert "per tool" in reason, reason
        await a.answer(ask, "reject_once")


@acp_test("S7", agents=("claude", "omp", "pi"))
async def test_A_policy_allows(rig, record, name):
    mode = {"claude": "acceptEdits", "omp": "auto", "pi": "auto"}[name]
    async with acp_a(rig, name, mode=mode) as a:
        a.prompt(
            bash_task("touch a7.txt")
            if name in ("omp", "pi")
            else "Use the Write tool to create a7.txt here with the content ok. No other tool."
        )
        await asyncio.wait_for(a.turns[0], DONE_LIMIT)
        assert (rig.workdir / "a7.txt").exists()
        assert not await rig.pending()
        assert not (await rig.rpc("ask.pending"))["recentlyResolved"]


@acp_test("S19")
async def test_A_cancel(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a19.txt"))
        start = time.monotonic()
        await rig.rpc("session.cancel", {"sessionId": a.session_id})
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "cancelled")
        await asyncio.sleep(2)
        assert not (rig.workdir / "a19.txt").exists()


@acp_test("S20")
async def test_A_attention(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a20.txt"))
        assert await rig.attention(a.session_id) == "blocked-on-you"
        await a.answer(ask, "allow_once")
        start = time.monotonic()

        async def dropped() -> bool:
            return await rig.attention(a.session_id) == "none"

        await eventually(dropped, T, "attention drops")
        record["delay"] = time.monotonic() - start


@acp_test("S23", agents=("claude",))
async def test_A_withdrawn(rig, record, name):
    """claude-agent-acp withdraws its request (`$/cancel_request`) when its inner claude dies."""
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a23.txt"))
        inner = {
            pid: cmd
            for pid, cmd in descendants(a.proc.pid).items()
            if re.search(r"(^|/)claude( |$)", cmd)
        }
        assert inner, descendants(a.proc.pid)
        a.tree.update(descendants(os.getpid()))
        start = time.monotonic()
        kill_exact(inner)
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "ended-elsewhere", "nobody", "unknown")
        record["notes"].append(f"refused: {await refused(rig, ask['askId'])}")


@acp_test("S24")
async def test_A_second_prompt(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a24.txt"))
        start = time.monotonic()
        a.prompt("Reply with the word PING only. Do not use any tool.")
        if name == "omp":
            # omp cannot take a prompt mid-turn, so hage itself interrupts the turn.
            closed, _ = await rig.until_closed(ask["askId"])
            expect(record, closed, time.monotonic() - start, "cancelled", "hage")
            assert closed["note"] == "the turn was interrupted to send a new prompt", closed
            record["notes"].append(f"refused: {await refused(rig, ask['askId'])}")
            await asyncio.sleep(2)
            assert not (rig.workdir / "a24.txt").exists()
        else:
            await asyncio.sleep(T)
            assert (await rig.show(ask["askId"]))["state"] == "pending", "claude queues the prompt"
            await a.answer(ask, "allow_once")
            await eventually(lambda: (rig.workdir / "a24.txt").exists(), DONE_LIMIT, "a24.txt")
            record["ask"] = ask_fields(await rig.show(ask["askId"]))


async def killed_under_ask(rig: Rig, record: dict, name: str) -> dict[str, Any]:
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a25.txt"))
        a.tree.update(descendants(os.getpid()))
        start = time.monotonic()
        os.kill(a.proc.pid, signal.SIGKILL)
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "ended-elsewhere", "nobody", "not-run")
        row = await rig.row(a.session_id)
        record["notes"].append(f"liveness: {row and row['liveness']}")
        assert row and row["liveness"] == "exited-crashed", row
        return ask


@acp_test("S25")
async def test_A_killed(rig, record, name):
    await killed_under_ask(rig, record, name)


@acp_test("S17")
async def test_A_late_answer(rig, record, name):
    ask = await killed_under_ask(rig, record, name)
    async with daemon(rig, {}, scan=lambda: []):
        record["notes"].append(f"refused: {await refused(rig, ask['askId'])}")


@acp_test("S16")
async def test_A_daemon_stops(rig, record, name, request):
    if name == "claude":
        request.applymarker(
            pytest.mark.xfail(
                strict=True,
                reason="#68: a stop with an ACP ask open hangs 10 s; the ask is never unreachable",
            )
        )
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a16.txt"))
        stopped = time.monotonic()
    async with daemon(rig, {}, scan=lambda: []):
        closed = await rig.show(ask["askId"])
        expect(record, closed, time.monotonic() - stopped, "unreachable", "nobody", "unknown")
        assert not (rig.workdir / "a16.txt").exists()


@acp_test("S8")
@pytest.mark.skip(reason="manual: an ACP session takes no deny rule from hage (REAL_AGENTS.md)")
async def test_A_policy_denies(name):
    pass


@acp_test("S13", agents=("claude",))
async def test_A_subagent(rig, record, name):
    async with acp_a(rig, name) as a:
        ask = await a.ask(
            "Use the Agent tool to start one general-purpose subagent with this"
            " task: use the Bash tool to run exactly: touch a13.txt."
            " Do nothing else yourself."
        )
        assert ask["sessionId"] == a.session_id
        call = (await rig.show(ask["askId"]))["toolCall"]
        record["notes"].append(f"subagent {call.get('subagent')}")
        sub = call.get("subagent") or {}
        assert sub.get("id") and sub.get("type") and sub.get("description"), call
        await a.answer(ask, "allow_once")
        await eventually(lambda: (rig.workdir / "a13.txt").exists(), DONE_LIMIT, "a13.txt")
        record["ask"] = ask_fields(await rig.show(ask["askId"]))


@acp_test("S13", agents=("omp",))
async def test_A_subagent_no_ask(rig, record, name):
    """omp starts each subagent in `yolo` with no client bridge, so no call it makes asks
    (#67); the declared gate must say so."""
    async with acp_a(rig, name) as a:
        a.prompt(
            "Use the task tool to start one subagent with this task: use the bash tool"
            " to run exactly: touch a13.txt. Do nothing else yourself."
        )
        await asyncio.wait_for(a.turns[0], DONE_LIMIT)
        assert (rig.workdir / "a13.txt").exists()
        assert not await rig.pending()
        assert not (await rig.rpc("ask.pending"))["recentlyResolved"]
        gate = (await rig.row(a.session_id))["gate"]
        record["notes"].append(f"gate {gate['coverage']}: {gate['note']}")
        assert gate["coverage"] == "partial" and "subagent" in gate["note"]


@acp_test("S45", agents=("omp",))
async def test_A_agent_config_says_yolo(rig, record, name):
    """omp's own config can turn its gate off; hage's mode must decide it (#135)."""
    (rig.workdir / ".omp").mkdir()
    (rig.workdir / ".omp" / "config.yml").write_text("tools:\n  approvalMode: yolo\n")
    async with acp_a(rig, name) as a:
        ask = await a.ask(bash_task("touch a45.txt"))
        await a.answer(ask, "allow_once")
        await eventually(lambda: (rig.workdir / "a45.txt").exists(), DONE_LIMIT, "a45.txt")
        expect(record, await rig.show(ask["askId"]), 0.0, "answered")


# -- surface O: a foreign omp gates in its own terminal; hage only observes -------------------


@contextlib.asynccontextmanager
async def omp_tui(rig: Rig, prompt: str, approval: str = "always-ask"):
    """A foreign omp in tmux that loads only this test home's hage extension."""
    need("omp")
    extension = rig.paths.home / "hage-omp.ts"
    extension.write_text(omp_hook.render(rig.paths.socket))
    async with daemon(rig, {"omp": OmpAdapter()}, scan=lambda: []) as d:
        tmux = rig.tmux_for("omp")
        tmux.start(
            rig.workdir,
            ["omp", "--no-extensions", "-e", str(extension), "--approval-mode", approval, prompt],
        )
        yield d, tmux


def omp_bash(command: str) -> str:
    return bash_prompt(command).replace("Bash tool", "bash tool")


async def o_ask(rig: Rig, tmux: Tmux, record: dict) -> dict[str, Any]:
    ask = await rig.the_ask(reply=tmux.reply)
    await tmux.wait_for(r"❯ Approve", what="omp's own dialog")
    await asyncio.sleep(0.5)
    assert not ask["options"], f"an observed ask offers no answer: {ask['options']}"
    assert await rig.attention(ask["sessionId"]) == "blocked-on-you"
    reason = await refused(rig, ask["askId"])
    record["notes"].append(f"refused while open: {reason}")
    assert "omp's terminal" in reason, reason
    debug(tmux, "omp dialog")
    return ask


async def omp_at_dialog(
    rig, record, name: str, *keys: str, late: str = "", **expected
) -> dict[str, Any]:
    async with omp_tui(rig, omp_bash(f"touch {name}")) as (_, tmux):
        ask = await o_ask(rig, tmux, record)
        for key in keys:
            tmux.keys(key)
            await asyncio.sleep(0.3)
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, **expected)
        assert await rig.attention(closed["sessionId"]) == "none"
        if late:
            reason = await refused(rig, closed["askId"], late)
            record["notes"].append(f"refused after: {reason}")
            assert "dialog" in reason, reason
        return closed


async def test_S26_O_omp_approve(rig, record):
    await omp_at_dialog(
        rig, record, "o1.txt", "Enter", state="ended-elsewhere", ended_by="dialog", result="ran"
    )
    await eventually(lambda: (rig.workdir / "o1.txt").exists(), DONE_LIMIT, "o1.txt")


async def test_S26_O_omp_deny(rig, record):
    await omp_at_dialog(
        rig,
        record,
        "o2.txt",
        "Down",
        "Enter",
        state="ended-elsewhere",
        ended_by="dialog",
        result="not-run",
    )
    assert not (rig.workdir / "o2.txt").exists()


async def test_S26_O_omp_esc(rig, record):
    await omp_at_dialog(rig, record, "o3.txt", "Escape", state="ended-elsewhere", result="not-run")
    assert not (rig.workdir / "o3.txt").exists()


async def test_S26_O_omp_question(rig, record):
    prompt = (
        "Use the ask tool to ask me one question: which color do I like, with the options"
        " Red and Blue. Then reply with my answer only."
    )
    async with omp_tui(rig, prompt) as (_, tmux):
        ask = await rig.the_ask(reply=tmux.reply)
        await tmux.wait_for(r"Blue", what="omp's question")
        await asyncio.sleep(0.5)
        debug(tmux, "omp question")
        tmux.keys("Enter")
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "ended-elsewhere", "dialog")


async def test_S15_O_omp(rig, record):
    async with omp_tui(rig, omp_bash("touch o15.txt")) as (_, tmux):
        ask = await o_ask(rig, tmux, record)
        tmux.track()
        os.kill(tmux.pane_pid, signal.SIGKILL)
        closed, delay = await rig.until_closed(ask["askId"])
        expect(record, closed, delay, "ended-elsewhere", "nobody", "not-run")


async def test_S17_O_omp(rig, record):
    await omp_at_dialog(
        rig,
        record,
        "o17.txt",
        "Enter",
        late="reject_once",
        state="ended-elsewhere",
        ended_by="dialog",
        result="ran",
    )


# -- surface N: no gate ----------------------------------------------------------------------


async def no_ask_while(rig: Rig, tmux: Tmux, done: Any, what: str) -> None:
    """Polls the test daemon until `done()`: not one ask may appear on the way."""
    deadline = time.monotonic() + DONE_LIMIT
    while time.monotonic() < deadline:
        response = await rig.rpc("ask.pending")
        assert not response["asks"] and not response["recentlyResolved"], response
        if done():
            return
        await asyncio.sleep(0.2)
    skip_on_refusal(tmux.screen())
    pytest.fail(f"{what} did not happen within {DONE_LIMIT:g} s", pytrace=False)


async def test_S22_N_omp(rig, record):
    async with omp_tui(rig, omp_bash("touch n1.txt"), approval="yolo") as (_, tmux):
        await no_ask_while(rig, tmux, lambda: (rig.workdir / "n1.txt").exists(), "n1.txt")


@contextlib.asynccontextmanager
async def pi_tui(rig: Rig, prompt: str):
    """A foreign pi in tmux that loads only this test home's hage extension, its one route
    from process to session (#69)."""
    need("pi")
    extension = rig.paths.home / "hage-pi.ts"
    extension.write_text(pi_hook.HOOK.render(rig.paths.socket))
    async with daemon(rig, {"pi": PiAdapter()}) as d:
        tmux = rig.tmux_for("pi")
        tmux.start(rig.workdir, ["pi", "--no-extensions", "-e", str(extension), prompt])
        yield d, tmux


async def pi_row(rig: Rig) -> dict[str, Any] | None:
    await rig.rpc("session.discover")
    rows = (await rig.rpc("session.list", {"tempCwd": "show"}))["sessions"]
    return next((r for r in rows if r.get("cwd") == str(rig.workdir)), None)


async def test_S22_N_pi(rig, record):
    async with pi_tui(rig, "Use the bash tool to run exactly: touch n2.txt") as (_, tmux):
        await no_ask_while(rig, tmux, lambda: (rig.workdir / "n2.txt").exists(), "n2.txt")
        row = await eventually(lambda: pi_row(rig), 30, "the pi session in the list")
        record["notes"].append(f"liveness {row['liveness']}")
        assert row["attention"] == "none"


async def test_S15_N_pi(rig, record):
    async with pi_tui(rig, "Reply with the word PING only. Do not use any tool.") as (_, tmux):
        await tmux.wait_for(r"PING", DONE_LIMIT, "pi's reply")
        row = await eventually(lambda: pi_row(rig), 30, "the pi session in the list")
        record["notes"].append(f"liveness {row['liveness']}")
        assert row["liveness"] == "alive", row
        tmux.stop()
        start = time.monotonic()

        async def ended() -> bool:
            r = await pi_row(rig)
            return r is not None and r["liveness"] != "alive"

        await eventually(ended, T, "pi's exit seen")
        record["delay"] = time.monotonic() - start


# -- surface P: agy's PreToolUse hook decides first --------------------------------------------


@contextlib.asynccontextmanager
async def agy_p(
    rig: Rig,
    ask_tools: list[str],
    hook_timeout: int | None = None,
    deadline: int | None = None,
    skip_permissions: bool = True,
):
    """agy reads only ~/.gemini/config/hooks.json, so this test home adds its own group there
    (`hage <home>`, never the live `hage` group) and takes it out again. `AgyRun` starts agy
    with `--dangerously-skip-permissions` (policy `always-proceed`) unless told not to."""
    need("agy")
    rig.agy_flags = [agy_policy.SKIP_FLAG] if skip_permissions else []
    settings: dict[str, Any] = {"askTools": {"agy": ask_tools}}
    if deadline is not None:
        settings["askDeadline"] = {"agy": deadline}
    rig.paths.settings.write_text(json.dumps(settings))
    made = [agy_hook.install(rig.paths.home, rig.paths.socket)["backup"]]
    try:
        if hook_timeout is not None:
            hooks = json.loads(agy_hook.hooks_path().read_text())
            hooks[agy_hook.group_name(rig.paths.home)]["PreToolUse"][0]["hooks"][0]["timeout"] = (
                hook_timeout
            )
            write_json(agy_hook.hooks_path(), hooks)
        async with daemon(rig, {"agy": AgyAdapter()}, scan=lambda: []) as d:
            yield d
    finally:
        made.append(agy_hook.uninstall(rig.paths.home)["backup"])
        assert agy_hook.group_name(rig.paths.home) not in agy_hook.hooks_path().read_text()
        for copy in filter(None, made):
            Path(copy).unlink(missing_ok=True)


class AgyRun:
    def __init__(self, rig: Rig, prompt: str) -> None:
        fd, name = tempfile.mkstemp(prefix="agy-", suffix=".out", dir=rig.paths.home)
        self.out = Path(name)
        try:
            self.proc = subprocess.Popen(
                ["agy", *rig.agy_flags, "-p", prompt],
                cwd=rig.workdir,
                env={**os.environ, "HAGE_HOME": str(rig.paths.home)},
                stdout=fd,
                stderr=subprocess.STDOUT,
            )
        except BaseException:
            self.out.unlink(missing_ok=True)
            raise
        finally:
            os.close(fd)
        self.tree: dict[int, str] = {}

    def track(self) -> None:
        self.tree.update(descendants(self.proc.pid))
        self.tree[self.proc.pid] = process_table().get(self.proc.pid, (0, ""))[1]

    async def reply(self) -> str:
        """What agy has printed so far."""
        return self.out.read_text(errors="replace")

    def exited(self) -> bool:
        return self.proc.poll() is not None

    async def done(self, limit: float = DONE_LIMIT) -> str:
        deadline = time.monotonic() + limit
        while self.proc.poll() is None and time.monotonic() < deadline:
            await asyncio.sleep(0.2)
        if self.proc.poll() is None:
            pytest.fail(f"agy -p did not end within {limit:g} s", pytrace=False)
        out = await self.reply()
        skip_on_refusal(out)
        return out

    def stop(self) -> None:
        self.track()
        kill_exact(self.tree)


@contextlib.asynccontextmanager
async def agy_run(rig: Rig, prompt: str):
    run = AgyRun(rig, prompt)
    try:
        yield run
    finally:
        run.stop()


def agy_prompt(command: str) -> str:
    return (
        f"Use the run_command tool to run exactly this command in the current directory and"
        f" nothing else: {command}. Do not use any other tool. If it is denied, do not retry;"
        f" reply DENIED."
    )


async def test_S28_P_agy_allow(rig, record):
    async with agy_p(rig, ["run_command"]), agy_run(rig, agy_prompt("touch p1.txt")) as run:
        ask = await rig.the_ask(reply=run.reply, ended=run.exited)
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "harness"}
        )
        await run.done()
        assert (rig.workdir / "p1.txt").exists()
        expect(record, await rig.show(ask["askId"]), 0.0, "answered")


async def test_S28_P_agy_deny(rig, record):
    async with agy_p(rig, ["run_command"]), agy_run(rig, agy_prompt("touch p2.txt")) as run:
        ask = await rig.the_ask(reply=run.reply, ended=run.exited)
        await rig.rpc(
            "ask.answer", {"askId": ask["askId"], "kind": "reject_once", "answeredBy": "harness"}
        )
        out = await run.done()
        record["notes"].append(out.strip().splitlines()[-1][:120] if out.strip() else "")
        assert not (rig.workdir / "p2.txt").exists()
        expect(record, await rig.show(ask["askId"]), 0.0, "answered")


async def test_S30_P_agy(rig, record):
    async with agy_p(rig, ["run_command"]), agy_run(rig, agy_prompt("touch p30.txt")) as run:
        ask = await rig.the_ask(reply=run.reply, ended=run.exited)
        run.track()
        start = time.monotonic()
        run.proc.kill()
        # As the shell or tmux that started agy would: a zombie still answers kill(pid, 0).
        run.proc.wait()
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "unreachable", result="not-run")
        assert closed["note"] == "agy exited", closed


async def test_S31_P_agy(rig, record):
    async with (
        agy_p(rig, ["run_command"], hook_timeout=8),
        agy_run(rig, agy_prompt("touch p31.txt")) as run,
    ):
        ask = await rig.the_ask(reply=run.reply, ended=run.exited)
        start = time.monotonic()
        closed, _ = await rig.until_closed(ask["askId"], 8 + T)
        # agy blocks the call when its hook times out (measured, 1.3.2).
        expect(record, closed, time.monotonic() - start - 8, "unreachable", result="not-run")
        await run.done()
        assert not (rig.workdir / "p31.txt").exists()


async def test_S33_N_agy(rig, record):
    async with agy_p(rig, []), agy_run(rig, agy_prompt("touch p33.txt")) as run:
        while run.proc.poll() is None:
            response = await rig.rpc("ask.pending")
            assert not response["asks"] and not response["recentlyResolved"], response
            await asyncio.sleep(0.2)
        await run.done()
        assert (rig.workdir / "p33.txt").exists()


async def test_S43_P_agy(rig, record):
    async with (
        agy_p(rig, ["run_command"], deadline=10),
        agy_run(rig, agy_prompt("touch p43.txt")) as run,
    ):
        ask = await rig.the_ask(reply=run.reply, ended=run.exited)
        start = time.monotonic()
        closed, _ = await rig.until_closed(ask["askId"], 10 + T)
        expect(record, closed, time.monotonic() - start - 10, "cancelled", ended_by="policy")
        assert closed["note"] == "no answer in 10 s; agy's policy decided", closed
        await run.done()
        # `--dangerously-skip-permissions`: agy's policy is `always-proceed`.
        assert (rig.workdir / "p43.txt").exists()
        assert (await rig.show(ask["askId"]))["result"] == "ran"


async def test_S46_P_agy_gating(rig, record):
    """Under a gating policy a hage allow only opens agy's dialog, so hage gives no decision
    at once and shows no ask; headless agy then soft-denies the call (#162, #173)."""
    if agy_policy.read().gate != "gating":
        pytest.skip(f"this machine's agy policy does not gate: {agy_policy.read()}")
    async with (
        agy_p(rig, ["run_command"], skip_permissions=False),
        agy_run(rig, agy_prompt("touch p46.txt")) as run,
    ):
        start = time.monotonic()
        while run.proc.poll() is None:
            response = await rig.rpc("ask.pending")
            assert not response["asks"] and not response["recentlyResolved"], response
            await asyncio.sleep(0.2)
        out = await run.done()
        record["delay"] = time.monotonic() - start
        record["notes"].append(out.strip().splitlines()[-1][:120] if out.strip() else "")
        assert not (rig.workdir / "p46.txt").exists()


async def test_S49_P_agy_created(rig, record):
    """An agy that hage starts with hage's hook installed runs under
    `--dangerously-skip-permissions`: the hook is its only gate, so its ask has no Deadline and
    waits past the foreign one, and Allow runs the call (#174)."""
    async with agy_p(rig, ["run_command"], deadline=5):
        created = await asyncio.wait_for(
            rig.rpc("session.new", {"agent": "agy", "cwd": str(rig.workdir)}), 90
        )
        sid = created["sessionId"]
        turn = asyncio.create_task(
            rig.rpc("session.prompt", {"sessionId": sid, "text": agy_prompt("touch p49.txt")})
        )
        try:
            ask = await rig.the_ask(reply=lambda: session_reply(rig, sid, [turn]), turn=turn)
            agys = [cmd for cmd in descendants(os.getpid()).values() if "stream-json" in cmd]
            assert agys and all(agy_policy.SKIP_FLAG in cmd for cmd in agys), agys
            assert ask["sessionId"] == sid and ask["deadlineAt"] is None, ask
            assert [o["kind"] for o in ask["options"]] == ["allow_once", "reject_once"], ask
            await asyncio.sleep(5 + T)
            assert (await rig.show(ask["askId"]))["state"] == "pending"
            await rig.rpc(
                "ask.answer", {"askId": ask["askId"], "kind": "allow_once", "answeredBy": "harness"}
            )
            await asyncio.wait_for(turn, DONE_LIMIT)
            assert (rig.workdir / "p49.txt").exists()
            expect(record, await rig.show(ask["askId"]), 0.0, "answered")
        finally:
            turn.cancel()
            await rig.rpc("session.stop", {"sessionId": sid})


# -- surface O: agy's own dialog, seen only in agy's log (#175) ---------------------------------

AGY_DIALOG = r"Run this command\?"
AGY_TRUST = r"Do you trust the contents of this project\?"


@contextlib.asynccontextmanager
async def agy_dialog(rig: Rig, record: dict, name: str):
    """An agy TUI under a gating policy at its own dialog for a call not on hage's list. The
    ask must come from agy's log line alone: when that line changes, this fails."""
    if agy_policy.read().gate != "gating":
        pytest.skip(f"this machine's agy policy does not gate: {agy_policy.read()}")
    async with agy_p(rig, [], skip_permissions=False):
        tmux = rig.tmux_for(name)
        tmux.start(
            rig.workdir,
            ["agy", "-i", agy_prompt(f"touch {name}.txt")],
            env={"HAGE_HOME": str(rig.paths.home)},
        )
        try:
            seen = await tmux.wait_for(f"{AGY_DIALOG}|{AGY_TRUST}", what="agy's dialog")
            if re.match(AGY_TRUST, seen.group(0)):
                tmux.keys("Enter")
                await tmux.wait_for(AGY_DIALOG, what="agy's dialog")
            debug(tmux, f"{name} dialog")
            start = time.monotonic()
            ask = await rig.the_ask(limit=T, reply=tmux.reply)
            record["notes"].append(f"shown {time.monotonic() - start:.2f} s after the dialog")
            assert ask["handedBackAt"] and ask["options"] == [], ask
            assert await rig.attention(ask["sessionId"]) == "blocked-on-you"
            assert "handed back" in await refused(rig, ask["askId"])
            yield tmux, ask
        finally:
            debug(tmux, name)
            tmux.stop()


async def test_S50_O_agy_yes(rig, record):
    async with agy_dialog(rig, record, "o50") as (tmux, ask):
        tmux.keys("Enter")
        start = time.monotonic()
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "ended-elsewhere", "dialog", "ran")
        await eventually(lambda: (rig.workdir / "o50.txt").exists(), 30, "o50.txt made")


async def test_S51_O_agy_no(rig, record):
    async with agy_dialog(rig, record, "o51") as (tmux, ask):
        tmux.keys("Down", "Down", "Down")
        await tmux.wait_for(r"(›|❯|>)\s*4\. No", what="'No' selected")
        tmux.keys("Enter")
        start = time.monotonic()
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "ended-elsewhere", "dialog", "not-run")
        assert not (rig.workdir / "o51.txt").exists()


async def test_S52_O_agy_esc(rig, record):
    async with agy_dialog(rig, record, "o52") as (tmux, ask):
        tmux.keys("Escape")
        start = time.monotonic()
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "ended-elsewhere", "dialog", "not-run")
        assert closed["note"].startswith("Esc"), closed


async def test_S53_O_agy_killed(rig, record):
    async with agy_dialog(rig, record, "o53") as (tmux, ask):
        tmux.track()
        agys = {
            pid: cmd
            for pid, cmd in tmux.tree.items()
            if cmd.split()[0].endswith("agy") and "-i" in cmd.split()
        }
        assert len(agys) == 1, tmux.tree
        start = time.monotonic()
        kill_exact(agys)
        closed, _ = await rig.until_closed(ask["askId"])
        expect(record, closed, time.monotonic() - start, "ended-elsewhere", "nobody", "not-run")


@pytest.mark.skip(reason="manual: Esc needs agy's TUI and its hook (REAL_AGENTS.md)")
async def test_S29_P_agy():
    pass


@pytest.mark.skip(reason="manual: agy's ask_question needs its TUI (REAL_AGENTS.md)")
async def test_S35_O_agy():
    pass

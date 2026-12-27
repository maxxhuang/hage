"""When the Assistant sends an OS notification (#497, the policy decided in #260)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import time

import pytest
from conftest import call, running_daemon
from test_assistant import FEEDER, feed, new, open_ask, web
from test_extension_load import write_ext

from hage import extension_host, preflight
from hage.cli import _main
from hage.extension_host import BUILTINS
from hage.extensions.assistant import notify
from hage.extensions.assistant.notify import Banner, Note, Policy, words


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def item(item_id, kind, sid="s_1", late=False):
    return {"id": item_id, "sessionId": sid, "kind": kind, "late": late}


def policy():
    clock = Clock()
    return Policy(clock), clock


def fired(p):
    return [(b.kind, b.itemIds) for b in p.due()]


def test_an_ask_fires_at_once():
    p, _ = policy()
    p.came(item("ask/a_1", "ask"))
    assert fired(p) == [("ask", ("ask/a_1",))]


def test_a_loose_end_that_fires_alone_waits_15_seconds():
    for kind in ("decision", "approval", "error", "interrupted"):
        p, clock = policy()
        p.came(item("t_1", kind))
        clock.t += 14.9
        assert fired(p) == []
        clock.t += 0.1
        assert fired(p) == [(kind, ("t_1",))]
        assert fired(p) == []


def test_the_banner_is_cancelled_when_the_item_is_seen_or_leaves_in_the_delay():
    p, clock = policy()
    p.came(item("t_1", "decision"))
    p.came(item("t_2", "error", sid="s_2"))
    p.gone("t_1")
    p.gone("t_2")
    clock.t += 60
    assert fired(p) == []


def test_actions_and_offers_group_into_one_banner_2_minutes_after_the_first():
    p, clock = policy()
    p.came(item("t_1", "offer"))
    clock.t += 60
    p.came(item("t_2", "action", sid="s_2"))
    p.came(item("t_3", "offer", sid="s_3"))
    clock.t += 59.9
    assert fired(p) == []
    clock.t += 0.1
    (banner,) = p.due()
    assert (banner.kind, banner.itemIds) == ("group", ("t_1", "t_2", "t_3"))
    assert banner.counts == {"offer": 2, "action": 1}


def test_a_result_to_review_groups_with_actions_and_offers():
    p, clock = policy()
    p.came(item("t_1", "result"))
    p.came(item("t_2", "offer", sid="s_2"))
    p.came(item("t_3", "result", sid="s_3"))
    clock.t += 120
    (banner,) = p.due()
    assert (banner.kind, banner.counts) == ("group", {"result": 2, "offer": 1})
    assert words(banner, [], None) == ("hage", "Assistant", "1 offer · 2 results waiting")


def test_the_grouped_banner_fires_at_most_every_10_minutes():
    p, clock = policy()
    p.came(item("t_1", "offer"))
    clock.t += 120
    assert fired(p) == [("group", ("t_1",))]
    clock.t += 60
    p.came(item("t_2", "action"))
    clock.t += 120
    assert fired(p) == []
    clock.t += 419.9
    assert fired(p) == []
    clock.t += 0.1
    assert fired(p) == [("group", ("t_2",))]
    clock.t += 1000
    p.came(item("t_3", "offer"))
    clock.t += 120
    assert fired(p) == [("group", ("t_3",))]


def test_a_grouped_item_seen_or_gone_leaves_the_group():
    p, clock = policy()
    p.came(item("t_1", "offer"))
    p.came(item("t_2", "action"))
    p.gone("t_1")
    clock.t += 120
    assert fired(p) == [("group", ("t_2",))]
    p.came(item("t_3", "offer"))
    p.gone("t_3")
    clock.t += 1200
    assert fired(p) == []


def test_turns_found_late_make_one_summary_banner():
    p, clock = policy()
    p.came(item("t_1", "decision", late=True))
    p.came(item("t_2", "offer", late=True))
    p.came(item("t_3", "error", sid="s_2", late=True))
    p.gone("t_3")
    clock.t += 1200
    assert fired(p) == []
    p.late(["t_1", "t_2", "t_3"])
    (banner,) = p.due()
    assert (banner.kind, banner.itemIds) == ("late", ("t_1", "t_2"))
    assert fired(p) == []


def test_no_summary_when_every_late_item_was_seen():
    p, _ = policy()
    p.came(item("t_1", "decision", late=True))
    p.gone("t_1")
    p.late(["t_1"])
    assert fired(p) == []


def test_the_words_of_each_banner():
    ask = {"kind": "ask", "ask": {"toolCall": {"title": "Run the tests?"}}, "items": []}
    decision = {"kind": "decision", "items": [{"kind": "decision", "quote": "Merge or rebase?"}]}
    assert words(Banner("ask", ("ask/a_1",), "s_1"), [ask], "fix-login") == (
        "hage",
        "fix-login",
        "Asks you: Run the tests?",
    )
    assert words(Banner("decision", ("t_1",), "s_1"), [decision], "fix-login") == (
        "hage",
        "fix-login",
        "Decision: Merge or rebase?",
    )
    group = Banner("group", ("t_1", "t_2", "t_3"), None, {"offer": 2, "action": 1})
    assert words(group, [], None) == ("hage", "Assistant", "2 offers · 1 action waiting")
    one = Banner("group", ("t_1",), "s_1", {"offer": 1})
    assert words(one, [], "fix-login") == ("hage", "fix-login", "1 offer waiting")
    late = Banner("late", ("t_1", "t_2", "t_3", "t_4", "t_5"))
    assert words(late, [], None) == (
        "hage",
        "Assistant",
        "5 things waited while hage was down",
    )


def acting_item():
    return {
        "kind": "approval",
        "items": [],
        "act": {"due": time.time() + 15},
        "acting": {"answer": "Yes, push."},
    }


def test_an_acting_banner_says_click_to_stop_only_when_a_click_opens_hage_web():
    banner = Banner("acting", ("t_1",), "s_1", actions=("stop",))
    plain = words(banner, [acting_item()], "web-ui")[2]
    clickable = words(banner, [acting_item()], "web-ui", clickable=True)[2]
    assert plain.endswith("Yes, push. · Stop it in hage web")
    assert clickable.endswith("Yes, push. · Click to stop it")


@pytest.fixture
def macos(monkeypatch):
    monkeypatch.delenv("HAGE_NOTIFY")
    monkeypatch.setattr(notify.sys, "platform", "darwin")


def fake_sender(monkeypatch, *, returncode=0, stderr="", raises=None) -> list[list[str]]:
    """Stands in for `subprocess.run` for terminal-notifier and osascript: each call returns
    `returncode` and `stderr`, or raises `raises`. Other commands run for real. Returns the
    argv of each call."""
    calls: list[list[str]] = []
    run_for_real = subprocess.run

    def run(argv, **kw):
        if os.path.basename(argv[0]) not in ("terminal-notifier", "osascript"):
            return run_for_real(argv, **kw)
        calls.append(list(argv))
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(argv, returncode, "", stderr)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


@pytest.fixture
def ran(macos, monkeypatch):
    return fake_sender(monkeypatch)


def test_a_banner_with_a_link_goes_through_terminal_notifier(ran, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    notify.show(Note("hage", "web-ui", "Acting as you", "http://127.0.0.1:8765/?assistant=t_1"))
    [argv] = ran
    assert argv[0] == "/opt/bin/terminal-notifier"
    assert argv[argv.index("-open") + 1] == "http://127.0.0.1:8765/?assistant=t_1"
    assert argv[argv.index("-message") + 1] == "Acting as you"


def test_without_terminal_notifier_a_banner_is_text_only(ran, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: None)
    notify.show(Note("hage", "web-ui", "Acting as you", "http://127.0.0.1:8765/?assistant=t_1"))
    [argv] = ran
    assert argv[0] == "osascript" and argv[-1] == "Acting as you"


# -- in a daemon ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / "assistant", builtins / "assistant")
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


@pytest.fixture
def feeder(paths):
    write_ext(paths.home / "extensions", "feeder", daemon=FEEDER, api=44)


def notes_of(daemon):
    """The Assistant's notifier, its sender replaced by a list of what it would show."""
    tick = next(
        fn
        for _, fn in daemon.extensions.current.loaded["assistant"].timers
        if fn.__name__ == "tick"
    )
    notes = tick.__self__.notes
    shown: list[tuple[str, str, str]] = []
    notes.send = lambda note: shown.append((note.title, note.subtitle, note.body))
    return notes, shown


async def until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.05)


def test_tests_never_show_a_real_banner():
    assert os.environ["HAGE_NOTIFY"] == "off"


async def test_an_open_ask_shows_a_banner_with_the_sessions_line(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        _, shown = notes_of(daemon)
        form = {"agent": "fake", "cwd": "/tmp", "name": "fix-login"}
        sid = (await call(paths, "session.new", form))["sessionId"]
        await call(paths, "session.describe", {"sessionId": sid, "description": "Fix the login"})
        open_ask(daemon, sid)
        await until(lambda: shown)
    assert shown == [("hage", "Fix the login", "Asks you: Run the tests?")]


def test_a_sessions_title_is_its_line_else_its_folder_never_its_name():
    assert notify.session_title({"name": "n", "line": "a\nb  c"}) == "a b c"
    assert (
        notify.session_title({"line": None, "cwd": "/tmp/worktree/DEV-1-x/"}) == "worktree/DEV-1-x"
    )
    assert notify.session_title({"line": None, "cwd": None}) is None


async def test_a_loose_end_seen_in_its_delay_shows_no_banner(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        notes, shown = notes_of(daemon)
        sid = await new(paths)
        await feed(paths, sid, kinds=("decision",))
        await daemon.extensions.drain()
        await web(paths, "seen", {"id": "t_1"})
        notes.policy.now = lambda: time.time() + 60
        notes.tick()
        await asyncio.sleep(0.2)
    assert shown == []


async def test_a_loose_end_shows_its_banner_after_the_delay(paths, adapter, feeder):
    async with running_daemon(paths, adapter) as daemon:
        notes, shown = notes_of(daemon)
        sid = await new(paths)
        await feed(paths, sid, kinds=("error",))
        await daemon.extensions.drain()
        notes.policy.now = lambda: time.time() + 60
        notes.tick()
        await until(lambda: shown)
    assert shown[0][2] == "Error: Shall I error?"


async def test_the_notifications_switch_off_shows_none(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        _, shown = notes_of(daemon)
        await call(paths, "settings.set", {"extensions": {"assistant": {"notifications": False}}})
        sid = await new(paths)
        open_ask(daemon, sid)
        await daemon.extensions.drain()
        await asyncio.sleep(0.3)
    assert shown == []


async def test_with_a_clicker_a_banner_opens_hage_web_at_its_item(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        notes, _ = notes_of(daemon)
        sent: list = []
        notes.send = sent.append
        notes.clicker = lambda: "/opt/bin/terminal-notifier"
        await call(paths, "settings.set", {"extensions": {"assistant": {"webPort": 9001}}})
        sid = await new(paths)
        open_ask(daemon, sid)
        await until(lambda: sent)
        notes.clicker = lambda: None
        notes.show(Banner("ask", ("ask/a_1",), sid))
        await until(lambda: len(sent) == 2)
    assert [n.url for n in sent] == ["http://127.0.0.1:9001/?assistant=ask%2Fa_1", None]


# -- hage doctor ---------------------------------------------------------------------------


@pytest.fixture
def no_terminal_notifier(tmp_path, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setattr(sys, "platform", "darwin")


async def test_doctor_hints_terminal_notifier_while_notifications_are_on(
    paths, no_terminal_notifier, capsys
):
    await _main(["--home", str(paths.home), "doctor"])
    lines = capsys.readouterr().out.splitlines()
    row = next(i for i, line in enumerate(lines) if "a banner click opens hage web" in line)
    assert lines[row].split()[0] == "warn"
    hint = "\n".join(lines[row + 1 : row + 5])
    assert "a banner cannot open the item and its Stop in hage web" in hint
    assert "brew install terminal-notifier" in hint


def test_doctor_gives_no_terminal_notifier_hint_while_notifications_are_off(
    paths, no_terminal_notifier
):
    paths.settings.write_text(json.dumps({"extensions": {"assistant": {"notifications": False}}}))
    shown = {d.feature.id: d.state for d in preflight.diagnose(paths, {}).features}
    assert shown["assistant.terminal-notifier"] == "off"
    assert shown["assistant.terminal-notifier-allowed"] == "off"


# -- terminal-notifier on the PATH, and whether macOS lets it post -------------------------


def test_terminal_notifier_on_the_path_is_ok_even_when_macos_denies_it(macos, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    calls = fake_sender(monkeypatch, returncode=3)
    assert notify._clicker_found().state == "ok"
    assert calls == []


def test_terminal_notifier_missing_from_the_path_is_missing(macos, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: None)
    assert notify._clicker_found().state == "missing"


def test_allowed_is_not_applicable_when_terminal_notifier_is_not_on_the_path(macos, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: None)
    calls = fake_sender(monkeypatch)
    found = notify._allowed_found()
    assert found.state == "not applicable"
    assert found.reason == "terminal-notifier is not on the PATH"
    assert calls == []


def test_allowed_is_ok_when_diagnose_exits_0(macos, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    calls = fake_sender(monkeypatch, returncode=0)
    assert notify._allowed_found().state == "ok"
    assert calls == [["/opt/bin/terminal-notifier", "-diagnose"]]


def test_allowed_is_broken_with_a_reason_when_diagnose_exits_3(macos, monkeypatch):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    calls = fake_sender(monkeypatch, returncode=3)
    found = notify._allowed_found()
    assert calls == [["/opt/bin/terminal-notifier", "-diagnose"]]
    assert found.state == "broken"
    assert found.reason == "macOS does not allow terminal-notifier to post notifications"


@pytest.mark.parametrize(
    ("returncode", "raises", "said"),
    [
        (0, subprocess.TimeoutExpired(["terminal-notifier"], 5), "-diagnose did not answer in 5 s"),
        (4, None, "-diagnose exited 4"),
        (0, OSError("no such file"), "could not run -diagnose"),
    ],
)
def test_allowed_is_unknown_when_diagnose_does_not_answer_clean(
    macos, monkeypatch, returncode, raises, said
):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    fake_sender(monkeypatch, returncode=returncode, raises=raises)
    found = notify._allowed_found()
    assert found.state == "unknown"
    assert found.reason.startswith(said)


@pytest.fixture
def sender_on_path(tmp_path, macos, monkeypatch):
    """A terminal-notifier file on PATH. The doctor loads its own copy of the extension, so it
    finds the sender by PATH, not through `notify.clicker`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sender = bin_dir / "terminal-notifier"
    sender.write_text("#!/bin/sh\n")
    sender.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))


def doctor_block(lines: list[str], row: int) -> str:
    """The feature row at `row`, and the lines indented under it."""
    end = row + 1
    while end < len(lines) and lines[end].startswith(" " * 8):
        end += 1
    return "\n".join(lines[row:end])


def feature_row(lines: list[str], words: str) -> int:
    return next(i for i, line in enumerate(lines) if words in line)


ALLOWED_WORDS = "Assistant: banners sent through terminal-notifier reach the screen"
CLICK_WORDS = "a banner click opens hage web"


async def test_doctor_shows_the_tccutil_fix_on_the_allowed_row_when_macos_denies_it(
    paths, sender_on_path, monkeypatch, capsys
):
    fake_sender(monkeypatch, returncode=3)
    await _main(["--home", str(paths.home), "doctor"])
    lines = capsys.readouterr().out.splitlines()
    row = feature_row(lines, ALLOWED_WORDS)
    assert lines[row].split()[0] == "warn"
    block = doctor_block(lines, row)
    assert "macOS does not allow terminal-notifier to post notifications" in block
    assert (
        "reset terminal-notifier's notification permission, then allow it in System Settings"
        " > Notifications" in block
    )
    assert "tccutil reset UserNotification fr.julienxx.oss.terminal-notifier" in block
    assert "brew" not in block
    assert "tccutil" not in doctor_block(lines, feature_row(lines, CLICK_WORDS))


async def test_doctor_shows_no_tccutil_fix_while_terminal_notifier_is_missing(
    paths, no_terminal_notifier, capsys
):
    await _main(["--home", str(paths.home), "doctor"])
    out = capsys.readouterr().out
    assert "tccutil" not in out
    assert "brew install terminal-notifier" in out
    lines = out.splitlines()
    assert lines[feature_row(lines, ALLOWED_WORDS)].split()[0] == "n/a"


def test_a_post_that_exits_non_zero_is_logged_with_its_code_and_stderr(macos, monkeypatch, caplog):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    fake_sender(monkeypatch, returncode=5, stderr="service refused the banner")
    with caplog.at_level(logging.WARNING, logger="hage.ext.assistant"):
        notify.show(Note("hage", "web-ui", "Acting as you", "http://127.0.0.1:8765/?assistant=t_1"))
    assert "exited 5" in caplog.text
    assert "service refused the banner" in caplog.text


def test_a_post_that_cannot_start_is_logged(macos, monkeypatch, caplog):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    fake_sender(monkeypatch, raises=OSError("exec format error"))
    with caplog.at_level(logging.WARNING, logger="hage.ext.assistant"):
        notify.show(Note("hage", "web-ui", "Acting as you", "http://127.0.0.1:8765/?assistant=t_1"))
    assert "exec format error" in caplog.text


def test_a_text_only_post_that_fails_is_logged(macos, monkeypatch, caplog):
    monkeypatch.setattr(notify, "clicker", lambda: None)
    fake_sender(monkeypatch, returncode=1, stderr="not authorized")
    with caplog.at_level(logging.WARNING, logger="hage.ext.assistant"):
        notify.show(Note("hage", "web-ui", "Acting as you"))
    assert "osascript exited 1: not authorized" in caplog.text


def test_a_post_that_succeeds_logs_nothing(ran, monkeypatch, caplog):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    with caplog.at_level(logging.WARNING, logger="hage.ext.assistant"):
        notify.show(Note("hage", "web-ui", "Acting as you", "http://127.0.0.1:8765/?assistant=t_1"))
    assert caplog.text == ""


def test_a_post_that_times_out_is_logged(macos, monkeypatch, caplog):
    monkeypatch.setattr(notify, "clicker", lambda: "/opt/bin/terminal-notifier")
    fake_sender(monkeypatch, raises=subprocess.TimeoutExpired(["terminal-notifier"], 10))
    with caplog.at_level(logging.WARNING, logger="hage.ext.assistant"):
        notify.show(Note("hage", "web-ui", "Acting as you", "http://127.0.0.1:8765/?assistant=t_1"))
    assert "did not post" in caplog.text
    assert "terminal-notifier" in caplog.text

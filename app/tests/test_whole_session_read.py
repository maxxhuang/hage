"""The Whole-session read: its estimate, the bulk tier, its progress and its stop (#212, from #132)."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import threading
import time

import pytest
from conftest import call, running_daemon
from test_activity_rpc import Model, ended_session

from hage.cli import _estimate_text
from hage.client import Client, RemoteError
from hage.history import ROUGH, estimate
from hage.inference import REQUEST_SYSTEM, ClaudeCliDriver, Inference
from hage.paths import Paths
from hage.store import Store


class MeteredModel(Model):
    """Reports a fixed cost and time per call, and how many calls ran at once."""

    def __init__(self, cost=0.01, ms=2000.0, hold: threading.Event | None = None) -> None:
        super().__init__()
        self.cost, self.ms, self.hold = cost, ms, hold
        self.at_once = self.most_at_once = 0
        self.started: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def complete(self, system: str, user: str) -> str:
        with self._lock:
            self.started.append((system, user))
            self.at_once += 1
            self.most_at_once = max(self.most_at_once, self.at_once)
        try:
            if self.hold is not None:
                self.hold.wait(5)
            else:
                time.sleep(0.01)
            with self._lock:
                return super().complete(system, user)
        finally:
            with self._lock:
                self.at_once -= 1

    def measured(self):
        return (self.cost, self.ms)


async def sid(paths: Paths, d) -> str:
    await call(paths, "session.discover")
    return d.store.list()[0].session_id


async def until_done(d, session_id: str) -> None:
    """Waits on the daemon's own state: a `session.activity` poll would queue page reads."""
    for _ in range(500):
        if not d.history.whole_state(session_id)["running"]:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the Whole-session read did not end")


def test_the_estimate_counts_missing_texts_and_falls_back_to_rough_means():
    turns = [
        {"start_offset": 0, "end_offset": 10, "request_key": None, "line_key": None},
        {"start_offset": 20, "end_offset": 30, "request_key": "20", "line_key": None},
    ]
    got = estimate(turns, {})
    assert (got["calls"], got["requests"], got["lines"], got["rough"]) == (3, 1, 2, True)
    assert got["costUsd"] == round(ROUGH["request"][0] + 2 * ROUGH["line"][0], 4)

    measured = estimate(turns, {"request": (0.5, 1000.0), "line": (1.0, 3000.0)})
    assert (measured["costUsd"], measured["seconds"], measured["rough"]) == (2.5, 7, False)
    assert estimate([], {})["rough"] is False


def test_the_estimate_has_no_cost_when_a_needed_kind_has_an_unknown_cost():
    turns = [{"start_offset": 0, "end_offset": 10, "request_key": "0", "line_key": None}]
    got = estimate(turns, {"line": (None, 4000.0), "request": (0.5, 1000.0)})
    assert (got["calls"], got["costUsd"], got["seconds"], got["rough"]) == (1, None, 4, False)
    assert estimate(turns, {"line": (0.5, 1000.0), "request": (None, 1000.0)})["costUsd"] == 0.5


def test_the_cli_says_an_unknown_cost_is_unknown():
    est = {"calls": 2, "costUsd": None, "seconds": 9, "rough": False}
    assert _estimate_text(est) == "≈ 2 calls, cost unknown, ≈ 9 s"


async def test_the_estimate_is_counted_and_only_the_shown_entry_is_inferred(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=5)
    model = MeteredModel()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        got = await call(paths, "session.activity", {"sessionId": session_id, "limit": 1})
        whole = got["wholeSession"]
        assert whole["read"] is None
        assert (whole["estimate"]["calls"], whole["estimate"]["rough"]) == (10, True)
        await d.history.drain()
        # The shown entry is inferred on read: its Request and its end line, no older entry.
        assert len(model.calls) == 2
        assert model.calls[0][1] == "user: ask 4"


async def test_a_whole_session_read_infers_every_entry_and_measures_its_calls(
    paths: Paths,
    tmp_path,
):
    adapter, _ = ended_session(tmp_path, turns=5)
    model = MeteredModel(cost=0.02, ms=1500.0)
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        started = await call(paths, "session.activity.read", {"sessionId": session_id})
        assert started["read"]["total"] == 5
        await until_done(d, session_id)
        got = await call(paths, "session.activity", {"sessionId": session_id})
        assert got["wholeSession"]["read"] == {
            "total": 5,
            "done": 5,
            "failed": 0,
            "running": False,
            "stopped": False,
        }
        assert len(model.calls) == 10
        assert all(t["request"] and t["line"] for t in d.store.turns(session_id))
        assert model.most_at_once == 1
        assert got["wholeSession"]["estimate"]["calls"] == 0
        assert d.store.history_call_means() == {"request": (0.02, 1500.0), "line": (0.02, 1500.0)}


async def test_a_second_read_joins_the_running_one(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=3)
    hold = threading.Event()
    model = MeteredModel(hold=hold)
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        first = await call(paths, "session.activity.read", {"sessionId": session_id})
        again = await call(paths, "session.activity.read", {"sessionId": session_id})
        assert first["read"]["total"] == again["read"]["total"] == 3
        hold.set()
        await until_done(d, session_id)
        assert len(model.calls) == 6


async def test_stop_drops_the_queued_jobs_and_the_running_call_keeps_its_text(
    paths: Paths,
    tmp_path,
):
    adapter, _ = ended_session(tmp_path, turns=4)
    hold = threading.Event()
    model = MeteredModel(hold=hold)
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        while not model.at_once:
            await asyncio.sleep(0.01)
        stopped = await call(paths, "session.activity.stop", {"sessionId": session_id})
        assert stopped["read"]["stopped"] and stopped["read"]["running"]
        hold.set()
        await until_done(d, session_id)
        assert len([t for t in d.store.turns(session_id) if t["line"]]) == 1
        got = await call(paths, "session.activity", {"sessionId": session_id})
        assert got["wholeSession"]["read"]["done"] == 1
        again = await call(paths, "session.activity.stop", {"sessionId": session_id})
        assert again["read"] == got["wholeSession"]["read"]
        assert got["wholeSession"]["estimate"]["lines"] == 3


async def test_a_page_read_runs_before_the_bulk_jobs(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=6)
    hold = threading.Event()
    model = MeteredModel(hold=hold)
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        while not model.at_once:
            await asyncio.sleep(0.01)
        await call(paths, "session.activity", {"sessionId": session_id, "limit": 1})
        while model.at_once < 2:
            await asyncio.sleep(0.01)
        hold.set()
        await d.history.drain()
        assert model.started[:2] == [
            (REQUEST_SYSTEM, "user: ask 0"),
            (REQUEST_SYSTEM, "user: ask 5"),
        ]


async def test_a_read_with_the_model_off_is_refused(paths: Paths, tmp_path):
    adapter, _ = ended_session(tmp_path, turns=1)
    async with running_daemon(paths, adapter) as d:
        session_id = await sid(paths, d)
        with pytest.raises(RemoteError, match="model summaries are off"):
            await call(paths, "session.activity.read", {"sessionId": session_id})
        assert (await call(paths, "session.activity.stop", {"sessionId": session_id}))[
            "read"
        ] is None


def test_the_store_keeps_the_newest_calls_per_kind(tmp_path):
    store = Store.open(tmp_path / "h.db")
    for i in range(5):
        store.add_history_call("line", float(i), 10.0 * i, at=float(i), keep=2)
    store.add_history_call("request", 9.0, 90.0, at=0.0, keep=2)
    assert store.history_call_means() == {"line": (3.5, 35.0), "request": (9.0, 90.0)}


def test_the_mean_cost_is_unknown_only_while_the_newest_call_cost_is_unknown(tmp_path):
    store = Store.open(tmp_path / "h.db")
    store.add_history_call("line", 0.01, 100.0, at=0.0, keep=3)
    store.add_history_call("line", None, 300.0, at=1.0, keep=3)
    store.add_history_call("request", 0.02, 50.0, at=1.0, keep=3)
    assert store.history_call_means() == {"line": (None, 200.0), "request": (0.02, 50.0)}
    store.add_history_call("line", 0.03, 200.0, at=2.0, keep=3)
    assert store.history_call_means()["line"] == (0.02, 200.0)


def test_an_old_database_keeps_its_measured_calls_and_takes_an_unknown_cost(tmp_path):
    import sqlite3

    from hage.store import _MIGRATIONS

    db = tmp_path / "hage.db"
    conn = sqlite3.connect(db)
    before = next(i for i, m in enumerate(_MIGRATIONS) if "history_call_new" in m)
    for version, script in enumerate(_MIGRATIONS[:before]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version + 1}")
    conn.executemany(
        "INSERT INTO history_call VALUES (?, ?, ?, ?)",
        [("line", 0.01, 100.0, 0.0), ("line", 0.03, 300.0, 1.0), ("request", 0.02, 50.0, 1.0)],
    )
    conn.commit()
    conn.close()

    store = Store.open(db)
    assert store.history_call_means() == {"line": (0.02, 200.0), "request": (0.02, 50.0)}
    store.add_history_call("line", None, 200.0, at=2.0, keep=3)
    assert store.history_call_means()["line"] == (None, 200.0)


def test_a_kind_with_no_known_cost_has_an_unknown_mean_cost(tmp_path):
    store = Store.open(tmp_path / "h.db")
    store.add_history_call("line", None, 100.0, at=0.0, keep=3)
    assert store.history_call_means() == {"line": (None, 100.0)}


def _usage(basis: str) -> dict:
    return {"costUSD": 0.0123, "costBasis": basis}


def test_the_driver_reports_cost_and_time_once(monkeypatch):
    reply = {
        "result": "{}",
        "total_cost_usd": 0.0123,
        "duration_ms": 1,
        "modelUsage": {"claude-sonnet-5": _usage("list"), "claude-haiku-4-5": _usage("list")},
    }
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=json.dumps(reply), stderr=""),
    )
    driver = ClaudeCliDriver()
    inference = Inference(driver)
    assert inference.measured() is None
    driver.complete("s", "u")
    cost, ms = inference.measured()
    assert cost == 0.0123 and ms > 0
    assert inference.measured() is None


@pytest.mark.parametrize(
    "usage",
    [
        # CLI 2.1.285 prices claude-haiku-5-5 at Opus 5.5 rates and says so (#365).
        {"claude-haiku-5-5": _usage("unknown")},
        {"claude-sonnet-5": _usage("list"), "claude-haiku-4-5": _usage("unknown")},
        {"claude-sonnet-5": {"costUSD": 0.0123}},
        None,
    ],
)
def test_the_driver_reports_a_cost_not_priced_at_list_as_unknown(monkeypatch, usage):
    reply = {"result": "{}", "total_cost_usd": 0.0123, "duration_ms": 1}
    if usage is not None:
        reply["modelUsage"] = usage
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=json.dumps(reply), stderr=""),
    )
    driver = ClaudeCliDriver()
    driver.complete("s", "u")
    cost, ms = driver.measured()
    assert cost is None and ms > 0


async def hage_all(paths: Paths, session_id: str, *more: str) -> int:
    from hage.cli import _main

    return await _main(["--home", str(paths.home), "activity", session_id, "--all", *more])


@pytest.mark.parametrize("shown_first", [False, True], ids=["bulk-read-first", "shown-entry-first"])
async def test_hage_activity_all_reads_after_a_yes_and_prints_every_entry(
    paths: Paths,
    tmp_path,
    capsys,
    monkeypatch,
    shown_first: bool,
):
    monkeypatch.setattr("hage.cli._POLL", 0.01)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    adapter, _ = ended_session(tmp_path, turns=5)
    model = MeteredModel()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        real_call = Client.call

        async def call_after_shown(self, method, params=None, on_notification=None):
            if shown_first and method == "session.activity.read":
                await d.history.drain()
            return await real_call(self, method, params, on_notification)

        monkeypatch.setattr(Client, "call", call_after_shown)
        session_id = await sid(paths, d)
        assert await hage_all(paths, session_id) == 0
        out, err = capsys.readouterr()
        assert "≈ 10 calls" in err and "API-equivalent" in err and "(rough)" in err
        progress = re.search(r"Read (\d+) of (\d+)", err)
        # The bulk read covers the entries still without text: 4 when the shown one came first.
        expected = {"4"} if shown_first else {"4", "5"}
        assert progress and progress[1] == progress[2] and progress[2] in expected, err
        assert out.count("line (inferred): line") == 5
        assert "older entr" not in out
        assert len(model.calls) == 10


async def test_hage_activity_all_reads_nothing_without_a_yes(
    paths: Paths,
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    adapter, _ = ended_session(tmp_path, turns=3)
    model = MeteredModel()
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        assert await hage_all(paths, session_id) == 1
        assert d.history.whole_state(session_id) is None
        assert "nothing was read" in capsys.readouterr().err


async def test_hage_activity_all_yes_does_not_ask(paths: Paths, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("hage.cli._POLL", 0.01)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    adapter, _ = ended_session(tmp_path, turns=2)
    async with running_daemon(paths, adapter, inference=Inference(MeteredModel())) as d:
        session_id = await sid(paths, d)
        assert await hage_all(paths, session_id, "--yes") == 0
        assert capsys.readouterr().out.count("line (inferred): line") == 2


async def test_hage_activity_all_joins_a_running_read_without_asking(
    paths: Paths,
    tmp_path,
    capsys,
    monkeypatch,
):
    monkeypatch.setattr("hage.cli._POLL", 0.01)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    adapter, _ = ended_session(tmp_path, turns=3)
    hold = threading.Event()
    model = MeteredModel(hold=hold)
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        await call(paths, "session.activity.read", {"sessionId": session_id})
        reading = asyncio.create_task(hage_all(paths, session_id))
        out = err = ""
        while "joining the read" not in err and not reading.done():
            await asyncio.sleep(0.01)
            got = capsys.readouterr()
            out, err = out + got.out, err + got.err
        hold.set()
        assert await reading == 0
        out += capsys.readouterr().out
        assert "joining the read" in err
        assert out.count("line (inferred): line") == 3
        assert len(model.calls) == 6


async def test_ctrl_c_stops_the_read_hage_activity_all_started(
    paths: Paths,
    tmp_path,
    capsys,
    monkeypatch,
):
    import os
    import signal

    monkeypatch.setattr("hage.cli._POLL", 0.01)
    adapter, _ = ended_session(tmp_path, turns=4)
    hold = threading.Event()
    model = MeteredModel(hold=hold)
    async with running_daemon(paths, adapter, inference=Inference(model)) as d:
        session_id = await sid(paths, d)
        before = signal.getsignal(signal.SIGINT)
        reading = asyncio.create_task(hage_all(paths, session_id, "--yes"))
        # The calls can start before the CLI takes Ctrl-C from the test runner.
        while not model.at_once or signal.getsignal(signal.SIGINT) is before:
            await asyncio.sleep(0.01)
        os.kill(os.getpid(), signal.SIGINT)
        assert await reading == 130
        assert d.history.whole_state(session_id)["stopped"]
        hold.set()
        await until_done(d, session_id)
        assert "stopped" in capsys.readouterr().err


async def test_all_does_not_go_with_limit_or_before(paths: Paths, tmp_path, capsys):
    adapter, _ = ended_session(tmp_path, turns=1)
    async with running_daemon(paths, adapter, inference=Inference(MeteredModel())) as d:
        session_id = await sid(paths, d)
        assert await hage_all(paths, session_id, "--limit", "2") == 2
        assert "--all" in capsys.readouterr().err

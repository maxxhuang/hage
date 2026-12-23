"""The built-in extension `inferred`: Activity and Subject on a row, computed off the poll,
kept in `hage.state`, pushed as `ext.inferred`."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sqlite3
import sys
import threading
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import store as store_module
from hage.adapters import transcripts
from hage.adapters.base import Discovered
from hage.extension_api import _Model
from hage.extension_host import BUILTINS
from hage.inference import Inference, ModelUnavailable, render
from hage.paths import Paths
from hage.store import Store

_spec = importlib.util.spec_from_file_location(
    "inferred_under_test", BUILTINS / "inferred" / "daemon.py"
)
inferred = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inferred)
activity_line, subject_title = inferred.activity_line, inferred.subject_title


class FakeDriver:
    def __init__(self, reply: dict | str | None = None) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def _model(driver: FakeDriver) -> _Model:
    return _Model(driver.complete, render)


def _text(text: str) -> dict:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def test_activity_makes_no_call_under_four_records():
    driver = FakeDriver({"line": "editing fleet.js"})
    assert activity_line(_model(driver), [_text("a"), _text("b"), _text("c")]) is None
    assert driver.calls == []


def test_activity_is_the_models_line_over_the_last_twelve_records():
    driver = FakeDriver({"line": "editing the cache key in prose.py"})
    updates = [_text(f"turn {i}") for i in range(20)]
    assert activity_line(_model(driver), updates) == "editing the cache key in prose.py"
    ((_, user),) = driver.calls
    assert "turn 7" not in user and "turn 8" in user and "turn 19" in user


def test_activity_the_model_cannot_read_is_no_line():
    driver = FakeDriver({"line": "unclear from the tail"})
    assert activity_line(_model(driver), [_text("x")] * 6) is None


def test_activity_in_a_tense_that_claims_the_agent_is_busy_now_is_dropped():
    """The process may be gone; the transcript cannot say it is still working."""
    for line in (
        "is editing fleet.js",
        "Currently running the tests",
        "now rebasing onto main",
        "Are both running pytest",
    ):
        assert activity_line(_model(FakeDriver({"line": line})), [_text("x")] * 6) is None, line


def test_activity_may_report_a_claim_the_conversation_makes():
    """It reports what the conversation says; checking the work is the harness's job."""
    line = "agent reports the login fix done and the tests passing"
    assert activity_line(_model(FakeDriver({"line": line})), [_text("x")] * 6) == line


def test_an_unparseable_reply_is_no_line():
    assert activity_line(_model(FakeDriver("I think it is editing")), [_text("x")] * 6) is None


def _long(n_records: int = 30) -> list[dict]:
    return [
        _text(f"working through step {i} of the hage web fleet view " * 2) for i in range(n_records)
    ]


def test_subject_makes_no_call_under_one_kilobyte_rendered():
    """Under ~1 KB the whole file is the tail, and the row would say one thing twice."""
    driver = FakeDriver({"title": "hage fleet view"})
    assert subject_title(_model(driver), [_text("short")] * 5) is None
    assert driver.calls == []


def test_subject_is_a_noun_phrase_over_the_whole_file():
    driver = FakeDriver({"title": "hage web fleet view"})
    updates = _long()
    assert subject_title(_model(driver), updates) == "hage web fleet view"
    ((system, user),) = driver.calls
    assert "NOUN PHRASE" in system and "step 0 " in user and "step 29 " in user


def test_subject_the_model_cannot_find_is_no_line():
    driver = FakeDriver({"title": "no subject in the transcript"})
    assert subject_title(_model(driver), _long()) is None


def test_a_task_description_leads_the_subject_prompt():
    driver = FakeDriver({"title": "fleet view groups"})
    assert subject_title(_model(driver), _long(), "Ship the fleet view") == "fleet view groups"
    ((system, user),) = driver.calls
    assert user.startswith("Task: Ship the fleet view\n\nagent: ")
    assert "Do not repeat the task's own words" in system


def test_without_a_task_the_subject_prompt_has_no_task_line():
    driver = FakeDriver({"title": "fleet view groups"})
    subject_title(_model(driver), _long())
    ((_, user),) = driver.calls
    assert not user.startswith("Task:")


def test_subject_with_a_progress_word_is_dropped():
    """A Subject names the whole session; it cannot say the work is still going on."""
    for title in (
        "Ongoing flaky-test triage loop",
        "hage web build in progress",
        "Continuing the omp migration",
        "billing-api rollout underway",
        "still the cache key",
    ):
        assert subject_title(_model(FakeDriver({"title": title})), _long()) is None, title


def test_a_render_over_the_budget_keeps_the_head_and_the_tail_around_one_marker(monkeypatch):
    monkeypatch.setattr(inferred, "SUBJECT_BUDGET", 2000)
    driver = FakeDriver({"title": "fleet view groups"})
    updates = [_text(f"record {i:03d} " + "x" * 80) for i in range(100)]
    assert subject_title(_model(driver), updates) == "fleet view groups"
    ((_, user),) = driver.calls
    assert len(user.encode()) <= 2000
    assert user.startswith("agent: record 000 ")
    assert user.endswith("agent: record 099 " + "x" * 80)
    markers = [line for line in user.split("\n") if line.startswith("[... ")]
    assert len(markers) == 1 and markers[0].endswith(" lines left out ...]")
    assert "record 050 " not in user


def test_the_task_line_is_kept_when_the_render_is_cut(monkeypatch):
    monkeypatch.setattr(inferred, "SUBJECT_BUDGET", 2000)
    driver = FakeDriver({"title": "fleet view groups"})
    updates = [_text(f"record {i:03d} " + "x" * 80) for i in range(100)]
    subject_title(_model(driver), updates, "Ship the fleet view")
    ((_, user),) = driver.calls
    assert user.startswith("Task: Ship the fleet view\n\nagent: record 000 ")
    assert len(user.encode()) <= 2000


def test_a_render_under_the_budget_is_sent_as_it_is():
    driver = FakeDriver({"title": "fleet view groups"})
    updates = _long()
    subject_title(_model(driver), updates)
    ((_, user),) = driver.calls
    assert user == render(updates)


def test_the_default_budget_bounds_what_the_subject_call_sends():
    driver = FakeDriver({"title": "fleet view groups"})
    updates = [_text(f"record {i:05d} " + "x" * 400) for i in range(1500)]
    subject_title(_model(driver), updates)
    ((_, user),) = driver.calls
    assert len(user.encode()) <= inferred.SUBJECT_BUDGET


# -- in the daemon --------------------------------------------------------------------


class FileAdapter(FakeAdapter):
    """Real bytes and real cursors: each JSONL line already is an update."""

    def read_session(self, path, cursor, budget=None):
        return transcripts.read_delta(path, cursor, lambda r: [r], budget)

    def read_tail(self, path, budget=None):
        return transcripts.read_tail(path, lambda r: [r], budget)


class ScriptedDriver:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.down = False
        self.n = 0

    def complete(self, system, user):
        if self.down:
            raise ModelUnavailable("no credit")
        self.n += 1
        kind = "subject" if "NOUN PHRASE" in system else "activity"
        self.calls.append(kind)
        if kind == "subject":
            return json.dumps({"title": f"hage fleet view {self.n}"})
        return json.dumps({"line": f"editing fleet.js {self.n}"})


def _say(i: int) -> dict:
    return {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": f"step {i} of the hage web fleet view " * 3},
        "_meta": {"timestamp": 1790000000.0 + i},
    }


def _append(path: Path, start: int, n: int) -> None:
    with path.open("a") as fh:
        for i in range(start, start + n):
            fh.write(json.dumps(_say(i)) + "\n")


def _setup(tmp_path: Path, records: int = 30) -> tuple[FileAdapter, Path]:
    path = tmp_path / "a.jsonl"
    _append(path, 0, records)
    adapter = FileAdapter()
    adapter.on_disk = [
        Discovered(
            agent_session_id="a-1", path=str(path), cwd="/work", last_activity_at=time.time()
        )
    ]
    return adapter, path


def _loaded():
    """The copy the daemon loaded: each load imports the file under a new name."""
    name = max(
        (k for k in sys.modules if k.startswith("hage.ext.inferred_")),
        key=lambda k: int(k.rsplit("_", 1)[1]),
    )
    return sys.modules[name]


def _no_interval(monkeypatch) -> None:
    monkeypatch.setattr(_loaded(), "MIN_INTERVAL", 0)


async def _settle(paths: Paths, d) -> None:
    await d.extensions.drain()
    for _ in range(500):
        st = await call(paths, "ext.inferred.status", {})
        if not st["queued"] and not st["running"]:
            return
        await asyncio.sleep(0.01)
    pytest.fail("inferred did not settle")


async def _row(paths: Paths, d) -> dict:
    await call(paths, "session.discover")
    await _settle(paths, d)
    return (await call(paths, "session.list"))["sessions"][0]


def _inf(row: dict) -> dict:
    return row["ext"].get("inferred", {})


async def test_a_row_carries_its_activity_and_subject_once_they_are_computed(
    paths: Paths,
    tmp_path,
):
    adapter, _ = _setup(tmp_path)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        row = await _row(paths, d)
        assert _inf(row)["activity"].startswith("editing fleet.js")
        assert _inf(row)["activityAt"] == 1790000029.0
        assert _inf(row)["subject"].startswith("hage fleet view")
        assert "activity" not in row and "subject" not in row


class MeteredDriver(ScriptedDriver):
    def measured(self):
        return (0.004, 3000.0)


async def test_activity_and_subject_calls_are_measured_in_the_history_calls(paths: Paths, tmp_path):
    """§15: Activity was the largest model cost and was not measured."""
    adapter, _ = _setup(tmp_path)
    async with running_daemon(paths, adapter, inference=Inference(MeteredDriver())) as d:
        await _row(paths, d)
        assert d.store.history_call_means() == {
            "inferred:activity": (0.004, 3000.0),
            "inferred:subject": (0.004, 3000.0),
        }


def test_a_model_call_with_no_kind_is_not_logged():
    logged = []
    model = _Model(
        FakeDriver({"line": "x"}).complete,
        render,
        measured=lambda: (0.1, 1.0),
        log=lambda kind, m: logged.append((kind, m)),
    )
    model.complete("s", "u")
    model.complete("s", "u", kind="activity")
    assert logged == [("activity", (0.1, 1.0))]


async def test_a_sweep_over_unchanged_bytes_calls_no_model(paths: Paths, tmp_path, monkeypatch):
    adapter, _ = _setup(tmp_path)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        await _row(paths, d)
        await _row(paths, d)
        assert sorted(driver.calls) == ["activity", "subject"]


async def test_growth_under_a_third_keeps_the_subject_and_renews_the_activity(
    paths: Paths,
    tmp_path,
    monkeypatch,
):
    adapter, path = _setup(tmp_path, records=30)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        before = _inf(await _row(paths, d))
        _append(path, 30, 5)
        after = _inf(await _row(paths, d))
        assert after["subject"] == before["subject"]
        assert after["activity"] != before["activity"]
        assert after["activityAt"] == 1790000034.0
        assert driver.calls.count("subject") == 1


async def test_growth_past_a_third_recomputes_the_subject(paths: Paths, tmp_path, monkeypatch):
    adapter, path = _setup(tmp_path, records=30)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        before = _inf(await _row(paths, d))
        _append(path, 30, 11)
        after = _inf(await _row(paths, d))
        assert after["subject"] != before["subject"]
        assert driver.calls.count("subject") == 2


class SubjectPromptDriver(ScriptedDriver):
    def __init__(self) -> None:
        super().__init__()
        self.subject_prompts: list[str] = []

    def complete(self, system, user):
        if "NOUN PHRASE" in system:
            self.subject_prompts.append(user)
        return super().complete(system, user)


async def test_moving_a_session_or_editing_its_task_runs_the_subject_again(
    paths: Paths,
    tmp_path,
    monkeypatch,
):
    adapter, _ = _setup(tmp_path)
    driver = SubjectPromptDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        sid = (await _row(paths, d))["sessionId"]
        await call(paths, "task.new", {"description": "Ship the fleet view", "name": "fleet"})
        await call(paths, "task.new", {"description": "Fix the cache key", "name": "cache"})
        await call(paths, "session.assign", {"sessionId": sid, "task": "fleet"})
        await _row(paths, d)
        await _row(paths, d)
        assert [p.startswith("Task: Ship the fleet view\n") for p in driver.subject_prompts] == [
            False,
            True,
        ]
        await call(paths, "task.set", {"task": "fleet", "description": "Ship the fleet view v2"})
        await _row(paths, d)
        await call(paths, "session.assign", {"sessionId": sid, "task": "cache"})
        await _row(paths, d)
        assert [p.split("\n")[0] for p in driver.subject_prompts[2:]] == [
            "Task: Ship the fleet view v2",
            "Task: Fix the cache key",
        ]


async def test_a_session_in_a_task_keeps_its_subject_across_a_restart(
    paths: Paths,
    tmp_path,
    monkeypatch,
):
    adapter, _ = _setup(tmp_path)
    driver = SubjectPromptDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        sid = (await _row(paths, d))["sessionId"]
        await call(paths, "task.new", {"description": "Ship the fleet view", "name": "fleet"})
        await call(paths, "session.assign", {"sessionId": sid, "task": "fleet"})
        await _row(paths, d)
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        await _row(paths, d)
        assert len(driver.subject_prompts) == 2


def test_a_subject_saved_before_the_task_key_reruns_once_in_a_task(tmp_path):
    """A Subject saved before #625 has no task key: a session in a task runs it once more, one
    without a task does not."""
    transcript = tmp_path / "a.jsonl"
    transcript.write_text("x")
    st = transcript.stat()
    key = ("s_1", "subject")
    daemon = inferred.Inferred(None)
    daemon._state = {key: {"text": "old subject", "seen": [st.st_ino, st.st_size], "ran_at": 0.0}}
    assert daemon._stale(key, [st.st_ino, st.st_size], time.time(), "task-hash")
    assert not daemon._stale(key, [st.st_ino, st.st_size], time.time(), None)
    daemon._state[key]["task"] = "task-hash"
    assert not daemon._stale(key, [st.st_ino, st.st_size], time.time(), "task-hash")


def test_a_task_that_cannot_be_read_skips_its_session_and_not_the_others(tmp_path, monkeypatch):
    class Tasks:
        def get(self, task_id):
            if task_id == "broken":
                raise OSError("tasks store locked")
            return {"description": "Ship it"}

    transcript = tmp_path / "a.jsonl"
    transcript.write_text("x")
    hage = SimpleNamespace(
        model=object(),
        tasks=Tasks(),
        state=SimpleNamespace(items=lambda: []),
        log=logging.getLogger("test"),
    )
    monkeypatch.setattr(inferred, "WORKERS", 0)

    def session(sid: str, task_id: str) -> dict:
        return {
            "id": sid,
            "archived": False,
            "transcript": str(transcript),
            "live": False,
            "lastActivityAt": 1.0,
            "taskId": task_id,
        }

    daemon = inferred.Inferred(hage)
    daemon._consider([session("s_bad", "broken"), session("s_ok", "fine")])
    assert {key[0] for key in daemon._queue} == {"s_ok"}
    assert {key[1] for key in daemon._queue} == set(inferred.KINDS)


def test_a_write_to_one_session_of_a_shared_store_makes_only_that_session_stale(
    tmp_path, monkeypatch
):
    store = tmp_path / "store.db"
    store.write_bytes(b"store")
    hage = SimpleNamespace(
        model=object(),
        tasks=SimpleNamespace(get=lambda task_id: {"description": ""}),
        state=SimpleNamespace(items=lambda: []),
        log=logging.getLogger("test"),
    )
    monkeypatch.setattr(inferred, "WORKERS", 0)

    def session(sid: str, at: float) -> dict:
        return {
            "id": sid,
            "archived": False,
            "transcript": f"{store}/{sid}",
            "live": False,
            "lastActivityAt": at,
            "taskId": None,
        }

    daemon = inferred.Inferred(hage)
    keyed: dict[tuple[str, str], list] = {}
    stale = daemon._stale

    def record(key, seen, now, task):
        keyed[key] = seen
        return stale(key, seen, now, task)

    daemon._stale = record
    held = [session("ses_a", 1.0), session("ses_b", 1.0)]
    daemon._consider(held)
    assert {key[0] for key in daemon._queue} == {"ses_a", "ses_b"}
    daemon._queue.clear()
    daemon._state = {
        key: {"seen": seen, "task": None, "ran_at": 0.0} for key, seen in keyed.items()
    }

    daemon._consider(held)
    assert not daemon._queue

    store.write_bytes(b"store, and a write to ses_b")
    daemon._consider([session("ses_a", 1.0), session("ses_b", 2.0)])
    assert {key[0] for key in daemon._queue} == {"ses_b"}


def test_a_failure_at_the_back_off_cap_is_reported_on_each_try():
    daemon = inferred.Inferred(None)
    key = ("s_1", "subject")
    assert [daemon._fail(key, 0, None) for _ in range(9)] == [True] * 9


async def test_small_appends_that_add_up_past_a_third_recompute_the_subject(
    paths: Paths,
    tmp_path,
    monkeypatch,
):
    """The ratio is against the prefix the Subject read, not against the last check."""
    adapter, path = _setup(tmp_path, records=30)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        await _row(paths, d)
        for start in (30, 34, 38):
            _append(path, start, 4)
            await _row(paths, d)
        assert driver.calls.count("subject") == 2


async def test_a_same_size_rewrite_of_the_prefix_recomputes_the_subject(
    paths: Paths,
    tmp_path,
    monkeypatch,
):
    """Size and the head hash both hold; only the hash before the prefix's end sees it."""
    adapter, path = _setup(tmp_path, records=60)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        _no_interval(monkeypatch)
        await _row(paths, d)
        data = path.read_bytes()
        at = len(data) - 200
        path.write_bytes(
            data[:at] + data[at : at + 100].replace(b"step", b"STEP") + data[at + 100 :]
        )
        _append(path, 60, 1)
        await _row(paths, d)
        assert driver.calls.count("subject") == 2


async def test_a_restarted_daemon_serves_the_cached_lines_without_a_call(
    paths: Paths,
    tmp_path,
):
    adapter, _ = _setup(tmp_path)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        before = _inf(await _row(paths, d))
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        after = _inf(await _row(paths, d))
        assert after == before
        assert len(driver.calls) == 2


async def test_with_the_model_down_the_row_keeps_its_verbatim_prose(paths: Paths, tmp_path):
    adapter, _ = _setup(tmp_path)
    driver = ScriptedDriver()
    driver.down = True
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        row = await _row(paths, d)
        assert _inf(row) == {}
        for _ in range(60):
            if row["ext"].get("prose", {}).get("quote"):
                break
            await asyncio.sleep(0.1)
            row = (await call(paths, "session.list"))["sessions"][0]
        assert row["ext"]["prose"]["quote"].startswith("step 29")


class FakeClock:
    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now


class TimedDownDriver(ScriptedDriver):
    """Records the clock and the outcome of each try. With `only`, fails the prompts that hold it."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__()
        self.clock = clock
        self.only: str | None = None
        self.tries: list[tuple[str, float, bool]] = []

    def complete(self, system, user):
        kind = "subject" if "NOUN PHRASE" in system else "activity"
        failing = self.down and (self.only is None or self.only in user)
        self.tries.append((kind, self.clock.now, failing))
        if failing:
            raise ModelUnavailable("no credit")
        self.n += 1
        if kind == "subject":
            return json.dumps({"title": f"hage fleet view {self.n}"})
        return json.dumps({"line": f"editing fleet.js {self.n}"})


async def test_repeated_model_failures_space_out_to_the_cap(paths: Paths, tmp_path, monkeypatch):
    adapter, _ = _setup(tmp_path)
    clock = FakeClock(time.time())
    driver = TimedDownDriver(clock)
    driver.down = True
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        monkeypatch.setattr(_loaded(), "time", clock)
        await _row(paths, d)
        for wait in (60, 120, 240, 480, 960, 1920, 3600, 3600):
            clock.now += wait - 1
            await _row(paths, d)
            clock.now += 1
            await _row(paths, d)
    for kind in ("activity", "subject"):
        times = [t for k, t, _ in driver.tries if k == kind]
        assert [b - a for a, b in pairwise(times)] == [60, 120, 240, 480, 960, 1920, 3600, 3600]


async def test_a_success_starts_the_wait_again(paths: Paths, tmp_path, monkeypatch):
    adapter, path = _setup(tmp_path)
    clock = FakeClock(time.time())
    driver = TimedDownDriver(clock)
    driver.down = True
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        monkeypatch.setattr(_loaded(), "time", clock)
        await _row(paths, d)
        for wait in (60, 120, 240, 480):
            clock.now += wait
            await _row(paths, d)
        driver.down = False
        clock.now += 960
        await _row(paths, d)
        driver.down = True
        _append(path, 30, 1)
        mark = len(driver.tries)
        clock.now += 60
        await _row(paths, d)
        clock.now += 60
        await _row(paths, d)
    activity = [t for k, t, _ in driver.tries[mark:] if k == "activity"]
    assert len(activity) == 2
    assert activity[1] - activity[0] == 60


async def test_editing_the_task_retries_a_backed_off_subject_at_once(
    paths: Paths, tmp_path, monkeypatch
):
    adapter, _ = _setup(tmp_path)
    clock = FakeClock(time.time())
    driver = TimedDownDriver(clock)
    driver.down = True
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        monkeypatch.setattr(_loaded(), "time", clock)
        await call(paths, "task.new", {"description": "Ship the fleet view", "name": "fleet"})
        sid = (await _row(paths, d))["sessionId"]
        await call(paths, "session.assign", {"sessionId": sid, "task": "fleet"})
        await _row(paths, d)
        clock.now += 60
        await _row(paths, d)
        clock.now += 120
        await _row(paths, d)
        mark = len(driver.tries)
        edited = clock.now
        await call(paths, "task.set", {"task": "fleet", "description": "Ship the fleet view v2"})
        await _row(paths, d)
    subject = [t for k, t, _ in driver.tries[mark:] if k == "subject"]
    assert subject[:1] == [edited]


def _broken_and_healthy(tmp_path: Path) -> tuple[FileAdapter, Path]:
    healthy = tmp_path / "healthy.jsonl"
    _append(healthy, 0, 30)
    broken = tmp_path / "broken.jsonl"
    with broken.open("w") as fh:
        for i in range(30):
            record = {**_say(i), "content": {"type": "text", "text": f"BROKEN step {i} " * 3}}
            fh.write(json.dumps(record) + "\n")
    adapter = FileAdapter()
    adapter.on_disk = [
        Discovered(
            agent_session_id="broken-1", path=str(broken), cwd="/work", last_activity_at=time.time()
        ),
        Discovered(
            agent_session_id="healthy-1",
            path=str(healthy),
            cwd="/work",
            last_activity_at=time.time(),
        ),
    ]
    return adapter, healthy


async def test_a_session_in_back_off_does_not_hold_up_the_others(
    paths: Paths, tmp_path, monkeypatch
):
    adapter, healthy = _broken_and_healthy(tmp_path)
    clock = FakeClock(time.time())
    driver = TimedDownDriver(clock)
    driver.down = True
    driver.only = "BROKEN"
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        monkeypatch.setattr(_loaded(), "time", clock)
        await _row(paths, d)
        clock.now += 60
        await _row(paths, d)
        mark = len(driver.tries)
        _append(healthy, 30, 1)
        clock.now += 60
        await _row(paths, d)
    after = driver.tries[mark:]
    assert [t for k, t, failing in after if k == "activity" and not failing] == [clock.now]
    assert [t for _, t, failing in after if failing] == []


async def test_each_back_off_step_and_each_try_at_the_cap_logs_a_warning(
    paths: Paths, tmp_path, monkeypatch, caplog
):
    adapter, _ = _setup(tmp_path)
    clock = FakeClock(time.time())
    driver = TimedDownDriver(clock)
    driver.down = True
    caplog.set_level(logging.WARNING)
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        monkeypatch.setattr(_loaded(), "time", clock)
        await _row(paths, d)
        for wait in (60, 120, 240, 480, 960, 1920, 3600, 3600):
            clock.now += wait
            await _row(paths, d)
    for kind in ("activity", "subject"):
        logged = [r for r in caplog.records if r.getMessage().startswith(f"{kind} for ")]
        assert len(logged) == 9


async def test_with_the_model_off_nothing_is_queued(paths: Paths, tmp_path):
    adapter, _ = _setup(tmp_path)
    async with running_daemon(paths, adapter) as d:
        row = await _row(paths, d)
        assert _inf(row) == {}


async def test_a_session_changing_inside_the_interval_waits_for_it(paths: Paths, tmp_path):
    """Seven busy sessions with no limit cost about $1.40 an hour."""
    adapter, path = _setup(tmp_path)
    driver = ScriptedDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        await _row(paths, d)
        _append(path, 30, 1)
        await _row(paths, d)
        assert driver.calls.count("activity") == 1


async def test_an_archived_session_is_not_backfilled(paths: Paths, tmp_path, monkeypatch):
    adapter, _ = _setup(tmp_path)
    driver = ScriptedDriver()
    driver.down = True
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        sid = (await _row(paths, d))["sessionId"]
        await call(paths, "session.archive", {"sessionId": sid})
        driver.down = False
        _no_interval(monkeypatch)
        await _row(paths, d)
        assert driver.calls == []


async def test_a_forgotten_session_loses_its_lines(paths: Paths, tmp_path):
    adapter, _ = _setup(tmp_path)
    async with running_daemon(paths, adapter, inference=Inference(ScriptedDriver())) as d:
        sid = (await _row(paths, d))["sessionId"]
        await call(paths, "session.forget", {"sessionId": sid})
        await _settle(paths, d)
    with sqlite3.connect(paths.db) as db:
        assert (
            db.execute(
                "SELECT key FROM extension_state WHERE ext = 'inferred' AND key LIKE ?",
                (sid + ":%",),
            ).fetchall()
            == []
        )


async def test_switched_off_its_fields_leave_the_row_and_doctor_shows_it_off(
    paths: Paths,
    tmp_path,
):
    adapter, _ = _setup(tmp_path)
    async with running_daemon(paths, adapter, inference=Inference(ScriptedDriver())) as d:
        assert _inf(await _row(paths, d))
        await call(paths, "extensions.setOn", {"id": "inferred", "on": False})
        assert "inferred" not in (await call(paths, "session.list"))["sessions"][0]["ext"]
    from hage import preflight

    shown = {x.feature.id: x.state for x in preflight.diagnose(paths, {}).features}
    assert shown["inferred.lines"] == "off"


def _store_with_old_table(db: Path, *, copied: bool) -> dict:
    copy = next(i for i, m in enumerate(store_module._MIGRATIONS) if "FROM inferred" in m)
    conn = sqlite3.connect(db, isolation_level=None)
    state = {"seen": [1, 2], "text": "editing fleet.js", "at": 5.0, "ran_at": 6.0}
    for i, script in enumerate(store_module._MIGRATIONS[:copy]):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {i + 1}")
    conn.execute("INSERT INTO inferred VALUES ('s_1', 'activity', ?)", (json.dumps(state),))
    if copied:
        conn.executescript(store_module._MIGRATIONS[copy])
        conn.execute(f"PRAGMA user_version = {copy + 1}")
    conn.close()
    return state


def _tables(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


@pytest.mark.parametrize("copied", [False, True], ids=["before-copy", "after-copy"])
def test_an_old_store_keeps_the_lines_in_the_extensions_state_and_loses_the_old_table(
    tmp_path, copied
):
    db = tmp_path / "hage.db"
    state = _store_with_old_table(db, copied=copied)
    Store.open(db).close()
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT ext, key, value FROM extension_state").fetchall()
        assert [(e, k, json.loads(v)) for e, k, v in rows] == [("inferred", "s_1:activity", state)]
    assert "inferred" not in _tables(db)


def test_a_fresh_store_has_no_old_inferred_table(tmp_path):
    db = tmp_path / "hage.db"
    Store.open(db).close()
    assert "inferred" not in _tables(db)
    assert "extension_state" in _tables(db)


async def test_hage_activity_shows_the_open_turns_line_from_the_row(capsys):
    from hage.cli import _activity_now, _print_activity

    class Client:
        async def call(self, method, params=None):
            assert method == "session.list"
            return {
                "sessions": [
                    {"sessionId": "s_1", "ext": {"inferred": {"activity": "running the web tests"}}}
                ]
            }

    open_turn = {
        "kind": "turn",
        "startedAt": 1.0,
        "endedAt": None,
        "endReason": None,
        "source": "human",
        "open": True,
        "request": "run the tests",
        "line": None,
        "startOffset": 0,
        "endOffset": None,
    }
    result = {"sessionId": "s_1", "inferring": True, "olderUnread": 0, "entries": [open_turn]}
    _print_activity(result, await _activity_now(Client(), result))
    assert "  now (inferred): running the web tests" in capsys.readouterr().out


class HeldDriver(ScriptedDriver):
    """The first call waits until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.go = threading.Event()

    def complete(self, system, user):
        self.entered.set()
        self.go.wait(5)
        return super().complete(system, user)


async def _held(paths: Paths, d, driver: HeldDriver, monkeypatch) -> str:
    monkeypatch.setattr(_loaded(), "WORKERS", 1)
    await call(paths, "session.discover")
    await d.extensions.drain()
    assert await asyncio.to_thread(driver.entered.wait, 5)
    return (await call(paths, "session.list"))["sessions"][0]["sessionId"]


async def test_switched_off_the_old_copy_makes_no_more_calls(paths: Paths, tmp_path, monkeypatch):
    adapter, _ = _setup(tmp_path)
    driver = HeldDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        await _held(paths, d, driver, monkeypatch)
        await call(paths, "extensions.setOn", {"id": "inferred", "on": False})
        driver.go.set()
        await asyncio.sleep(0.3)
        assert len(driver.calls) == 1
        assert "inferred" not in (await call(paths, "session.list"))["sessions"][0]["ext"]


async def test_a_session_forgotten_during_its_job_keeps_no_state(
    paths: Paths, tmp_path, monkeypatch
):
    adapter, _ = _setup(tmp_path)
    driver = HeldDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        sid = await _held(paths, d, driver, monkeypatch)
        await call(paths, "session.forget", {"sessionId": sid})
        await d.extensions.drain()
        driver.go.set()
        await _settle(paths, d)
        assert len(driver.calls) == 1
    with sqlite3.connect(paths.db) as db:
        assert db.execute("SELECT key FROM extension_state WHERE ext = 'inferred'").fetchall() == []


async def test_restore_reenables_inference_without_accepting_the_forgotten_job(
    paths: Paths, tmp_path, monkeypatch
):
    adapter, path = _setup(tmp_path)
    driver = HeldDriver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        sid = await _held(paths, d, driver, monkeypatch)
        await call(paths, "session.forget", {"sessionId": sid})
        await d.extensions.drain()
        _append(path, 30, 15)
        await call(paths, "session.unforget", {"sessionId": sid})
        await d.extensions.drain()
        driver.go.set()
        await _settle(paths, d)
        row = (await call(paths, "session.list"))["sessions"][0]
        assert row["sessionId"] == sid
        assert _inf(row)["activityAt"] == 1790000044.0
        assert _inf(row)["subject"].startswith("hage fleet view")

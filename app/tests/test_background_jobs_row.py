"""The running background jobs on the session row (#585): `ext["background-jobs"].running`,
from the same reader as `session.backgroundJobs`, kept fresh while the turn is idle."""

from __future__ import annotations

import asyncio
import json
import shutil
import time

import pytest
import test_agy_background_jobs as agy
import test_claude_background_jobs as claude
import test_omp_background_jobs as omp
from conftest import builtin, call, running_daemon

from hage.adapters.base import Discovered, ProcessHandle
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp import adapter as omp_adapter

jobs_ext = builtin("background-jobs")


class FakeHage:
    """The parts of `hage` the daemon half uses: the session forms, the jobs of each and the
    row fields."""

    def __init__(self, forms, jobs):
        self.forms = forms
        self.jobs = jobs
        self.rows: dict = {}
        self.read: list[str] = []
        self.briefed: list = []

    @property
    def session(self):
        return self

    @property
    def sessions(self):
        return self

    def list(self):
        raise AssertionError("the tick must not build the full session snapshot")

    def brief(self, activeSince=None, ids=()):
        """Like the core read: alive, active since `activeSince`, or named in `ids`."""
        self.briefed.append((activeSince, list(ids)))
        return [
            f
            for f in self.forms
            if f["liveness"] == "alive"
            or f["id"] in ids
            or (f["lastActivityAt"] or 0) >= activeSince
        ]

    def backgroundJobs(self, sid):
        self.read.append(sid)
        return {"sessionId": sid, "readable": True, "backgroundJobs": self.jobs.get(sid, [])}

    def set(self, sid, key, value):
        assert key == "running"
        if value is None:
            self.rows.pop(sid, None)
        else:
            self.rows[sid] = value


def form(sid, liveness="alive", archived=False, last=None):
    return {
        "id": sid,
        "liveness": liveness,
        "archived": archived,
        "lastActivityAt": time.time() if last is None else last,
    }


def job(id_, state="running", label=None, started=1.0, sub=None):
    return {
        "id": id_,
        "state": state,
        "label": label or id_,
        "startedAt": started,
        "subagentId": sub and "a1",
        "subagentLabel": sub,
    }


def test_a_session_with_running_jobs_carries_them_newest_first():
    hage = FakeHage(
        [form("s1")],
        {
            "s1": [
                job("old", label="just check", started=10.0),
                job("gone", state="done", started=30.0),
                job("new", label="npm run dev", started=20.0, sub="reviewer"),
            ]
        },
    )
    jobs_ext.RunningJobsField(hage).tick()
    assert hage.rows["s1"] == {
        "count": 2,
        "newest": "npm run dev",
        "jobs": [
            {"id": "new", "label": "npm run dev", "startedAt": 20.0, "subagentLabel": "reviewer"},
            {"id": "old", "label": "just check", "startedAt": 10.0, "subagentLabel": None},
        ],
    }


def test_no_field_when_no_job_runs():
    hage = FakeHage([form("s1"), form("s2")], {"s1": [job("a", state="done")]})
    jobs_ext.RunningJobsField(hage).tick()
    assert hage.rows == {}


def test_the_field_goes_when_the_job_ends():
    hage = FakeHage([form("s1")], {"s1": [job("a")]})
    rows = jobs_ext.RunningJobsField(hage)
    rows.tick()
    hage.jobs["s1"] = [job("a", state="done")]
    rows.tick()
    assert hage.rows == {}


def test_a_session_that_is_not_alive_is_read_while_it_had_a_running_job():
    """An omp process can outlive its session; once none runs, the session is not read."""
    hage = FakeHage([form("s1")], {"s1": [job("forward")]})
    rows = jobs_ext.RunningJobsField(hage)
    rows.tick()
    hage.forms = [form("s1", liveness="unknown")]
    rows.tick()
    assert hage.rows["s1"]["count"] == 1
    hage.jobs["s1"] = []
    rows.tick()
    hage.read.clear()
    rows.tick()
    assert hage.rows == {} and hage.read == []


def test_after_a_start_recent_sessions_that_are_not_alive_are_read_once():
    """Row fields are memory only: a job that outlived its session shows again."""
    old = time.time() - 3 * 24 * 3600
    hage = FakeHage(
        [form("recent", liveness="unknown"), form("old", liveness="unknown", last=old)],
        {"recent": [job("forward")], "old": [job("forward")]},
    )
    rows = jobs_ext.RunningJobsField(hage)
    rows.tick()
    assert set(hage.rows) == {"recent"}
    hage.read.clear()
    hage.jobs["recent"] = []
    rows.tick()
    rows.tick()
    assert hage.read == ["recent"] and hage.rows == {}


def test_the_tick_reads_the_narrow_list_with_the_cutoff_and_the_sessions_it_pushed():
    hage = FakeHage([form("s1"), form("old", liveness="unknown", last=1.0)], {"s1": [job("a")]})
    rows = jobs_ext.RunningJobsField(hage)
    before = time.time()
    rows.tick()
    rows.tick()
    first, second = hage.briefed
    assert first[1] == [] and second[1] == ["s1"]
    assert before - jobs_ext.RECENT <= first[0] <= time.time() - jobs_ext.RECENT
    assert set(hage.rows) == {"s1"}


def test_a_pushed_session_the_core_no_longer_lists_loses_its_field():
    hage = FakeHage([form("s1")], {"s1": [job("a")]})
    rows = jobs_ext.RunningJobsField(hage)
    rows.tick()
    hage.forms = []
    rows.tick()
    assert hage.rows == {}


def test_an_archived_session_carries_no_jobs():
    hage = FakeHage([form("s1", archived=True)], {"s1": [job("a")]})
    jobs_ext.RunningJobsField(hage).tick()
    assert hage.rows == {} and hage.read == []


class SeesItsProcess:
    """Recognizes the test's live process (`live`, by pid) as its agent's, as a sweep sees an
    agent that a terminal started."""

    live: dict[int, Discovered] = {}

    def recognize_process(self, handle: ProcessHandle) -> Discovered | None:
        return self.live.get(handle.pid)


class OnlyThisClaude(SeesItsProcess, ClaudeAdapter):
    """Finds no session in the user's own claude folder."""

    def enumerate_sessions(self, cutoff):
        return []


@pytest.fixture
def only_background_jobs(tmp_path, monkeypatch):
    from hage import extension_host

    builtins = tmp_path / "builtins"
    shutil.copytree(extension_host.BUILTINS / "background-jobs", builtins / "background-jobs")
    daemon = builtins / "background-jobs" / "daemon.py"
    daemon.write_text(daemon.read_text().replace(f"TICK = {jobs_ext.TICK}", "TICK = 0.05"))
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


class AgyAdoptedOnly(SeesItsProcess, AgyAdapter):
    """Its home is the test's; the session stays as the test adopted it."""

    def enumerate_sessions(self, since):
        return []


class OnlyThisOmp(SeesItsProcess, omp_adapter.OmpAdapter):
    """Finds no session in the user's own omp folder."""

    def enumerate_sessions(self, since):
        return []


def alive(adapter, name, pid, transcript, agent_session_id="sess"):
    """The scan that shows `pid` as the agent `name`, holding the session of `transcript`."""
    adapter.live = {
        pid: Discovered(
            agent_session_id=agent_session_id,
            path=str(transcript),
            cwd="/tmp",
            last_activity_at=time.time(),
            pid=pid,
        )
    }
    handles = [ProcessHandle(pid=pid, argv=(name,), started_at=time.time())]
    return lambda: handles


async def adopt_alive(paths, d, agent, transcript, agent_session_id="sess"):
    sid = d.store.adopt(
        session_id=f"s_{agent}",
        agent_type=agent,
        agent_session_id=agent_session_id,
        cwd="/tmp",
        transcript_path=str(transcript),
        last_activity_at=time.time(),
        discovered_at=time.time(),
    ).session_id
    await call(paths, "session.discover")
    return sid


async def test_a_claude_job_after_the_turn_ended_reaches_the_row(
    only_background_jobs, paths, tmp_path, live_pid
):
    """The case of #584: `run_in_background`, the turn ended, the job still runs."""
    transcript = claude.write(
        tmp_path,
        [
            claude.bash("toolu_1", "just check", run_in_background=True),
            claude.asked("toolu_1", "bq1"),
        ],
    )
    claude_ = OnlyThisClaude()
    scan = alive(claude_, "claude", live_pid, transcript)
    async with running_daemon(paths, None, adapters={"claude": claude_}, scan=scan) as d:
        sid = await adopt_alive(paths, d, "claude", transcript)
        row = await wait_for_row(paths, sid, lambda r: "background-jobs" in r["ext"])
        assert row["turn"] != "running"
        assert row["ext"]["background-jobs"]["running"]["count"] == 1
        assert row["ext"]["background-jobs"]["running"]["newest"] == "just check"
        with open(transcript, "a") as f:
            note = claude.queued(claude.note("bq1", "completed", "exit code 0"))
            f.write(json.dumps(note) + "\n")
        await wait_for_row(paths, sid, lambda r: "background-jobs" not in r["ext"])


async def test_an_agy_job_with_no_end_reaches_the_row(
    only_background_jobs, paths, tmp_path, live_pid
):
    home = tmp_path / "agy"
    transcript = agy.transcript(
        home,
        [
            agy.called(5, "2026-10-29T06:38:27Z", agy.command("sleep 900", "Wait for build")),
            agy.backgrounded(6, "2026-10-29T06:38:42Z", "sleep 900"),
        ],
    )
    agy_ = AgyAdoptedOnly(home=str(home))
    scan = alive(agy_, "agy", live_pid, transcript, agent_session_id=agy.CID)
    async with running_daemon(paths, None, adapters={"agy": agy_}, scan=scan) as d:
        sid = await adopt_alive(paths, d, "agy", transcript, agent_session_id=agy.CID)
        row = await wait_for_row(paths, sid, lambda r: "background-jobs" in r["ext"])
        running = row["ext"]["background-jobs"]["running"]
        assert (running["count"], running["newest"]) == (1, "Wait for build")


async def test_an_omp_async_bash_job_reaches_the_row(
    only_background_jobs, paths, tmp_path, monkeypatch, live_pid
):
    monkeypatch.setattr(omp_adapter, "DAEMONS_ROOT", str(tmp_path / "run"))
    transcript = omp.write(tmp_path, omp.bash("c1", "bg_1", "make test", i="Running the tests"))
    omp_ = OnlyThisOmp()
    scan = alive(omp_, "omp", live_pid, transcript)
    async with running_daemon(paths, None, adapters={"omp": omp_}, scan=scan) as d:
        sid = await adopt_alive(paths, d, "omp", transcript)
        row = await wait_for_row(paths, sid, lambda r: "background-jobs" in r["ext"])
        running = row["ext"]["background-jobs"]["running"]
        assert (running["count"], running["newest"]) == (1, "Running the tests")


async def wait_for_row(paths, sid, ok, seconds=5.0):
    end = time.monotonic() + seconds
    while True:
        rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
        row = next(r for r in rows if r["sessionId"] == sid)
        if ok(row) or time.monotonic() > end:
            assert ok(row), row["ext"]
            return row
        await asyncio.sleep(0.05)


def test_the_fake_codex_job_verbs_write_a_job_the_codex_reader_reads(tmp_path, monkeypatch):
    """`job:` and `jobend:` give `verify` a live job (#586, #587 reuse them)."""
    import fake_codex

    from hage.extensions.codex import jobs as codex_jobs

    monkeypatch.setenv("FAKE_CODEX_HOME", str(tmp_path))
    fake_codex.write_job("t1", "job:4242:just check")
    [rollout] = tmp_path.rglob("rollout-*-t1.jsonl")
    assert [(j["label"], j["state"]) for j in codex_jobs.background_jobs(str(rollout))] == [
        ("just check", "running")
    ]
    fake_codex.write_job("t1", "jobend:4242:0")
    assert [j["state"] for j in codex_jobs.background_jobs(str(rollout))] == ["done"]

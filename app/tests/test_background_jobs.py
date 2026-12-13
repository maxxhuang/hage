"""`session.backgroundJobs` and `hage jobs` (#371): a session's background jobs, as its agent
records them. A running job of a session that is not alive is `ended`."""

from __future__ import annotations

import os
import time

import test_agy_background_jobs as agy
import test_claude_background_jobs as claude
import test_codex_background_jobs as codex
import test_omp_background_jobs as omp_jobs
from conftest import FakeAdapter, call, running_daemon

from hage.adapters.base import Discovered, ProcessHandle
from hage.cli import _main
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.codex.adapter import CodexAdapter
from hage.extensions.omp import adapter as omp
from hage.paths import Paths


async def new_session(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


def foreign(d) -> str:
    """A session hage found and does not drive, with no process: not alive."""
    sid = "s_foreign1"
    d.store.adopt(
        session_id=sid,
        agent_type="fake",
        agent_session_id="f-1",
        cwd="/tmp",
        transcript_path=None,
        last_activity_at=time.time(),
        discovered_at=time.time(),
    )
    return sid


def in_terminal(adapter: FakeAdapter, pid: int):
    """The scan that shows `pid` as the fake agent of a session that a terminal started: hage
    finds it and does not drive it, so its stored liveness stays `unknown`."""
    adapter.processes[pid] = Discovered(
        agent_session_id="f-1", path="/t/f.jsonl", cwd="/work", last_activity_at=time.time()
    )
    handles = [ProcessHandle(pid=pid, argv=("fake",), started_at=time.time())]
    return lambda: handles


async def found_session(paths: Paths) -> dict:
    await call(paths, "session.discover")
    [row] = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    return row


async def test_session_background_jobs_gives_what_the_agent_records(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.job_list = [{"id": "bq1", "state": "running", "how": "asked"}]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert reply == {"sessionId": sid, "readable": True, "backgroundJobs": adapter.job_list}


async def test_a_running_job_of_a_session_that_is_not_alive_ended(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.job_list = [
        {"id": "bq1", "state": "running", "endedAt": None},
        {"id": "bq2", "state": "failed", "endedAt": 9.0},
    ]
    async with running_daemon(paths, adapter) as d:
        sid = foreign(d)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert [(j["state"], j["endedAt"]) for j in reply["backgroundJobs"]] == [
        ("ended", None),
        ("failed", 9.0),
    ]


async def test_a_running_job_of_a_live_session_hage_does_not_drive_runs(
    paths: Paths, live_pid: int
) -> None:
    """Alive is what the session's process does now, not the liveness stored at discovery."""
    adapter = FakeAdapter()
    adapter.job_list = [{"id": "bq1", "state": "running", "endedAt": None}]
    async with running_daemon(paths, adapter, scan=in_terminal(adapter, live_pid)):
        row = await found_session(paths)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": row["sessionId"]})
    assert (row["origin"], row["liveness"]) == ("foreign", "alive")
    assert [j["state"] for j in reply["backgroundJobs"]] == ["running"]


async def test_a_process_whose_state_the_agent_read_outlives_the_session(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.job_list = [
        {
            "id": "forward",
            "kind": "process",
            "state": "running",
            "endedAt": None,
            "outlivesSession": True,
        }
    ]
    async with running_daemon(paths, adapter) as d:
        sid = foreign(d)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert [j["state"] for j in reply["backgroundJobs"]] == ["running"]


async def test_an_agent_with_no_reader_gives_no_jobs(paths: Paths) -> None:
    class NoReader(FakeAdapter):
        background_jobs = None

    adapter = NoReader()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert reply == {"sessionId": sid, "readable": True, "backgroundJobs": []}


async def test_jobs_prints_one_line_each(daemon, paths: Paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    started = time.time() - 125
    adapter.job_list = [
        {
            "id": "bq1",
            "label": "Run the tests",
            "how": "asked",
            "state": "running",
            "exitCode": None,
            "startedAt": started,
            "endedAt": None,
        },
        {
            "id": "bm1",
            "label": "make all",
            "how": "moved",
            "state": "failed",
            "exitCode": 2,
            "startedAt": started,
            "endedAt": started + 240,
        },
        {
            "id": "bq2",
            "label": "ls",
            "how": "asked",
            "state": "done",
            "exitCode": 0,
            "startedAt": None,
            "endedAt": None,
        },
    ]
    assert await _main(["--home", str(paths.home), "jobs", sid]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "running  asked        2 m  Run the tests",
        "failed   moved    ran 4 m  make all  (exit 2)",
        "done     asked          -  ls",
    ]


async def test_jobs_marks_a_process_and_its_note(daemon, paths: Paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    started = time.time() - 125
    adapter.job_list = [
        {
            "id": "forward",
            "kind": "process",
            "label": "forward",
            "how": "asked",
            "state": "running",
            "exitCode": None,
            "startedAt": started,
            "endedAt": None,
            "note": "omp's daemon keeps no record of it",
        }
    ]
    assert await _main(["--home", str(paths.home), "jobs", sid]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "running  asked        2 m  forward  [process]  (omp's daemon keeps no record of it)"
    ]


async def test_jobs_names_the_subagent_that_started_a_job(
    daemon, paths: Paths, adapter, capsys
) -> None:
    """#410: a subagent's job is the session's job, named by its subagent."""
    sid = await new_session(paths)
    adapter.job_list = [
        {
            "id": "bs1",
            "label": "Sleep then fail",
            "how": "asked",
            "state": "failed",
            "exitCode": 3,
            "startedAt": None,
            "endedAt": None,
            "subagentId": "a1",
            "subagentLabel": "Job probe",
        }
    ]
    assert await _main(["--home", str(paths.home), "jobs", sid]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "failed   asked          -  Sleep then fail  (exit 3)  (in subagent Job probe)"
    ]


async def test_jobs_says_when_there_are_none(daemon, paths: Paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    adapter.job_list = []
    assert await _main(["--home", str(paths.home), "jobs", sid]) == 0
    assert capsys.readouterr().out == "no background jobs\n"


async def test_jobs_says_when_there_is_no_transcript(daemon, paths: Paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    adapter.job_list = None
    assert await _main(["--home", str(paths.home), "jobs", sid]) == 0
    assert capsys.readouterr().out == "no transcript yet: background jobs not readable\n"


def adopted(d, agent: str, transcript: str, agent_session_id: str) -> str:
    return d.store.adopt(
        session_id=f"s_{agent}",
        agent_type=agent,
        agent_session_id=agent_session_id,
        cwd="/tmp",
        transcript_path=transcript,
        last_activity_at=1.0,
        discovered_at=1.0,
    ).session_id


async def test_a_running_claude_job_of_a_session_that_is_not_alive_ended(
    paths: Paths, tmp_path
) -> None:
    transcript = claude.write(
        tmp_path,
        [
            claude.bash("toolu_1", "sleep 99", run_in_background=True),
            claude.asked("toolu_1", "bq1"),
            claude.bash("toolu_2", "false", run_in_background=True),
            claude.asked("toolu_2", "bq2"),
            claude.queued(claude.note("bq2", "failed", "failed with exit code 1")),
        ],
    )
    async with running_daemon(paths, None, adapters={"claude": ClaudeAdapter()}) as d:
        sid = adopted(d, "claude", transcript, "sess")
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert [(j["id"], j["state"]) for j in reply["backgroundJobs"]] == [
        ("bq1", "ended"),
        ("bq2", "failed"),
    ]


async def test_a_running_agy_job_of_a_session_that_is_not_alive_ended(
    paths: Paths, tmp_path
) -> None:
    path = agy.transcript(
        tmp_path,
        [
            agy.called(37, "2026-10-29T06:38:27Z", agy.command("sleep 99", "Wait")),
            agy.backgrounded(38, "2026-10-29T06:38:41Z", "sleep 99"),
        ],
    )
    async with running_daemon(paths, None, adapters={"agy": AgyAdapter(home=str(tmp_path))}) as d:
        sid = adopted(d, "agy", str(path), agy.CID)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert [(j["label"], j["state"]) for j in reply["backgroundJobs"]] == [("Wait", "ended")]


async def test_a_running_codex_job_of_a_session_that_is_not_alive_ended(
    paths: Paths, tmp_path
) -> None:
    rollout = codex.cut(tmp_path, codex.LEFT, '"process_id":"10592"')
    async with running_daemon(
        paths, None, adapters={"codex": CodexAdapter(home=str(tmp_path))}
    ) as d:
        sid = adopted(d, "codex", rollout, codex.LEFT)
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    assert [(j["label"], j["state"]) for j in reply["backgroundJobs"]] == [
        ("sleep 300", "stopped"),
        ("sleep 400", "ended"),
    ]


async def omp_jobs_of_a_session_not_alive(
    paths: Paths, tmp_path, monkeypatch, records: list[dict]
) -> list[dict]:
    monkeypatch.setattr(omp, "DAEMONS_ROOT", str(tmp_path / "run"))
    transcript = omp_jobs.write(tmp_path, records)
    async with running_daemon(paths, None, adapters={"omp": omp.OmpAdapter()}) as d:
        sid = adopted(d, "omp", transcript, "019f-sess")
        reply = await call(paths, "session.backgroundJobs", {"sessionId": sid})
    return reply["backgroundJobs"]


async def test_a_running_omp_bash_job_of_a_session_that_is_not_alive_ended(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    found = await omp_jobs_of_a_session_not_alive(
        paths,
        tmp_path,
        monkeypatch,
        [
            *omp_jobs.bash("c1", "bg_1", "sleep 99"),
            *omp_jobs.bash("c2", "bg_2", "false"),
            omp_jobs.delivered([("bg_2", "bash", 10, "Command exited with code 1")], omp_jobs.AT),
        ],
    )
    assert [(j["id"], j["kind"], j["state"]) for j in found] == [
        ("bg_1", "bash", "ended"),
        ("bg_2", "bash", "failed"),
    ]


async def test_an_omp_process_with_no_broker_record_of_a_session_that_is_not_alive_ended(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    found = await omp_jobs_of_a_session_not_alive(paths, tmp_path, monkeypatch, omp_jobs.started())
    assert [(j["kind"], j["state"], j["note"]) for j in found] == [
        ("process", "ended", "omp's daemon keeps no record of it")
    ]


async def test_an_omp_process_the_broker_records_keeps_its_state_when_the_session_is_not_alive(
    paths: Paths, tmp_path, monkeypatch
) -> None:
    omp_jobs.record(tmp_path / "run", omp_jobs.snapshot("ready", pid=os.getpid(), persist=True))
    found = await omp_jobs_of_a_session_not_alive(paths, tmp_path, monkeypatch, omp_jobs.started())
    assert [(j["kind"], j["state"], j["outlivesSession"]) for j in found] == [
        ("process", "running", True)
    ]

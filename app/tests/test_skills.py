"""`session.skills` and `hage skills` (#446): a session's skill uses, as its agent records them."""

from __future__ import annotations

import json
import time

import test_claude_skill_uses as claude
from conftest import FakeAdapter, call, running_daemon

from hage.cli import _main
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.paths import Paths


async def new_session(paths: Paths) -> str:
    return (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]


def use(name: str, origin: str, at: float | None, **more) -> dict:
    return {
        "name": name,
        "short": name.rsplit(":", 1)[-1],
        "origin": origin,
        "at": at,
        "turn": None,
        "subagentId": None,
        "subagentLabel": None,
        **more,
    }


def clock(at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at))


async def test_session_skills_gives_what_the_agent_records(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.skill_list = [use("tdd", "model", 5.0)]
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        reply = await call(paths, "session.skills", {"sessionId": sid})
    assert reply == {"sessionId": sid, "readable": True, "skills": adapter.skill_list}


async def test_an_agent_with_no_reader_gives_no_skills(paths: Paths) -> None:
    class NoReader(FakeAdapter):
        skills = None

    async with running_daemon(paths, NoReader()):
        sid = await new_session(paths)
        reply = await call(paths, "session.skills", {"sessionId": sid})
    assert reply == {"sessionId": sid, "readable": True, "skills": []}


async def test_skills_prints_one_line_each_in_time_order(
    daemon, paths: Paths, adapter, capsys
) -> None:
    sid = await new_session(paths)
    adapter.skill_list = [
        use("pstack:teach", "human", 1793524800.0),
        use("tdd", "model", 1793524900.0),
        use("loop", "scheduled", 1793525000.0),
        use("review", "model", 1793525100.0, subagentId="a1", subagentLabel="Reviewer"),
        use("old", "model", None),
    ]
    assert await _main(["--home", str(paths.home), "skills", sid]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{clock(1793524800.0)}  human      pstack:teach",
        f"{clock(1793524900.0)}  model      tdd",
        f"{clock(1793525000.0)}  scheduled  loop",
        f"{clock(1793525100.0)}  model      review  (in subagent Reviewer)",
        "-                    model      old",
    ]


async def test_skills_json_prints_the_reply(daemon, paths: Paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    adapter.skill_list = [use("tdd", "model", 5.0)]
    assert await _main(["--home", str(paths.home), "skills", sid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "sessionId": sid,
        "readable": True,
        "skills": adapter.skill_list,
    }


async def test_skills_says_when_there_are_none(daemon, paths: Paths, adapter, capsys) -> None:
    sid = await new_session(paths)
    assert await _main(["--home", str(paths.home), "skills", sid]) == 0
    assert capsys.readouterr().out == "no skill uses\n"


async def test_skills_says_when_there_is_no_transcript(
    daemon, paths: Paths, adapter, capsys
) -> None:
    sid = await new_session(paths)
    adapter.skill_list = None
    assert await _main(["--home", str(paths.home), "skills", sid]) == 0
    assert capsys.readouterr().out == "no transcript yet: skill uses not readable\n"


async def test_a_session_of_a_real_adapter_reads_its_transcript_through_the_daemon(
    paths: Paths, tmp_path
) -> None:
    transcript = claude.write(
        tmp_path,
        [
            claude.slash("tools:wayfinder", "2026-11-05T10:00:00.000Z", "p1"),
            claude.text("go", "2026-11-05T10:01:00.000Z", "p2"),
            claude.skill_call("c1", "tdd", "2026-11-05T10:01:05.000Z"),
        ],
    )
    async with running_daemon(paths, None, adapters={"claude": ClaudeAdapter()}) as d:
        sid = d.store.adopt(
            session_id="s_claude",
            agent_type="claude",
            agent_session_id="a1",
            cwd="/tmp",
            transcript_path=transcript,
            last_activity_at=1.0,
            discovered_at=1.0,
        ).session_id
        reply = await call(paths, "session.skills", {"sessionId": sid})
    assert [(u["name"], u["origin"]) for u in reply["skills"]] == [
        ("tools:wayfinder", "human"),
        ("tdd", "model"),
    ]


async def test_the_list_gives_skills_only_when_asked(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.skill_list = [use("tdd", "model", 5.0)]
    async with running_daemon(paths, adapter):
        await new_session(paths)
        asked = (await call(paths, "session.list", {"skills": True, "tempCwd": "show"}))[
            "sessions"
        ][0]
        plain = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"][0]
    assert asked["skills"] == adapter.skill_list and "turnStartedAt" in asked
    assert "skills" not in plain and "turnStartedAt" not in plain


async def test_a_session_with_no_transcript_or_reader_lists_no_skills(paths: Paths) -> None:
    adapter = FakeAdapter()
    adapter.skill_list = None
    async with running_daemon(paths, adapter):
        await new_session(paths)
        row = (await call(paths, "session.list", {"skills": True, "tempCwd": "show"}))["sessions"][
            0
        ]
    assert row["skills"] == []


class CountingSkills(FakeAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def skills(self, transcript_path, agent_session_id=None):
        self.reads += 1
        return [dict(u) for u in self.skill_list or []]


async def listed_skills(paths: Paths) -> list:
    (row,) = (await call(paths, "session.list", {"skills": True, "tempCwd": "show"}))["sessions"]
    return row["skills"]


async def test_a_live_session_is_read_on_every_list(paths: Paths, tmp_path) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    adapter = CountingSkills()
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        d.store.set_transcript(sid, str(transcript))
        assert await listed_skills(paths) == []
        # A subagent loads a skill; the parent transcript does not change.
        adapter.skill_list = [use("tdd", "model", 5.0, subagentId="a1", subagentLabel="Helper")]
        assert await listed_skills(paths) == adapter.skill_list
    assert adapter.reads == 2


async def test_an_unknown_session_is_read_on_every_list(paths: Paths, tmp_path) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    adapter = CountingSkills()
    adapter.skill_list = [use("tdd", "model", 5.0)]
    async with running_daemon(paths, adapter) as d:
        d.store.create_session(
            session_id="s_foreign",
            agent_type="fake",
            origin="created",
            cwd="/tmp",
            mode=None,
            created_at=time.time(),
            liveness="unknown",
        )
        d.store.set_transcript("s_foreign", str(transcript))
        assert await listed_skills(paths) == adapter.skill_list
        adapter.skill_list = [use("review", "model", 6.0)]
        assert await listed_skills(paths) == adapter.skill_list
    assert adapter.reads == 2


async def test_a_session_that_is_not_alive_is_read_again_only_when_its_transcript_changes(
    paths: Paths, tmp_path
) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}\n")
    adapter = CountingSkills()
    adapter.skill_list = [use("tdd", "model", 5.0)]
    async with running_daemon(paths, adapter) as d:
        sid = await new_session(paths)
        d.store.set_transcript(sid, str(transcript))
        await call(paths, "session.stop", {"sessionId": sid})
        first = await listed_skills(paths)
        assert await listed_skills(paths) == first == adapter.skill_list
        assert adapter.reads == 1
        with transcript.open("a") as f:
            f.write("{}\n")
        assert await listed_skills(paths) == adapter.skill_list
        assert adapter.reads == 2


async def test_a_session_with_no_transcript_is_read_on_every_list(paths: Paths) -> None:
    adapter = CountingSkills()
    async with running_daemon(paths, adapter):
        sid = await new_session(paths)
        await call(paths, "session.stop", {"sessionId": sid})
        await listed_skills(paths)
        await listed_skills(paths)
    assert adapter.reads == 2

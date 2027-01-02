"""`hage search` through the CLI: the hits by section with a key, the filters, `context`,
`index`/`unindex`, `resume` with `--model` and `--effort`, and the access level of each form."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_message_feed import FeedAdapter, said, write

from hage import extension_host
from hage.adapters.base import Discovered
from hage.cli import RemoteError, _main
from hage.daemon import AGENT_NOT_GRANTED
from hage.extension_host import BUILTINS

ID = "search"
PROMPT = "Fix the failing test"


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


@pytest.fixture
def adapter() -> FeedAdapter:
    """Reads a transcript's messages, which the index set needs."""
    return FeedAdapter()


async def hage(paths, *argv) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def made(paths, **params) -> str:
    result = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp/ledger-svc", **params})
    return result["sessionId"]


async def sweep(daemon) -> None:
    await daemon.sweep()
    await daemon.extensions.drain()


class Disk:
    """Transcripts the fake agent keeps on disk, and what its scan finds."""

    def __init__(self, adapter: FeedAdapter, root: Path) -> None:
        self.root = root
        self.rows: list[Discovered] = []
        self.prompts: dict[str, str] = {}
        adapter.inventory_sessions = lambda: iter(self.rows)
        adapter.inventory_label = lambda row: {
            "agentTitle": None,
            "firstPrompt": self.prompts[row.agent_session_id],
        }

    def add(self, sid: str, *updates, cwd: str = "/work/billing") -> Path:
        path = self.root / f"{sid}.jsonl"
        write(path, *(updates or (said(PROMPT),)))
        self.rows.append(Discovered(sid, str(path), cwd, time.time()))
        self.prompts[sid] = PROMPT
        return path


async def until(check, seconds: float = 5.0):
    deadline = time.monotonic() + seconds
    while True:
        value = await check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the search extension")
        await asyncio.sleep(0.02)


async def scanned(paths) -> None:
    await call(paths, f"ext.{ID}.rescan")

    async def ready():
        view = await call(paths, f"ext.{ID}.disk")
        return (
            view if view["snapshot"]["inventoryId"] and not view["snapshot"]["scanning"] else None
        )

    await until(ready)


async def search_rpc(paths, query: str = "", **params) -> dict:
    return await call(paths, f"ext.{ID}.search", {"query": query, **params})


def hit(key, level, score=None, match="text"):
    return {
        "key": key,
        "place": "live",
        "title": f"title {key}",
        "snippet": "",
        "match": match,
        "level": level,
        "score": score,
    }


def rendered(section, query="bill", meaning=None):
    from hage.extensions.search.cli import render

    result = {"sessions": section, **({"meaning": meaning} if meaning else {})}
    return render("search", result, query, False).text.splitlines()


def test_a_hit_line_carries_its_match_tag_and_meaning_score():
    lines = rendered(
        {
            "count": 3,
            "offset": 0,
            "exactTotal": 1,
            "relatedTotal": 2,
            "hits": [
                hit("a", "exact", 0.62),
                hit("b", "meaning", 0.55, match="meaning"),
                hit("c", "words"),
            ],
        }
    )
    assert lines == [
        "sessions  3 hits",
        "  Exact words · 1",
        "  a  live · exact · 62%  title a",
        "  Related · 2",
        "  b  live · meaning · 55%  title b",
        "  c  live · all words  title c",
    ]


def test_a_page_says_its_range_and_shows_only_the_separators_of_its_levels():
    hits = [hit(f"k{n}", "words", 0.5) for n in range(20)]
    section = {"count": 105, "offset": 20, "exactTotal": 4, "relatedTotal": 101, "hits": hits}
    lines = rendered(section)
    assert lines[0] == "sessions  105 hits, 21–40 shown"
    assert lines[1] == "  Related · 101" and "Exact words" not in "\n".join(lines)


def test_one_level_alone_has_no_separator_and_most_recent_has_none():
    alone = {
        "count": 1,
        "offset": 0,
        "exactTotal": 0,
        "relatedTotal": 1,
        "hits": [hit("a", "words")],
    }
    assert rendered(alone) == ["sessions  1 hits", "  a  live · all words  title a"]
    recent = {"count": 2, "offset": 0, "hits": [hit("b", "meaning", 0.5), hit("a", "exact")]}
    assert [line for line in rendered(recent) if "·" in line and "live" not in line] == []


def test_a_page_past_the_end_says_so():
    section = {"count": 25, "offset": 40, "exactTotal": 25, "relatedTotal": 0, "hits": []}
    assert rendered(section) == ["sessions  25 hits, none from 41"]


async def test_last_activity_counts_back_from_as_of_so_the_pages_share_one_border(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        old, new = await made(paths, name="billing-old"), await made(paths, name="billing-new")
        daemon.store.set_activity(old, 1_000_000)
        daemon.store.set_activity(new, 1_000_100)
        await sweep(daemon)
        found = []
        for as_of in (1_000_100, 1_000_100, None):
            filters = {"lastActivity": 100, "asOf": as_of}
            out = await call(paths, "ext.search.search", {"query": "billing", "filters": filters})
            found.append(sorted(h["sessionId"] for h in out["sessions"]["hits"]))
    assert found == [sorted([old, new]), sorted([old, new]), []]


async def test_an_empty_query_answers_no_meaning_entry_even_with_meaning_search_off(
    paths, adapter, monkeypatch
):
    monkeypatch.setenv("HAGE_INFERENCE", "off")
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await sweep(daemon)
        empty = await call(paths, "ext.search.search", {"query": ""})
        worded = await call(paths, "ext.search.search", {"query": "billing"})
    assert "meaning" not in empty
    assert worded["meaning"] == {"on": False, "reason": "HAGE_INFERENCE=off"}


def test_sort_and_page_are_the_params_of_the_search():
    from hage.extensions.search.cli import Usage, parse

    _, params, _ = parse(["bill", "--sort", "recent", "--page", "3", "--limit", "10"])
    assert (params["sort"], params["offset"], params["limitPerKind"]) == ("recent", 20, 10)
    _, params, _ = parse(["bill"])
    assert (params["sort"], params["offset"]) == ("best", 0)
    with pytest.raises(Usage, match="--sort is best or recent"):
        parse(["bill", "--sort", "newest"])
    with pytest.raises(Usage, match="--page takes a number from 1"):
        parse(["bill", "--page", "0"])


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_a_help_word_after_the_separator_is_query_text(flag):
    from hage.extensions.search.cli import parse

    assert parse(["--", flag])[1]["query"] == flag
    assert parse(["bill", "--", flag])[1]["query"] == f"bill {flag}"
    assert parse(["index", "--", flag])[1]["targets"] == [flag]
    assert parse(["unindex", "--", flag])[1]["targets"] == [flag]
    assert parse(["context", "--", flag])[1]["hit"] == {"key": flag}
    assert parse(["resume", "--", flag])[1]["key"] == flag


@pytest.mark.parametrize(
    "argv",
    [["-h"], ["--help"], ["bill", "-h"], ["index", "--help"], ["context", "-h"], ["resume", "-h"]],
)
def test_a_help_word_before_the_separator_asks_for_help(argv):
    from hage.extensions.search.cli import parse

    assert parse(argv)[0] == "help"


async def test_a_help_word_after_the_separator_is_searched_for(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        assert await hage(paths, "search", "--", "-h") == 0
    out = capsys.readouterr().out
    assert "hage search <query>" not in out and "no hits for '-h'" in out


async def test_hits_are_grouped_by_section_with_the_key_of_each(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        agent_session_id = daemon.store.get(sid).agent_session_id
        assert await hage(paths, "search", "billing") == 0
    out = capsys.readouterr().out
    assert "sessions" in out
    assert f"fake/{agent_session_id}" in out
    assert "live" in out and "billing-api" in out


async def test_the_output_says_meaning_search_is_off_and_why(paths, adapter, capsys, monkeypatch):
    monkeypatch.setenv("HAGE_INFERENCE", "off")
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await sweep(daemon)
        assert await hage(paths, "search", "billing") == 0
    assert capsys.readouterr().out.splitlines()[0] == "meaning search off: HAGE_INFERENCE=off"


async def test_json_says_meaning_search_is_off_in_the_result(paths, adapter, capsys, monkeypatch):
    monkeypatch.setenv("HAGE_INFERENCE", "off")
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await sweep(daemon)
        assert await hage(paths, "search", "billing", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["meaning"] == {"on": False, "reason": "HAGE_INFERENCE=off"}
    assert [h["title"] for h in result["sessions"]["hits"]] == ["tmp/ledger-svc"]


async def test_json_is_the_search_result_with_its_hits(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        agent_session_id = daemon.store.get(sid).agent_session_id
        assert await hage(paths, "search", "billing", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    (hit,) = result["sessions"]["hits"]
    assert hit["key"] == f"fake/{agent_session_id}" and hit["sessionId"] == sid


async def test_kind_narrows_the_sections(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await call(paths, "task.new", {"description": "Billing cleanup"})
        await sweep(daemon)
        assert await hage(paths, "search", "billing", "--kind", "tasks", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert [k for k in result if k != "meaning"] == ["tasks"]
    assert result["tasks"]["count"] == 1


async def test_since_drops_the_sessions_idle_for_longer(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        new = await made(paths, name="billing-new")
        daemon.store.set_activity(new, time.time())
        old = await made(paths, name="billing-old")
        daemon.store.set_activity(old, time.time() - 30 * 86400)
        await sweep(daemon)
        assert await hage(paths, "search", "billing", "--since", "7d", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert [h["sessionId"] for h in result["sessions"]["hits"]] == [new]


async def test_limit_caps_the_hits_of_each_section(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-a")
        await made(paths, name="billing-b")
        await sweep(daemon)
        assert await hage(paths, "search", "billing", "--limit", "1", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["sessions"]["count"] == 2 and len(result["sessions"]["hits"]) == 1


async def test_sort_recent_and_page_walk_the_hits_newest_first(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        made_ids = [await made(paths, name=f"billing-{n}") for n in range(3)]
        for n, sid in enumerate(made_ids):
            daemon.store.set_activity(sid, time.time() - 3600 * (3 - n))
        await sweep(daemon)
        pages = []
        for page in ("1", "2", "3"):
            argv = ("search", "billing", "--sort", "recent", "--limit", "1", "--page", page)
            assert await hage(paths, *argv, "--json") == 0
            pages.append(json.loads(capsys.readouterr().out)["sessions"])
    assert [p["hits"][0]["sessionId"] for p in pages] == made_ids[::-1]
    assert [p["offset"] for p in pages] == [0, 1, 2] and {p["count"] for p in pages} == {3}


async def test_a_session_scope_gives_the_messages_section_only(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        sid = await made(paths, name="billing-api")
        await sweep(daemon)
        assert await hage(paths, "search", "billing", "--session", sid, "--json") == 0
    assert [k for k in json.loads(capsys.readouterr().out) if k != "meaning"] == ["messages"]


async def test_help_prints_the_usage(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        assert await hage(paths, "search", "--help") == 0
    out = capsys.readouterr().out
    assert "hage search <query>" in out and "hage search resume" in out


async def test_a_bad_since_is_refused_with_the_reason(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        assert await hage(paths, "search", "billing", "--since", "soon") != 0
    assert "--since" in capsys.readouterr().err


async def test_index_then_unindex_say_what_changed(paths, adapter, tmp_path, capsys):
    disk = Disk(adapter, tmp_path)
    disk.add("d-1")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        assert await hage(paths, "search", "index", "fake/d-1") == 0
        picked = capsys.readouterr().out

        async def read_done():
            view = await call(paths, f"ext.{ID}.disk")
            return view["groups"][0]["sessions"][0]["state"] == "indexed" or None

        await until(read_done)
        assert await hage(paths, "search", "unindex", "fake/d-1") == 0
        removed = capsys.readouterr().out
        assert await hage(paths, "search", "index", "fake/nope") != 0
    assert "fake/d-1" in picked
    assert "fake/d-1" in removed


async def test_context_shows_the_messages_around_a_message_hit(paths, adapter, tmp_path, capsys):
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"), said("check the rounding"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        assert await hage(paths, "search", "index", "fake/d-1") == 0

        async def found():
            hits = (await search_rpc(paths, "rounding", kinds=["messages"]))["messages"]["hits"]
            return hits

        (hit,) = await until(found)
        assert await hage(paths, "search", "context", hit["key"], "--around", "1") == 0
    out = capsys.readouterr().out
    assert "ledger totals are off" in out and "check the rounding" in out


def at_rest(path: Path) -> None:
    """A transcript last written an hour ago: a Resume does not wait for a writer."""
    old = time.time() - 3600
    os.utime(path, (old, old))


async def test_resume_adopts_the_session_then_resumes_it_with_model_and_effort(
    paths, adapter, tmp_path
):
    disk = Disk(adapter, tmp_path)
    at_rest(disk.add("d-1", cwd=str(tmp_path)))
    async with running_daemon(paths, adapter) as daemon:
        await scanned(paths)
        assert (
            await hage(paths, "search", "resume", "fake/d-1", "--model", "m-x", "--effort", "high")
            == 0
        )
        (row,) = (await call(paths, "session.list"))["sessions"]
        config = daemon.store.get(row["sessionId"]).config
    assert row["agentSessionId"] == "d-1"
    assert config["model"] == "m-x" and config["effort"] == "high"


async def test_resume_rpc_passes_model_and_effort_to_the_session(paths, adapter, tmp_path):
    disk = Disk(adapter, tmp_path)
    at_rest(disk.add("d-1", cwd=str(tmp_path)))
    async with running_daemon(paths, adapter) as daemon:
        await scanned(paths)
        out = await call(
            paths,
            f"ext.{ID}.resume",
            {"key": "fake/d-1", "model": "m-y", "effort": "low"},
        )
        config = daemon.store.get(out["sessionId"]).config
    assert out["resumed"] is True
    assert config["model"] == "m-y" and config["effort"] == "low"


async def test_resume_without_a_key_is_refused_with_usage(paths, adapter, capsys):
    async with running_daemon(paths, adapter):
        assert await hage(paths, "search", "resume") != 0
    assert "hage search resume <key>" in capsys.readouterr().err


async def test_an_agent_cannot_resume_while_drive_is_off(paths, adapter, tmp_path, monkeypatch):
    disk = Disk(adapter, tmp_path)
    disk.add("d-1")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        me = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        monkeypatch.setenv("FAKE_SESSION_ID", me["agentSessionId"])
        with pytest.raises(RemoteError) as refused:
            await hage(paths, "search", "resume", "fake/d-1")
    assert refused.value.code == AGENT_NOT_GRANTED
    assert refused.value.data == {"operation": "search resume", "level": "drive", "reason": "off"}


async def test_an_agent_searches_with_a_bare_query_at_read(paths, adapter, monkeypatch, capsys):
    async with running_daemon(paths, adapter) as daemon:
        await made(paths, name="billing-api")
        await sweep(daemon)
        me = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        monkeypatch.setenv("FAKE_SESSION_ID", me["agentSessionId"])
        assert await hage(paths, "search", "billing") == 0
    assert "billing-api" in capsys.readouterr().out


async def test_an_agent_with_read_off_is_refused_a_bare_query(paths, adapter, monkeypatch):
    async with running_daemon(paths, adapter):
        await call(paths, "settings.set", {"agentAccess": {"read": False}})
        me = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        monkeypatch.setenv("FAKE_SESSION_ID", me["agentSessionId"])
        with pytest.raises(RemoteError) as refused:
            await hage(paths, "search", "billing")
    assert refused.value.code == AGENT_NOT_GRANTED
    assert refused.value.data == {"operation": "search", "level": "read", "reason": "off"}


async def test_an_agent_indexes_at_organise_which_is_on_by_default(
    paths, adapter, tmp_path, monkeypatch
):
    disk = Disk(adapter, tmp_path)
    disk.add("d-1")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        me = await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})
        monkeypatch.setenv("FAKE_SESSION_ID", me["agentSessionId"])
        assert await hage(paths, "search", "index", "fake/d-1") == 0


async def test_task_repeats_and_finds_the_sessions_of_each_task(paths, adapter, capsys):
    async with running_daemon(paths, adapter) as daemon:
        first = await call(paths, "task.new", {"description": "Billing cleanup"})
        second = await call(paths, "task.new", {"description": "Billing reports"})
        a = await made(paths, name="billing-a")
        b = await made(paths, name="billing-b")
        await made(paths, name="billing-c")
        await call(paths, "session.assign", {"sessionId": a, "task": first["name"]})
        await call(paths, "session.assign", {"sessionId": b, "task": second["name"]})
        await sweep(daemon)
        argv = ["search", "billing", "--task", first["name"], "--task", second["name"], "--json"]
        assert await hage(paths, *argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert sorted(h["sessionId"] for h in result["sessions"]["hits"]) == sorted([a, b])

"""The built-in `search` extension's sessions On disk: their labels from the last scan, the index
set (read without adopting, read again when the file changes, removed by unindex), and Resume
from a hit, which adopts the session by its binding and then resumes it."""

from __future__ import annotations

import asyncio
import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from conftest import call, running_daemon
from test_message_feed import FeedAdapter, answer, said, write

from hage import extension_api, extension_host
from hage.adapters import transcripts
from hage.adapters.base import Discovered
from hage.client import RemoteError
from hage.extension_host import BUILTINS

ID = "search"
PROMPT = "Fix the failing test"


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


class Disk:
    """Transcripts the fake agent keeps on disk, and what its scan finds."""

    def __init__(self, adapter: FeedAdapter, root: Path) -> None:
        self.root = root
        self.rows: list[Discovered] = []
        self.prompts: dict[str, str] = {}
        self.scans = 0
        adapter.inventory_sessions = self.inventory
        adapter.inventory_label = lambda row: {
            "agentTitle": None,
            "firstPrompt": self.prompts[row.agent_session_id],
        }

    def inventory(self):
        self.scans += 1
        return iter(self.rows)

    def add(self, sid: str, *updates, cwd: str = "/work/billing", prompt: str = PROMPT) -> Path:
        path = self.root / f"{sid}.jsonl"
        write(path, *(updates or (said(prompt),)))
        self.rows.append(Discovered(sid, str(path), cwd, time.time()))
        self.prompts[sid] = prompt
        return path


async def search(paths, query: str = "", **params) -> dict:
    return await call(paths, f"ext.{ID}.search", {"query": query, **params})


async def method(paths, name: str, params: dict | None = None) -> dict:
    return await call(paths, f"ext.{ID}.{name}", params)


async def until(check, seconds: float = 5.0):
    deadline = time.monotonic() + seconds
    while True:
        value = await check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the search extension")
        await asyncio.sleep(0.02)


async def scanned(paths) -> dict:
    """Start a rescan, then wait until its snapshot is there and not scanning."""
    await method(paths, "rescan")

    async def ready():
        view = await method(paths, "disk")
        return (
            view if view["snapshot"]["inventoryId"] and not view["snapshot"]["scanning"] else None
        )

    return await until(ready)


async def indexed_at(paths, key: str) -> float | None:
    view = await method(paths, "disk")
    return next((e["indexedAt"] for e in view["indexSet"] if e["key"] == key), None)


async def indexed_messages(paths, query: str) -> list[dict]:
    async def found():
        hits = (await search(paths, query, kinds=["messages"]))["messages"]["hits"]
        return hits

    return await until(found)


async def test_a_scan_labels_the_sessions_on_disk_and_adopts_none(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", cwd="/work/billing")
    async with running_daemon(paths, adapter):
        view = await scanned(paths)
        out = await search(paths, "billing", kinds=["sessions"])
        sessions = (await call(paths, "session.list"))["sessions"]
    (group,) = view["groups"]
    assert (group["agent"], group["cwd"], group["count"]) == ("fake", "/work/billing", 1)
    assert [s["state"] for s in group["sessions"]] == ["none"]
    (hit,) = out["sessions"]["hits"]
    assert (hit["place"], hit["key"], hit["sessionId"]) == ("disk", "fake/d-1", None)
    assert hit["title"] == PROMPT
    assert sessions == []


async def test_a_disk_session_with_no_title_or_prompt_takes_its_folder_as_title(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", cwd="/work/billing", prompt="")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        out = await search(paths, "billing", kinds=["sessions"])
    (hit,) = out["sessions"]["hits"]
    assert hit["title"] == "work/billing"


async def test_search_never_starts_a_scan(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1")
    async with running_daemon(paths, adapter):
        await search(paths, "Fix", kinds=["sessions"])
        await method(paths, "disk")
    assert disk.scans == 0


async def test_an_indexed_session_is_searched_by_its_messages_and_stays_unadopted(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"), answer("the rounding is wrong"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        picked = await method(paths, "index", {"targets": ["fake/d-1"]})
        (hit,) = await indexed_messages(paths, "rounding")
        sessions = (await call(paths, "session.list"))["sessions"]
    assert picked["picked"] == ["fake/d-1"] and picked["skipped"] == []
    assert (hit["place"], hit["binding"], hit["sessionId"]) == ("disk", "fake/d-1", None)
    assert (hit["role"], hit["match"], hit["transcriptGone"]) == ("agent", "text", False)
    assert sessions == []


async def test_a_changed_file_is_read_again_on_the_next_open(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    path = disk.add("d-1", said("the ledger totals are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await indexed_messages(paths, "ledger")
        write(path, answer("the carry column was dropped"))
        await method(paths, "disk")
        (hit,) = await indexed_messages(paths, "carry column")
    assert hit["binding"] == "fake/d-1"


async def _messages_of(paths, query: str, count: int) -> bool:
    hits = (await search(paths, query, kinds=["messages"]))["messages"]["hits"]
    return len(hits) == count


async def test_a_folder_or_path_target_picks_the_sessions_below_it(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1")
    disk.add("d-2")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        by_folder = await method(paths, "index", {"targets": [str(tmp_path)]})
        by_key = await method(paths, "index", {"targets": ["fake/d-2"]})
        view = await method(paths, "disk")
        await until(lambda: _messages_of(paths, "Fix", 2))
    assert sorted(by_folder["picked"]) == ["fake/d-1", "fake/d-2"]
    assert by_key["picked"] == []
    assert [i["key"] for i in view["indexSet"]] == ["fake/d-1", "fake/d-2"]


async def test_unindex_takes_the_messages_out_and_keeps_the_label(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await indexed_messages(paths, "ledger")
        removed = await method(paths, "unindex", {"targets": ["fake/d-1"]})
        messages = (await search(paths, "ledger", kinds=["messages"]))["messages"]["hits"]
        labels = (await search(paths, "Fix", kinds=["sessions"]))["sessions"]["hits"]
    assert removed["removed"] == ["fake/d-1"]
    assert messages == []
    assert [h["key"] for h in labels] == ["fake/d-1"]


async def test_resume_adopts_a_disk_hit_by_its_binding_then_resumes_it(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    path = disk.add("d-1", cwd=str(tmp_path))
    old = time.time() - 3600
    os.utime(path, (old, old))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        out = await method(paths, "resume", {"key": "fake/d-1"})
        sessions = (await call(paths, "session.list"))["sessions"]
        (hit,) = (await search(paths, tmp_path.name, kinds=["sessions"]))["sessions"]["hits"]
    assert out["adopted"] is True and out["resumed"] is True and out["pending"] is False
    (row,) = sessions
    assert (row["sessionId"], row["agentSessionId"]) == (out["sessionId"], "d-1")
    assert (hit["place"], hit["sessionId"]) == ("live", row["sessionId"])


async def test_resume_refuses_a_session_that_is_not_on_disk(paths, tmp_path):
    adapter = FeedAdapter()
    Disk(adapter, tmp_path)
    async with running_daemon(paths, adapter):
        await scanned(paths)
        with pytest.raises(RemoteError, match="not in the last On disk scan"):
            await method(paths, "resume", {"key": "fake/nope"})


async def test_the_picker_shows_a_session_hage_holds_with_its_place_and_counts_it(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    path = disk.add("d-1", cwd=str(tmp_path))
    disk.add("d-2", cwd=str(tmp_path))
    old = time.time() - 3600
    os.utime(path, (old, old))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "resume", {"key": "fake/d-1"})
        view = await method(paths, "disk")
        out = await method(paths, "index", {"targets": ["fake/d-1"]})
    (group,) = view["groups"]
    by_key = {s["key"]: s for s in group["sessions"]}
    assert (by_key["fake/d-1"]["state"], by_key["fake/d-1"]["place"]) == ("held", "live")
    assert by_key["fake/d-2"]["state"] == "none"
    assert (group["count"], group["indexed"], group["inHage"]) == (2, 0, 1)
    assert [(a["agent"], a["count"], a["inHage"]) for a in view["agents"]] == [("fake", 2, 1)]
    assert out["picked"] == [] and out["skipped"][0]["reason"] == "hage holds it: searched already"


async def test_index_names_a_session_that_is_not_in_the_scan(paths, tmp_path):
    adapter = FeedAdapter()
    Disk(adapter, tmp_path).add("d-1")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        out = await method(paths, "index", {"targets": ["fake/other"]})
    assert out["picked"] == []
    assert out["skipped"] == [{"target": "fake/other", "reason": "not in the last scan"}]


async def test_the_picker_shows_what_is_indexed(paths, tmp_path):
    adapter = FeedAdapter()
    Disk(adapter, tmp_path).add("d-1", said("the ledger totals are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})

        async def read_done():
            view = await method(paths, "disk")
            return view if view["groups"][0]["sessions"][0]["state"] == "indexed" else None

        view = await until(read_done)
    (group,) = view["groups"]
    assert (group["count"], group["indexed"]) == (1, 1)
    assert [s["state"] for s in group["sessions"]] == ["indexed"]
    (entry,) = view["indexSet"]
    assert (entry["key"], entry["inSnapshot"], entry["state"]) == ("fake/d-1", True, "ok")


async def test_an_indexed_session_whose_file_is_gone_keeps_its_text(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    path = disk.add("d-1", said("the ledger totals are off"), answer("the rounding is wrong"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await indexed_messages(paths, "rounding")
        path.unlink()
        disk.rows.clear()
        await scanned(paths)
        (hit,) = await indexed_messages(paths, "rounding")
        view = await method(paths, "disk")
    assert (hit["transcriptGone"], hit["binding"]) == (True, "fake/d-1")
    assert [e["state"] for e in view["indexSet"]] == ["gone"]


async def test_a_new_search_index_reads_the_index_set_again(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"), answer("the rounding is wrong"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await indexed_messages(paths, "rounding")
    (paths.home / "search.db").unlink()
    async with running_daemon(paths, adapter):
        await scanned(paths)
        (hit,) = await indexed_messages(paths, "rounding")
    assert hit["binding"] == "fake/d-1"


class SharedStore:
    def __init__(self, adapter: FeedAdapter, root: Path) -> None:
        self.store = root / "store.db"
        self.store.write_bytes(b"store")
        self.disk = Disk(adapter, root)
        adapter.read_path_for = lambda sid: f"{self.store}/{sid}"
        adapter.read_session = lambda path, cursor, budget=None: transcripts.read_delta(
            str(root / f"{os.path.basename(path)}.jsonl"), cursor, lambda r: [r], budget
        )

    def add(self, sid: str, *updates) -> Path:
        path = self.disk.add(sid, *updates)
        self.disk.rows[-1] = Discovered(
            sid, None, "/work/billing", self.disk.rows[-1].last_activity_at
        )
        return path

    def write(self, sid: str, path: Path, *updates, at: float) -> None:
        write(path, *updates)
        self.store.write_bytes(self.store.read_bytes() + b".")
        self.disk.rows = [
            Discovered(
                r.agent_session_id,
                None,
                r.cwd,
                at if r.agent_session_id == sid else r.last_activity_at,
            )
            for r in self.disk.rows
        ]


async def test_a_session_in_a_shared_store_is_indexed_and_is_not_gone(paths, tmp_path):
    adapter = FeedAdapter()
    shared = SharedStore(adapter, tmp_path)
    shared.add("d-1", said("the ledger totals are off"), answer("the rounding is wrong"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        (hit,) = await indexed_messages(paths, "rounding")
        view = await method(paths, "disk")
    assert (hit["binding"], hit["transcriptGone"]) == ("fake/d-1", False)
    assert [e["state"] for e in view["indexSet"]] == ["ok"]


async def test_a_write_to_another_session_of_the_store_does_not_index_a_session_again(
    paths, tmp_path
):
    adapter = FeedAdapter()
    shared = SharedStore(adapter, tmp_path)
    shared.add("d-1", said("the ledger totals are off"))
    second = shared.add("d-2", said("the invoice dates are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1", "fake/d-2"]})
        await indexed_messages(paths, "ledger")
        await indexed_messages(paths, "invoice")
        before = {
            key: await until(lambda key=key: indexed_at(paths, key))
            for key in ("fake/d-1", "fake/d-2")
        }
        shared.write("d-2", second, answer("the carry column was dropped"), at=time.time() + 5)
        await scanned(paths)

        async def read_again():
            return await indexed_at(paths, "fake/d-2") > before["fake/d-2"]

        await until(read_again)
        await indexed_messages(paths, "carry column")
        assert await indexed_at(paths, "fake/d-1") == before["fake/d-1"]


async def test_the_first_search_does_not_index_a_session_again(paths, tmp_path):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"))
    disk.add("d-2", said("the invoice dates are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        first = await until(lambda: indexed_at(paths, "fake/d-1"))
        await indexed_messages(paths, "ledger")
        await method(paths, "index", {"targets": ["fake/d-2"]})
        await until(lambda: indexed_at(paths, "fake/d-2"))
        assert await indexed_at(paths, "fake/d-1") == first


SETTLE_LIMIT = 30.0  # a safety net: a healthy run settles in milliseconds


class WatchedLock:
    """Stands in for `OnDisk.lock`. `waiting` is set when a thread has to wait for the lock."""

    def __init__(self, lock) -> None:
        self.lock = lock
        self.waiting = threading.Event()

    def __enter__(self) -> WatchedLock:
        if not self.lock.acquire(blocking=False):
            self.waiting.set()
            self.lock.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.lock.release()


class Landing:
    """Lands one unindex inside the reader thread's write of a pick's state, and holds that
    write until the unindex has finished or is waiting for the lock. The fixed code writes
    under the lock, so the unindex waits there; the unfixed code lets it run through first."""

    def __init__(self, paths, real_put) -> None:
        self.paths = paths
        self.real_put = real_put
        self.target: str | None = None
        self.owner = None
        self.landing: threading.Thread | None = None
        self.written = threading.Event()
        self.error: BaseException | None = None

    def arm(self, target: str) -> None:
        self.target = target

    def put(self, state, key: str, value) -> None:
        owner = self.owner
        if self.target is None or owner is None or threading.current_thread() is not owner.reader:
            self.real_put(state, key, value)
            return
        target, self.target = self.target, None
        owner.lock = WatchedLock(owner.lock)
        self.landing = threading.Thread(target=self._unindex, args=(target,), daemon=True)
        self.landing.start()
        try:
            self._settle(owner.lock)
            self.real_put(state, key, value)
        except BaseException as exc:
            self.error = exc
            raise
        finally:
            self.written.set()

    def _settle(self, lock: WatchedLock) -> None:
        deadline = time.monotonic() + SETTLE_LIMIT
        while not (lock.waiting.is_set() or not self.landing.is_alive()):
            if time.monotonic() > deadline:
                raise AssertionError("the unindex neither finished nor waited for the lock")
            time.sleep(0.001)

    def _unindex(self, target: str) -> None:
        asyncio.run(call(self.paths, f"ext.{ID}.unindex", {"targets": [target]}))

    async def done(self) -> None:
        async def written() -> bool:
            return self.written.is_set()

        async def finished() -> bool:
            return not self.landing.is_alive()

        await until(written)
        await until(finished)
        assert self.error is None, f"the landing did not settle: {self.error!r}"


@pytest.fixture
def landing(paths, monkeypatch) -> Landing:
    real_put = extension_host._StateView.put
    real_rpc = extension_host.Backend.rpc
    landing = Landing(paths, real_put)

    def rpc(self, name, fn, params, result, web, public) -> None:
        if self.id == ID and name == "disk":
            landing.owner = fn.__self__  # the OnDisk whose `view` is the `disk` rpc
        real_rpc(self, name, fn, params, result, web, public)

    def put(state, key: str, value) -> None:
        landing.put(state, key, value)

    monkeypatch.setattr(extension_host.Backend, "rpc", rpc)
    monkeypatch.setattr(extension_host._StateView, "put", put)
    return landing


async def test_an_unindex_that_lands_in_the_first_pass_of_a_new_index_keeps_the_pick_gone(
    paths, tmp_path, landing
):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await indexed_messages(paths, "ledger")
        await until(lambda: indexed_at(paths, "fake/d-1"))
    (paths.home / "search.db").unlink()
    landing.arm("fake/d-1")
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await landing.done()
        view = await method(paths, "disk")
    assert [e["key"] for e in view["indexSet"]] == []


async def test_an_unindex_that_lands_at_the_end_of_a_read_keeps_the_pick_gone(
    paths, tmp_path, landing
):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        landing.arm("fake/d-1")
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await landing.done()
        view = await method(paths, "disk")
    assert [e["key"] for e in view["indexSet"]] == []


PAGE_BYTES = 2048  # a few messages a page: the transcript below takes several pages


async def test_an_unindex_and_reindex_between_pages_keeps_the_new_pick_whole(
    paths, tmp_path, monkeypatch
):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add(
        "d-1", said("zephyrfirst opening line"), *(said(f"filler {n} " * 8) for n in range(40))
    )
    real_disk = extension_api._Transcripts.disk
    paused: list[bool] = []

    def page(self, agent, agent_session_id, cursor=None, budget=0):
        if cursor is not None and agent_session_id == "d-1" and not paused:
            paused.append(True)
            asyncio.run(call(paths, f"ext.{ID}.unindex", {"targets": ["fake/d-1"]}))
            asyncio.run(call(paths, f"ext.{ID}.index", {"targets": ["fake/d-1"]}))
        return real_disk(self, agent, agent_session_id, cursor, PAGE_BYTES)

    monkeypatch.setattr(extension_api._Transcripts, "disk", page)
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await until(lambda: indexed_at(paths, "fake/d-1"))
        hits = (await search(paths, "zephyrfirst", kinds=["messages"]))["messages"]["hits"]
    assert paused, "the read never reached a second page"
    assert hits


@pytest.fixture
def on_disk(monkeypatch) -> list:
    """The daemon's `OnDisk`, taken from the `disk` rpc it registers."""
    found: list = []
    real_rpc = extension_host.Backend.rpc

    def rpc(self, name, fn, params, result, web, public) -> None:
        if self.id == ID and name == "disk":
            found.append(fn.__self__)
        real_rpc(self, name, fn, params, result, web, public)

    monkeypatch.setattr(extension_host.Backend, "rpc", rpc)
    return found


def held_by(owner, binding: str) -> list[str]:
    """The attributes of `owner` that keep a dict or set entry for the binding."""
    return [
        name
        for name, value in vars(owner).items()
        if isinstance(value, (dict, set)) and binding in value
    ]


async def test_unindex_and_reindex_keep_no_per_binding_state_once_no_read_runs(
    paths, tmp_path, on_disk
):
    adapter = FeedAdapter()
    disk = Disk(adapter, tmp_path)
    disk.add("d-1", said("the ledger totals are off"))
    async with running_daemon(paths, adapter):
        await scanned(paths)
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await until(lambda: indexed_at(paths, "fake/d-1"))
        await method(paths, "unindex", {"targets": ["fake/d-1"]})
        await method(paths, "index", {"targets": ["fake/d-1"]})
        await until(lambda: indexed_at(paths, "fake/d-1"))
        await method(paths, "unindex", {"targets": ["fake/d-1"]})
        (owner,) = on_disk
    assert held_by(owner, "fake/d-1") == []

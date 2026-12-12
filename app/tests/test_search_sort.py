"""The order of a kind's hits (#905): Best match (exact words, then related by closest topic),
Most recent, the pages of a kind, and the meaning cut. The fake embedder of
`test_search_meaning` stands in for the model."""

from __future__ import annotations

import asyncio
import shutil
import sys
import time
import types

import pytest
from conftest import call, running_daemon
from test_search_meaning import FakeEmbedder, doc, embed_all, ids, make_meaning, search

from hage import extension_host
from hage.extension_host import BUILTINS
from hage.inference import Inference

# Similarities to "invoice april" (only "invoice" has a direction): 1.0 for a text with
# "invoice" and no other known word, 0.99 payment, 0.95 fee, 0.45 half, 0.32 for
# "invoice sunset sunset sunset".
DOCS = [
    doc("exact-old", "invoice april", last=1.0),
    doc("exact-new", "an invoice april note", last=2.0),
    doc("words-near", "april invoice", last=3.0),
    doc("words-far", "april invoice sunset sunset sunset", last=9.0),
    doc("meant-payment", "payment", last=8.0),
    doc("meant-fee", "fee", last=4.0),
    doc("meant-half", "half", last=7.0),
    doc("sunny", "sunset", last=6.0),
]


@pytest.fixture
def world(tmp_path):
    index = search.Index(tmp_path / "search.db")
    index.sync("sessions", DOCS)
    mean = make_meaning(tmp_path)
    mean.load()
    embed_all(index, mean)
    return index, mean


def section(index, mean, **params):
    params.setdefault("meaning", mean)
    return index.search("invoice april", kinds=("sessions",), **params)["sessions"]


def test_best_match_puts_exact_words_first_then_related_by_closest_topic(world):
    index, mean = world
    out = section(index, mean)
    keys = [h["key"] for h in out["hits"]]
    assert set(keys[:2]) == {"exact-old", "exact-new"}
    assert keys[2:] == ["words-near", "meant-payment", "meant-fee", "words-far"]
    assert [h["level"] for h in out["hits"]] == ["exact"] * 2 + [
        "words",
        "meaning",
        "meaning",
        "words",
    ]
    assert (out["count"], out["exactTotal"], out["relatedTotal"]) == (6, 2, 4)


def test_each_hit_carries_its_meaning_score(world):
    index, mean = world
    scores = {h["key"]: h["score"] for h in section(index, mean)["hits"]}
    assert scores["meant-payment"] == pytest.approx(0.99, abs=0.005)
    assert scores["words-near"] == pytest.approx(1.0, abs=0.005)
    assert scores["words-far"] == pytest.approx(0.32, abs=0.005)


def test_without_a_query_vector_related_keeps_the_word_order(world):
    index, _ = world
    out = section(index, None, meaning=None)
    keys = [h["key"] for h in out["hits"]]
    assert set(keys[:2]) == {"exact-old", "exact-new"}
    assert keys[2:] == ["words-near", "words-far"]
    assert {h["score"] for h in out["hits"]} == {None}
    assert (out["exactTotal"], out["relatedTotal"]) == (2, 2)


def test_a_query_with_fewer_than_three_text_hits_keeps_the_gate(world):
    index, mean = world
    out = index.search("payment", kinds=("sessions",), meaning=mean)["sessions"]
    assert [h["level"] for h in out["hits"]][0] == "exact"
    assert len([h for h in out["hits"] if h["level"] == "meaning"]) <= 5


def test_most_recent_mixes_word_and_meaning_hits_newest_first(world):
    index, mean = world
    out = section(index, mean, sort="recent")
    assert [h["key"] for h in out["hits"]] == [
        "words-far",
        "meant-payment",
        "meant-fee",
        "words-near",
        "exact-new",
        "exact-old",
    ]
    assert out["count"] == 6 and "exactTotal" not in out


def test_an_empty_query_has_no_match_level(world):
    index, mean = world
    out = index.search("", kinds=("sessions",), places=("live",), meaning=mean)["sessions"]
    assert out["count"] == len(DOCS)
    assert {h["level"] for h in out["hits"]} == {None}


@pytest.mark.parametrize("sort", ["best", "recent"])
def test_the_pages_of_a_kind_are_the_whole_list_cut_in_order(world, sort):
    index, mean = world
    whole = [h["key"] for h in section(index, mean, sort=sort, limit=200)["hits"]]
    pages = []
    for offset in range(0, 8, 4):
        page = section(index, mean, sort=sort, limit=4, offset=offset)
        assert page["offset"] == offset and page["count"] == 6
        pages.append([h["key"] for h in page["hits"]])
    assert [len(p) for p in pages] == [4, 2]
    assert sum(pages, []) == whole and len(set(whole)) == 6


def test_the_totals_of_the_levels_are_over_the_whole_list(world):
    index, mean = world
    page = section(index, mean, limit=2, offset=2)
    assert [h["level"] for h in page["hits"]] == ["words", "meaning"]
    assert (page["exactTotal"], page["relatedTotal"]) == (2, 4)


def test_the_cut_decides_which_meaning_hits_show(world):
    index, mean = world
    strict = ids({"sessions": section(index, mean, cut=0.96)})
    loose = ids({"sessions": section(index, mean, cut=0.45)})
    assert "meant-fee" not in strict and "meant-payment" in strict
    assert "meant-half" in loose and "sunny" not in loose


# ---------------------------------------------------------------- through the daemon


class Quiet:
    """The model of model summaries: the search extension only needs it to be on."""

    def complete(self, system: str, user: str) -> str:
        return ""


@pytest.fixture
def meaning_on(tmp_path, paths, monkeypatch):
    """The search extension alone, meaning search on, and a fetched fake model."""
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / "search", builtins / "search")
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)
    monkeypatch.setenv("HAGE_INFERENCE", "on")
    fake = types.ModuleType("model2vec")

    class StaticModel:
        dim = FakeEmbedder.dims

        @classmethod
        def from_pretrained(cls, directory):
            return cls()

        def encode(self, texts, use_multiprocessing=False):
            return FakeEmbedder().embed(texts)

    fake.StaticModel = StaticModel
    monkeypatch.setitem(sys.modules, "model2vec", fake)
    model_dir = paths.home / "search-model" / "potion-base-32M"
    model_dir.mkdir(parents=True)
    for name in ("config.json", "tokenizer.json", "model.safetensors"):
        (model_dir / name).write_text("")
    return Inference(Quiet())


async def rpc(paths, query, **params):
    return await call(paths, "ext.search.search", {"query": query, "kinds": ["sessions"], **params})


async def embedded(paths, query, name):
    """The search once `name` is a meaning hit: the worker embeds in the background."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        out = await rpc(paths, query)
        if name in names(out, "meaning"):
            return out
        await asyncio.sleep(0.05)
    raise AssertionError(f"{name} was never a meaning hit")


SESSIONS: dict[str, str] = {}


async def named(daemon, paths, *wanted):
    """A session for each name; each later one has the newer activity."""
    SESSIONS.clear()
    for n, name in enumerate(wanted):
        made = await call(paths, "session.new", {"agent": "fake", "cwd": "/w", "name": name})
        daemon.store.set_activity(made["sessionId"], 1_000_000 + n)
        SESSIONS[made["sessionId"]] = name
    await daemon.sweep()


def names(out, level=None):
    hits = out["sessions"]["hits"]
    return [SESSIONS[h["sessionId"]] for h in hits if level in (None, h["level"])]


async def test_the_meaning_cut_setting_applies_to_the_next_search(paths, adapter, meaning_on):
    async with running_daemon(paths, adapter, inference=meaning_on) as daemon:
        await named(daemon, paths, "invoice-1", "invoice-2", "invoice-3", "bill", "half")
        out = await embedded(paths, "invoice", "bill")
        assert names(out, "meaning") == ["bill"]
        await call(paths, "settings.set", {"extensions": {"search": {"meaningCut": 45}}})
        assert names(await rpc(paths, "invoice"), "meaning") == ["bill", "half"]
        await call(paths, "settings.set", {"extensions": {"search": {"meaningCut": 65}}})
        assert names(await rpc(paths, "invoice"), "meaning") == []


async def test_the_first_search_after_a_restart_loads_the_model(paths, adapter, meaning_on):
    async with running_daemon(paths, adapter, inference=meaning_on) as daemon:
        await named(daemon, paths, "invoice-1", "invoice-2", "invoice-3", "bill")
        await embedded(paths, "invoice", "bill")
    async with running_daemon(paths, adapter, inference=meaning_on):
        out = await rpc(paths, "invoice")
    assert out["meaning"] == {"on": True, "reason": None}
    assert names(out, "meaning") == ["bill"]


async def test_a_short_query_says_meaning_search_did_not_run(paths, adapter, meaning_on):
    async with running_daemon(paths, adapter, inference=meaning_on) as daemon:
        await named(daemon, paths, "invoice-1")
        out = await rpc(paths, "in")
    assert out["meaning"] == {"on": False, "reason": "the query is under 3 characters"}


async def test_the_rpc_takes_the_sort_and_the_offset(paths, adapter, meaning_on):
    async with running_daemon(paths, adapter, inference=meaning_on) as daemon:
        await named(daemon, paths, "invoice-1", "invoice-2", "invoice-3", "bill")
        await embedded(paths, "invoice", "bill")
        recent = await rpc(paths, "invoice", sort="recent", limitPerKind=2, offset=2)
        best = await rpc(paths, "invoice", limitPerKind=2, offset=2)
    assert recent["sessions"]["offset"] == 2 and recent["sessions"]["count"] == 4
    assert names(recent) == ["invoice-2", "invoice-1"]
    assert names(best, "meaning") == ["bill"] and best["sessions"]["exactTotal"] == 3

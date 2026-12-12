"""The meaning layer of the built-in `search` extension: chunk vectors, the mix and cuts per kind,
the model's lifecycle and its fetch. A fake embedder stands in for the model: nothing downloads."""

from __future__ import annotations

import importlib.util
import io
import re
import sqlite3
import sys
import threading
import time
import urllib.request
from contextlib import closing

import pytest

from hage.extension_host import BUILTINS

np = pytest.importorskip("numpy")

_folder = BUILTINS / "search"
_spec = importlib.util.spec_from_file_location(
    "search_meaning_under_test", _folder / "daemon.py", submodule_search_locations=[str(_folder)]
)
search = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = search
_spec.loader.exec_module(search)
meaning = sys.modules["search_meaning_under_test.meaning"]

DIMS = 8
# A word is a direction in a small space; a text is the normalised sum of its words.
WORDS = {
    "invoice": {0: 1.0},
    "payment": {0: 0.99, 1: 0.14},
    "fee": {0: 0.95, 1: 0.31},
    "bill": {0: 0.6, 2: 0.8},
    "half": {0: 0.45, 4: 0.89},
    "sunset": {6: 1.0},
}


class FakeEmbedder:
    dims = DIMS

    def embed(self, texts):
        out = np.zeros((len(texts), DIMS), dtype=np.float32)
        for i, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                for dim, value in WORDS.get(word, {}).items():
                    out[i, dim] += value
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-12)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def doc(key, text, *, place="live", last=1.0, kind="sessions", task_id=None):
    return search.Doc(
        kind=kind,
        key=key,
        session_id=key if kind == "sessions" else None,
        task_id=task_id,
        title=key,
        text=text,
        place=place,
        binding=key if kind == "sessions" else None,
        last_activity=last,
        extra={},
    )


def make_meaning(home, clock=None, load=None):
    return meaning.Meaning(
        home,
        load=load or (lambda directory: FakeEmbedder()),
        fetch=lambda directory: None,
        clock=clock or Clock(),
    )


def embed_all(index, mean):
    while index.backfill(mean):
        pass


def ids(out, kind="sessions"):
    return [h["key"] for h in out[kind]["hits"]]


@pytest.fixture
def world(tmp_path):
    index = search.Index(tmp_path / "search.db")
    index.sync(
        "sessions",
        [
            doc("text-a", "invoice for april"),
            doc("text-b", "the invoice is late"),
            doc("text-c", "invoice archive"),
            doc("meant-payment", "payment plan"),
            doc("meant-bill", "bill"),
            doc("meant-half", "half"),
            doc("sunny", "sunset"),
        ],
    )
    mean = make_meaning(tmp_path)
    mean.load()
    embed_all(index, mean)
    return index, mean


def test_chunks_cut_a_text_every_1024_characters():
    assert [len(c) for c in meaning.chunks("a" * 2500)] == [1024, 1024, 452]
    assert meaning.chunks("") == []


def test_without_the_gate_a_meaning_hit_must_reach_the_cut():
    cands = [(0.9, 1, 0), (0.52, 2, 0), (0.49, 3, 0)]
    assert meaning.pick("sessions", cands, gate=False) == [(0.9, 1, 0), (0.52, 2, 0)]


def test_the_gate_keeps_hits_within_the_margin_of_the_best():
    cands = [(0.8, 1, 0), (0.7, 2, 0), (0.61, 3, 0), (0.59, 4, 0)]
    assert [c[1] for c in meaning.pick("sessions", cands, gate=True)] == [1, 2, 3]


def test_the_gate_floor_is_per_kind():
    cands = [(0.40, 1, 0), (0.35, 2, 0), (0.33, 3, 0)]
    assert [c[1] for c in meaning.pick("sessions", cands, gate=True)] == [1, 2, 3]
    assert [c[1] for c in meaning.pick("messages", cands, gate=True)] == [1, 2]


def test_the_gate_takes_at_most_five():
    cands = [(0.9 - i * 0.01, i, 0) for i in range(8)]
    assert len(meaning.pick("sessions", cands, gate=True)) == 5


def test_text_hits_come_first_and_meaning_hits_follow_at_the_cut(world):
    index, mean = world
    out = index.search("invoice", kinds=("sessions",), meaning=mean)
    hits = out["sessions"]["hits"]
    assert set(ids(out)[:3]) == {"text-a", "text-b", "text-c"}
    assert ids(out)[3:] == ["meant-payment", "meant-bill"]
    assert [h["match"] for h in hits] == ["text"] * 3 + ["meaning"] * 2
    assert out["sessions"]["count"] == 5


def test_the_gate_shows_only_the_strongest_meaning_hits_when_text_finds_under_three(world):
    index, mean = world
    out = index.search("sunset", kinds=("sessions",), meaning=mean)
    assert ids(out) == ["sunny"] and out["sessions"]["hits"][0]["match"] == "text"
    out = index.search("zebra", kinds=("sessions",), meaning=mean)
    assert ids(out) == [] and out["sessions"]["count"] == 0


def test_a_gate_with_one_text_hit_cuts_meaning_hits_at_the_best_minus_margin(tmp_path):
    index = search.Index(tmp_path / "search.db")
    index.sync(
        "sessions",
        [
            doc("text", "invoice"),
            doc("pay", "payment"),
            doc("fee", "fee"),
            doc("bill", "bill"),
            doc("half", "half"),
        ],
    )
    mean = make_meaning(tmp_path)
    mean.load()
    embed_all(index, mean)
    out = index.search("invoice", kinds=("sessions",), meaning=mean)
    assert ids(out) == ["text", "pay", "fee"]
    assert out["sessions"]["count"] == 3


def test_a_meaning_hit_is_labelled_and_its_snippet_is_its_chunk(world):
    index, mean = world
    hits = index.search("invoice", kinds=("sessions",), meaning=mean)["sessions"]["hits"]
    hit = next(h for h in hits if h["key"] == "meant-payment")
    assert hit["match"] == "meaning"
    assert hit["snippet"] == "payment plan"
    assert hit["highlights"] and all(
        0 <= s < e <= len(hit["snippet"]) for s, e in hit["highlights"]
    )


def test_a_meaning_hit_keeps_the_filters_of_the_search(world):
    index, mean = world
    out = index.search("invoice", kinds=("sessions",), places=("archived",), meaning=mean)
    assert out["sessions"]["hits"] == [] and out["sessions"]["count"] == 0


def test_the_state_counts_do_not_depend_on_the_state_filter(world):
    index, mean = world
    everything = index.search("invoice", kinds=("sessions",), meaning=mean)["sessions"]
    archived = index.search("invoice", kinds=("sessions",), places=("archived",), meaning=mean)
    assert archived["sessions"]["states"] == everything["states"]


def test_a_query_under_three_characters_is_never_embedded(world):
    index, mean = world
    calls = []
    mean.query_vector = lambda q: calls.append(q)
    index.search("in", kinds=("sessions",), meaning=mean)
    assert calls == []


def test_vectors_are_float16_rows_in_a_file(world, tmp_path):
    _, mean = world
    with closing(sqlite3.connect(tmp_path / "search.db")) as db:
        chunk_rows = db.execute("SELECT COUNT(*) FROM vec_chunk").fetchone()[0]
    size = (tmp_path / "search-vectors.f16").stat().st_size
    assert size >= chunk_rows * DIMS * 2 and size % (DIMS * 2) == 0


def test_a_changed_doc_loses_its_vectors_and_its_rows_are_reused(world, tmp_path):
    index, mean = world
    db = index._db
    before = db.execute("SELECT MAX(row) FROM vec_chunk").fetchone()[0]
    index.sync(
        "sessions",
        [
            doc("text-a", "invoice for april"),
            doc("text-b", "the invoice is late"),
            doc("text-c", "invoice archive"),
            doc("meant-payment", "payment plan, renamed"),
            doc("meant-bill", "bill"),
            doc("meant-half", "half"),
            doc("sunny", "sunset"),
        ],
    )
    assert index.backfill(mean) == 1
    after = db.execute("SELECT MAX(row) FROM vec_chunk").fetchone()[0]
    assert after <= before
    assert db.execute("SELECT COUNT(*) FROM vec_free").fetchone()[0] == 0


def test_a_model_change_wipes_the_vectors_and_embeds_again(world, tmp_path, monkeypatch):
    index, mean = world
    monkeypatch.setattr(meaning, "MODEL_ID", "another/model@000000000000")
    embed_all(index, mean)
    db = index._db
    assert db.execute("SELECT value FROM vec_meta WHERE key = 'model'").fetchone()[0] == (
        "another/model@000000000000"
    )
    out = index.search("invoice", kinds=("sessions",), meaning=mean)
    assert "meant-payment" in ids(out)


def test_a_backfill_with_nothing_to_embed_does_not_load_the_model(tmp_path):
    loads = []

    def load(directory):
        loads.append(directory)
        return FakeEmbedder()

    index = search.Index(tmp_path / "search.db")
    index.sync("sessions", [doc("a", "invoice")])
    mean = make_meaning(tmp_path, load=load)
    embed_all(index, mean)
    mean._model = None
    assert index.backfill(mean) == 0
    assert len(loads) == 1


def test_a_store_skips_a_doc_changed_while_it_was_embedded(world):
    index, mean = world
    index.sync(
        "sessions",
        [
            doc("text-a", "invoice for april"),
            doc("text-b", "the invoice is late"),
            doc("text-c", "invoice archive"),
            doc("meant-payment", "payment plan"),
            doc("meant-bill", "bill"),
            doc("meant-half", "a new text"),
            doc("sunny", "sunset"),
        ],
    )
    (doc_id,) = index._db.execute("SELECT id FROM doc WHERE key = 'meant-half'").fetchone()
    with index._write():
        mean.store(index._db, [(doc_id, "stale-sig", mean.embed(["half"]))])
    stored = index._db.execute("SELECT COUNT(*) FROM vec_chunk WHERE doc_id = ?", (doc_id,))
    assert stored.fetchone()[0] == 0


def fetched(mean):
    mean.model_dir.mkdir(parents=True, exist_ok=True)
    for name in meaning.FILES:
        (mean.model_dir / name).write_text("")
    return mean


def test_a_query_loads_a_fetched_model_after_the_idle_unload(tmp_path):
    clock = Clock()
    mean = fetched(make_meaning(tmp_path, clock=clock))
    mean.load()
    clock.now += meaning.IDLE_SECONDS
    mean.unload_if_idle()
    assert not mean.ready()
    assert mean.query_vector("invoice") is not None
    assert mean.ready()


def test_a_query_without_the_model_files_fetches_them_in_the_background_and_says_so(tmp_path):
    fetches = threading.Event()

    def fetch(directory):
        fetches.wait(5)
        fetched(mean)

    mean = meaning.Meaning(tmp_path, load=lambda d: FakeEmbedder(), fetch=fetch, clock=Clock())
    with pytest.raises(meaning.NoMeaning, match="being fetched"):
        mean.query_vector("invoice")
    fetches.set()
    deadline = time.monotonic() + 5
    while not mean.ready() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert mean.query_vector("invoice") is not None


def test_a_failed_load_backs_off_for_ten_minutes_and_says_why(tmp_path):
    clock = Clock()

    def broken(directory):
        raise OSError("no network")

    mean = fetched(make_meaning(tmp_path, clock=clock, load=broken))
    with pytest.raises(meaning.NoMeaning, match="no network"):
        mean.query_vector("x")
    assert mean.backing_off()
    with pytest.raises(meaning.NoMeaning, match="tries again in 10 min"):
        mean.query_vector("x")
    clock.now += meaning.RETRY_SECONDS
    assert not mean.backing_off()


def test_a_missing_extra_is_named(tmp_path):
    def missing(directory):
        raise ModuleNotFoundError("No module named 'model2vec'")

    mean = fetched(make_meaning(tmp_path, load=missing))
    with pytest.raises(meaning.NoMeaning, match=r"hage\[search\]"):
        mean.query_vector("invoice")


def test_the_result_says_whether_meaning_search_ran_and_why_not(world, tmp_path):
    index, mean = world
    ran = index.search("invoice", kinds=("sessions",), meaning=mean)
    assert ran["meaning"] == {"on": True, "reason": None}
    short = index.search("in", kinds=("sessions",), meaning=mean)
    assert short["meaning"] == {"on": False, "reason": "the query is under 3 characters"}
    cold = make_meaning(tmp_path / "cold")
    cold_out = index.search("invoice", kinds=("sessions",), meaning=cold)
    assert cold_out["meaning"]["on"] is False and "fetched" in cold_out["meaning"]["reason"]
    assert all(h["match"] == "text" for h in cold_out["sessions"]["hits"])


def test_an_index_without_vectors_of_the_model_says_meaning_search_did_not_run(
    tmp_path, monkeypatch
):
    index = search.Index(tmp_path / "search.db")
    index.sync("sessions", [doc("text-a", "invoice for april"), doc("meant-payment", "payment")])
    mean = make_meaning(tmp_path)
    mean.load()
    fresh = index.search("invoice", kinds=("sessions",), meaning=mean)
    embed_all(index, mean)
    monkeypatch.setattr(meaning, "MODEL_ID", "another/model@000000000000")
    changed = index.search("invoice", kinds=("sessions",), meaning=mean)
    for out in (fresh, changed):
        assert out["meaning"] == {
            "on": False,
            "reason": "the index has no vectors of its model yet",
        }
        assert ids(out) == ["text-a"] and out["sessions"]["hits"][0]["score"] is None


def test_an_empty_query_answers_no_meaning_entry(world):
    index, mean = world
    out = index.search("", kinds=("sessions",), places=("live",), meaning=mean)
    assert "meaning" not in out and out["sessions"]["count"] == 7


def test_the_model_unloads_after_ten_idle_minutes(tmp_path):
    clock = Clock()
    mean = make_meaning(tmp_path, clock=clock)
    mean.load()
    clock.now += meaning.IDLE_SECONDS - 1
    mean.unload_if_idle()
    assert mean.ready()
    clock.now += 1
    mean.unload_if_idle()
    assert not mean.ready()


def test_a_query_keeps_the_model_loaded(tmp_path):
    clock = Clock()
    mean = fetched(make_meaning(tmp_path, clock=clock))
    mean.load()
    clock.now += meaning.IDLE_SECONDS - 1
    mean.query_vector("invoice")
    clock.now += meaning.IDLE_SECONDS - 1
    mean.unload_if_idle()
    assert mean.ready()


def test_the_model_is_fetched_only_when_its_folder_lacks_it(tmp_path):
    fetched = []
    mean = meaning.Meaning(
        tmp_path,
        load=lambda directory: FakeEmbedder(),
        fetch=lambda directory: fetched.append(directory),
    )
    mean.load()
    assert fetched == [mean.model_dir]
    mean._model = None
    for name in meaning.FILES:
        (mean.model_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (mean.model_dir / name).write_bytes(b"x")
    mean.load()
    assert fetched == [mean.model_dir]


def test_a_download_is_kept_only_when_its_hash_is_the_pinned_one(tmp_path, monkeypatch):
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"not the model")
    )
    with pytest.raises(ValueError, match="pinned"):
        meaning.fetch_model(tmp_path / "model")
    assert not (tmp_path / "model" / "config.json").exists()
    assert not any((tmp_path / "model").glob("*.part"))


def test_the_switch_names_why_meaning_search_is_off(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(search.Path, "home", lambda: fake_home)
    default = str(fake_home / ".hage")
    other = str(tmp_path / "test-home")
    assert search.switch_off(default, {}, False) == "Meaning search is off in Settings"
    assert search.switch_off(default, {"HAGE_INFERENCE": "off"}, True) == "HAGE_INFERENCE=off"
    assert search.switch_off(other, {}, True) == (
        "off outside the default home; HAGE_INFERENCE=on turns it on"
    )
    assert search.switch_off(other, {"HAGE_INFERENCE": "on"}, True) is None
    assert search.switch_off(default, {}, True) is None

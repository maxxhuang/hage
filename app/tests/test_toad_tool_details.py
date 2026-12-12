"""A closed Toad tool card builds its details only when opened (#559).

Each test runs a real, installed Toad on a fake ACP agent (`toad_cards.py`) that replays the
sanitized fixture `fixtures/toad/tool-details.json`. Toad without hage's patch is the oracle for
what an open card shows; the patched Toad must show the same, and build nothing while closed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from test_conversation import toads_python

from hage.web.views import TOAD_PATCH

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(toads_python() is None, reason="needs an installed toad"),
]

HERE = Path(__file__).parent
FIXTURE = HERE / "fixtures/toad/tool-details.json"
FIXTURE_SHA256 = "d4454f5a14eb878f0cd8da90c2017f12f7c6b59e4ddff95f4f228aed4e32005c"
CARDS = json.loads(FIXTURE.read_text())
CARD_IDS = list(dict.fromkeys(u["toolCallId"] for u in CARDS["replay"] if "toolCallId" in u))
CACHE: dict[tuple, dict] = {}


def run_toad(tmp: Path, *, patched: bool, expand: str | None, fail_once: str = "") -> dict:
    key = (patched, expand, fail_once)
    if key in CACHE:
        return CACHE[key]
    work, config = tmp / "work", tmp / "config/toad"
    work.mkdir(parents=True)
    config.mkdir(parents=True)
    if expand is not None:
        (config / "toad.json").write_text(json.dumps({"tools": {"expand": expand}}))
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp),
        "PYTHONPATH": str(TOAD_PATCH) if patched else "",
        "XDG_CONFIG_HOME": str(tmp / "config"),
        "XDG_DATA_HOME": str(tmp / "data"),
        "XDG_STATE_HOME": str(tmp / "state"),
        "HAGE_CARDS_FAIL_ONCE": fail_once,
    }
    out = subprocess.run(
        [toads_python(), str(HERE / "toad_cards.py"), "cards", str(FIXTURE), str(work)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-3000:]
    CACHE[key] = json.loads(out.stdout)
    return CACHE[key]


@pytest.fixture
def toad(tmp_path_factory):
    return lambda **kw: run_toad(tmp_path_factory.mktemp("toad"), **kw)


def test_the_fixture_is_the_one_the_assertions_were_written_for():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == FIXTURE_SHA256


def test_a_closed_card_builds_no_detail_widgets_and_keeps_its_title_and_status(toad):
    lazy = toad(patched=True, expand="never")
    eager = toad(patched=False, expand="never")
    for card in CARD_IDS:
        assert lazy["cards"][card]["replayed"]["built"] == 0, card
        assert (
            lazy["cards"][card]["replayed"]["header"] == eager["cards"][card]["replayed"]["header"]
        )
        assert (
            lazy["cards"][card]["replayed"]["classes"]
            == eager["cards"][card]["replayed"]["classes"]
        )
    # The oracle builds them: the count above is not zero by accident.
    assert eager["cards"]["t-markdown"]["replayed"]["built"] > 0
    assert lazy["cards"]["t-failed"]["replayed"]["header"].endswith("▌failed▐")
    assert lazy["cards"]["t-subagent"]["replayed"]["header"] == "▶ 🔧 [Explore] Read invoices.py"


def test_an_opened_card_shows_all_of_its_retained_output_as_toad_does(toad):
    lazy = toad(patched=True, expand="never")
    eager = toad(patched=False, expand="never")
    for card in CARD_IDS:
        assert lazy["cards"][card]["open"] == eager["cards"][card]["open"], card
        assert lazy["cards"][card]["reopen"] == eager["cards"][card]["open"], card
    shown = dict(lazy["cards"]["t-markdown"]["open"])
    assert shown["MarkdownContent"].endswith("invoice 199 billed\nTEXT_OUTPUT_END\n```")
    assert lazy["cards"]["t-diff"]["open"][0] == ["DiffView", "billing.py|TAX = 0.1\n|TAX = 0.2\n"]
    assert lazy["cards"]["t-replace"]["open"] == [
        ["TextContent", "billing.py:3 TODO\nREPLACED_END"]
    ]
    assert lazy["cards"]["t-null"]["open"] == [["TextContent", "port = 8080\nNULL_KEPT_END"]]
    assert lazy["plainOnScreen"] is True
    # The first open says it is loading; a second open reuses what the first built.
    assert lazy["loadingSeen"] == [True, False] * len(CARD_IDS)


def test_the_raw_tool_fields_toad_keeps_are_unchanged(toad):
    assert toad(patched=True, expand="never")["raw"] == toad(patched=False, expand="never")["raw"]


def test_an_update_to_an_open_card_shows_at_once(toad):
    lazy = toad(patched=True, expand="never")
    eager = toad(patched=False, expand="never")
    assert lazy["runningAfterUpdate"] == eager["runningAfterUpdate"]
    assert lazy["runningAfterUpdate"]["open"] == [["TextContent", "line 1\nline 2\nRUNNING_DONE"]]
    assert lazy["raceAfterUpdate"] == [["TextContent", "RACE_UPDATE_END"]]
    assert [p["params"]["prompt"] for p in lazy["prompts"]] == [
        [{"type": "text", "text": "Show the log"}]
    ]


@pytest.mark.parametrize("expand", [None, "both", "always"])
def test_toads_automatic_expansion_opens_the_same_cards_with_their_details(toad, expand):
    lazy = toad(patched=True, expand=expand)
    eager = toad(patched=False, expand=expand)
    for card in CARD_IDS:
        replayed = lazy["cards"][card]["replayed"]
        assert replayed["classes"] == eager["cards"][card]["replayed"]["classes"], card
        if "-expanded" in replayed["classes"]:
            assert replayed["built"] == eager["cards"][card]["replayed"]["built"], card
        else:
            assert replayed["built"] == 0, card


def test_a_failure_to_build_the_details_is_shown_and_a_second_open_retries(toad):
    failed = toad(patched=True, expand="never", fail_once="t-plain")
    shown = failed["cards"]["t-plain"]
    assert len(shown["open"]) == 1
    kind, text = shown["open"][0]
    assert (
        "Could not show" in text and "injected render failure" in text and "open it again" in text
    )
    assert shown["reopen"] == [
        ["TextContent", "On branch BILL-1042\nnothing to commit\nPLAIN_OUTPUT_END"]
    ]

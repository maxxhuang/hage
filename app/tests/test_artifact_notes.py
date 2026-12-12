"""The built-in extension `artifact-notes` (#335): one sentence about a kept artifact, from
the model, written to the artifact's `description`."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.cli import _main
from hage.daemon import Daemon
from hage.extension_api import _Model
from hage.extension_host import BUILTINS
from hage.inference import Inference, render
from hage.paths import Paths

_spec = importlib.util.spec_from_file_location(
    "artifact_notes_under_test", BUILTINS / "artifact-notes" / "daemon.py"
)
notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(notes)


class FakeDriver:
    def __init__(self, reply: str | dict = "") -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def _model(driver: FakeDriver) -> _Model:
    return _Model(driver.complete, render)


def art(value: str, **kw) -> dict:
    return {
        "id": 1,
        "value": value,
        "kind": kw.pop("kind", "file"),
        "title": None,
        "context": None,
        "mediaType": None,
        **kw,
    }


# -- what the model reads ------------------------------------------------------------


def test_a_file_s_input_is_its_value_context_and_first_4_kb_of_text(tmp_path: Path):
    f = tmp_path / "plan.md"
    f.write_text("# Plan\n" + "x" * 5000 + "TAIL")
    said = notes.note_input(art(str(f), context="the release steps", title="Plan"))
    assert str(f) in said and "the release steps" in said
    assert "# Plan" in said and "TAIL" not in said
    assert said.count("x") <= notes.HEAD_BYTES


def test_a_binary_or_missing_file_gives_no_head(tmp_path: Path):
    blob = tmp_path / "a.png"
    blob.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    assert "IHDR" not in notes.note_input(art(str(blob)))
    assert str(tmp_path / "gone.md") in notes.note_input(art(str(tmp_path / "gone.md")))


def test_a_file_cut_inside_a_character_still_gives_its_text(tmp_path: Path):
    f = tmp_path / "u.txt"
    f.write_bytes(("é" * notes.HEAD_BYTES).encode())
    assert "éé" in notes.note_input(art(str(f)))


def test_a_url_is_never_fetched(monkeypatch):
    def no_network(*a, **kw):
        raise AssertionError("no network for a URL")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    said = notes.note_input(art("https://e.com/pr/3", kind="url", context="the fix"))
    assert "https://e.com/pr/3" in said and "the fix" in said


# -- the sentence --------------------------------------------------------------------


def test_the_sentence_is_the_model_s_one_line():
    driver = FakeDriver({"sentence": "  The release steps for v2.\nmore"})
    assert notes.sentence(_model(driver), art("/w/plan.md")) == "The release steps for v2."
    ((system, user),) = driver.calls
    assert "/w/plan.md" in user and "one sentence" in system.lower()


@pytest.mark.parametrize(
    "reply", ["not json", {"sentence": ""}, {"other": "x"}, {"sentence": "unknown"}]
)
def test_no_sentence_from_a_reply_that_has_none(reply):
    assert notes.sentence(_model(FakeDriver(reply)), art("/w/a")) is None


def test_a_long_sentence_is_cut():
    said = notes.sentence(_model(FakeDriver({"sentence": "word " * 200})), art("/w/a"))
    assert len(said) <= notes.SENTENCE_MAX


# -- in a daemon ---------------------------------------------------------------------


async def _idle(paths: Paths, daemon: Daemon) -> dict:
    for _ in range(200):
        await daemon.extensions.drain()
        status = await call(paths, "ext.artifact-notes.status", {})
        if not status["queued"] and not status["running"]:
            return status
        await asyncio.sleep(0.02)
    raise AssertionError("artifact-notes did not finish")


async def _two_finds(daemon: Daemon, paths: Paths, tmp_path: Path) -> tuple[str, int, int]:
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": str(tmp_path)}))["sessionId"]
    (tmp_path / "plan.md").write_text("# Plan\nship it")
    daemon.store.put_artifacts(
        "artifacts.file",
        sid,
        [
            {"value": str(tmp_path / "plan.md"), "kind": "file", "context": "the plan"},
            {"value": "https://e.com/x", "kind": "url"},
        ],
        at=1.0,
    )
    rows = {r.value: r.id for r in daemon.store.list_artifacts(session_id=sid)}
    return sid, rows[str(tmp_path / "plan.md")], rows["https://e.com/x"]


async def _descriptions(paths: Paths) -> dict[int, str | None]:
    return {
        a["id"]: a["description"] for a in (await call(paths, "artifacts.list", {}))["artifacts"]
    }


async def test_a_kept_artifact_is_described_once_and_a_found_one_never(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    driver = FakeDriver({"sentence": "The plan to ship."})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await _idle(paths, daemon)
        assert driver.calls == []
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        await _idle(paths, daemon)
        await call(paths, "artifacts.status", {"id": plan, "status": "found"})
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        await _idle(paths, daemon)
        described = await _descriptions(paths)
    assert described == {plan: "The plan to ship.", url: None}
    assert len(driver.calls) == 1 and "ship it" in driver.calls[0][1]


async def test_describe_writes_the_selection_again_found_ones_too(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    driver = FakeDriver({"sentence": "First."})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        await _idle(paths, daemon)
        driver.reply = {"sentence": "Second."}
        said = await call(paths, "ext.artifact-notes.describe", {"ids": [plan, url]})
        await _idle(paths, daemon)
        described = await _descriptions(paths)
    assert said == {"queued": 2, "off": None}
    assert described == {plan: "Second.", url: "Second."}


async def test_a_failed_call_leaves_no_description_and_is_not_tried_again_at_once(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    driver = FakeDriver("no json here")
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        await _idle(paths, daemon)
        await call(paths, "artifacts.status", {"id": url, "status": "kept"})
        await _idle(paths, daemon)
        described = await _descriptions(paths)
    assert described == {plan: None, url: None}
    assert len(driver.calls) == 2


async def test_only_a_change_to_kept_is_described_not_an_older_kept_row(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    async with running_daemon(paths, adapter) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
    driver = FakeDriver({"sentence": "The page."})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        await call(paths, "artifacts.status", {"id": url, "status": "kept"})
        await _idle(paths, daemon)
        described = await _descriptions(paths)
    assert described == {plan: None, url: "The page."}


async def test_a_failed_row_is_tried_again_only_by_a_new_keep_or_describe(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    driver = FakeDriver("no json here")
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        await _idle(paths, daemon)
        await call(paths, "artifacts.status", {"id": url, "status": "dismissed"})
        await _idle(paths, daemon)
        assert len(driver.calls) == 1
        await call(paths, "artifacts.status", {"id": plan, "status": "found"})
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        await _idle(paths, daemon)
        assert len(driver.calls) == 2
        driver.reply = {"sentence": "The plan."}
        await call(paths, "ext.artifact-notes.describe", {"ids": [plan]})
        await _idle(paths, daemon)
        described = await _descriptions(paths)
    assert len(driver.calls) == 3 and described[plan] == "The plan."


async def test_describe_counts_only_the_artifacts_that_are_there(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    driver = FakeDriver({"sentence": "The plan."})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        said = await call(paths, "ext.artifact-notes.describe", {"ids": [plan, plan, 99999]})
        await _idle(paths, daemon)
    assert said == {"queued": 1, "off": None}


async def test_with_the_model_off_describe_says_why_and_nothing_runs(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    async with running_daemon(paths, adapter) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await call(paths, "artifacts.status", {"id": plan, "status": "kept"})
        said = await call(paths, "ext.artifact-notes.describe", {"ids": [plan]})
        status = await _idle(paths, daemon)
    assert said["queued"] == 0 and "HAGE_INFERENCE=on" in said["off"]
    assert "HAGE_INFERENCE=on" in status["off"]


async def test_the_page_may_call_describe_and_status(paths: Paths, adapter: FakeAdapter):
    async with running_daemon(paths, adapter):
        contract = await call(paths, "extensions.contract", {"id": "artifact-notes"})
    for method in ("describe", "status"):
        m = contract["methods"][f"ext.artifact-notes.{method}"]
        assert m["web"] and m["public"]


# -- hage artifacts ----------------------------------------------------------------


async def test_cli_lists_a_description_and_has_no_describe_verb(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path, capsys
):
    driver = FakeDriver({"sentence": "The plan."})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid, plan, url = await _two_finds(daemon, paths, tmp_path)
        await call(paths, "ext.artifact-notes.describe", {"ids": [plan]})
        await _idle(paths, daemon)
        assert await _main(["--home", str(paths.home), "artifacts", sid]) == 0
        assert "The plan." in capsys.readouterr().out
        with pytest.raises(SystemExit):
            await _main(["--home", str(paths.home), "artifacts", "describe", str(plan)])
        assert len(driver.calls) == 1

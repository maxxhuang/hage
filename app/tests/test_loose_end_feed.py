"""A turn end makes one queue item through loose-end detection (#495): typed items, the reason,
which check found it, a promoting rule and a draft. No real model or Jev."""

from __future__ import annotations

import asyncio
import json
import shutil
import time

import pytest
from conftest import call, running_daemon

from hage import extension_host
from hage.cli import RemoteError
from hage.extension_host import BUILTINS
from hage.extensions.assistant.detect import DEFAULT_RULE
from hage.inference import Inference

ID = "assistant"
GATE = "The migration is ready and the tests pass.\n\nI did not push. Say the word and I will push."
LANDING = "The docs fix is committed on `docs/typo`.\n\nWant me to push it and open a PR?"
QUIET = "Updated the parser. It now keeps blank lines inside code blocks."


class Driver:
    """The daemon's model: answers each call with the next JSON reply, and records the model
    each call ran on."""

    def __init__(self, *replies: dict, model: str = "claude-sonnet-5") -> None:
        self.replies = list(replies)
        self.model = model
        self.calls: list[tuple[str, str, str]] = []

    def for_model(self, model: str) -> Driver:
        other = Driver(model=model)
        other.replies, other.calls = self.replies, self.calls
        return other

    def complete(self, system: str, user: str) -> str:
        self.calls.append((self.model, system, user))
        return json.dumps(self.replies.pop(0))


@pytest.fixture(autouse=True)
def only_this_builtin(tmp_path, monkeypatch):
    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / ID, builtins / ID)
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)


async def new(paths, name=None) -> str:
    params = {"agent": "fake", "cwd": "/tmp"}
    if name:
        params["name"] = name
    return (await call(paths, "session.new", params))["sessionId"]


def turn_ended(daemon, sid, text, turn="t_1", ended="completed", late=False, prior=None):
    daemon.extensions.notify(
        "turn.ended",
        {
            "sessionId": sid,
            "source": "hage",
            "at": time.time() - 5,
            "turnId": turn,
            "finalText": text,
            "priorText": prior,
            "ended": ended,
            "late": late,
        },
    )


async def checked(paths, daemon) -> list[dict]:
    """The queue once every check so far has run."""
    for _ in range(200):
        await daemon.extensions.drain()
        busy = await call(paths, f"ext.{ID}.detecting", {})
        if busy == {"waiting": 0, "running": 0}:
            break
        await asyncio.sleep(0.02)
    await daemon.extensions.drain()
    return (await call(paths, f"ext.{ID}.queue", {}))["items"]


async def web(paths, method, params):
    return await call(
        paths, "extensions.fromWeb", {"method": f"ext.{ID}.{method}", "params": params}
    )


async def test_a_turn_end_makes_one_item_with_a_promoting_rule_and_a_draft(paths, adapter):
    driver = Driver(
        {
            "leaves": True,
            "items": [
                {"kind": "approval", "words": "Want me to push it and open a PR?", "rule": 1}
            ],
            "reply": "Yes, push it and open the PR.",
        }
    )
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, LANDING)
        items = await checked(paths, daemon)
    [item] = items
    assert (item["id"], item["sessionId"], item["kind"]) == ("t_1", sid, "approval")
    assert item["items"] == [
        {"kind": "approval", "quote": "Want me to push it and open a PR?", "rule": DEFAULT_RULE}
    ]
    assert item["rule"] == DEFAULT_RULE
    assert item["draft"] == "Yes, push it and open the PR."
    assert item["found"] == "regex+model"
    assert item["reason"]
    assert [model for model, _, _ in driver.calls] == ["claude-haiku-5-5"]


async def test_a_loose_end_in_the_message_before_a_closing_line_is_found(paths, adapter):
    """A Stop hook can make the agent run a tool and write one more line after its report."""
    closing = "I skipped the knowledge-base update: nothing here is worth keeping."
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, closing, prior=LANDING)
        [item] = await checked(paths, daemon)
    assert (item["id"], item["kind"]) == ("t_1", "offer")
    assert item["tail"].endswith(closing) and LANDING in item["tail"]


async def test_a_turn_told_again_with_its_final_text_is_checked_again(paths, adapter):
    """The first end of a claude message read in two parts has no text (#524)."""
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, None)
        await checked(paths, daemon)
        turn_ended(daemon, sid, LANDING)
        items = await checked(paths, daemon)
    [item] = items
    assert (item["id"], item["kind"]) == ("t_1", "offer")
    assert item["tail"] == LANDING


async def test_a_result_told_again_with_a_loose_end_in_its_full_text_becomes_the_loose_end(
    paths, adapter
):
    """The first end's cut text reports work; the full text asks for a push (#524, #525)."""
    cut = LANDING.split("\n")[0]
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, cut)
        [first] = await checked(paths, daemon)
        turn_ended(daemon, sid, LANDING)
        items = await checked(paths, daemon)
    assert (first["id"], first["kind"]) == ("t_1", "result")
    [item] = items
    assert (item["id"], item["kind"], item["tier"]) == ("t_1", "offer", 5)
    assert [p["kind"] for p in item["items"]] == ["offer"]
    assert item["tail"] == LANDING


async def test_a_turn_told_again_with_text_that_leaves_nothing_takes_its_item_out(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, LANDING)
        [first] = await checked(paths, daemon)
        turn_ended(daemon, sid, "Done.")
        items = await checked(paths, daemon)
        gone = (await call(paths, f"ext.{ID}.item", {"id": "t_1"}))["item"]
    assert first["kind"] == "offer"
    assert items == []
    assert (gone["left"]["why"], gone["left"]["how"]) == ("superseded", "retold")


async def test_with_the_model_off_the_regex_finds_it_with_no_promotion_and_no_draft(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, LANDING, turn="t_1")
        turn_ended(daemon, sid, QUIET, turn="t_2")
        items = await checked(paths, daemon)
    [item] = [i for i in items if i["id"] == "t_1"]
    assert (item["kind"], item["found"], item["rule"], item["draft"]) == (
        "offer",
        "regex",
        None,
        None,
    )


async def test_with_the_model_off_jev_is_not_asked(paths, adapter, monkeypatch):
    import urllib.request

    asked = []
    monkeypatch.setenv("JEV_API_KEY", "k")
    monkeypatch.setattr(urllib.request, "urlopen", lambda r, timeout: asked.append(r.full_url))
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, QUIET)
        items = await checked(paths, daemon)
    assert asked == [] and [i["kind"] for i in items] == ["result"]


async def test_an_interrupted_turn_is_an_item_without_a_model_call(paths, adapter):
    driver = Driver()
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, "Reading the logs", ended="interrupted")
        [item] = await checked(paths, daemon)
    assert (item["kind"], item["found"]) == ("interrupted", "ended")
    assert driver.calls == []


async def test_the_loose_end_model_setting_picks_the_model(paths, adapter):
    driver = Driver({"leaves": False, "items": [], "reply": ""})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        await call(paths, "settings.set", {"extensions": {ID: {"looseEndModel": "daemon"}}})
        sid = await new(paths)
        turn_ended(daemon, sid, QUIET)
        assert [i["kind"] for i in await checked(paths, daemon)] == ["result"]
    assert [model for model, _, _ in driver.calls] == ["claude-sonnet-5"]


async def test_the_rules_the_human_turned_off_are_not_read(paths, adapter):
    driver = Driver({"leaves": False, "items": [], "reply": ""})
    async with running_daemon(paths, adapter, inference=Inference(driver)) as daemon:
        start = await call(paths, f"ext.{ID}.promotionRules", {})
        await web(
            paths,
            "setPromotionRules",
            {
                "rules": [
                    {"text": DEFAULT_RULE, "on": False},
                    {"text": "A docs offer is an action."},
                ]
            },
        )
        sid = await new(paths)
        turn_ended(daemon, sid, GATE)
        await checked(paths, daemon)
    assert start == {"rules": [{"text": DEFAULT_RULE, "on": True}]}
    system = driver.calls[0][1]
    assert "1. A docs offer is an action." in system
    assert DEFAULT_RULE not in system


async def test_an_agent_cannot_change_the_promotion_rules(paths, adapter):
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError):
            await call(paths, f"ext.{ID}.setPromotionRules", {"rules": []})


async def test_an_item_keeps_the_end_of_the_turns_words_for_its_quote(paths, adapter):
    long = "Earlier work. " * 80 + LANDING
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, long, turn="t_1")
        [item] = await checked(paths, daemon)
    assert item["tail"].endswith("Want me to push it and open a PR?")
    assert len(item["tail"]) == 600
    assert item["items"][0]["quote"] in item["tail"]


async def test_a_turn_that_reports_work_and_leaves_nothing_is_a_result_to_review(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, QUIET)
        [item] = await checked(paths, daemon)
    assert (item["id"], item["kind"], item["found"]) == ("t_1", "result", "report")
    assert item["items"] == [{"kind": "result", "quote": QUIET}]
    assert item["draft"] is None and item["acting"] is None
    assert item["tier"] == 6


async def test_a_turn_with_a_loose_end_makes_only_the_loose_end(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, GATE)
        items = await checked(paths, daemon)
    assert [i["kind"] for i in items] == ["decision"]
    assert [p["kind"] for p in items[0]["items"]] == ["decision"]


async def test_an_empty_or_trivial_reply_is_no_result(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, "Done.", turn="t_1")
        turn_ended(daemon, sid, "   ", turn="t_2")
        turn_ended(daemon, sid, None, turn="t_3")
        assert await checked(paths, daemon) == []


async def test_a_short_report_is_a_result(paths, adapter):
    async with running_daemon(paths, adapter) as daemon:
        sid = await new(paths)
        turn_ended(daemon, sid, "Filed #524 and linked it.", turn="t_1")
        items = await checked(paths, daemon)
    assert [i["kind"] for i in items] == ["result"]

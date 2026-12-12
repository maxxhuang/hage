"""The model-suggested session name (#489): `ext.inferred.suggestName` and
`hage name <session> --suggest`. No real model: a fake driver answers."""

from __future__ import annotations

import json

from conftest import FakeAdapter, call, running_daemon

from hage.cli import _main
from hage.inference import Inference, ModelUnavailable
from hage.paths import Paths


class NameDriver:
    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return json.dumps({"name": self.replies.pop(0)})


async def new(paths: Paths, **params) -> str:
    made = await call(paths, "session.new", {"agent": "fake", "cwd": "/work/billing", **params})
    return made["sessionId"]


async def suggest(paths: Paths, sid: str) -> dict:
    return await call(paths, "ext.inferred.suggestName", {"sessionId": sid})


async def test_the_model_reads_the_short_sources_and_its_reply_is_folded(
    paths: Paths, adapter: FakeAdapter
):
    driver = NameDriver("Refresh the API Docs!")
    async with running_daemon(paths, adapter, inference=Inference(driver)):
        sid = await new(paths, description="Bring the API reference up to date")
        assert await suggest(paths, sid) == {
            "sessionId": sid,
            "name": "refresh-api-docs",
            "source": "model",
            "error": None,
        }
        assert (await call(paths, "session.list"))["sessions"][0]["name"] is None
    [(system, user)] = driver.calls
    assert "Description: Bring the API reference up to date" in user
    assert "Directory: billing" in user
    assert all(line.split(":")[0] in ("Description", "Directory") for line in user.splitlines())
    assert "64" in system


async def test_a_taken_suggestion_gets_a_number_and_each_call_asks_the_model_again(
    paths: Paths, adapter: FakeAdapter
):
    driver = NameDriver("billing fix", "billing fix")
    async with running_daemon(paths, adapter, inference=Inference(driver)):
        other = await new(paths)
        await call(paths, "session.name", {"sessionId": other, "name": "billing-fix"})
        sid = await new(paths)
        assert (await suggest(paths, sid))["name"] == "billing-fix-2"
        assert (await call(paths, "ext.inferred.suggestName", {"sessionId": sid}))["name"] == (
            "billing-fix-2"
        )
    assert len(driver.calls) == 2


async def test_a_session_is_addressed_by_its_name(paths: Paths, adapter: FakeAdapter):
    driver = NameDriver("payments retry")
    async with running_daemon(paths, adapter, inference=Inference(driver)):
        sid = await new(paths)
        await call(paths, "session.name", {"sessionId": sid, "name": "pay"})
        assert (await suggest(paths, "pay"))["sessionId"] == sid
        assert (await suggest(paths, "nope"))["error"] == "no session matches 'nope'"


async def test_with_no_model_there_is_no_suggestion_and_no_button(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter, inference=None):
        sid = await new(paths, description="Refresh the docs")
        assert await call(paths, "ext.inferred.canSuggest", {}) == {"ok": False}
        assert await suggest(paths, sid) == {
            "sessionId": sid,
            "name": None,
            "source": "model",
            "error": "no model: model summaries are off",
        }


async def test_a_model_that_fails_or_says_nothing_gives_an_error(
    paths: Paths, adapter: FakeAdapter
):
    class Down:
        def complete(self, system: str, user: str) -> str:
            raise ModelUnavailable("no credit")

    async with running_daemon(paths, adapter, inference=Inference(Down())):
        sid = await new(paths)
        assert await call(paths, "ext.inferred.canSuggest", {}) == {"ok": True}
        assert (await suggest(paths, sid))["error"] == "model unavailable: no credit"
    async with running_daemon(paths, adapter, inference=Inference(NameDriver("!!!"))):
        sid = await new(paths)
        assert (await suggest(paths, sid))["error"] == "the model gave no name"


async def hage(paths: Paths, capsys, *argv: str) -> tuple[int | str, str, str]:
    capsys.readouterr()
    try:
        code = await _main(["--home", str(paths.home), *argv])
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out, out.err


async def test_hage_name_suggest_prints_the_name_and_saves_nothing(
    paths: Paths, adapter: FakeAdapter, capsys
):
    async with running_daemon(paths, adapter, inference=Inference(NameDriver("docs refresh"))):
        sid = await new(paths)
        assert await hage(paths, capsys, "name", sid, "--suggest") == (
            0,
            "docs-refresh (suggested by a model)\n",
            "",
        )
        assert (await call(paths, "session.list"))["sessions"][0]["name"] is None


async def test_hage_name_suggest_with_no_model_is_an_error(
    paths: Paths, adapter: FakeAdapter, capsys
):
    async with running_daemon(paths, adapter, inference=None):
        sid = await new(paths)
        code, out, _ = await hage(paths, capsys, "name", sid, "--suggest")
        assert (code, out) == ("hage name: no model: model summaries are off", "")


async def test_hage_name_suggest_with_inferred_off_is_an_error(
    paths: Paths, adapter: FakeAdapter, capsys
):
    async with running_daemon(paths, adapter, inference=Inference(NameDriver("x"))):
        sid = await new(paths)
        await call(paths, "extensions.setOn", {"id": "inferred", "on": False})
        code, _, _ = await hage(paths, capsys, "name", sid, "--suggest")
        assert code == "hage name: no model: the inferred extension is off"


async def test_hage_name_suggest_takes_no_other_action(paths: Paths, adapter: FakeAdapter, capsys):
    async with running_daemon(paths, adapter, inference=Inference(NameDriver("x"))):
        sid = await new(paths)
        code, _, _ = await hage(paths, capsys, "name", sid, "n", "--suggest")
        assert code == "hage name: give a name, --clear, --release OLD or --suggest"


async def test_the_prompt_has_the_five_short_sources_in_advice_order(
    paths: Paths, adapter: FakeAdapter, monkeypatch
):
    driver = NameDriver("x")
    async with running_daemon(paths, adapter, inference=Inference(driver)) as d:
        sid = await new(paths, description="Ship v2")
        fields = {
            "inferred": {"subject": "Payments retry"},
            "prose": {"title": "Fix flaky test", "firstMessage": "hello\n  there " + "y" * 400},
        }
        monkeypatch.setattr(d.extensions, "row_ext", lambda session_id: fields)
        await suggest(paths, sid)
    assert driver.calls[0][1].splitlines() == [
        "Description: Ship v2",
        "Subject: Payments retry",
        "Reported title: Fix flaky test",
        "First message: hello there " + "y" * 288,
        "Directory: billing",
    ]

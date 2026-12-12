"""Session name advice (#487): `session.name {advise: true}` and bare `hage name <session>`."""

from __future__ import annotations

import pytest
from conftest import call

from hage.cli import _main
from hage.daemon import Daemon
from hage.paths import Paths


async def new(paths: Paths, **params) -> dict:
    return await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", **params})


async def advise(paths: Paths, sid: str) -> dict:
    return await call(paths, "session.name", {"sessionId": sid, "advise": True})


async def test_the_description_is_folded_into_the_advice_and_nothing_is_saved(
    daemon: Daemon, paths: Paths
):
    sid = (await new(paths, description="Please fix the login bug in the API"))["sessionId"]
    assert await advise(paths, sid) == {
        "sessionId": sid,
        "current": None,
        "name": "fix-login-bug-api",
        "source": "description",
        "from": "Please fix the login bug in the API",
    }
    rows = (await call(paths, "session.list", {"tempCwd": "show"}))["sessions"]
    assert [r["name"] for r in rows] == [None]


async def test_a_source_that_folds_to_nothing_falls_through_to_the_directory(
    daemon: Daemon, paths: Paths, tmp_path
):
    cwd = tmp_path / "Payments Service"
    cwd.mkdir()
    sid = (await new(paths, cwd=str(cwd), description="the ??? of it"))["sessionId"]
    advice = await advise(paths, sid)
    assert (advice["name"], advice["source"], advice["from"]) == (
        "payments-service",
        "directory",
        "Payments Service",
    )


async def test_the_advice_keeps_twelve_words_and_cuts_at_a_word_boundary_at_64(
    daemon: Daemon, paths: Paths
):
    twelve = " ".join(f"w{i}" for i in range(1, 15))
    sid = (await new(paths, description=twelve))["sessionId"]
    assert (await advise(paths, sid))["name"] == "w1-w2-w3-w4-w5-w6-w7-w8-w9-w10-w11-w12"
    long = "alpha bravo charlie delta echo foxtrot golf hotel india juliett kilo"
    sid = (await new(paths, description=long))["sessionId"]
    assert (await advise(paths, sid))["name"] == (
        "alpha-bravo-charlie-delta-echo-foxtrot-golf-hotel-india-juliett"
    )


async def test_a_name_taken_now_or_before_by_any_session_gets_a_number(
    daemon: Daemon, paths: Paths
):
    a = (await new(paths, name="docs"))["sessionId"]
    b = (await new(paths))["sessionId"]
    await call(paths, "session.name", {"sessionId": b, "name": "docs-2"})
    await call(paths, "session.name", {"sessionId": b, "name": "other"})
    await call(paths, "session.archive", {"sessionId": a})
    sid = (await new(paths, description="Docs"))["sessionId"]
    assert (await advise(paths, sid))["name"] == "docs-3"


async def test_a_numbered_advice_still_fits_64_characters(daemon: Daemon, paths: Paths):
    long = "alpha bravo charlie delta echo foxtrot golf hotel india juliett kilo"
    first = (await new(paths, description=long))["sessionId"]
    taken = (await advise(paths, first))["name"]
    await call(paths, "session.name", {"sessionId": first, "name": taken})
    sid = (await new(paths, description=long))["sessionId"]
    assert (await advise(paths, sid))["name"] == (
        "alpha-bravo-charlie-delta-echo-foxtrot-golf-hotel-india-2"
    )


async def hage(paths: Paths, capsys, *argv: str) -> tuple[int, str, str]:
    capsys.readouterr()
    try:
        code = await _main(["--home", str(paths.home), *argv])
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out, out.err


async def test_bare_hage_name_prints_the_name_or_the_advice(daemon: Daemon, paths: Paths, capsys):
    sid = (await new(paths, description="Refresh the docs"))["sessionId"]
    assert await hage(paths, capsys, "name", sid) == (
        0,
        "no name; advised: refresh-docs (from description)\n",
        "",
    )
    await call(paths, "session.name", {"sessionId": sid, "name": "readme"})
    assert await hage(paths, capsys, "name", sid) == (0, "readme\n", "")


@pytest.mark.parametrize("flag", ["--clear", "--release"])
async def test_hage_name_still_refuses_two_actions(daemon: Daemon, paths: Paths, capsys, flag):
    sid = (await new(paths))["sessionId"]
    argv = [flag, "x"] if flag == "--release" else [flag]
    code, _, _ = await hage(paths, capsys, "name", sid, "n", *argv)
    assert code == "hage name: give a name, --clear, --release OLD or --suggest"


async def test_the_sources_go_description_subject_reported_title_first_message(
    daemon: Daemon, paths: Paths, monkeypatch
):
    sid = (await new(paths))["sessionId"]
    fields = {
        "inferred": {"subject": "Payments retry"},
        "prose": {"title": "Fix flaky test", "firstMessage": "hello there"},
    }
    monkeypatch.setattr(daemon.extensions, "row_ext", lambda session_id: fields)
    seen = []
    for drop in ("inferred", "prose-title", "prose-first"):
        advice = await advise(paths, sid)
        seen.append((advice["source"], advice["name"]))
        if drop == "inferred":
            fields["inferred"] = {"subject": "!!!"}
        elif drop == "prose-title":
            del fields["prose"]["title"]
        else:
            del fields["prose"]["firstMessage"]
    seen.append(((await advise(paths, sid))["source"], None))
    assert seen == [
        ("subject", "payments-retry"),
        ("reportedTitle", "fix-flaky-test"),
        ("firstMessage", "hello-there"),
        ("directory", None),
    ]
    await call(paths, "session.describe", {"sessionId": sid, "description": "Ship v2"})
    assert (await advise(paths, sid))["source"] == "description"

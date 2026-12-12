"""The fleet page's full read reports what it had to fix: a field no hint brought, and a hint
read that failed (#733). The daemon logs each one and counts them; `hage doctor` shows the count."""

from __future__ import annotations

import asyncio
import logging

from conftest import call, running_daemon

from hage import preflight
from hage.web import FORWARDED


async def test_a_reported_miss_is_logged_with_its_row_and_field_and_counted(paths, daemon, caplog):
    caplog.set_level(logging.WARNING, logger="hage.daemon")
    await call(
        paths,
        "hints.report",
        {"missed": [{"sessionId": "s_a", "field": "liveness"}], "failedReads": 0},
    )
    await call(paths, "hints.report", {"missed": [], "failedReads": 2})
    said = [r.getMessage() for r in caplog.records if "hint" in r.getMessage()]
    assert any("s_a" in m and "liveness" in m for m in said), said
    assert any("2 hint read(s) failed" in m for m in said), said
    got = await call(paths, "hints.missed")
    assert got["missed"] == 1 and got["failedReads"] == 2
    assert got["last"] == [{"sessionId": "s_a", "field": "liveness"}]


async def test_a_bad_report_is_refused(paths, daemon):
    for params in ({"missed": "x"}, {"missed": [{"sessionId": 1}]}, {"failedReads": -1}):
        try:
            await call(paths, "hints.report", params)
        except Exception as exc:  # noqa: BLE001
            assert "missed" in str(exc) or "failedReads" in str(exc)
        else:
            raise AssertionError(params)


async def test_doctor_says_broken_after_a_missed_hint_and_ok_before(paths, adapter):
    async with running_daemon(paths, adapter):
        before = (await asyncio.to_thread(preflight.diagnose, paths)).found["missed-hints"]
        await call(paths, "hints.report", {"missed": [{"sessionId": "s_a", "field": "branch"}]})
        after = (await asyncio.to_thread(preflight.diagnose, paths)).found["missed-hints"]
    assert before.state == "ok"
    assert after.state == "broken"
    assert "1 missed" in after.reason


def test_doctor_without_a_daemon_has_no_count(paths):
    assert preflight.diagnose(paths).found["missed-hints"].state == "not applicable"


def test_the_page_may_report_through_hage_web():
    assert "hints.report" in FORWARDED

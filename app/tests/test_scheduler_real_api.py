"""The scheduler on a real daemon (#847): its runs call the extension API the daemon has, not
the fake's. The fake hage can hide a name the real API lacks, so a run is made here."""

from __future__ import annotations

import asyncio

from conftest import call, running_daemon

from hage.cli import _main
from hage.extension_host import _StateView
from hage.extensions.scheduler.store import Store
from hage.extensions.scheduler.timer import TICK


async def test_a_message_run_ends_at_delivery_on_the_real_daemon(paths, adapter):
    home = ["--home", str(paths.home)]
    async with running_daemon(paths, adapter) as daemon:
        # The first timer tick interrupts runs left from a stop; a run made before it would be cut.
        await asyncio.sleep(2 * TICK)
        made = await call(
            paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "docs-refresh"}
        )
        held = adapter.created[0].hold_turn()
        await call(
            paths, "session.prompt", {"sessionId": made["sessionId"], "text": "work", "wait": False}
        )
        await _main(
            [
                *home,
                "schedule",
                "add",
                "--name",
                "m",
                "--every",
                "1h",
                "--message",
                "docs-refresh",
                "--text",
                "x",
            ]
        )
        await _main([*home, "schedule", "run", "now", "m"])
        store = Store(_StateView(daemon.extensions.state_store(), "scheduler"))
        schedule_id = store.find("m")["id"]
        assert store.runs(schedule_id)[-1]["state"] == "running"
        held.set_result("end_turn")
        loop = asyncio.get_running_loop()
        end = loop.time() + 15.0
        while store.runs(schedule_id)[-1]["state"] == "running" and loop.time() < end:
            await asyncio.sleep(0.2)
        run = store.runs(schedule_id)[-1]
        failures = daemon.extensions.counts.get("scheduler", {})
    assert run["state"] == "succeeded", failures.get("last")
    assert run["sessionId"] == made["sessionId"]


async def test_a_run_that_makes_a_session_makes_it_on_the_real_daemon(paths, adapter, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    home = ["--home", str(paths.home)]
    async with running_daemon(paths, adapter) as daemon:
        await _main(
            [
                *home,
                "schedule",
                "add",
                "--name",
                "nightly",
                "--spawn",
                "fake",
                "--cwd",
                str(work),
                "--text",
                "do it",
                "--every",
                "1h",
            ]
        )
        await _main([*home, "schedule", "run", "now", "nightly"])
        store = Store(_StateView(daemon.extensions.state_store(), "scheduler"))
        runs = store.runs(store.find("nightly")["id"])
        listed = (await call(paths, "session.list", {}))["sessions"]
    (run,) = runs
    assert run["state"] != "failed", run.get("error")
    assert run["sessionId"] is not None
    assert any(s["sessionId"] == run["sessionId"] for s in listed)


async def test_a_spawn_stored_before_adr_0015_runs_as_a_new_session_after_a_restart(
    paths, adapter, tmp_path
):
    """A row written by the old daemon: a spawn, read raw, with no target (ADR 0015)."""
    work = tmp_path / "work"
    work.mkdir()
    old = {
        "id": "s-old0001",
        "name": "nightly",
        "when": {"kind": "interval", "every": 3600, "zone": "UTC"},
        "action": {
            "kind": "spawn",
            "agent": "fake",
            "cwd": str(work),
            "prompt": "do it",
            "model": None,
            "effort": None,
            "mode": None,
            "sessionName": None,
            "forkOf": None,
        },
        "owner": {"kind": "global", "id": None},
        "missed": {"policy": "catchUp", "grace": None},
        "timeout": None,
        "madeBy": {"kind": "human", "id": None},
        "paused": None,
        "done": None,
        "createdAt": 1_800_000_000.0,
        "updatedAt": 1_800_000_000.0,
        "anchor": 1_800_000_000.0,
        "lastFireTime": None,
        "runCount": 0,
        "failedInRow": 0,
    }
    async with running_daemon(paths, adapter) as daemon:
        _StateView(daemon.extensions.state_store(), "scheduler").put("s/s-old0001", old)
    async with running_daemon(paths, adapter) as daemon:
        await _main(["--home", str(paths.home), "schedule", "ls", "--all"])
        store = Store(_StateView(daemon.extensions.state_store(), "scheduler"))
        got = store.get("s-old0001")
    assert got["action"]["kind"] == "prompt"
    assert got["action"]["target"] == "new"
    assert (got["action"]["text"], got["action"]["cwd"]) == ("do it", str(work))


async def test_a_schedule_name_with_a_space_names_its_session_validly(paths, adapter, tmp_path):
    """A duplicate is named "<name> copy": a session cannot take a space (#849)."""
    work = tmp_path / "work"
    work.mkdir()
    home = ["--home", str(paths.home)]
    async with running_daemon(paths, adapter) as daemon:
        for flag in ("--new-session", "--kept-session"):
            name = f"tab r2 copy {flag[2:5]}"
            await _main(
                [
                    *home,
                    "schedule",
                    "add",
                    "--name",
                    name,
                    flag,
                    "fake",
                    "--cwd",
                    str(work),
                    "--text",
                    "do it",
                    "--every",
                    "1h",
                    "--end",
                    "forget",
                ]
            )
            await _main([*home, "schedule", "run", "now", name])
        store = Store(_StateView(daemon.extensions.state_store(), "scheduler"))
        runs = [
            r for s in store.list() for r in store.runs(s["id"]) if s["name"].startswith("tab r2")
        ]
    assert len(runs) == 2
    assert all(r["state"] != "failed" for r in runs), [r.get("error") for r in runs]


async def test_two_prompt_runs_at_one_session_each_keep_their_own_turn_on_the_real_daemon(
    paths, adapter
):
    home = ["--home", str(paths.home)]
    async with running_daemon(paths, adapter) as daemon:
        await asyncio.sleep(2 * TICK)
        await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp", "name": "shared"})
        for name, text in (("first", "one"), ("second", "two")):
            await _main(
                [
                    *home,
                    "schedule",
                    "add",
                    "--name",
                    name,
                    "--every",
                    "1h",
                    "--prompt",
                    "shared",
                    "--text",
                    text,
                ]
            )
        await _main([*home, "schedule", "run", "now", "first"])
        await _main([*home, "schedule", "run", "now", "second"])
        store = Store(_StateView(daemon.extensions.state_store(), "scheduler"))
        loop = asyncio.get_running_loop()
        end = loop.time() + 15.0
        while loop.time() < end and any(
            store.runs(store.find(n)["id"])[-1]["state"] in ("running", "waiting")
            for n in ("first", "second")
        ):
            await asyncio.sleep(0.2)
        first, second = (store.runs(store.find(n)["id"])[-1] for n in ("first", "second"))
        prompts = list(adapter.created[0].prompts)
    assert (first["state"], second["state"]) == ("succeeded", "succeeded")
    assert (first["excerpt"], second["excerpt"]) == ("echo:one", "echo:two")
    assert first["turnId"] and second["turnId"] and first["turnId"] != second["turnId"]
    assert prompts == ["one", "two"]

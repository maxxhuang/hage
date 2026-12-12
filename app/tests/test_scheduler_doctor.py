"""The scheduler's `hage doctor` checks (#715): a daemon that nothing keeps up, and a fire time
that has passed. A fake daemon answers `update.status` on the socket, as the real one does."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from hage import preflight
from hage.cli import _main
from hage.extension_host import StateStore, _StateView
from hage.extensions.scheduler.store import Store

ID = "scheduler"
KEPT_UP = f"{ID}.daemon-kept-up"
ON_TIME = f"{ID}.fire-times"
LAUNCHD = {"kind": "launchd", "label": "com.example.hage"}


@contextmanager
def fake_daemon(paths, supervisor: dict[str, str] | None) -> Iterator[None]:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(paths.socket))
    server.listen()
    server.settimeout(0.1)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except TimeoutError:
                continue
            with conn:
                request = json.loads(conn.makefile("rb").readline())
                if request["method"] == "update.status":
                    reply = {"result": {"supervisor": supervisor}}
                else:
                    reply = {"error": {"code": -32601, "message": "method not found"}}
                conn.sendall(
                    json.dumps({"jsonrpc": "2.0", "id": request["id"], **reply}).encode() + b"\n"
                )

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        server.close()


def test_the_daemon_status_is_read_from_its_socket(paths):
    from hage import update

    assert update.daemon_status(paths) is None
    with fake_daemon(paths, LAUNCHD):
        assert update.daemon_status(paths)["supervisor"] == LAUNCHD


def put_schedule(paths, *, anchor_ago: float = 600, every: int = 60, paused: bool = False) -> str:
    started = time.time() - anchor_ago
    store = Store(_StateView(StateStore(paths.db), ID), clock=lambda: started)
    s = store.add(
        {
            "name": "nightly",
            "when": {"kind": "interval", "zone": "UTC", "every": every},
            "action": {"kind": "message", "to": "s-alpha", "text": "hi"},
        }
    )
    if paused:
        store.pause(s["id"], "held by a person")
    return s["id"]


def switch_off(paths) -> None:
    Store(_StateView(StateStore(paths.db), ID)).switch(False)


def states(paths) -> dict[str, Any]:
    diagnosis = preflight.diagnose(paths, {})
    return {d.feature.id: d for d in diagnosis.features}


def test_no_active_schedule_makes_both_checks_not_applicable(paths):
    shown = states(paths)
    assert shown[KEPT_UP].state == "not applicable"
    assert shown[ON_TIME].state == "not applicable"
    assert not paths.db.exists()


def test_an_active_schedule_with_no_daemon_warns_that_nothing_fires(paths):
    put_schedule(paths)
    (u,) = states(paths)[KEPT_UP].unmet
    assert u.state == "missing"
    assert "nothing fires" in u.reason
    assert states(paths)[ON_TIME].state == "not applicable"


def test_the_daemon_warning_offers_the_install_command_as_its_fix(paths):
    put_schedule(paths)
    (u,) = states(paths)[KEPT_UP].unmet
    assert u.check.fix.commands == ("hage daemon install",)


def test_a_daemon_started_by_hand_warns_that_no_launchagent_keeps_it_up(paths):
    put_schedule(paths)
    with fake_daemon(paths, supervisor=None):
        shown = states(paths)
    (u,) = shown[KEPT_UP].unmet
    assert u.state == "missing"
    assert "LaunchAgent" in u.reason
    assert "LaunchAgent" in u.check.fix.text


def test_a_daemon_under_a_supervisor_passes(paths):
    put_schedule(paths, anchor_ago=30)
    with fake_daemon(paths, supervisor=LAUNCHD):
        shown = states(paths)
    assert shown[KEPT_UP].state == "available"
    assert shown[ON_TIME].state == "available"


def test_a_paused_schedule_is_not_active(paths):
    put_schedule(paths, paused=True)
    with fake_daemon(paths, supervisor=None):
        shown = states(paths)
    assert shown[KEPT_UP].state == "not applicable"


def test_a_schedule_while_the_switch_is_off_is_not_active(paths):
    put_schedule(paths)
    switch_off(paths)
    assert states(paths)[KEPT_UP].state == "not applicable"


def test_a_fire_time_more_than_a_minute_late_warns_and_names_the_schedule(paths):
    put_schedule(paths, anchor_ago=600, every=60)
    with fake_daemon(paths, supervisor=LAUNCHD):
        d = states(paths)[ON_TIME]
    assert d.state == "unavailable"
    (u,) = d.unmet
    assert "nightly" in u.reason


def test_a_fire_time_within_a_minute_is_on_time(paths):
    put_schedule(paths, anchor_ago=30, every=60)
    with fake_daemon(paths, supervisor=LAUNCHD):
        assert states(paths)[ON_TIME].state == "available"


def test_a_late_fire_time_says_nothing_while_no_daemon_runs(paths):
    put_schedule(paths, anchor_ago=600, every=60)
    assert states(paths)[ON_TIME].state == "not applicable"


async def test_doctor_prints_the_scheduler_warning_for_an_unsupervised_daemon(paths, capsys):
    put_schedule(paths)
    with fake_daemon(paths, supervisor=None):
        await _main(["--home", str(paths.home), "doctor"])
    lines = capsys.readouterr().out.splitlines()
    row = next(i for i, line in enumerate(lines) if "Schedules fire while no hage" in line)
    assert lines[row].split()[0] == "warn"
    assert "nothing fires while the daemon is down" in "\n".join(lines[row : row + 4])

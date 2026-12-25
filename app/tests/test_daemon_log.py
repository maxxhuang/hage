"""What `hage daemon`, started as the CLI starts it, writes to its home's `daemon.log` (#524)."""

from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

import pytest
from conftest import call
from waits import until

FAKE = Path(__file__).parent / "fake_codex.py"

# The daemon's start asks each installed agent for its model catalog: these are not installed.
NO_LISTS = {
    name: "/nonexistent/agent" for name in ("HAGE_OMP", "HAGE_PI", "HAGE_AGY", "HAGE_CURSOR")
}


async def test_the_daemon_log_has_the_final_text_length_of_each_told_turn_end(paths, tmp_path):
    home = tmp_path / "user"
    home.mkdir()
    codex = tmp_path / "codex-bin"
    codex.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    codex.chmod(0o755)
    # A home of its own: the daemon sees no agent session and no ledger of the user's.
    env = {
        **os.environ,
        "HOME": str(home),
        "HAGE_HOME": str(paths.home),
        "HAGE_CODEX": str(codex),
        **NO_LISTS,
        "CODEX_HOME": str(home / ".codex"),
        "FAKE_CODEX_HOME": str(home / ".codex"),
    }
    # As `client.connect_or_start` starts it.
    with paths.daemon_stderr.open("a") as log:
        daemon = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "hage",
            "daemon",
            stdout=log,
            stderr=log,
            stdin=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
    try:
        for _ in range(500):
            if paths.socket.exists():
                break
            await asyncio.sleep(0.02)
        sid = (await call(paths, "session.new", {"agent": "codex", "cwd": str(tmp_path)}))[
            "sessionId"
        ]
        await call(paths, "session.prompt", {"sessionId": sid, "text": "echo:All done."})
        for _ in range(250):
            if "turn.ended" in paths.log.read_text():
                break
            await asyncio.sleep(0.02)
    finally:
        daemon.terminate()
        await daemon.wait()
    text = paths.log.read_text()
    assert re.search(
        rf"^\d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d,\d{{3}} INFO hage\.daemon: "
        rf"turn\.ended {sid}:\S+: final text 9 chars$",
        text,
        re.MULTILINE,
    ), text


def _isolated_env(paths, tmp_path) -> dict[str, str]:
    home = tmp_path / "user"
    home.mkdir(exist_ok=True)
    # The fake codex: the daemon's start asks codex for its model catalog.
    codex = tmp_path / "codex-bin"
    codex.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    codex.chmod(0o755)
    return {
        **os.environ,
        "HOME": str(home),
        "HAGE_HOME": str(paths.home),
        "HAGE_CODEX": str(codex),
        **NO_LISTS,
    }


async def test_a_daemon_whose_stderr_goes_elsewhere_still_writes_daemon_log(paths, tmp_path):
    # As launchd starts it: stderr is the plist's StandardErrorPath, not daemon.log (#548).
    elsewhere = tmp_path / "launchd-daemon.log"
    with elsewhere.open("a") as stderr:
        daemon = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "hage",
            "daemon",
            stdout=stderr,
            stderr=stderr,
            stdin=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            env=_isolated_env(paths, tmp_path),
        )
    try:
        await until(
            lambda: paths.log.exists() and "listening on" in paths.log.read_text(),
            10,
            "listening on in daemon.log",
        )
    finally:
        daemon.terminate()
        await daemon.wait()
    assert "INFO hage.daemon: listening on" in paths.log.read_text()
    assert "listening on" not in elsewhere.read_text()


async def test_a_daemon_the_cli_starts_writes_each_line_once(paths, tmp_path, monkeypatch):
    from hage import client as client_module

    monkeypatch.setenv(client_module.AUTOSTART_ENV, "1")
    for key, value in _isolated_env(paths, tmp_path).items():
        monkeypatch.setenv(key, value)
    started = []
    spawn = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        started.append(await spawn(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(client_module.asyncio, "create_subprocess_exec", spy)
    client = await client_module.connect_or_start(paths)
    try:
        await client.call("daemon.ping")
        await client.close()
    finally:
        started[0].terminate()
        await started[0].wait()
    assert paths.log.read_text().count("listening on") == 1


def test_the_daemon_log_rotates_at_its_size_limit(paths):
    import logging

    from hage.daemon_log import setup

    level = logging.getLogger("hage").level
    handler = setup(paths, max_bytes=2000, stderr=False)
    try:
        for i in range(200):
            logging.getLogger("hage.daemon").info("line %d of a long run", i)
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()
        logging.getLogger("hage").setLevel(level)
    assert paths.log.stat().st_size <= 2000
    assert paths.log.with_name("daemon.log.1").exists()
    assert "line 199 of a long run" in paths.log.read_text()


def test_the_daemon_log_has_the_info_lines_of_extension_modules(paths):
    import logging

    from test_extension_load import host_for, write_ext

    from hage.daemon_log import setup

    folder = write_ext(
        paths.home / "extensions",
        "talker",
        daemon=(
            "import logging\nfrom . import helper\n"
            "def register(hage):\n"
            "    logging.getLogger(__name__).info('talker registers')\n"
            "    helper.say()\n"
        ),
    )
    (folder / "helper.py").write_text(
        "import logging\n"
        "def say():\n"
        "    logging.getLogger(__name__).info('ending pid 7 (talker): its acp is gone')\n"
    )
    level = logging.getLogger("hage").level
    handler = setup(paths, stderr=False)
    try:
        host_for(paths).load()
        logging.getLogger("some_library").info("a library's info line")
        logging.getLogger("some_library").warning("a library's warning line")
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()
        logging.getLogger("hage").setLevel(level)
    text = paths.log.read_text()
    assert "talker registers" in text
    assert "ending pid 7 (talker): its acp is gone" in text
    assert "a library's warning line" in text
    assert "a library's info line" not in text


async def test_a_daemon_that_does_not_come_up_names_its_log_files(paths, monkeypatch):
    from hage import client as client_module

    monkeypatch.setenv(client_module.AUTOSTART_ENV, "1")
    monkeypatch.setattr(client_module, "START_TIMEOUT", 0.3)
    monkeypatch.setattr(client_module.sys, "executable", "/usr/bin/false")
    with pytest.raises(client_module.DaemonUnreachable) as exc:
        await client_module.connect_or_start(paths)
    assert str(paths.log) in str(exc.value)
    assert str(paths.daemon_stderr) in str(exc.value)


async def test_a_second_daemon_that_loses_the_lock_leaves_daemon_log_alone(paths, tmp_path):
    env = _isolated_env(paths, tmp_path)
    live = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "hage",
        "daemon",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        stdin=asyncio.subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    try:
        await until(
            lambda: paths.log.exists() and "listening on" in paths.log.read_text(),
            10,
            "listening on in daemon.log",
        )
        before = paths.log.read_bytes()
        loser = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "hage",
            "daemon",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
            env=env,
        )
        async with asyncio.timeout(30):
            _, stderr = await loser.communicate()
    finally:
        live.terminate()
        await live.wait()
    assert loser.returncode != 0
    assert str(paths.lock) in stderr.decode()
    # The live daemon may still append its own start lines; the loser neither cuts nor writes.
    after = paths.log.read_bytes()
    assert after.startswith(before)
    assert str(paths.lock).encode() not in after[len(before) :]

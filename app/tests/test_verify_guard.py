"""The verify skill's `vh` guard runs each check on its own files, so parallel calls do not race (#802)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shlex import quote

import pytest

REPO = Path(__file__).resolve().parents[2]
VH = REPO / ".agents" / "skills" / "verify" / "scripts" / "vh"
TOKEN = "vh-test-token"
PARALLEL_CALLS = 6


def _fake_web(session_list_delay: float) -> ThreadingHTTPServer:
    class Rpc(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if body["method"] == "session.list":
                time.sleep(session_list_delay)
                result: dict = {"sessions": []}
            else:
                result = {"asks": []}
            payload = json.dumps({"result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Rpc)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def vh_instance(tmp_path: Path):
    server = _fake_web(session_list_delay=0.2)
    hv_root = tmp_path / "hv"
    _write_instance(hv_root, server.server_port)
    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "HV_ROOT": str(hv_root)}
    try:
        yield env, hv_root
    finally:
        server.shutdown()


def _write_instance(hv_root: Path, port: int) -> None:
    (hv_root / "h").mkdir(parents=True, exist_ok=True)
    (hv_root / "instance.env").write_text(
        f"REPO={quote(str(REPO))}\n"
        f"HAGE_HOME_DIR={quote(str(hv_root / 'h'))}\n"
        f"PORT={port}\n"
        f"TOKEN={TOKEN}\n"
    )


def test_failing_web_leaves_no_guard_files(vh_instance) -> None:
    env, hv_root = vh_instance
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        _write_instance(hv_root, probe.getsockname()[1])

    result = subprocess.run(
        [str(VH), "rpc", "session.list", "{}"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode != 0
    assert not list(hv_root.glob("guard-*")), "a failed guard check left its temp files behind"


def test_parallel_guard_checks_do_not_read_each_others_files(vh_instance) -> None:
    env, hv_root = vh_instance
    procs = []
    for _ in range(PARALLEL_CALLS):
        procs.append(
            subprocess.Popen(
                [str(VH), "rpc", "session.list", "{}"],
                cwd=REPO,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        time.sleep(0.05)

    outputs = [p.communicate(timeout=60) for p in procs]

    for proc, (out, err) in zip(procs, outputs, strict=True):
        assert proc.returncode == 0, err
        assert "Traceback" not in err
        assert json.loads(out)["result"] == {"sessions": []}
    assert not list(hv_root.glob("guard-*")), "a guard check left its temp files behind"


GUARD = REPO / ".agents" / "skills" / "verify" / "scripts" / "vh_guard.py"
MOVE = "session.moveToHerdr"


def _guard_rpc(
    tmp_path: Path,
    sessions: list[dict],
    method: str,
    params: dict,
    instance_home: Path | None,
    daemon_pid: int | None = None,
    asks: list[dict] | None = None,
) -> subprocess.CompletedProcess:
    sessions_file = tmp_path / "sessions.json"
    asks_file = tmp_path / "asks.json"
    sessions_file.write_text(json.dumps({"result": {"sessions": sessions}}))
    asks_file.write_text(json.dumps({"result": {"asks": asks or []}}))
    env = {"PATH": os.environ["PATH"]}
    if instance_home is not None:
        env["HV_HOME"] = str(instance_home)
    if daemon_pid is not None:
        env["HV_DAEMON_PID"] = str(daemon_pid)
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(GUARD),
            "rpc",
            str(sessions_file),
            str(asks_file),
            method,
            json.dumps(params),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _sleeper(*argv: str) -> subprocess.Popen:
    return subprocess.Popen(list(argv), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _sleeper_with_home(home: Path) -> subprocess.Popen:
    # ps eww hides the environment of Apple platform binaries such as /bin/sleep.
    return _sleeper("env", f"HOME={home}", sys.executable, "-c", "import time; time.sleep(60)")


def _row(session_id: str, pid: int | None, origin: str = "foreign", **extra) -> dict:
    row = {"sessionId": session_id, "origin": origin, "agent": "cursor", "pid": pid, **extra}
    return row


@pytest.fixture
def instance_home(tmp_path: Path) -> Path:
    home = tmp_path / "hv" / "home"
    home.mkdir(parents=True)
    return home


def test_move_to_herdr_allowed_for_own_foreign_chat(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_rpc(
            tmp_path, [_row("s_own", proc.pid)], MOVE, {"sessionId": "s_own"}, instance_home
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 0, result.stderr


def test_move_to_herdr_allowed_for_own_created_session(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        row = _row("s_made", proc.pid, origin="created")
        result = _guard_rpc(tmp_path, [row], MOVE, {"sessionId": "s_made"}, instance_home)
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 0, result.stderr


def test_move_to_herdr_refused_for_process_of_another_home(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(tmp_path / "real-home")
    try:
        result = _guard_rpc(
            tmp_path, [_row("s_real", proc.pid)], MOVE, {"sessionId": "s_real"}, instance_home
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3
    assert "refused" in result.stderr


def test_move_to_herdr_refused_when_home_is_a_prefix_of_instance_home(
    tmp_path, instance_home
) -> None:
    proc = _sleeper_with_home(Path(str(instance_home) + "2"))
    try:
        result = _guard_rpc(
            tmp_path, [_row("s_pre", proc.pid)], MOVE, {"sessionId": "s_pre"}, instance_home
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def test_move_to_herdr_refused_when_home_appears_only_in_argv(tmp_path, instance_home) -> None:
    proc = _sleeper(
        "env",
        f"HOME={tmp_path / 'real-home'}",
        sys.executable,
        "-c",
        "import time; time.sleep(60)",
        f"HOME={instance_home}",
    )
    try:
        result = _guard_rpc(
            tmp_path, [_row("s_argv", proc.pid)], MOVE, {"sessionId": "s_argv"}, instance_home
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def test_move_to_herdr_refused_when_pid_is_not_running(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    proc.kill()
    proc.wait()
    result = _guard_rpc(
        tmp_path, [_row("s_dead", proc.pid)], MOVE, {"sessionId": "s_dead"}, instance_home
    )
    assert result.returncode == 3


def test_move_to_herdr_refused_without_pid(tmp_path, instance_home) -> None:
    result = _guard_rpc(
        tmp_path, [_row("s_nopid", None)], MOVE, {"sessionId": "s_nopid"}, instance_home
    )
    assert result.returncode == 3


def test_move_to_herdr_refused_for_unlisted_session(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_rpc(
            tmp_path, [_row("s_other", proc.pid)], MOVE, {"sessionId": "s_missing"}, instance_home
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def test_move_to_herdr_refused_without_instance_home(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_rpc(
            tmp_path, [_row("s_nohome", proc.pid)], MOVE, {"sessionId": "s_nohome"}, None
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def test_move_to_herdr_judged_by_writer_pid_not_viewer(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(tmp_path / "real-home")
    try:
        row = _row("s_view", proc.pid, terminalPid=os.getpid())
        result = _guard_rpc(tmp_path, [row], MOVE, {"sessionId": "s_view"}, instance_home)
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def test_take_over_refused_even_for_own_process(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_rpc(
            tmp_path,
            [_row("s_take", proc.pid)],
            "session.takeOver",
            {"sessionId": "s_take"},
            instance_home,
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def _driven_row(session_id: str) -> dict:
    return _row(session_id, None, origin="created", drives=True)


def test_move_to_herdr_allowed_for_chat_hage_drives(tmp_path, instance_home) -> None:
    daemon = _sleeper_with_home(instance_home)
    try:
        result = _guard_rpc(
            tmp_path,
            [_driven_row("s_drv")],
            MOVE,
            {"sessionId": "s_drv"},
            instance_home,
            daemon_pid=daemon.pid,
        )
    finally:
        daemon.kill()
        daemon.wait()
    assert result.returncode == 0, result.stderr


def test_move_to_herdr_refused_for_chat_of_another_daemon(tmp_path, instance_home) -> None:
    daemon = _sleeper_with_home(tmp_path / "real-home")
    try:
        result = _guard_rpc(
            tmp_path,
            [_driven_row("s_drv")],
            MOVE,
            {"sessionId": "s_drv"},
            instance_home,
            daemon_pid=daemon.pid,
        )
    finally:
        daemon.kill()
        daemon.wait()
    assert result.returncode == 3


def test_move_to_herdr_refused_for_chat_hage_drives_without_daemon(tmp_path, instance_home) -> None:
    result = _guard_rpc(
        tmp_path, [_driven_row("s_drv")], MOVE, {"sessionId": "s_drv"}, instance_home
    )
    assert result.returncode == 3


def _guard_cli(
    tmp_path: Path, listing: dict, asks: dict, *args: str, home: Path | None = None
) -> subprocess.CompletedProcess:
    sessions_file = tmp_path / "sessions.json"
    asks_file = tmp_path / "asks.json"
    sessions_file.write_text(json.dumps(listing))
    asks_file.write_text(json.dumps(asks))
    return subprocess.run(
        [sys.executable, "-I", str(GUARD), "cli", str(sessions_file), str(asks_file), *args],
        env={"PATH": os.environ["PATH"], **({"HV_HOME": str(home)} if home else {})},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_cli_mode_refuses_a_name_of_a_foreign_session_in_the_daemon_listing(tmp_path) -> None:
    listing = {"sessions": [_row("s_foreign", None, name="billing")]}
    result = _guard_cli(tmp_path, listing, {"asks": []}, "stop", "billing")
    assert result.returncode == 3
    assert "s_foreign" in result.stderr


def test_cli_mode_allows_a_plain_call_when_the_daemon_lists_nothing(tmp_path) -> None:
    result = _guard_cli(tmp_path, {}, {}, "ls")
    assert result.returncode == 0, result.stderr


def _ask(ask_id: str, session_id: str) -> dict:
    return {"askId": ask_id, "sessionId": session_id}


@pytest.mark.parametrize("verb", ["allow", "deny", "answer", "handback", "show"])
def test_cli_ask_verb_allowed_for_foreign_session_in_the_instance_home(
    tmp_path, instance_home, verb
) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_cli(
            tmp_path,
            {"sessions": [_row("s_own", proc.pid)]},
            {"asks": [_ask("a_1", "s_own")]},
            verb,
            "a_1",
            home=instance_home,
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 0, result.stderr


def test_cli_ask_verb_refused_for_foreign_session_of_another_home(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(tmp_path / "real-home")
    try:
        result = _guard_cli(
            tmp_path,
            {"sessions": [_row("s_real", proc.pid)]},
            {"asks": [_ask("a_1", "s_real")]},
            "allow",
            "a_1",
            home=instance_home,
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3
    assert "a session this instance did not create" in result.stderr


@pytest.mark.parametrize("pid", [None, 0])
def test_cli_ask_verb_refused_for_foreign_session_with_no_process(
    tmp_path, instance_home, pid
) -> None:
    result = _guard_cli(
        tmp_path,
        {"sessions": [_row("s_nopid", pid)]},
        {"asks": [_ask("a_1", "s_nopid")]},
        "allow",
        "a_1",
        home=instance_home,
    )
    assert result.returncode == 3


def test_cli_ask_verb_refused_without_instance_home(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_cli(
            tmp_path,
            {"sessions": [_row("s_own", proc.pid)]},
            {"asks": [_ask("a_1", "s_own")]},
            "allow",
            "a_1",
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


def test_cli_ask_verb_still_allowed_for_created_session(tmp_path, instance_home) -> None:
    result = _guard_cli(
        tmp_path,
        {"sessions": [_row("s_made", None, origin="created")]},
        {"asks": [_ask("a_1", "s_made")]},
        "allow",
        "a_1",
        home=instance_home,
    )
    assert result.returncode == 0, result.stderr


def test_cli_ask_verb_does_not_open_the_session_handles(tmp_path, instance_home) -> None:
    proc = _sleeper_with_home(instance_home)
    try:
        result = _guard_cli(
            tmp_path,
            {"sessions": [_row("s_own", proc.pid)]},
            {"asks": [_ask("a_1", "s_own")]},
            "show",
            "s_own",
            home=instance_home,
        )
    finally:
        proc.kill()
        proc.wait()
    assert result.returncode == 3


@pytest.mark.parametrize("method", ["ask.answer", "ask.handBack", "ask.show"])
def test_rpc_ask_method_allowed_only_for_foreign_session_in_the_instance_home(
    tmp_path, instance_home, method
) -> None:
    own = _sleeper_with_home(instance_home)
    other = _sleeper_with_home(tmp_path / "real-home")
    try:
        rows = [_row("s_own", own.pid), _row("s_real", other.pid)]
        asks = [_ask("a_own", "s_own"), _ask("a_real", "s_real")]
        allowed = _guard_rpc(tmp_path, rows, method, {"askId": "a_own"}, instance_home, asks=asks)
        refused = _guard_rpc(tmp_path, rows, method, {"askId": "a_real"}, instance_home, asks=asks)
    finally:
        for proc in (own, other):
            proc.kill()
            proc.wait()
    assert allowed.returncode == 0, allowed.stderr
    assert refused.returncode == 3


GUARD = REPO / ".agents" / "skills" / "verify" / "scripts" / "vh_guard.py"


@pytest.mark.parametrize(
    ("verb", "code"), [("plan", 0), ("skills", 0), ("subagents", 0), ("jobs", 0), ("prompt", 3)]
)
def test_a_read_only_verb_may_name_a_foreign_session_and_a_drive_verb_may_not(tmp_path, verb, code):
    sessions = tmp_path / "sessions.json"
    sessions.write_text(
        json.dumps({"sessions": [{"sessionId": "s_foreign1", "origin": "foreign"}]})
    )
    asks = tmp_path / "asks.json"
    asks.write_text(json.dumps({"asks": []}))
    found = subprocess.run(
        [sys.executable, str(GUARD), "cli", str(sessions), str(asks), verb, "s_foreign1"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert found.returncode == code, found.stderr


@pytest.mark.parametrize(
    ("method", "code"),
    [
        ("session.subagents", 0),
        ("session.backgroundJobs", 0),
        ("session.send", 3),
    ],
)
def test_a_read_only_rpc_may_name_a_foreign_session_and_a_drive_rpc_may_not(
    tmp_path, instance_home, method, code
) -> None:
    sessions = [{"sessionId": "s_foreign1", "origin": "foreign"}]
    found = _guard_rpc(tmp_path, sessions, method, {"sessionId": "s_foreign1"}, instance_home)
    assert found.returncode == code, found.stderr

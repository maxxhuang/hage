"""The verify skill's `vh` guard runs each check on its own files, so parallel calls do not race (#802)."""

from __future__ import annotations

import importlib.util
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

from hage.extensions.opencode.processes import _program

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
    daemon_pid: int | str | None = None,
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


def test_move_to_herdr_allowed_for_own_chat_when_the_instance_home_has_a_space(tmp_path) -> None:
    home = tmp_path / "hv root" / "home"
    home.mkdir(parents=True)
    proc = _sleeper_with_home(home)
    try:
        result = _guard_rpc(tmp_path, [_row("s_own", proc.pid)], MOVE, {"sessionId": "s_own"}, home)
    finally:
        _stop(proc)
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


def test_move_to_herdr_refuses_a_daemon_pid_that_is_not_a_number(tmp_path, instance_home) -> None:
    result = _guard_rpc(
        tmp_path,
        [_driven_row("s_drv")],
        MOVE,
        {"sessionId": "s_drv"},
        instance_home,
        daemon_pid="12x",
    )
    assert result.returncode == 3
    assert "HV_DAEMON_PID" in result.stderr
    assert "Traceback" not in result.stderr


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


def test_cli_read_allowed_for_foreign_session_whose_store_is_in_the_instance_home(
    tmp_path, instance_home
) -> None:
    row = _row("s_store", None, transcript=f"{instance_home}/opencode.db/ses_store")
    result = _guard_cli(
        tmp_path, {"sessions": [row]}, {"asks": []}, "read", "s_store", home=instance_home
    )
    assert result.returncode == 0, result.stderr


def test_cli_read_refused_for_foreign_session_whose_store_is_another_home(
    tmp_path, instance_home
) -> None:
    row = _row("s_real", None, transcript=f"{tmp_path / 'real-home'}/opencode.db/ses_real")
    result = _guard_cli(
        tmp_path, {"sessions": [row]}, {"asks": []}, "read", "s_real", home=instance_home
    )
    assert result.returncode == 3
    assert "a session this instance did not create" in result.stderr


def test_cli_drive_verb_refused_for_foreign_session_whose_store_is_in_the_instance_home(
    tmp_path, instance_home
) -> None:
    row = _row("s_store", None, transcript=f"{instance_home}/opencode.db/ses_store")
    result = _guard_cli(
        tmp_path, {"sessions": [row]}, {"asks": []}, "prompt", "s_store", home=instance_home
    )
    assert result.returncode == 3


def test_rpc_read_allowed_for_foreign_session_whose_store_is_in_the_instance_home(
    tmp_path, instance_home
) -> None:
    sessions = [_row("s_store", None, transcript=f"{instance_home}/opencode.db/ses_store")]
    found = _guard_rpc(tmp_path, sessions, "session.read", {"sessionId": "s_store"}, instance_home)
    assert found.returncode == 0, found.stderr


def _guard_processes(root: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", str(GUARD), "processes"],
        env={"PATH": os.environ["PATH"], "HV_ROOT": str(root), **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def _clean_env() -> dict[str, str]:
    # The test run may set XDG_* itself; an instance process must start from none.
    return {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "OPENCODE_"))}


def _opencode_process(home: Path, **folders: Path) -> subprocess.Popen:
    pairs = [f"{name}={path}" for name, path in folders.items()]
    return subprocess.Popen(
        ["env", f"HOME={home}", *pairs, sys.executable, "-c", "import time; time.sleep(60)"],
        env=_clean_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _stop(*procs: subprocess.Popen) -> None:
    for proc in procs:
        proc.kill()
        proc.wait()


def _four_folders(home: Path) -> dict[str, Path]:
    return {
        "XDG_CONFIG_HOME": home / ".config",
        "XDG_DATA_HOME": home / ".local" / "share",
        "XDG_STATE_HOME": home / ".local" / "state",
        "XDG_CACHE_HOME": home / ".cache",
    }


@pytest.mark.parametrize("var", ["XDG_DATA_HOME", "XDG_STATE_HOME"])
def test_process_check_refuses_an_instance_process_with_a_folder_of_the_user(tmp_path, var) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    user_folder = tmp_path / "user" / "opencode-folder"
    proc = _opencode_process(home, **{**_four_folders(home), var: user_folder})
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 3
    assert f"process {proc.pid}" in result.stderr
    assert var in result.stderr
    assert str(user_folder) in result.stderr


def test_process_check_allows_an_instance_process_with_all_four_folders_inside(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    proc = _opencode_process(home, **_four_folders(home))
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 0, result.stderr


def test_process_check_allows_an_instance_process_whose_folder_defaults_are_inside(
    tmp_path,
) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    proc = _opencode_process(home)
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 0, result.stderr


def test_process_check_refuses_an_instance_process_with_a_user_home_for_the_defaults(
    tmp_path,
) -> None:
    root = tmp_path / "hv"
    (root / "home").mkdir(parents=True)
    user_home = tmp_path / "user-home"
    proc = _opencode_process(user_home, XDG_CONFIG_HOME=root / "home" / ".config")
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 3
    assert "XDG_DATA_HOME" in result.stderr


def test_process_check_runs_in_every_mode_when_hv_root_is_set(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    proc = _opencode_process(home, **{**_four_folders(home), "XDG_DATA_HOME": tmp_path / "user"})
    sessions = tmp_path / "sessions.json"
    sessions.write_text("{}")
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(GUARD), "cli", str(sessions), str(sessions), "ls"],
            env={"PATH": os.environ["PATH"], "HV_ROOT": str(root)},
            capture_output=True,
            text=True,
            timeout=60,
        )
    finally:
        _stop(proc)
    assert result.returncode == 3
    assert "XDG_DATA_HOME" in result.stderr


_LISTEN_CODE = (
    "import socket, sys, time; s = socket.socket(); "
    "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1); s.bind(('127.0.0.1', 0)); s.listen(); "
    "print(s.getsockname()[1], flush=True); time.sleep(60)"
)
_CONNECT_CODE = (
    "import socket, sys, time; c = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); "
    "print('up', flush=True); time.sleep(60)"
)


def _user_service(tmp_path: Path, home: Path | None = None) -> tuple[subprocess.Popen, int]:
    proc = subprocess.Popen(
        [
            "env",
            f"HOME={home or tmp_path / 'user-home'}",
            sys.executable,
            "-c",
            _LISTEN_CODE,
            "serve",
            "--service",
        ],
        env=_clean_env(),
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    return proc, int(proc.stdout.readline())


def _connecting_instance_process(home: Path, port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        ["env", f"HOME={home}", sys.executable, "-c", _CONNECT_CODE, str(port)],
        env=_clean_env(),
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "up"
    return proc


def test_process_check_refuses_an_instance_process_connected_to_a_user_service(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    service, port = _user_service(tmp_path)
    client = _connecting_instance_process(home, port)
    try:
        result = _guard_processes(root)
    finally:
        _stop(client, service)
    assert result.returncode == 3
    assert f"port {port}" in result.stderr


def _listener(home: Path) -> tuple[subprocess.Popen, int]:
    proc = subprocess.Popen(
        ["env", f"HOME={home}", sys.executable, "-c", _LISTEN_CODE],
        env=_clean_env(),
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    return proc, int(proc.stdout.readline())


_BOUND_CONNECT_CODE = (
    "import socket, sys, time; c = socket.socket(); "
    "c.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1); "
    "c.bind(('127.0.0.1', int(sys.argv[1]))); c.connect(('127.0.0.1', int(sys.argv[2]))); "
    "print('up', flush=True); time.sleep(60)"
)


def test_process_check_allows_an_instance_socket_whose_local_port_is_a_user_service_port(
    tmp_path,
) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    service, service_port = _user_service(tmp_path)
    other, other_port = _listener(tmp_path / "user-home")
    client = subprocess.Popen(
        [
            "env",
            f"HOME={home}",
            sys.executable,
            "-c",
            _BOUND_CONNECT_CODE,
            str(service_port),
            str(other_port),
        ],
        env=_clean_env(),
        stdout=subprocess.PIPE,
        text=True,
    )
    assert client.stdout is not None
    assert client.stdout.readline().strip() == "up"
    try:
        result = _guard_processes(root)
    finally:
        _stop(client, other, service)
    assert result.returncode == 0, result.stderr


def test_process_check_allows_an_instance_client_of_its_own_service(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    service, port = _user_service(tmp_path, home=home)
    client = _connecting_instance_process(home, port)
    try:
        result = _guard_processes(root)
    finally:
        _stop(client, service)
    assert result.returncode == 0, result.stderr


def test_process_check_ignores_a_name_value_token_in_the_argv_of_a_user_process(tmp_path) -> None:
    root = tmp_path / "hv"
    (root / "home").mkdir(parents=True)
    proc = subprocess.Popen(
        [
            "env",
            "-i",
            f"PATH={os.environ['PATH']}",
            f"HOME={tmp_path / 'user-home'}",
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            f"XDG_STATE_HOME={root / 'home' / '.local' / 'state'}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 0, result.stderr


def test_process_check_resolves_a_symlink_in_the_root(tmp_path) -> None:
    real = tmp_path / "real"
    (real / "home").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    proc = _opencode_process(
        real / "home", **{**_four_folders(real / "home"), "XDG_DATA_HOME": tmp_path / "outside"}
    )
    try:
        result = _guard_processes(link)
    finally:
        _stop(proc)
    assert result.returncode == 3
    assert "XDG_DATA_HOME" in result.stderr


def test_process_check_allows_an_instance_process_not_connected_to_a_user_service(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    service, _ = _user_service(tmp_path)
    proc = _opencode_process(home)
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc, service)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", ["XDG_DATA_HOME", "OPENCODE_CONFIG", "HAGE_HOME", "HOME"])
def test_up_refuses_an_env_that_names_an_instance_folder_or_opencode_setting(
    name, tmp_path
) -> None:
    # --agents bogus makes `up` die on its next check if the --env refusal is missing, so a
    # broken check starts no instance.
    result = subprocess.run(
        [str(VH), "up", "--agents", "bogus", "--env", f"{name}=/x"],
        cwd=REPO,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert name in result.stderr
    assert "--agents" not in result.stderr


def test_process_check_refuses_when_the_process_table_cannot_be_read(tmp_path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "ps").write_text("#!/bin/sh\nexit 1\n")
    (fake_bin / "ps").chmod(0o755)
    result = subprocess.run(
        [sys.executable, "-I", str(GUARD), "processes"],
        env={"PATH": f"{fake_bin}:{os.environ['PATH']}", "HV_ROOT": str(tmp_path / "hv")},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 3
    assert "could not run" in result.stderr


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


def test_process_check_reads_an_env_value_with_a_space_whole(tmp_path) -> None:
    root = tmp_path / "hv root"
    home = root / "home"
    home.mkdir(parents=True)
    user_folder = tmp_path / "user dir" / "data"
    proc = _opencode_process(home, **{**_four_folders(home), "XDG_DATA_HOME": user_folder})
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 3
    assert str(user_folder) in result.stderr


def test_process_check_allows_an_instance_root_with_a_space(tmp_path) -> None:
    root = tmp_path / "hv root"
    home = root / "home"
    home.mkdir(parents=True)
    good = _opencode_process(home, **_four_folders(home))
    try:
        allowed = _guard_processes(root)
        # Refused only if HOME with its space is read as inside: the process is taken.
        bad = _opencode_process(home, XDG_DATA_HOME=tmp_path / "user-data")
        try:
            refused = _guard_processes(root)
        finally:
            _stop(bad)
    finally:
        _stop(good)
    assert allowed.returncode == 0, allowed.stderr
    assert refused.returncode == 3
    assert f"process {bad.pid} uses {tmp_path / 'user-data'}" in refused.stderr


def test_process_check_keeps_every_value_of_a_key_that_appears_twice(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    folders = {**_four_folders(home), "XDG_DATA_HOME": tmp_path / "user-data"}
    # A value that holds ` NAME=` text reads as a second XDG_DATA_HOME, after the real one.
    junk = f"JUNK=x XDG_DATA_HOME={home / '.local' / 'share'}"
    proc = subprocess.Popen(
        [
            "env",
            "-i",
            f"PATH={os.environ['PATH']}",
            f"HOME={home}",
            *(f"{k}={v}" for k, v in folders.items()),
            junk,
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        result = _guard_processes(root)
    finally:
        _stop(proc)
    assert result.returncode == 3
    assert f"process {proc.pid} uses {tmp_path / 'user-data'}" in result.stderr


# "²" passes str.isdigit() but int() rejects it.
@pytest.mark.parametrize("value", ["12x", "²"], ids=["letter", "superscript"])
@pytest.mark.parametrize("var", ["HV_DAEMON_PID", "HV_DAEMON_UP_PID", "HV_WEB_PID"])
def test_process_check_refuses_a_root_pid_that_is_not_a_number(tmp_path, var, value) -> None:
    (tmp_path / "hv" / "home").mkdir(parents=True)
    result = _guard_processes(tmp_path / "hv", **{var: value})
    assert result.returncode == 3
    assert var in result.stderr
    assert "Traceback" not in result.stderr


def test_process_check_takes_an_empty_root_pid_as_none(tmp_path) -> None:
    (tmp_path / "hv" / "home").mkdir(parents=True)
    result = _guard_processes(tmp_path / "hv", HV_DAEMON_PID="", HV_WEB_PID="")
    assert result.returncode == 0, result.stderr


# The grandchild's argv comes from GRANDCHILD, so only the grandchild names it.
_SPAWN_CODE = (
    "import json, os, subprocess, sys, time; "
    "child = subprocess.Popen(sys.argv[1:] or json.loads(os.environ['GRANDCHILD'])); "
    "print(child.pid, flush=True); time.sleep(60)"
)


def _python_keeping_argv0() -> str:
    # A framework Python re-executes Python.app, which drops a custom argv[0].
    app = Path(sys.base_prefix) / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    return str(app) if app.exists() else sys.executable


def _reduced_grandchild(tmp_path: Path, argv0: str, *args: str) -> list[str]:
    """Runs as `argv0 ... args` with a reduced env: no HOME of the instance, no XDG_*."""
    return [
        "env",
        "-i",
        f"PATH={os.environ['PATH']}",
        f"HOME={tmp_path / 'user-home'}",
        "bash",
        "-c",
        'exec -a "$0" "$@"',
        argv0,
        _python_keeping_argv0(),
        "-c",
        "import time; time.sleep(60)",
        *args,
    ]


def _instance_parent_of(
    tmp_path: Path, argv0: str, *args: str
) -> tuple[subprocess.Popen, list[int]]:
    """A parent with a reduced-env grandchild. Returns the parent and the pids under it."""
    parent = subprocess.Popen(
        [sys.executable, "-c", _SPAWN_CODE, sys.executable, "-c", _SPAWN_CODE],
        env={**_clean_env(), "GRANDCHILD": json.dumps(_reduced_grandchild(tmp_path, argv0, *args))},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert parent.stdout is not None
    return parent, [int(parent.stdout.readline()), int(parent.stdout.readline())]


def _kill(*pids: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


def _stop_tree(parent: subprocess.Popen, pids: list[int]) -> None:
    _kill(*pids)
    _stop(parent)


OPENCODE = "/opt/opencode-ai/bin/opencode"
OPENCODE_PROGRAMS = [
    OPENCODE,
    "/opt/u/Library/Application Support/ai.opencode.desktop/opencode-cli",
    "/opt/u/My Tools/.opencode/bin/opencode",
]


@pytest.mark.parametrize(
    "argv0", OPENCODE_PROGRAMS, ids=["opencode", "desktop-cli", "opencode-path-with-a-space"]
)
@pytest.mark.parametrize("var", ["HV_DAEMON_PID", "HV_WEB_PID"])
def test_process_check_takes_an_opencode_descendant_of_the_daemon_or_web(
    tmp_path, var, argv0
) -> None:
    root = tmp_path / "hv"
    (root / "home").mkdir(parents=True)
    parent, (middle, grandchild) = _instance_parent_of(tmp_path, argv0)
    try:
        taken = _guard_processes(root, **{var: str(parent.pid)})
        not_named = _guard_processes(root)
    finally:
        _stop_tree(parent, [grandchild, middle])
    assert taken.returncode == 3
    assert f"process {grandchild}" in taken.stderr
    assert str(tmp_path / "user-home") in taken.stderr
    assert not_named.returncode == 0, not_named.stderr


@pytest.mark.parametrize(
    ("argv0", "args"),
    [("/opt/helper/bin/git", ()), ("tail", ("opencode.log",))],
    ids=["other-program", "opencode-named-argument"],
)
def test_process_check_ignores_a_descendant_whose_program_is_not_opencode(
    tmp_path, argv0, args
) -> None:
    root = tmp_path / "hv"
    (root / "home").mkdir(parents=True)
    parent, pids = _instance_parent_of(tmp_path, argv0, *args)
    try:
        result = _guard_processes(root, HV_DAEMON_PID=str(parent.pid))
    finally:
        _stop_tree(parent, pids)
    assert result.returncode == 0, result.stderr


def _names_opencode():
    spec = importlib.util.spec_from_file_location("vh_guard", GUARD)
    assert spec and spec.loader
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    return guard.names_opencode


@pytest.mark.parametrize(
    ("argv", "guard", "hage"),
    [
        (("opencode", "-s", "ses_1"), True, True),
        ((OPENCODE, "serve", "--service"), True, True),
        (("/opt/oc/opencode-cli", "acp"), True, True),
        # No such file: hage needs the joined path to be the program.
        (
            ("/opt/u/Library/Application", "Support/ai.opencode.desktop/opencode-cli", "acp"),
            True,
            False,
        ),
        (("tail", "opencode.log"), False, False),
        (("/opt/helper/bin/git", "log"), False, False),
        (("/usr/bin/node", "/opt/oc/bin/opencode"), False, False),
        (("/opt/u/My", "Tools/bin/opencode.log"), False, False),
        ((), False, False),
        # A relative `…/opencode` argument: the guard takes it (fail-closed), hage does not.
        (("/usr/bin/rg", "docs/opencode", "-s", "ses_1"), True, False),
        (("/usr/bin/vim", "app/x/opencode", "acp"), True, False),
        (("/usr/bin/vim", "notes/opencode-cli", "-s", "x"), True, False),
    ],
)
def test_the_guard_and_hage_read_the_same_argv_as_opencode(argv, guard, hage) -> None:
    assert _names_opencode()(list(argv)) is guard
    assert (_program(argv) is not None) is hage


@pytest.mark.parametrize("name", ["opencode", "opencode-cli"])
@pytest.mark.parametrize("spaces", [1, 2, 4])
def test_the_guard_and_hage_read_an_opencode_binary_under_a_path_with_a_space(
    tmp_path, spaces, name
) -> None:
    binary = tmp_path / " ".join(["My"] * (spaces + 1)) / ".opencode" / "bin" / name
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    argv = [*str(binary).split(" "), "-s", "ses_1"]
    assert _names_opencode()(argv)
    assert _program(argv) == spaces


def _fake_lsof(tmp_path: Path, sockets: str, default_port_listeners: str = "") -> Path:
    """An `lsof` that prints canned `-F` records: the instance's sockets, and the listeners of
    49374."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (tmp_path / "sockets").write_text(sockets)
    (tmp_path / "listeners").write_text(default_port_listeners)
    (fake_bin / "lsof").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        f"  *-iTCP:49374*) cat {quote(str(tmp_path / 'listeners'))} ;;\n"
        f'  *"-a -iTCP -p "*) cat {quote(str(tmp_path / "sockets"))} ;;\n'
        "esac\n"
    )
    (fake_bin / "lsof").chmod(0o755)
    return fake_bin


@pytest.mark.parametrize(
    ("sockets", "listeners", "code"),
    [
        ("f5\nn127.0.0.1:49374\nTST=LISTEN\n", "", 3),
        ("f5\nn127.0.0.1:49374\nTST=CLOSED\n", "", 0),
        ("f5\nn127.0.0.1:50000->127.0.0.1:49374\nTST=ESTABLISHED\n", "", 0),
        ("f5\nn127.0.0.1:50000->127.0.0.1:49374\nTST=ESTABLISHED\n", "p1\nf9\n", 3),
    ],
    ids=[
        "instance-listener",
        "bound-not-listening",
        "remote-no-listener",
        "remote-foreign-listener",
    ],
)
def test_process_check_judges_the_default_service_port(tmp_path, sockets, listeners, code) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    proc = _opencode_process(home)
    fake_bin = _fake_lsof(tmp_path, f"p{proc.pid}\n{sockets}", listeners)
    try:
        result = _guard_processes(root, PATH=f"{fake_bin}:{os.environ['PATH']}")
    finally:
        _stop(proc)
    assert result.returncode == code, result.stderr
    if code:
        assert "port 49374" in result.stderr


def test_down_runs_the_process_check_and_still_stops_and_cleans(tmp_path) -> None:
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    (root / "h").mkdir()
    evidence = tmp_path / "evidence"
    # Detached, so it is reaped once it ends: a zombie child of the test still answers `kill -0`.
    web_pid = int(
        subprocess.run(
            [
                "sh",
                "-c",
                f'{quote(sys.executable)} -c "import time; time.sleep(60)" >/dev/null 2>&1 & echo $!',
            ],
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(home),
                "HAGE_HOME": str(root / "h"),
                **{k: str(v) for k, v in _four_folders(home).items()},
            },
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    )
    bad = _opencode_process(home, **{**_four_folders(home), "XDG_DATA_HOME": tmp_path / "user"})
    (root / "instance.env").write_text(
        f"REPO={quote(str(REPO))}\n"
        f"HAGE_HOME_DIR={quote(str(root / 'h'))}\n"
        f"EVIDENCE={quote(str(evidence))}\n"
        f"WEB_PID={web_pid}\n"
        "DAEMON_PID=\n"
    )
    try:
        result = subprocess.run(
            [str(VH), "down"],
            cwd=REPO,
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HV_ROOT": str(root)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        web_ended = (
            subprocess.run(["kill", "-0", str(web_pid)], capture_output=True).returncode != 0
        )
    finally:
        _stop(bad)
        subprocess.run(["kill", "-9", str(web_pid)], capture_output=True)
    assert result.returncode != 0
    assert "XDG_DATA_HOME" in result.stderr
    assert web_ended
    assert not root.exists()
    assert (evidence / "logs" / "live-daemon.txt").exists()


def test_down_names_a_left_over_process_without_its_environment(tmp_path) -> None:
    root = tmp_path / "hv"
    (root / "home").mkdir(parents=True)
    (root / "h").mkdir()
    left = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(root / "home"),
            "HAGE_HOME": str(root / "h"),
            "VH_TEST_SECRET": "leaked-secret-value",
        },
    )
    (root / "instance.env").write_text(
        f"REPO={quote(str(REPO))}\n"
        f"HAGE_HOME_DIR={quote(str(root / 'h'))}\n"
        f"EVIDENCE={quote(str(tmp_path / 'evidence'))}\n"
        "WEB_PID=\n"
        "DAEMON_PID=\n"
    )
    try:
        result = subprocess.run(
            [str(VH), "down"],
            cwd=REPO,
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HV_ROOT": str(root)},
            capture_output=True,
            text=True,
            timeout=60,
        )
    finally:
        _stop(left)
    assert result.returncode != 0
    assert "still running" in result.stderr
    listed = [
        line for line in result.stderr.splitlines() if line.strip().startswith(f"{left.pid} ")
    ]
    assert listed and listed[0].endswith("time.sleep(60)"), result.stderr
    assert "leaked-secret-value" not in result.stderr + result.stdout


def test_free_port_never_gives_the_default_service_port(tmp_path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    calls = tmp_path / "calls"
    (fake_bin / "python3").write_text(
        f"#!/bin/sh\necho x >> {quote(str(calls))}\n"
        f'[ "$(wc -l < {quote(str(calls))})" -lt 3 ] && echo 49374 || echo 50001\n'
    )
    (fake_bin / "python3").chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", 'eval "$(sed -n "/^free_port()/,/^}/p" "$0")"; free_port', str(VH)],
        env={"PATH": f"{fake_bin}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.stdout.strip() == "50001", result.stderr


def test_free_port_fails_when_python_fails(tmp_path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "python3").write_text("#!/bin/sh\nexit 1\n")
    (fake_bin / "python3").chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", 'eval "$(sed -n "/^free_port()/,/^}/p" "$0")"; free_port', str(VH)],
        env={"PATH": f"{fake_bin}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert result.stdout.strip() == ""


def _vh_down_with_fake_daemon(
    tmp_path: Path,
    *,
    in_lock: bool,
    recorded: str | None,
    extra_env: dict[str, str] | None = None,
    hage_home: str | None = None,
) -> tuple[subprocess.CompletedProcess, int, bool]:
    """`vh down` with a fake daemon that has an OpenCode-named reduced-env grandchild. The daemon
    is named by daemon.lock when `in_lock`, by the `recorded` var (DAEMON_PID or WEB_PID); its
    HAGE_HOME is the instance's unless `hage_home` is given. Returns the result, the grandchild pid
    and whether the fake daemon still runs after down."""
    root = tmp_path / "hv"
    home = root / "home"
    home.mkdir(parents=True)
    (root / "h").mkdir()
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    daemon_env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "HAGE_HOME": hage_home or str(root / "h"),
        **{k: str(v) for k, v in _four_folders(home).items()},
        **(extra_env or {}),
    }
    # Detached, so it is reaped once vh stops it: a zombie child of the test answers `kill -0`.
    launcher = subprocess.Popen(
        ["sh", "-c", '"$@" & echo $!', "sh", sys.executable, "-c", _SPAWN_CODE]
        + [sys.executable, "-c", _SPAWN_CODE],
        env={**daemon_env, "GRANDCHILD": json.dumps(_reduced_grandchild(tmp_path, OPENCODE))},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert launcher.stdout is not None
    daemon, middle, grandchild = (int(launcher.stdout.readline()) for _ in range(3))
    launcher.wait()
    if in_lock:
        (root / "h" / "daemon.lock").write_text(str(daemon))
    pids = {"WEB_PID": "", "DAEMON_PID": str(dead.pid)}
    if recorded:
        pids[recorded] = str(daemon)
    (root / "instance.env").write_text(
        f"REPO={quote(str(REPO))}\n"
        f"HAGE_HOME_DIR={quote(str(root / 'h'))}\n"
        f"EVIDENCE={quote(str(tmp_path / 'evidence'))}\n"
        + "".join(f"{var}={pid}\n" for var, pid in pids.items())
    )
    try:
        result = subprocess.run(
            [str(VH), "down"],
            cwd=REPO,
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HV_ROOT": str(root)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        survived = subprocess.run(["kill", "-0", str(daemon)], capture_output=True).returncode == 0
    finally:
        _kill(grandchild, middle, daemon)
    return result, grandchild, survived


def test_down_takes_the_opencode_children_of_the_lock_holder(tmp_path) -> None:
    # A daemon that `hage daemon start` made: DAEMON_PID does not name it, the lock does.
    result, grandchild, _ = _vh_down_with_fake_daemon(tmp_path, in_lock=True, recorded=None)
    assert result.returncode != 0
    assert f"process {grandchild} uses" in result.stderr


def test_down_finds_the_lock_holder_with_a_large_env(tmp_path) -> None:
    big = {"BIG": "x" * 70_000}
    result, grandchild, _ = _vh_down_with_fake_daemon(
        tmp_path, in_lock=True, recorded=None, extra_env=big
    )
    assert result.returncode != 0
    assert f"process {grandchild} uses" in result.stderr


@pytest.mark.parametrize("recorded", ["DAEMON_PID", "WEB_PID"])
def test_down_takes_the_opencode_children_of_the_recorded_daemon_and_web(
    tmp_path, recorded
) -> None:
    # No lock holder: the recorded pid is a root too.
    result, grandchild, survived = _vh_down_with_fake_daemon(
        tmp_path, in_lock=False, recorded=recorded
    )
    assert result.returncode != 0
    assert f"process {grandchild} uses" in result.stderr
    assert not survived


@pytest.mark.parametrize("recorded", ["DAEMON_PID", "WEB_PID"])
def test_down_neither_judges_nor_stops_a_recorded_pid_that_another_home_reuses(
    tmp_path, recorded
) -> None:
    result, _, survived = _vh_down_with_fake_daemon(
        tmp_path, in_lock=False, recorded=recorded, hage_home=str(tmp_path / "other-hage")
    )
    assert result.returncode == 0, result.stderr
    assert survived


def test_doctor_finds_the_build_when_ps_writes_on_after_the_match(tmp_path) -> None:
    # `grep -q` stops at the first match: a writer with more to write gets a SIGPIPE, and pipefail
    # fails the row on a good daemon.
    root = tmp_path / "hv"
    (root / "h").mkdir(parents=True)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    rest = tmp_path / "rest"
    rest.write_text(("x" * 99 + "\n") * 10_000)
    (fake_bin / "ps").write_text(
        f"#!/bin/sh\necho {quote(f'python HV_BUILD={REPO} BIG=x')}\nexec cat {quote(str(rest))}\n"
    )
    (fake_bin / "ps").chmod(0o755)
    fake_py = tmp_path / "python"
    fake_py.write_text(
        f"#!/bin/sh\necho {quote(str(REPO / 'app' / 'src' / 'hage' / '__init__.py'))}\n"
    )
    fake_py.chmod(0o755)
    (root / "instance.env").write_text(
        f"REPO={quote(str(REPO))}\n"
        f"HAGE_HOME_DIR={quote(str(root / 'h'))}\n"
        f"PY={quote(str(fake_py))}\n"
        f"DAEMON_PID={os.getpid()}\n"
        "WEB_PID=\nPORT=1\nTOKEN=\n"
    )
    result = subprocess.run(
        [str(VH), "doctor"],
        cwd=REPO,
        env={
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "HV_ROOT": str(root),
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "ok    daemon runs this worktree's build" in result.stdout, result.stdout


def test_hage_does_not_read_a_folder_named_opencode_as_the_program(tmp_path) -> None:
    folder = tmp_path / "My Tools" / "opencode"
    folder.mkdir(parents=True)
    assert _program([*str(folder).split(" "), "-s", "ses_1"]) is None


def _cli_instance(tmp_path: Path) -> tuple[dict, Path]:
    hv_root = tmp_path / "hv"
    _write_instance(hv_root, 1)
    with (hv_root / "instance.env").open("a") as env_file:
        env_file.write(f"PY={quote(str(REPO / 'app' / '.venv' / 'bin' / 'python'))}\nAGENTS=fake\n")
    (hv_root / "tmp").mkdir()
    # The call under the guard must not start a daemon here either, if the guard lets it through.
    (hv_root / "extra.env").write_text("HAGE_AUTOSTART=0\n")
    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "HV_ROOT": str(hv_root), "USER": "u"}
    return env, hv_root


def _vh_hage(env: dict, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(VH), "hage", *argv], cwd=REPO, env=env, capture_output=True, text=True, timeout=60
    )


def test_a_cli_call_with_no_daemon_and_no_stop_mark_is_refused_and_starts_none(tmp_path) -> None:
    env, hv_root = _cli_instance(tmp_path)
    result = _vh_hage(env, "ls")
    assert result.returncode != 0
    assert "no daemon.stopped mark is set" in result.stderr, result.stderr
    assert not (hv_root / "h" / "daemon.lock").exists()


def test_a_cli_call_after_a_daemon_stop_passes_the_guard_and_starts_none(tmp_path) -> None:
    env, hv_root = _cli_instance(tmp_path)
    (hv_root / "h" / "daemon.stopped").write_text("{}")
    result = _vh_hage(env, "ls")
    assert "no daemon.stopped mark" not in result.stderr
    assert result.stderr.startswith("hage: "), result.stderr
    assert not (hv_root / "h" / "daemon.lock").exists()

"""Tests for scripts/restart-hage.sh launchd ordering and stale-lock handling."""

from __future__ import annotations

import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "restart-hage.sh"


def _write_exe(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _setup_harness(
    tmp_path: Path, *, spawn_daemon: bool, daemon_delay: float = 0.2
) -> dict[str, Path]:
    home = tmp_path / "home"
    home.mkdir()
    hage_home = Path(tempfile.mkdtemp(prefix="hage-rh-"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    calls_log = state_dir / "calls.log"
    daemon_pid_file = state_dir / "daemon.pid"
    holders_file = state_dir / "holders.txt"

    _write_exe(bin_dir / "uv", "#!/usr/bin/env bash\nexit 0\n")

    fake_daemon = state_dir / "fake_daemon.py"
    fake_daemon.write_text(
        textwrap.dedent(
            """\
            import os, signal, socket, sys, time
            from pathlib import Path

            hage_home = Path(sys.argv[1])
            holders_file = Path(sys.argv[2])
            delay = float(sys.argv[3])
            sock_path = hage_home / "daemon.sock"
            lock_path = hage_home / "daemon.lock"

            running = True
            def _stop(_sig, _frame):
                global running
                running = False
            signal.signal(signal.SIGTERM, _stop)

            time.sleep(delay)
            lock_path.touch()
            holders_file.write_text(f"{os.getpid()}\\n")
            if sock_path.exists():
                sock_path.unlink()
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(5)
            srv.settimeout(0.1)
            try:
                while running:
                    try:
                        conn, _ = srv.accept()
                        conn.close()
                    except TimeoutError:
                        pass
            finally:
                srv.close()
                if sock_path.exists():
                    sock_path.unlink()
            """
        )
    )

    _write_exe(
        bin_dir / "lsof",
        textwrap.dedent(
            f"""\
            #!/usr/bin/env python3
            import os, sys
            from pathlib import Path

            holders_file = Path({str(holders_file)!r})
            if not holders_file.exists():
                sys.exit(1)
            alive = []
            for line in holders_file.read_text().splitlines():
                line = line.strip()
                if not line:
                    continue
                pid = int(line)
                try:
                    os.kill(pid, 0)
                    alive.append(str(pid))
                except OSError:
                    pass
            if not alive:
                sys.exit(1)
            print("\\n".join(alive))
            """
        ),
    )

    _write_exe(
        bin_dir / "launchctl",
        textwrap.dedent(
            f"""\
            #!/usr/bin/env python3
            import os, signal, socket, subprocess, sys
            from pathlib import Path

            calls_log = Path({str(calls_log)!r})
            daemon_pid_file = Path({str(daemon_pid_file)!r})
            holders_file = Path({str(holders_file)!r})
            hage_home = Path({str(hage_home)!r})
            fake_daemon = Path({str(fake_daemon)!r})
            spawn_daemon = {spawn_daemon!r}
            daemon_delay = {daemon_delay!r}
            py = {sys.executable!r}

            def sock_ready() -> bool:
                sock_path = hage_home / "daemon.sock"
                if not sock_path.exists():
                    return False
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(0.2)
                try:
                    s.connect(str(sock_path))
                    return True
                except OSError:
                    return False
                finally:
                    s.close()

            args = sys.argv[1:]
            if args[:1] == ["print"] and len(args) >= 2:
                target = args[1]
                if target.endswith("/com.hage.daemon") and daemon_pid_file.exists():
                    pid = int(daemon_pid_file.read_text().strip())
                    try:
                        os.kill(pid, 0)
                        print(f"\\tpid = {{pid}}")
                    except OSError:
                        pass
                elif target.endswith("/com.hage.web"):
                    print("\\tpid = 999999")
                sys.exit(0)

            if args[:2] == ["kickstart", "-k"] and len(args) >= 3:
                target = args[2]
                if target.endswith("/com.hage.daemon"):
                    with calls_log.open("a") as f:
                        f.write("kickstart:daemon\\n")
                    if daemon_pid_file.exists():
                        old = int(daemon_pid_file.read_text().strip())
                        try:
                            os.kill(old, signal.SIGTERM)
                        except OSError:
                            pass
                        daemon_pid_file.unlink(missing_ok=True)
                    if spawn_daemon:
                        proc = subprocess.Popen(
                            [py, str(fake_daemon), str(hage_home), str(holders_file), str(daemon_delay)],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True,
                        )
                        daemon_pid_file.write_text(str(proc.pid))
                elif target.endswith("/com.hage.web"):
                    ready = sock_ready()
                    with calls_log.open("a") as f:
                        f.write(f"kickstart:web:sock_ready={{ready}}\\n")
                sys.exit(0)

            sys.exit(0)
            """
        ),
    )

    return {
        "home": home,
        "hage_home": hage_home,
        "bin_dir": bin_dir,
        "calls_log": calls_log,
        "daemon_pid_file": daemon_pid_file,
        "holders_file": holders_file,
    }


def _cleanup_harness(h: dict[str, Path]) -> None:
    for pfile in (h["daemon_pid_file"], h["holders_file"]):
        if pfile.exists():
            for line in pfile.read_text().splitlines():
                line = line.strip()
                if line.isdigit():
                    try:
                        os.kill(int(line), 15)
                    except OSError:
                        pass
    shutil.rmtree(h["hage_home"], ignore_errors=True)


def _run_script(
    h: dict[str, Path], *extra_args: str, wait_s: str = "5"
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": f"{h['bin_dir']}:{os.environ['PATH']}",
        "HOME": str(h["home"]),
        "HAGE_HOME": str(h["hage_home"]),
        "RESTART_HAGE_DAEMON_WAIT": wait_s,
        "RESTART_HAGE_STOP_WAIT": "3",
    }
    return subprocess.run(
        ["bash", str(SCRIPT), "--both", "--no-pull", "--no-resume", *extra_args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_both_waits_for_launchd_daemon_before_restarting_web(tmp_path: Path) -> None:
    h = _setup_harness(tmp_path, spawn_daemon=True, daemon_delay=0.3)
    try:
        res = _run_script(h)
        assert res.returncode == 0, res.stderr
        lines = h["calls_log"].read_text().splitlines()
        assert lines == ["kickstart:daemon", "kickstart:web:sock_ready=True"]
    finally:
        _cleanup_harness(h)


def test_both_stops_non_launchd_daemon_holding_lock(tmp_path: Path) -> None:
    h = _setup_harness(tmp_path, spawn_daemon=True, daemon_delay=0.1)
    rogue = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (h["hage_home"] / "daemon.lock").touch()
        h["holders_file"].write_text(f"{rogue.pid}\n")

        res = _run_script(h)
        assert res.returncode == 0, res.stderr
        assert (
            f"Stopping non-launchd daemon holding {h['hage_home']}/daemon.lock (pid {rogue.pid})"
            in res.stdout
        )
        assert rogue.wait(timeout=3) != 0
        lines = h["calls_log"].read_text().splitlines()
        assert lines == ["kickstart:daemon", "kickstart:web:sock_ready=True"]
    finally:
        if rogue.poll() is None:
            rogue.kill()
            rogue.wait()
        _cleanup_harness(h)


def test_both_aborts_before_web_when_launchd_daemon_fails_to_start(tmp_path: Path) -> None:
    h = _setup_harness(tmp_path, spawn_daemon=False)
    try:
        # Leave a stale unix socket file with no listener to prove -S alone does not pass.
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(h["hage_home"] / "daemon.sock"))
        stale.close()

        res = _run_script(h, wait_s="1")
        assert res.returncode != 0
        assert "did not become ready under launchd" in res.stderr
        lines = h["calls_log"].read_text().splitlines()
        assert lines == ["kickstart:daemon"]
    finally:
        _cleanup_harness(h)

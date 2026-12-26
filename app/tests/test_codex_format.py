"""codex's format markers in `hage doctor` (#965, `docs/research/agent-format-markers.md`).

Every home is a synthetic folder under `tmp_path`. The app-server that `codex-hook` asks is a
small fake that answers `hooks/list` from a file: no real codex runs here.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import textwrap
import time
import tomllib
from pathlib import Path

import pytest

from hage.agent_api import FORMAT_LOSS
from hage.extensions.codex import doctor as codex_doctor
from hage.extensions.codex import hook as codex_hook
from hage.extensions.codex.adapter import CodexAdapter

FAKE_APP_SERVER = textwrap.dedent(
    """\
    import json, sys, time
    reply = json.load(open(sys.argv[1]))
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        result = {}
        if message["method"] == "hooks/list":
            time.sleep(reply.get("sleep", 0))
            result = {"data": [{"cwd": "/", "hooks": reply["hooks"], "warnings": [], "errors": []}]}
        sys.stdout.write(json.dumps({"id": message["id"], "result": result}) + "\\n")
        sys.stdout.flush()
    """
)


def check_of(home: Path, check_id: str, command: list[str] | None = None):
    checks, _ = CodexAdapter(home=str(home), command=command).checks()
    return next(c for c in checks if c.id == check_id)


def rollout(home: Path, stamp: str, first: dict) -> Path:
    folder = home / "sessions" / "2026" / "12" / "26"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-{stamp}-0a1b2c.jsonl"
    path.write_text(json.dumps(first) + "\n" + json.dumps({"type": "turn_context"}) + "\n")
    return path


def session_meta(history_mode: str, cli_version: str = "0.172.0") -> dict:
    payload = {"id": "0a1b2c", "cwd": "/work/example", "cli_version": cli_version}
    return {"type": "session_meta", "payload": {**payload, "history_mode": history_mode}}


# -- codex-format: the newest rollout's history_mode -----------------------------------


def test_a_rollout_in_a_format_hage_was_not_tested_on_warns_with_both_values(tmp_path):
    rollout(tmp_path, "2026-12-26T10-00-00", session_meta("paginated"))
    rollout(tmp_path, "2026-12-26T11-00-00", session_meta("future", cli_version="0.173.0"))
    found = check_of(tmp_path, "codex-format").probe(None)
    assert found.state == "unknown"
    assert found.found == "future"
    assert "tested paginated" in found.reason
    assert "cli_version is 0.173.0" in found.reason


def test_a_rollout_in_the_tested_format_is_ok(tmp_path):
    rollout(tmp_path, "2026-12-26T10-00-00", session_meta("paginated"))
    found = check_of(tmp_path, "codex-format").probe(None)
    assert found.state == "ok"
    assert found.found == "paginated"


def test_the_newest_rollout_is_the_latest_by_mtime_not_the_largest_name(tmp_path):
    named_last = rollout(tmp_path, "2026-12-27T10-00-00", session_meta("future"))
    newest = rollout(tmp_path, "2026-12-26T10-00-00", session_meta("paginated"))
    os.utime(named_last, (1000, 1000))
    os.utime(newest, (2000, 2000))
    found = check_of(tmp_path, "codex-format").probe(None)
    assert found.state == "ok"
    assert found.found == "paginated"


def test_a_rollout_with_no_session_meta_first_has_no_marker(tmp_path):
    rollout(tmp_path, "2026-12-26T10-00-00", {"type": "event_msg", "payload": {}})
    found = check_of(tmp_path, "codex-format").probe(None)
    assert found.state == "unknown"
    assert found.found == "no marker"


def test_no_rollout_yet_is_ok(tmp_path):
    found = check_of(tmp_path, "codex-format").probe(None)
    assert found.state == "ok"
    assert found.found == "no file yet"


def test_the_format_feature_is_optional_and_shows_what_it_found(tmp_path):
    _, features = CodexAdapter(home=str(tmp_path)).checks()
    [feature] = [f for f in features if f.id == "codex-format"]
    assert feature.level == "optional"
    assert feature.show_found is True
    assert feature.impact == FORMAT_LOSS
    assert [r.checks for r in feature.requirements] == [("codex-format",)]


# -- codex-session-index: the last line has id and thread_name -------------------------


def test_an_index_whose_last_line_has_id_and_thread_name_is_ok(tmp_path):
    index = tmp_path / "session_index.jsonl"
    index.write_text(
        json.dumps({"id": "a", "thread_name": "one", "updated_at": "t"})
        + "\n"
        + json.dumps({"id": "b", "thread_name": "two", "updated_at": "t"})
        + "\n"
    )
    assert check_of(tmp_path, "codex-session-index").probe(None).state == "ok"


def test_an_index_whose_last_line_lacks_thread_name_warns(tmp_path):
    index = tmp_path / "session_index.jsonl"
    index.write_text(
        json.dumps({"id": "a", "thread_name": "one", "updated_at": "t"})
        + "\n"
        + json.dumps({"id": "b", "updated_at": "t"})
        + "\n"
    )
    found = check_of(tmp_path, "codex-session-index").probe(None)
    assert found.state == "unknown"
    assert "thread_name" in found.reason and "id, updated_at" in found.reason


def test_a_missing_index_is_missing(tmp_path):
    assert check_of(tmp_path, "codex-session-index").probe(None).state == "missing"


# -- codex-hook: codex's own trustStatus from hooks/list -------------------------------


@pytest.fixture
def hooks_on(tmp_path, monkeypatch, paths):
    config = tmp_path / "codex" / "config.toml"
    config.parent.mkdir()
    config.write_text("")
    monkeypatch.setenv(codex_hook.CONFIG_ENV, str(config))
    codex_hook.install(paths.home, paths.socket)
    return config


@pytest.fixture
def app_server(tmp_path):
    """`answer(hooks, sleep)` gives the argv of a fake app-server that lists `hooks`."""
    script = tmp_path / "fake_app_server.py"
    script.write_text(FAKE_APP_SERVER)

    def answer(hooks: list[dict], sleep: float = 0) -> list[str]:
        reply = tmp_path / "reply.json"
        reply.write_text(json.dumps({"hooks": hooks, "sleep": sleep}))
        return [sys.executable, str(script), str(reply)]

    return answer


def hage_keys(config: Path) -> dict[str, str]:
    """The keys codex gives hage's entries: the `hooks.state` tables hage wrote."""
    return {key: "" for key in tomllib.loads(config.read_text())["hooks"]["state"]}


def listed(config: Path, status: dict[str, str] | None = None, default="trusted") -> list[dict]:
    status = status or {}
    return [
        {"key": key, "trustStatus": status.get(key, default), "currentHash": "sha256:x"}
        for key in hage_keys(config)
    ]


def key_of(config: Path, event: str) -> str:
    return next(k for k in hage_keys(config) if f":{event.lower()}:" in k)


def test_codex_trusting_hage_s_entries_is_ok_even_when_hage_s_own_hash_says_otherwise(
    hooks_on, app_server, paths
):
    text = hooks_on.read_text()
    hooks_on.write_text(text.replace('trusted_hash = "sha256:', 'trusted_hash = "sha256:0'))
    check = check_of(paths.home, "codex-hook", app_server(listed(hooks_on)))
    assert check.probe(paths).state == "ok"


@pytest.mark.parametrize("status", ["untrusted", "modified"])
def test_an_entry_codex_reports_as_not_trusted_warns_with_codex_s_word(
    hooks_on, app_server, paths, status
):
    key = key_of(hooks_on, "interrupt")
    check = check_of(paths.home, "codex-hook", app_server(listed(hooks_on, {key: status})))
    found = check.probe(paths)
    assert found.state == "unknown"
    assert "Interrupt" in found.reason and status in found.reason


def test_an_entry_codex_does_not_list_warns(hooks_on, app_server, paths):
    check = check_of(paths.home, "codex-hook", app_server([]))
    found = check.probe(paths)
    assert found.state == "unknown" and "not listed" in found.reason


def test_without_codex_hage_s_own_hash_is_the_answer(hooks_on, paths):
    config_text = hooks_on.read_text()
    hooks_on.write_text(config_text.replace("timeout = 3\n", "timeout = 2\n"))
    check = check_of(paths.home, "codex-hook", ["/nonexistent/codex"])
    found = check.probe(paths)
    assert found.state == "unknown"
    assert "Interrupt" in found.reason and "not on PATH" in found.reason


def test_a_codex_that_does_not_answer_within_the_probe_timeout_falls_back(
    hooks_on, app_server, paths, monkeypatch
):
    monkeypatch.setattr(codex_doctor, "PROBE_TIMEOUT", 0.3)
    hooks_on.write_text(hooks_on.read_text().replace("timeout = 3\n", "timeout = 2\n"))
    started = time.monotonic()
    check = check_of(paths.home, "codex-hook", app_server(listed(hooks_on), sleep=30))
    found = check.probe(paths)
    assert found.state == "unknown" and "did not answer" in found.reason
    assert time.monotonic() - started < 15


def test_the_trust_probe_starts_the_app_server_in_the_adapters_codex_home(
    hooks_on, paths, tmp_path, monkeypatch
):
    calls = []

    async def pages(argv, cwd, method, params, env=None):
        calls.append({"argv": argv, "cwd": cwd, "method": method, "env": env, "params": params})
        return []

    monkeypatch.setattr(codex_doctor, "pages", pages)
    monkeypatch.setattr(codex_doctor.shutil, "which", lambda _: "/usr/bin/codex")
    home = tmp_path / "codex-home"
    check_of(home, "codex-hook", ["codex"]).probe(paths)
    [call] = calls
    assert call["argv"] == ["codex", "app-server"]
    assert call["method"] == "hooks/list"
    assert call["env"] == {"CODEX_HOME": str(home)}
    assert call["cwd"] == str(tmp_path)
    assert call["params"] == {"cwds": [str(tmp_path)]}


def test_hooks_not_installed_is_missing(tmp_path, paths, monkeypatch):
    monkeypatch.setenv(codex_hook.CONFIG_ENV, str(tmp_path / "none" / "config.toml"))
    check = check_of(paths.home, "codex-hook", ["/nonexistent/codex"])
    assert check.probe(paths).state == "missing"


# -- codex-state-db: the columns stay the read guard; the migration is named -----------


def state_db(path: Path, *, version: int | None = 64, columns=("id", "name")) -> Path:
    db = sqlite3.connect(path)
    db.execute(f"create table threads ({', '.join(f'{c} text' for c in columns)})")
    if version is not None:
        db.execute("create table _sqlx_migrations (version integer)")
        db.execute("insert into _sqlx_migrations values (?)", (version,))
    db.commit()
    db.close()
    return path


def test_a_state_db_at_the_tested_migration_is_ok(tmp_path):
    state_db(tmp_path / "state_5.sqlite", version=64)
    assert check_of(tmp_path, "codex-state-db").probe(None).state == "ok"


def test_a_state_db_at_another_migration_with_the_columns_is_ok_and_its_reason_names_both(tmp_path):
    state_db(tmp_path / "state_5.sqlite", version=65)
    found = check_of(tmp_path, "codex-state-db").probe(None)
    assert found.state == "ok"
    assert "65" in found.reason and "64" in found.reason


def test_a_state_db_missing_a_column_is_broken_and_names_the_migration(tmp_path):
    state_db(tmp_path / "state_5.sqlite", version=64, columns=("id",))
    found = check_of(tmp_path, "codex-state-db").probe(None)
    assert found.state == "broken"
    assert "name" in found.reason and "64" in found.reason


def test_a_missing_state_5_names_the_other_state_file_codex_has(tmp_path):
    state_db(tmp_path / "state_6.sqlite", version=70)
    found = check_of(tmp_path, "codex-state-db").probe(None)
    assert found.state == "missing"
    assert "state_6.sqlite" in found.reason

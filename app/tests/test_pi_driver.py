"""The pi driver over pi-acp (#155): what hage adds around the third-party adapter.

Measured on pi 1.1.0 and pi-acp 0.0.34 with a working model; the real-agent tests drive it.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile

import pytest

from hage.adapters.base import OperationUnavailable, UnsupportedOperation
from hage.extensions.pi.adapter import PiAdapter, PiUpdates, name_the_call, turn_error


def test_pi_is_driven_but_never_forked():
    caps = PiAdapter().static_capabilities
    assert (caps.create, caps.prompt, caps.cancel, caps.resume) == (True, True, True, True)
    assert caps.set_config
    assert not (caps.fork or caps.set_mode)


def test_a_foreign_pi_session_stays_read_only():
    assert not PiAdapter().session_capabilities("foreign").prompt


def test_the_gate_is_hages_extension_and_only_in_default():
    assert PiAdapter().gate("auto").coverage == "none"
    assert PiAdapter().gate("default").coverage == "full"
    with pytest.raises(OperationUnavailable):
        PiAdapter().gate("plan")


async def test_a_fork_is_refused_so_a_child_starts_blank():
    with pytest.raises(UnsupportedOperation):
        await PiAdapter().fork_session()


def ask(tool_call_id: str, message: str) -> dict:
    return {
        "toolCallId": tool_call_id,
        "kind": "other",
        "title": "pi wants to run bash",
        "rawInput": {"method": "confirm", "title": "pi wants to run bash", "message": message},
    }


def test_the_gates_confirm_becomes_an_ask_about_the_real_call():
    """The real call's `tool_call` frame comes before the ask (measured)."""
    payload = ask(
        "pi-ui-1",
        json.dumps(
            {"toolCallId": "call_a|fc_b", "toolName": "bash", "input": {"command": "echo hi"}}
        ),
    )
    name_the_call(payload)
    assert payload == {
        "toolCallId": "call_a|fc_b",
        "kind": "execute",
        "title": "bash",
        "rawInput": {"command": "echo hi"},
    }


def test_another_extensions_confirm_is_left_as_pi_acp_sent_it():
    payload = ask("pi-ui-2", "Delete the branch?")
    before = json.loads(json.dumps(payload))
    name_the_call(payload)
    assert payload == before


def frames(updates: PiUpdates, *items: dict) -> None:
    for item in items:
        updates(item)


def chunk(text: str, replay: bool = False) -> dict:
    return {
        "sessionId": "s",
        "replay": replay,
        "update": {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text},
        },
    }


def test_pi_acps_own_words_never_reach_the_record():
    seen: list[dict] = []
    updates = PiUpdates(seen.append)
    updates.startup = "pi-acp 0.0.34\ncwd: /tmp"
    frames(updates, chunk("pi-acp 0.0.34\ncwd: /tmp"))
    updates.turns = 1
    frames(
        updates,
        chunk("pi-acp 0.0.34\ncwd: /tmp"),
        chunk("Queued message (position 1)."),
        chunk("Starting queued message. (0 remaining)"),
        chunk("ALPHA"),
    )
    assert [f["update"]["content"]["text"] for f in seen] == ["ALPHA"]


def test_a_resume_drops_the_replay_unless_asked():
    seen: list[dict] = []
    updates = PiUpdates(seen.append)
    updates.keep_replay = False
    frames(updates, chunk("old", replay=True))
    updates.keep_replay = True
    frames(updates, chunk("old", replay=True))
    assert [f["update"]["content"]["text"] for f in seen] == ["old"]


def record(role: str, stop: str, error: str | None = None) -> str:
    message = {"role": role, "content": [], "stopReason": stop}
    if error:
        message["errorMessage"] = error
    return json.dumps({"type": "message", "message": message})


def test_a_failed_turn_is_read_from_the_transcript(tmp_path):
    """pi-acp answers `end_turn` with no text when the provider fails (measured)."""
    path = tmp_path / "s.jsonl"
    path.write_text(
        "\n".join([record("user", ""), record("assistant", "error", "usage limit reached")]) + "\n"
    )
    assert turn_error(str(path)) == "usage limit reached"
    path.write_text(record("assistant", "stop") + "\n")
    assert turn_error(str(path)) is None
    assert turn_error(str(tmp_path / "missing.jsonl")) is None


def _fake_pi(path):
    path.write_text('#!/bin/sh\necho "$@"\n')
    path.chmod(0o700)
    return str(path)


def test_the_gated_pi_is_a_script_that_loads_the_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("HAGE_HOME", str(tmp_path / "home"))
    fake = _fake_pi(tmp_path / "pi")
    script = PiAdapter(pi=fake)._pi_command(gate_on=True)
    said = subprocess.run([script, "--mode", "rpc"], capture_output=True, text=True).stdout
    gate, rest = said.split(" ", 2)[1], said.split(" ", 2)[2]
    assert said.startswith("-e ") and gate.endswith("pi_gate.ts") and os.path.exists(gate)
    assert rest.strip() == "--mode rpc"
    assert PiAdapter(pi=fake)._pi_command(gate_on=False) == fake


def test_every_adapter_in_a_home_shares_one_gate_script_and_leaves_no_temp_folder(
    tmp_path, monkeypatch
):
    temp, home = tmp_path / "tmp", tmp_path / "home"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setenv("HAGE_HOME", str(home))
    fake = _fake_pi(tmp_path / "pi")
    scripts = {PiAdapter(pi=fake)._pi_command(gate_on=True) for _ in range(3)}
    assert list(temp.iterdir()) == []
    (folder,) = (home / "pi").iterdir()
    assert scripts == {str(folder / "pi")}
    assert sorted(p.name for p in folder.iterdir()) == ["pi", "pi_gate.ts"]


def test_the_gate_script_is_per_home_per_pi_and_made_again_when_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("HAGE_HOME", str(tmp_path / "env-home"))
    fake, other = _fake_pi(tmp_path / "pi"), _fake_pi(tmp_path / "other-pi")
    a, b = PiAdapter(pi=fake), PiAdapter(pi=fake)
    a.hage_home, b.hage_home = tmp_path / "a", tmp_path / "b"
    in_a, in_b = a._pi_command(gate_on=True), b._pi_command(gate_on=True)
    assert in_a.startswith(str(tmp_path / "a")) and in_b.startswith(str(tmp_path / "b"))
    assert not (tmp_path / "env-home").exists()

    c = PiAdapter(pi=other)
    c.hage_home = tmp_path / "a"
    assert c._pi_command(gate_on=True) != in_a and os.path.exists(in_a)

    os.unlink(in_a)
    assert a._pi_command(gate_on=True) == in_a
    said = subprocess.run([in_a], capture_output=True, text=True).stdout
    assert said.startswith("-e ") and os.path.exists(said.split()[1])


def test_a_missing_pi_acp_is_environmental_and_names_the_package():
    with pytest.raises(OperationUnavailable) as exc:
        PiAdapter(command="/definitely/not/here/pi-acp").probe()
    assert "pi-acp@0.0.34" in exc.value.reason


def test_a_pi_older_than_pi_acp_needs_is_refused(tmp_path):
    old = tmp_path / "pi"
    old.write_text("#!/bin/sh\necho 0.80.3\n")
    old.chmod(0o700)
    adapter = PiAdapter(command=str(old), pi=str(old))
    with pytest.raises(OperationUnavailable) as exc:
        adapter.probe()
    assert "0.80.3 is too old" in exc.value.reason


def test_pi_acp_is_upgraded_when_npm_global_has_another_version(tmp_path, monkeypatch):
    package = tmp_path / "pi-acp"
    (package / "dist").mkdir(parents=True)
    (package / "package.json").write_text('{"name": "pi-acp", "version": "0.0.33"}')
    (package / "dist" / "index.js").write_text("")
    command = tmp_path / "bin" / "pi-acp"
    command.parent.mkdir()
    command.symlink_to(package / "dist" / "index.js")
    npm: list[list[str]] = []
    monkeypatch.setattr(
        "hage.extensions.pi.adapter.shutil.which",
        lambda name: str(command) if name == "pi-acp" else "/bin/npm",
    )
    monkeypatch.setattr(
        "hage.extensions.pi.adapter.subprocess.run", lambda args, **kw: npm.append(args)
    )
    assert PiAdapter().upgrade_companion() == "upgraded pi-acp 0.0.33 -> 0.0.34"
    assert npm == [["npm", "install", "-g", "pi-acp@0.0.34"]]


def test_pi_acp_at_the_pin_or_not_installed_is_left_alone(monkeypatch):
    monkeypatch.setattr("hage.extensions.pi.adapter.shutil.which", lambda name: None)
    assert PiAdapter().upgrade_companion() is None
    assert PiAdapter().companion_plan() is None


def test_pi_acp_plan_names_the_upgrade_and_installs_nothing(tmp_path, monkeypatch):
    package = tmp_path / "pi-acp"
    (package / "dist").mkdir(parents=True)
    (package / "package.json").write_text('{"name": "pi-acp", "version": "0.0.33"}')
    (package / "dist" / "index.js").write_text("")
    command = tmp_path / "bin" / "pi-acp"
    command.parent.mkdir()
    command.symlink_to(package / "dist" / "index.js")
    npm: list[list[str]] = []
    monkeypatch.setattr(
        "hage.extensions.pi.adapter.shutil.which",
        lambda name: str(command) if name == "pi-acp" else "/bin/npm",
    )
    monkeypatch.setattr(
        "hage.extensions.pi.adapter.subprocess.run", lambda args, **kw: npm.append(args)
    )
    assert PiAdapter().companion_plan() == "pi-acp 0.0.33 -> 0.0.34"
    assert npm == []

"""The OpenCode plugin's hook part (#1014): the installer, the outdated marker and the table that
reads the plugin's messages.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import call, running_daemon

from hage import preflight
from hage.adapters.base import UnsupportedOperation
from hage.extensions.opencode import hook as opencode_hook
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.hook import HOOK, OpencodeHook, read
from hage.paths import Paths

SESSION = "ses_d6bc19000001AbCdEfGhIjKlMn"
REQUEST = "per_2a3c26914001PLHMHXM7zUj350"
FORM = "frm_29448fe74001UJrOgFs1NxdSq1"
TOOL = "call_hv2"


def payload(**more) -> dict:
    return {
        "sessionId": SESSION,
        "sessionFile": f"/data/opencode/opencode.db/{SESSION}",
        "cwd": "/work/proj",
        "pid": 4242,
        "server": "private",
        **more,
    }


def test_install_writes_one_file_with_the_socket_and_keeps_every_other_entry(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    tmp_path = tmp_path / ".hage"
    folder = Path(opencode_hook.HOOK.path(tmp_path)).parent
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "herdr-opencode.ts").write_text("// herdr\n")
    (folder / "notes").mkdir()
    before = sorted(p.name for p in folder.iterdir())
    result = HOOK.install(tmp_path, tmp_path / "d.sock")
    target = Path(result["shim"])
    assert target == folder / "hage.ts"
    assert json.dumps(str(tmp_path / "d.sock")) in target.read_text()
    assert "__HAGE_" not in target.read_text()
    assert sorted(p.name for p in folder.iterdir()) == sorted([*before, "hage.ts"])
    assert (folder / "herdr-opencode.ts").read_text() == "// herdr\n"


def test_installing_twice_leaves_the_same_file(tmp_path) -> None:
    HOOK.install(tmp_path, tmp_path / "d.sock")
    first = HOOK.path(tmp_path).read_text()
    HOOK.install(tmp_path, tmp_path / "d.sock")
    assert HOOK.path(tmp_path).read_text() == first


def test_install_says_whether_it_created_rewrote_or_kept_the_file(tmp_path) -> None:
    assert HOOK.install(tmp_path, tmp_path / "d.sock")["written"] == "created"
    assert HOOK.install(tmp_path, tmp_path / "d.sock")["written"] == "current"
    assert HOOK.install(tmp_path, tmp_path / "e.sock")["written"] == "rewritten"
    assert HOOK.state(tmp_path)["kind"] == "plugin"


def test_uninstall_removes_only_its_file(tmp_path) -> None:
    HOOK.install(tmp_path, tmp_path / "d.sock")
    other = HOOK.path(tmp_path).with_name("another-plugin.ts")
    other.write_text("// another\n")
    assert HOOK.uninstall(tmp_path)["removed"] == 1
    assert not HOOK.path(tmp_path).exists() and other.exists()
    assert HOOK.uninstall(tmp_path)["removed"] == 0


def test_the_folder_is_the_xdg_config_folder_unless_the_variable_names_one(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv(opencode_hook.PLUGINS_ENV)
    monkeypatch.setenv("HOME", str(tmp_path))
    home = tmp_path / ".hage"
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert HOOK.path(home) == tmp_path / ".config/opencode/plugins/hage.ts"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert HOOK.path(home) == tmp_path / "xdg/opencode/plugins/hage.ts"
    monkeypatch.setenv(opencode_hook.PLUGINS_ENV, str(tmp_path / "chosen"))
    assert HOOK.path(home) == tmp_path / "chosen/hage.ts"


def test_another_home_gets_its_own_file_and_never_touches_the_live_one(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    live, test = tmp_path / ".hage", tmp_path / "hgtest"
    assert HOOK.path(live).name == "hage.ts" and HOOK.path(test).name.startswith("hage-")
    HOOK.install(live, live / "daemon.sock")
    assert HOOK.state(test)["installed"] is False
    HOOK.install(test, test / "daemon.sock")
    HOOK.uninstall(test)
    assert HOOK.state(live)["installed"] is True
    assert str(live / "daemon.sock") in HOOK.path(live).read_text()


def test_a_file_that_differs_from_a_fresh_render_is_outdated_and_refresh_keeps_its_socket(
    tmp_path,
) -> None:
    part = OpencodeHook()
    HOOK.install(tmp_path, tmp_path / "a.sock")
    assert part.state(tmp_path)["stale"] is False
    assert part.state(tmp_path)["shimCurrent"] is True
    target = HOOK.path(tmp_path)
    target.write_text(target.read_text().replace("REPLY_MS = 2000", "REPLY_MS = 1"))
    state = part.state(tmp_path)
    assert (state["stale"], state["shimCurrent"]) == (True, False)
    part.refresh(tmp_path, tmp_path / "b.sock")
    assert part.state(tmp_path)["stale"] is False
    assert opencode_hook.HOOK.state(tmp_path)["socket"] == str(tmp_path / "a.sock")


async def test_the_daemon_installs_the_plugin_and_refreshes_an_outdated_one_at_start(
    paths, adapter
) -> None:
    adapters = {"opencode": OpencodeAdapter()}
    async with running_daemon(paths, adapter, adapters=adapters):
        installed = await call(paths, "hook.install", {"agent": "opencode"})
        assert installed["installed"] and installed["state"]["reach"] == "asks"
        assert Path(installed["shim"]) == HOOK.path(paths.home)
        assert (await call(paths, "hook.status"))["hooks"]["opencode"]["installed"]
        other = HOOK.path(paths.home).with_name("another-plugin.ts")
        other.write_text("// another\n")
        await call(paths, "hook.uninstall", {"agent": "opencode"})
        assert not HOOK.path(paths.home).exists() and other.exists()
        await call(paths, "hook.install", {"agent": "opencode"})
    target = HOOK.path(paths.home)
    target.write_text(target.read_text().replace("REPLY_MS = 2000", "REPLY_MS = 1"))
    assert OpencodeHook().state(paths.home)["stale"] is True
    async with running_daemon(paths, adapter, adapters=adapters):
        pass
    assert OpencodeHook().state(paths.home)["stale"] is False


def row(home: Path):
    return preflight.diagnose(Paths(home)).found["opencode-plugin"]


@pytest.mark.usefixtures("present_agents")
def test_the_doctor_row_reads_missing_ok_and_too_old(tmp_path) -> None:
    assert row(tmp_path).state == "missing"
    HOOK.install(tmp_path, tmp_path / "d.sock")
    assert row(tmp_path).state == "ok"
    target = HOOK.path(tmp_path)
    target.write_text(target.read_text() + "\n// edited\n")
    found = row(tmp_path)
    assert found.state == "too old"
    assert found.reason == "hage's plugin is out of date; reinstall"
    HOOK.install(tmp_path, tmp_path / "d.sock")
    assert row(tmp_path).state == "ok"


def test_the_row_is_fixed_by_the_install_command_and_a_feature_needs_it() -> None:
    checks, features = OpencodeAdapter().checks()
    plugin = next(c for c in checks if c.id == "opencode-plugin")
    assert plugin.fix.commands == ("hage hook install --agent opencode",)
    feature = next(f for f in features if f.id == "opencode-plugin")
    assert feature.level == "optional" and feature.group == "opencode"
    assert [c for r in feature.requirements for c in r.checks] == ["opencode-plugin"]


@pytest.mark.parametrize(
    "event, action, turn_end",
    [
        ("session.execution.started", "hold", False),
        ("session.execution.succeeded", "pass", True),
        ("session.execution.failed", "pass", True),
        ("session.execution.interrupted", "pass", True),
        ("session.something.new", "pass", False),
        (None, "pass", False),
    ],
)
def test_a_turn_is_held_and_its_end_is_a_turn_end(event, action, turn_end) -> None:
    call_ = read(event, payload())
    assert (call_.action, call_.turn_end) == (action, turn_end)
    assert call_.agent_session_id == SESSION and call_.cwd == "/work/proj"
    assert call_.transcript_path.endswith(SESSION)


def test_an_ask_names_the_request_and_offers_once_and_reject_only() -> None:
    asked = read(
        "permission.asked",
        payload(
            callKey=REQUEST,
            toolCallId=TOOL,
            action="shell",
            resources=["echo hvask1\nsecond line"],
            save=["echo *"],
        ),
    )
    assert asked.action == "ask" and asked.call_key == REQUEST and asked.tool_name == "shell"
    assert asked.tool_call["title"] == "shell(echo hvask1)"
    assert asked.tool_call["kind"] == "execute" and "subagent" not in asked.tool_call
    assert [(o["optionId"], o["kind"]) for o in asked.options] == [
        ("once", "allow_once"),
        ("reject", "reject_once"),
    ]
    assert not any(o.get("takesFeedback") for o in asked.options)
    assert not asked.hook_only and asked.hand_back is False


def test_a_subagent_ask_is_marked_so_it_can_be_handed_back() -> None:
    asked = read(
        "permission.asked",
        payload(callKey=REQUEST, action="edit", subagent={"id": "ses_child", "type": "general"}),
    )
    assert asked.tool_call["subagent"] == {"id": "ses_child", "type": "general"}
    assert OpencodeHook().hands_back_to_dialog is True
    assert OpencodeHook().ask_deadline is None


@pytest.mark.parametrize(
    "server, driven", [("driven", True), ("private", False), ("service", False)]
)
def test_only_an_ask_from_a_server_hage_drives_is_marked_driven(server, driven) -> None:
    asked = read("permission.asked", payload(callKey=REQUEST, action="shell", server=server))
    assert asked.driven is driven


@pytest.mark.parametrize("event", ["permission.asked", "form.created", "permission.replied"])
def test_a_message_without_its_key_is_no_decision(event) -> None:
    assert read(event, payload(action="shell", questions=[{"question": "q"}])).action == "pass"


@pytest.mark.parametrize(
    "reply, result, who",
    [("once", "ran", "dialog"), ("always", "ran", "dialog"), ("reject", "not-run", "dialog")],
)
def test_the_dialog_answer_ends_the_ask_with_what_it_did(reply, result, who) -> None:
    ended = read("permission.replied", payload(callKey=REQUEST, reply=reply))
    [ending] = ended.endings
    assert ended.action == "end"
    assert (ending.call_key, ending.result, ending.ended_by) == (REQUEST, result, who)


def test_a_question_form_is_an_observed_ask_that_ends_at_its_cancel_or_its_tool() -> None:
    asked = read(
        "form.created",
        payload(callKey=FORM, toolCallId=TOOL, questions=[{"question": "Pick one", "header": "q"}]),
    )
    assert asked.action == "observe" and asked.call_key == FORM and not asked.options
    assert asked.tool_call["questions"] == ["Pick one"]
    [cancelled] = read("form.cancelled", payload(callKey=FORM)).endings
    assert (cancelled.result, cancelled.ended_by) == ("not-run", "dialog")
    [done] = read("session.tool.success", payload(callKey=FORM)).endings
    assert (done.result, done.ended_by) == ("ran", "dialog")
    [failed] = read("session.tool.failed", payload(callKey=FORM, error="boom")).endings
    assert (failed.result, failed.ended_by) == ("unknown", "nobody") and "boom" in failed.note


def test_an_answer_becomes_what_ctx_permission_reply_takes() -> None:
    part = OpencodeHook()
    asked = read("permission.asked", payload(callKey=REQUEST, action="shell"))
    allow, reject = asked.options
    assert part.decision(allow, asked) == {"decision": "once"}
    assert part.decision(reject, asked) == {"decision": "reject"}
    with pytest.raises(UnsupportedOperation):
        part.decision({"kind": "allow_always"}, asked)


def test_standing_text_comes_by_the_session_id_the_plugin_sends() -> None:
    part = OpencodeHook()
    assert part.standing_session({"sessionId": SESSION}) == SESSION
    assert part.standing_reply("text") == {"text": "text"}

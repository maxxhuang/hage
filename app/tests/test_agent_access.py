"""The grant check for agent callers (#565, decided in #463): one check in the daemon, by access
level, for every operation an agent session can reach."""

from __future__ import annotations

import json

import pytest
from conftest import call
from test_extension_load import write_ext

from hage import grants
from hage.cli import RemoteError, _main
from hage.daemon import AGENT_NOT_GRANTED, UNAVAILABLE, _ExtensionCore
from hage.extension_api import API_LEVEL
from hage.extension_host import BadManifest, command_access, read_manifest


async def run(paths, *argv) -> int:
    return await _main(["--home", str(paths.home), *argv])


async def refusal(paths, *argv) -> RemoteError:
    with pytest.raises(RemoteError) as error:
        await run(paths, *argv)
    assert error.value.code == AGENT_NOT_GRANTED
    return error.value


async def new(paths) -> dict:
    return await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"})


@pytest.fixture
async def agent(paths, daemon, monkeypatch):
    """This test's commands run in an agent session that hage drives."""
    me = await new(paths)
    monkeypatch.setenv("FAKE_SESSION_ID", me["agentSessionId"])
    return me


async def test_an_agent_session_reads_with_read_on_by_default(paths, agent, capsys):
    assert await run(paths, "ls") == 0
    assert agent["sessionId"] in capsys.readouterr().out


async def test_drive_is_off_by_default(paths, agent, daemon):
    error = await refusal(paths, "new", "--agent", "fake", "--cwd", "/tmp")
    assert error.data == {"operation": "new", "level": "drive", "reason": "off"}
    assert "turn on Drive in hage web Settings" in str(error)
    assert len(daemon.store.list()) == 1


async def drive_on(paths) -> None:
    await call(paths, "settings.set", {"agentAccess": {"drive": True}})


async def test_the_human_turns_on_drive_and_the_agent_starts_a_session(paths, agent, daemon):
    await drive_on(paths)
    assert await run(paths, "new", "--agent", "fake", "--cwd", "/tmp") == 0
    assert len(daemon.store.list()) == 2


async def test_the_human_is_never_checked(paths, daemon, monkeypatch):
    monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    assert await run(paths, "new", "--agent", "fake", "--cwd", "/tmp") == 0


async def test_a_session_an_agent_starts_in_a_task_is_placed_by_the_agent(paths, agent, daemon):
    await drive_on(paths)
    await call(paths, "task.new", {"description": "t", "name": "t"})
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    made = await call(
        paths, "session.new", {"agent": "fake", "cwd": "/tmp", "task": "t", "env": env}
    )
    row = daemon.store.get(made["sessionId"])
    assert (row.task_id, row.task_assigned_by) == (daemon.store.resolve_task("t").task_id, "agent")


async def test_the_human_places_a_session_and_gives_it_a_description(
    paths, daemon, monkeypatch, capsys
):
    monkeypatch.delenv("FAKE_SESSION_ID", raising=False)
    await call(paths, "task.new", {"description": "t", "name": "t"})
    argv = ["new", "--agent", "fake", "--cwd", "/tmp", "--task", "t", "--description", "mine"]
    assert await run(paths, *argv) == 0
    row = daemon.store.get(capsys.readouterr().out.strip())
    assert (row.task_assigned_by, row.description) == ("human", "mine")


async def test_an_agent_cannot_give_a_session_it_starts_a_description(paths, agent, daemon):
    await drive_on(paths)
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    before = len(daemon.store.list())
    with pytest.raises(RemoteError) as error:
        await call(
            paths,
            "session.new",
            {"agent": "fake", "cwd": "/tmp", "description": "mine", "env": env},
        )
    assert error.value.code == UNAVAILABLE
    assert "takes no description" in str(error.value)
    assert len(daemon.store.list()) == before


async def test_the_cli_says_plainly_that_an_agent_session_takes_no_description(
    paths, agent, daemon
):
    await drive_on(paths)
    before = len(daemon.store.list())
    with pytest.raises(RemoteError) as error:
        await run(paths, "new", "--agent", "fake", "--cwd", "/tmp", "--description", "mine")
    assert str(error.value) == (
        "a session an agent starts takes no description: a Description is the human's"
        " own words, and the human sets it"
    )
    assert len(daemon.store.list()) == before


@pytest.mark.parametrize("command", ["prompt", "cancel", "stop"])
async def test_drive_never_works_on_the_agents_own_session(paths, agent, command):
    await drive_on(paths)
    argv = [command, agent["sessionId"], *(["hi"] if command == "prompt" else [])]
    error = await refusal(paths, *argv)
    assert error.data == {"operation": command, "level": "drive", "reason": "own-session"}
    assert "not allowed on your own session" in str(error)


async def test_an_extension_resume_never_resumes_the_callers_own_session(paths, agent, daemon):
    await drive_on(paths)
    other = await new(paths)
    await call(paths, "session.stop", {"sessionId": other["sessionId"]})
    core = _ExtensionCore(daemon)
    with pytest.raises(grants.NotGranted) as error:
        await core.resume(agent["sessionId"], None, None, caller=agent["sessionId"])
    assert (error.value.operation, error.value.reason) == ("resume", grants.OWN_SESSION)
    resumed = await core.resume(other["sessionId"], None, None, caller=agent["sessionId"])
    assert resumed["sessionId"] == other["sessionId"]


async def test_search_resume_never_resumes_the_agents_own_exited_session(paths, agent):
    await drive_on(paths)
    await call(paths, "session.stop", {"sessionId": agent["sessionId"]})
    error = await refusal(paths, "search", "resume", f"fake/{agent['agentSessionId']}")
    assert error.data == {"operation": "resume", "level": "drive", "reason": "own-session"}


async def test_drive_prompts_another_session(paths, agent):
    await drive_on(paths)
    other = await new(paths)
    assert await run(paths, "prompt", other["sessionId"], "hi") == 0


@pytest.mark.parametrize("argv", [["--yes"], ["--yes", "unmanaged"], []])
async def test_uninstall_is_never_run_by_an_agent_and_stops_nothing(
    paths, agent, capsys, monkeypatch, argv
):
    from hage import uninstall
    from hage.install import InstallChannel

    if "unmanaged" in argv:
        argv.remove("unmanaged")
        monkeypatch.setattr(uninstall, "install_channel", lambda: InstallChannel("unmanaged", "0"))
    assert await run(paths, "uninstall", *argv) == 1
    assert "never allowed for agent sessions" in capsys.readouterr().err


async def test_update_is_ungated_for_an_agent_caller_with_every_level_off(paths, agent):
    await call(paths, "settings.set", {"agentAccess": ALL_OFF})
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    assert (await call(paths, "update.begin", {"env": env}))["draining"] is True
    assert (await call(paths, "update.status", {"env": env}))["draining"] is True
    assert (await call(paths, "update.end", {"env": env}))["draining"] is False


@pytest.mark.parametrize(
    ("argv", "operation"),
    [
        (["forget", "OTHER"], "forget"),
        (["archive", "OTHER"], "archive"),
        (["task", "rm", "t"], "task rm"),
        (["extensions"], "extensions"),
        (["ext", "inferred", "suggestName"], "ext"),
        (["daemon", "install"], "daemon install"),
        (["daemon", "uninstall"], "daemon uninstall"),
        (["web", "install"], "web install"),
        (["web", "uninstall"], "web uninstall"),
        (["daemon", "stop"], "daemon start, stop or restart"),
        (["daemon", "start"], "daemon start, stop or restart"),
        (["daemon", "restart"], "daemon start, stop or restart"),
        (["web", "start"], "web start, stop or restart"),
        (["web", "stop"], "web start, stop or restart"),
        (["web", "restart"], "web start, stop or restart"),
    ],
)
async def test_never_operations_are_refused_with_no_switch(paths, agent, argv, operation):
    other = await new(paths)
    await call(paths, "task.new", {"description": "t", "name": "t"})
    await drive_on(paths)
    argv = [other["sessionId"] if a == "OTHER" else a for a in argv]
    error = await refusal(paths, *argv)
    assert error.data == {"operation": operation, "level": "never", "reason": "never"}
    assert "never allowed for agent sessions" in str(error)


async def test_an_agent_cannot_change_a_setting_on_the_socket(paths, agent):
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    with pytest.raises(RemoteError) as error:
        await call(paths, "settings.set", {"agentAccess": {"drive": True}, "env": env})
    assert error.value.code == AGENT_NOT_GRANTED
    assert (await call(paths, "settings.get"))["agentAccess"] == {
        "read": True,
        "talk": True,
        "organise": True,
        "drive": False,
    }


async def test_an_undeclared_method_is_refused(paths, agent):
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    with pytest.raises(RemoteError) as error:
        await call(paths, "session.takeOver", {"sessionId": agent["sessionId"], "env": env})
    assert error.value.code == AGENT_NOT_GRANTED
    assert error.value.data["reason"] == "undeclared"


async def test_a_level_turned_off_refuses_its_operations(paths, agent):
    await call(paths, "settings.set", {"agentAccess": {"read": False}})
    error = await refusal(paths, "ls")
    assert error.data == {"operation": "ls", "level": "read", "reason": "off"}


async def test_organise_names_only_the_agents_own_session(paths, agent, daemon):
    other = await new(paths)
    assert await run(paths, "name", agent["sessionId"], "me") == 0
    error = await refusal(paths, "name", other["sessionId"], "them")
    assert error.data == {"operation": "name", "level": "organise", "reason": "not-own-session"}
    assert daemon.store.get(other["sessionId"]).name != "them"


async def test_organise_assigns_only_the_agents_own_session(paths, agent):
    other = await new(paths)
    await call(paths, "task.new", {"description": "t", "name": "t"})
    assert await run(paths, "assign", agent["sessionId"], "t") == 0
    error = await refusal(paths, "assign", other["sessionId"], "t")
    assert error.data["reason"] == "not-own-session"


async def test_a_task_the_agent_makes_takes_its_session_and_only_it_is_changed(
    paths, agent, daemon
):
    await call(paths, "task.new", {"description": "theirs", "name": "theirs"})
    assert await run(paths, "task", "new", "mine", "--name", "mine") == 0
    mine = daemon.store.resolve_task("mine")
    assert daemon.store.get(agent["sessionId"]).task_id == mine.task_id
    assert await run(paths, "task", "rename", "mine", "ours") == 0
    error = await refusal(paths, "task", "rename", "theirs", "stolen")
    assert error.data == {
        "operation": "task rename",
        "level": "organise",
        "reason": "not-own-task",
    }
    error = await refusal(paths, "task", "set", "theirs", "--description", "x")
    assert error.data["reason"] == "not-own-task"


async def test_an_extension_command_is_checked_by_its_verb(paths, agent, capsys):
    assert await run(paths, "message", "ls") == 0
    await call(paths, "settings.set", {"agentAccess": {"read": False}})
    error = await refusal(paths, "message", "ls")
    assert error.data == {"operation": "message ls", "level": "read", "reason": "off"}
    other = await new(paths)
    assert await run(paths, "message", "send", other["sessionId"], "hi") == 0
    await call(paths, "settings.set", {"agentAccess": {"talk": False}})
    error = await refusal(paths, "message", "discard", "m1")
    assert error.data == {"operation": "message discard", "level": "talk", "reason": "off"}


async def test_a_verb_the_extension_does_not_declare_is_refused(paths, agent):
    error = await refusal(paths, "message", "deliver", "m1")
    assert error.data == {"operation": "message deliver", "level": None, "reason": "undeclared"}


async def test_an_extension_method_is_checked_by_its_declared_level(paths, agent):
    await call(paths, "settings.set", {"agentAccess": {"organise": False}})
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    with pytest.raises(RemoteError) as error:
        await call(paths, "ext.inferred.suggestName", {"sessionId": agent["sessionId"], "env": env})
    assert error.value.data == {
        "operation": "ext.inferred.suggestName",
        "level": "organise",
        "reason": "off",
    }


@pytest.mark.parametrize(
    ("method", "level"), [("index", "organise"), ("unindex", "organise"), ("resume", "drive")]
)
async def test_a_search_disk_method_is_checked_by_its_level(paths, agent, method, level):
    await call(paths, "settings.set", {"agentAccess": {level: False}})
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    with pytest.raises(RemoteError) as error:
        await call(
            paths,
            f"ext.search.{method}",
            {"sessionId": agent["sessionId"], "env": env, "targets": ["fake/x"], "key": "fake/x"},
        )
    assert error.value.data == {
        "operation": f"ext.search.{method}",
        "level": level,
        "reason": "off",
    }


async def test_an_agent_cannot_open_an_artifact_file_through_a_public_method(paths, agent):
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    with pytest.raises(RemoteError) as error:
        await call(
            paths,
            "ext.artifacts.open",
            {"id": 1, "sessionId": agent["sessionId"], "env": env},
        )
    assert error.value.data == {
        "operation": "ext.artifacts.open",
        "level": "never",
        "reason": "never",
    }


@pytest.mark.parametrize(
    ("api", "access", "says"),
    [
        (58, {"commands": {"greet": "sometimes"}}, "a level is one of"),
        (58, {"commands": {"other": "read"}}, "which commands does not have"),
        (57, {"commands": {"greet": "read"}}, "access needs api 58"),
    ],
)
def test_a_bad_access_declaration_does_not_load(tmp_path, api, access, says):
    folder = write_ext(tmp_path, "greet", api=api, commands={"greet": "cli"}, access=access)
    with pytest.raises(BadManifest, match=says):
        read_manifest(folder, "local")


def greet_access(tmp_path, verbs: dict, methods: dict):
    folder = write_ext(
        tmp_path,
        "greet",
        api=API_LEVEL,
        commands={"greet": "cli"},
        access={"commands": {"greet": verbs}, "methods": methods},
    )
    return read_manifest(folder, "local")


@pytest.mark.parametrize(
    ("argv", "level"),
    [
        ([], "read"),
        (["help"], "read"),
        (["ls"], "read"),
        (["run"], "read"),
        (["run", "now"], "drive"),
        (["stop"], None),
    ],
)
def test_a_verb_with_no_entry_takes_the_level_of_its_method(tmp_path, argv, level):
    manifest = greet_access(
        tmp_path, {"help": "read"}, {"ls": "read", "run": "read", "run-now": "drive"}
    )
    assert command_access(manifest, "greet", argv)[0] == level


def test_a_verb_with_an_entry_keeps_it_over_its_method(tmp_path):
    manifest = greet_access(tmp_path, {"ls": "drive"}, {"ls": "read"})
    assert command_access(manifest, "greet", ["ls"]) == ("drive", "greet ls")


def test_a_free_word_takes_the_star_level_not_the_method_of_its_name(tmp_path):
    manifest = greet_access(
        tmp_path, {"*": "read", "index": "organise"}, {"rescan": "organise", "index": "organise"}
    )
    assert command_access(manifest, "greet", ["rescan"]) == ("read", "greet")
    assert command_access(manifest, "greet", ["index"]) == ("organise", "greet index")


async def test_whoami_reports_the_levels_the_human_set(paths, agent, capsys):
    await call(paths, "settings.set", {"agentAccess": {"drive": True, "talk": False}})
    capsys.readouterr()
    assert await run(paths, "whoami", "--json") == 0
    got = json.loads(capsys.readouterr().out)
    assert got["sessionId"] == agent["sessionId"]
    assert got["access"] == ["read", "organise", "drive"]


ALL_OFF = {"read": False, "talk": False, "organise": False, "drive": False}


async def test_whoami_works_with_every_level_off(paths, agent, capsys):
    await call(paths, "settings.set", {"agentAccess": ALL_OFF})
    capsys.readouterr()
    assert await run(paths, "whoami", "--json") == 0
    got = json.loads(capsys.readouterr().out)
    assert got["sessionId"] == agent["sessionId"]
    assert got["access"] == []


async def test_an_agent_finds_its_own_session_with_every_level_off(paths, agent):
    await call(paths, "settings.set", {"agentAccess": ALL_OFF})
    env = {"FAKE_SESSION_ID": agent["agentSessionId"]}
    found = await call(paths, "session.caller", {"env": env})
    assert found["sessionId"] == agent["sessionId"]


async def test_an_agent_describes_its_own_session_and_not_another(paths, agent, daemon):
    other = await new(paths)
    assert await run(paths, "describe", "mine") == 0
    assert daemon.store.get(agent["sessionId"]).description == "mine"
    error = await refusal(paths, "describe", other["sessionId"], "theirs")
    assert error.data == {
        "operation": "describe",
        "level": "organise",
        "reason": "not-own-session",
    }
    assert daemon.store.get(other["sessionId"]).description is None


async def test_describe_is_an_organise_operation(paths, agent):
    await call(paths, "settings.set", {"agentAccess": {"organise": False}})
    error = await refusal(paths, "describe", "mine")
    assert error.data == {"operation": "describe", "level": "organise", "reason": "off"}


async def test_the_task_an_agent_makes_is_joined_by_that_agent_not_the_human(paths, agent, daemon):
    assert await run(paths, "task", "new", "mine", "--name", "mine") == 0
    assert daemon.store.get(agent["sessionId"]).task_assigned_by == "agent"


async def test_run_now_is_a_drive_operation_not_a_read(paths, agent, daemon):
    await call(paths, "settings.set", {"agentAccess": {"read": True, "drive": False}})
    error = await refusal(paths, "schedule", "run", "now", "nightly")
    assert error.data == {"operation": "schedule run now", "level": "drive", "reason": "off"}


async def test_cancel_of_a_schedule_run_is_a_drive_operation(paths, agent, daemon):
    await call(paths, "settings.set", {"agentAccess": {"read": True, "drive": False}})
    error = await refusal(paths, "schedule", "cancel", "r-none-1")
    assert error.data == {"operation": "schedule cancel", "level": "drive", "reason": "off"}


async def test_a_new_kept_session_of_a_schedule_is_a_drive_operation(paths, agent, daemon):
    await call(paths, "settings.set", {"agentAccess": {"read": True, "drive": False}})
    error = await refusal(paths, "schedule", "new-kept", "nightly")
    assert error.data == {"operation": "schedule new-kept", "level": "drive", "reason": "off"}


async def test_the_schedule_verbs_follow_their_access_levels(paths, agent, daemon):
    """`hage schedule`: ls is Read, add a message is Talk, and on or off is Never (#714)."""
    await call(paths, "settings.set", {"agentAccess": {"read": True, "talk": False}})
    assert await run(paths, "schedule", "ls") == 0
    assert (await refusal(paths, "schedule", "off")).data == {
        "operation": "schedule off",
        "level": "never",
        "reason": "never",
    }
    error = await refusal(
        paths, "schedule", "add", "--every", "1h", "--message", "x", "--text", "y"
    )
    assert error.data["level"] == "talk" and error.data["reason"] == "off"

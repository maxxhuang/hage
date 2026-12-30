"""The hage skill (#532): `hage hook install` writes one SKILL.md into each agent's own skill
root, daemon start makes a stale one current, and `hage hook uninstall` removes it."""

from __future__ import annotations

import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import call, running_daemon

from hage import preflight
from hage.cli import _hook, _main, _parser
from hage.extensions.agy import hook as agy_hook
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.claude import hook as claude_hook
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.cursor import hook as cursor_hook
from hage.extensions.cursor.adapter import CursorAdapter
from hage.extensions.omp import hook as omp_hook
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.opencode import hook as opencode_hook
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.pi import hook as pi_hook
from hage.extensions.pi.adapter import PiAdapter

AGENTS = ("claude", "omp", "pi", "agy", "cursor")
SKILLS = {
    "claude": claude_hook.SKILL,
    "omp": omp_hook.SKILL,
    "pi": pi_hook.SKILL,
    "agy": agy_hook.SKILL,
    "cursor": cursor_hook.SKILL,
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv(claude_hook.SETTINGS_ENV, str(tmp_path / "settings.json"))
    monkeypatch.setenv(claude_hook.MANAGED_ENV, str(tmp_path / "managed.json"))
    monkeypatch.setenv(agy_hook.HOOKS_ENV, str(tmp_path / "hooks.json"))


def daemon(paths, adapter):
    return running_daemon(
        paths,
        adapter,
        adapters={
            "fake": adapter,
            "claude": ClaudeAdapter(),
            "omp": OmpAdapter(),
            "pi": PiAdapter(),
            "agy": AgyAdapter(),
            "cursor": CursorAdapter(),
            "opencode": OpencodeAdapter(),
        },
    )


def skill_file(agent: str) -> Path:
    return Path(os.environ[SKILLS[agent].root_env]) / "hage" / "SKILL.md"


@pytest.mark.parametrize("agent", AGENTS)
async def test_hook_install_writes_the_skill_and_uninstall_removes_it(paths, adapter, agent):
    async with daemon(paths, adapter):
        result = await call(paths, "hook.install", {"agent": agent})
        assert result["skill"] == str(skill_file(agent))
        assert skill_file(agent).read_text().startswith("---\nname: hage\n")
        assert result["state"]["skill"]["current"] is True
        await call(paths, "hook.uninstall", {"agent": agent})
    assert not skill_file(agent).parent.exists()


async def test_uninstall_leaves_a_file_of_the_users_in_the_skill_folder(paths, adapter):
    async with daemon(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
        mine = skill_file("claude").parent / "notes.md"
        mine.write_text("mine")
        await call(paths, "hook.uninstall", {"agent": "claude"})
    assert mine.read_text() == "mine"
    assert not skill_file("claude").exists()


@pytest.mark.parametrize("agent", AGENTS)
async def test_a_stale_skill_is_made_current_at_daemon_start(paths, adapter, agent):
    async with daemon(paths, adapter):
        await call(paths, "hook.install", {"agent": agent})
    skill_file(agent).write_text("an old skill")
    async with daemon(paths, adapter):
        assert skill_file(agent).read_text().startswith("---\nname: hage\n")


async def test_a_missing_skill_is_written_at_daemon_start(paths, adapter):
    async with daemon(paths, adapter):
        await call(paths, "hook.install", {"agent": "claude"})
    skill_file("claude").unlink()
    async with daemon(paths, adapter):
        assert skill_file("claude").exists()


async def test_daemon_start_writes_no_skill_for_an_agent_without_the_hook(paths, adapter):
    async with daemon(paths, adapter):
        status = await call(paths, "hook.status")
    assert status["hooks"]["claude"]["skill"]["present"] is False
    assert not skill_file("claude").exists()


async def test_a_home_other_than_the_default_leaves_the_users_skill_root_alone(
    paths, adapter, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.delenv(claude_hook.SKILL.root_env)
    async with daemon(paths, adapter):
        result = await call(paths, "hook.install", {"agent": "claude"})
    assert result["skill"] is None
    assert not (tmp_path / "user" / ".claude" / "skills").exists()


def test_each_agent_has_its_own_skill_root(monkeypatch):
    for skill in SKILLS.values():
        monkeypatch.delenv(skill.root_env)
    home = Path.home()  # concern-lint: reads the default roots, writes nothing
    assert {a: SKILLS[a].path() for a in AGENTS} == {
        "claude": home / ".claude/skills/hage/SKILL.md",
        "omp": home / ".omp/agent/skills/hage/SKILL.md",
        "pi": home / ".pi/agent/skills/hage/SKILL.md",
        "agy": home / ".gemini/config/skills/hage/SKILL.md",
        "cursor": home / ".cursor/skills/hage/SKILL.md",
    }


@pytest.mark.usefixtures("present_agents")
def test_doctor_has_a_skill_row_per_agent_fixed_by_hook_install(paths):
    def found(agent: str) -> str:
        return preflight.diagnose(paths).found[f"{agent}-skill-file"].state

    features = {d.feature.id: d for d in preflight.diagnose(paths).features}
    for agent in AGENTS:
        row = features[f"{agent}-hage-skill"]
        assert row.state == "unavailable"
        [fix] = [u.check.fix for u in row.unmet if u.check.id == f"{agent}-skill-file"]
        assert f"hage hook install --agent {agent}" in fix.commands
    for agent in AGENTS:
        SKILLS[agent].install(paths.home)
    assert [found(a) for a in AGENTS] == ["ok"] * len(AGENTS)
    skill_file("pi").write_text("an old skill")
    assert found("pi") == "too old"


@pytest.mark.usefixtures("present_agents")
def test_doctor_asks_no_skill_of_a_home_that_owns_no_skill_root(paths, monkeypatch):
    for skill in SKILLS.values():
        monkeypatch.delenv(skill.root_env)
    features = {d.feature.id: d.state for d in preflight.diagnose(paths).features}
    assert {a: features[f"{a}-hage-skill"] for a in AGENTS} == dict.fromkeys(
        AGENTS, "not applicable"
    )


# -- the text ------------------------------------------------------------------


def test_the_skill_names_only_commands_the_cli_has():
    text = claude_hook.SKILL.render()
    parser = _parser()
    top = next(a for a in parser._actions if a.dest == "command").choices
    named = set(re.findall(r"`hage ([a-z]+)", text))
    extension_commands = {"message", "schedule"}
    assert named - extension_commands <= set(top)
    assert {"whoami", "ls", "read", "task"} <= named


def test_the_skill_is_the_same_for_every_agent():
    assert len({skill.render() for skill in SKILLS.values()}) == 1


def test_the_skill_has_a_name_and_a_description():
    head = claude_hook.SKILL.render().split("---\n")[1]
    assert re.search(r"^name: hage$", head, re.MULTILINE)
    [description] = re.findall(r"^description: (.+hage.*)$", head, re.MULTILINE)
    # pi warns above 1,024 chars; claude's listing budget drops long descriptions first.
    assert len(description) <= 300


async def test_the_hook_commands_name_the_skill_file(paths, adapter, capsys):
    home = ["--home", str(paths.home)]
    async with daemon(paths, adapter):
        await _main([*home, "hook", "install", "--agent", "pi"])
        assert f"  skill     {skill_file('pi')}" in capsys.readouterr().out
        skill_file("pi").write_text("an old skill")
        await _main([*home, "hook", "status"])
        assert f"  skill     {skill_file('pi')}  (stale — reinstall)" in capsys.readouterr().out
        await _main([*home, "hook", "uninstall", "--agent", "pi"])
        assert "skill removed" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("agent", "hook", "folder_env", "kind"),
    [
        ("omp", omp_hook.HOOK, omp_hook.EXTENSIONS_ENV, "extension"),
        ("pi", pi_hook.HOOK, pi_hook.EXTENSIONS_ENV, "extension"),
        ("opencode", opencode_hook.HOOK, opencode_hook.PLUGINS_ENV, "plugin"),
    ],
)
async def test_an_extension_hook_says_what_it_did_to_its_one_file(
    paths, adapter, capsys, monkeypatch, tmp_path, agent, hook, folder_env, kind
):
    monkeypatch.setenv(folder_env, str(tmp_path / "folder"))
    target = hook.path(paths.home)
    home = ["--home", str(paths.home)]
    async with daemon(paths, adapter):
        await _main([*home, "hook", "install", "--agent", agent])
        assert f"installed: {target} (created)" in capsys.readouterr().out
        await _main([*home, "hook", "install", "--agent", agent])
        assert f"installed: {target} (already current)" in capsys.readouterr().out
        target.write_text("// an older one\n")
        await _main([*home, "hook", "install", "--agent", agent])
        assert f"installed: {target} (rewritten)" in capsys.readouterr().out
        await _main([*home, "hook", "status"])
        assert f"  {kind:<10}{target}" in capsys.readouterr().out
        await _main([*home, "hook", "uninstall", "--agent", agent])
        assert f"1 hook entry removed, {kind} deleted" in capsys.readouterr().out


async def test_a_hook_part_whose_state_has_no_kind_reads_as_a_shim(capsys):
    state = {
        "installed": True,
        "shimPresent": False,
        "settings": "/s.json",
        "shim": "/s.py",
        "stale": False,
    }

    class Client:
        async def call(self, method, params=None):
            if method == "hook.status":
                return {"hooks": {"ext": state}}
            return {"removed": 0, "shim": "/s.py", "state": state, "skill": None, "backup": None}

    await _hook(Client(), SimpleNamespace(hook_command="status"))
    assert "installed but the shim is missing" in capsys.readouterr().out
    await _hook(Client(), SimpleNamespace(hook_command="uninstall", agent="ext"))
    assert "shim deleted" in capsys.readouterr().out


async def test_hook_prune_counts_one_dead_entry_in_the_singular(capsys):
    class Client:
        async def call(self, method, params=None):
            return {"pruned": {"claude": {"removed": 1, "backup": None, "homes": ["/h"]}}}

    await _hook(Client(), SimpleNamespace(hook_command="prune", agent="claude"))
    assert "claude: 1 dead hook entry removed" in capsys.readouterr().out


async def test_hook_prune_counts_two_dead_entries_in_the_plural(capsys):
    class Client:
        async def call(self, method, params=None):
            return {"pruned": {"claude": {"removed": 2, "backup": None, "homes": ["/h"]}}}

    await _hook(Client(), SimpleNamespace(hook_command="prune", agent="claude"))
    assert "claude: 2 dead hook entries removed" in capsys.readouterr().out


async def test_hook_uninstall_counts_two_entries_in_the_plural(capsys):
    state = {"installed": False, "shimPresent": False, "kind": "shim", "shim": "/s.py"}

    class Client:
        async def call(self, method, params=None):
            return {"removed": 2, "shim": None, "state": state, "skill": None, "backup": None}

    await _hook(Client(), SimpleNamespace(hook_command="uninstall", agent="claude"))
    assert capsys.readouterr().out.startswith("2 hook entries removed")


def test_a_hook_state_with_an_unknown_kind_is_named_as_it_is():
    from hage.adapters.hook_files import file_kind

    assert file_kind({"kind": "gadget"}) == "gadget"


def test_the_agent_api_exports_the_install_write_beside_the_hook_file_kind():
    from hage import agent_api
    from hage.adapters import hook_files

    assert agent_api.InstallWrite is hook_files.InstallWrite
    assert "InstallWrite" in agent_api.__all__


async def test_hook_install_reads_an_older_daemons_reply_without_a_written_field(capsys):
    class OlderDaemon:
        async def call(self, method, params=None):
            state = {"installed": True, "shimPresent": True, "kind": "shim", "shim": "/s.py"}
            return {
                "shim": "/s.py",
                "settings": "/settings.json",
                "backup": None,
                "state": state,
                "skill": None,
            }

    await _hook(OlderDaemon(), SimpleNamespace(hook_command="install", agent="claude"))
    out = capsys.readouterr().out
    assert "installed: /s.py" in out
    assert "/settings.json (created)" in out

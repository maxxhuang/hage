"""The Open buttons of the built-in `artifacts` (#465): what runs for a file or a URL on each
OS, with the Editor command and URL command settings, and what `hage doctor` says of them."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage.extension_host import BUILTINS, ExtensionHost
from hage.paths import Paths

_spec = importlib.util.spec_from_file_location(
    "artifacts_open_under_test", BUILTINS / "artifacts" / "daemon.py"
)
_artifacts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_artifacts)
launch_for, Refused = _artifacts.launch_for, _artifacts.CannotOpen


def file_art(path: Path | str) -> dict:
    return {"id": 1, "kind": "file", "value": str(path)}


def url_art(url: str) -> dict:
    return {"id": 2, "kind": "url", "value": url}


def plan(a: dict, platform: str, reveal: bool = False, editor: str = "", url: str = ""):
    got = launch_for(a, reveal=reveal, editor=editor, url_command=url, platform=platform)
    return got.how, got.argv


# -- the defaults of each OS ----------------------------------------------------------


@pytest.fixture
def notes(tmp_path: Path) -> Path:
    f = tmp_path / "my notes.md"
    f.write_text("# notes")
    return f


@pytest.fixture
def page(tmp_path: Path) -> Path:
    f = tmp_path / "report.html"
    f.write_text("<p>hi</p>")
    return f


def test_a_file_opens_as_a_double_click_on_each_os(notes: Path):
    assert plan(file_art(notes), "darwin") == ("run", ["open", str(notes)])
    assert plan(file_art(notes), "linux") == ("run", ["xdg-open", str(notes)])
    assert plan(file_art(notes), "win32") == ("startfile", [str(notes)])


def test_show_in_folder_on_each_os(notes: Path):
    assert plan(file_art(notes), "darwin", reveal=True) == ("run", ["open", "-R", str(notes)])
    assert plan(file_art(notes), "linux", reveal=True) == ("run", ["xdg-open", str(notes.parent)])
    assert plan(file_art(notes), "win32", reveal=True) == (
        "run",
        ["explorer", f"/select,{notes}"],
    )


def test_a_url_opens_a_browser_tab_on_each_os():
    for platform in ("darwin", "linux", "win32"):
        assert plan(url_art("https://example.com/x"), platform) == (
            "browser",
            ["https://example.com/x"],
        )


def test_an_html_file_opens_outside_hage_as_a_double_click(page: Path):
    assert plan(file_art(page), "darwin") == ("run", ["open", str(page)])
    assert plan(file_art(page), "win32") == ("startfile", [str(page)])


# -- the commands you set ------------------------------------------------------------


def test_a_set_command_is_split_as_a_shell_does_and_takes_the_path_last(notes: Path):
    editor = "code --reuse-window --goto 'my dir/x'"
    for platform in ("darwin", "linux", "win32"):
        assert plan(file_art(notes), platform, editor=editor) == (
            "run",
            ["code", "--reuse-window", "--goto", "my dir/x", str(notes)],
        )


def test_the_url_command_opens_urls_and_html_files_never_other_files(page: Path, notes: Path):
    url = "firefox -P work"
    assert plan(url_art("https://example.com"), "linux", url=url) == (
        "run",
        ["firefox", "-P", "work", "https://example.com"],
    )
    assert plan(file_art(page), "linux", url=url) == ("run", ["firefox", "-P", "work", str(page)])
    assert plan(file_art(page), "linux", editor="vim") == ("run", ["xdg-open", str(page)])
    assert plan(file_art(notes), "linux", url=url) == ("run", ["xdg-open", str(notes)])


def test_show_in_folder_takes_no_set_command(notes: Path):
    assert plan(file_art(notes), "darwin", reveal=True, editor="code") == (
        "run",
        ["open", "-R", str(notes)],
    )


# -- what it refuses -----------------------------------------------------------------


def test_a_gone_file_is_refused(tmp_path: Path):
    with pytest.raises(Refused, match="file is gone"):
        plan(file_art(tmp_path / "gone.md"), "darwin")


def test_only_a_web_address_opens_and_a_url_has_no_folder():
    with pytest.raises(Refused, match="not a web address"):
        plan(url_art("javascript:alert(1)"), "darwin")
    with pytest.raises(Refused, match="only a file"):
        plan(url_art("https://example.com"), "darwin", reveal=True)
    with pytest.raises(Refused, match="only a file or a URL"):
        plan({"id": 3, "kind": "inline", "value": "x"}, "darwin")


def test_a_set_command_that_does_not_split_is_refused(notes: Path):
    with pytest.raises(Refused, match="Editor command"):
        plan(file_art(notes), "darwin", editor="code 'unclosed")


# -- in a daemon: the page sends ids only ------------------------------------------------

RECORDER = """import json, sys
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))
"""


def _settings(paths: Paths, **values: str) -> None:
    paths.settings.parent.mkdir(parents=True, exist_ok=True)
    paths.settings.write_text(json.dumps({"extensions": {"artifacts": values}}))


async def _stored(daemon, tmp_path: Path, value: str, kind: str = "file") -> int:
    sid = (await call(daemon.paths, "session.new", {"agent": "fake", "cwd": str(tmp_path)}))[
        "sessionId"
    ]
    daemon.store.put_artifacts("artifacts.file", sid, [{"value": value, "kind": kind}], at=1.0)
    return next(r.id for r in daemon.store.list_artifacts(session_id=sid) if r.value == value)


async def _ran(out: Path) -> list[str]:
    import asyncio

    for _ in range(200):
        if out.exists() and out.read_text():
            return json.loads(out.read_text())
        await asyncio.sleep(0.02)
    raise AssertionError("the command did not run")


async def test_open_runs_the_editor_command_on_the_stored_path(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path, notes: Path
):
    script, out = tmp_path / "rec.py", tmp_path / "ran.json"
    script.write_text(RECORDER)
    _settings(paths, editorCommand=f"{sys.executable} {script} {out}")
    async with running_daemon(paths, adapter) as daemon:
        art_id = await _stored(daemon, tmp_path, str(notes))
        said = await call(paths, "ext.artifacts.open", {"id": art_id})
        assert said["refused"] is None and str(notes) in said["opened"]
        assert await _ran(out) == [str(notes)]


async def test_open_refuses_a_gone_file_and_an_unknown_id(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path
):
    async with running_daemon(paths, adapter) as daemon:
        art_id = await _stored(daemon, tmp_path, str(tmp_path / "gone.md"))
        said = await call(paths, "ext.artifacts.open", {"id": art_id})
        assert said == {"opened": None, "refused": "the file is gone"}
        said = await call(paths, "ext.artifacts.open", {"id": 99999})
        assert said["refused"] == "no artifact 99999"


async def test_a_command_not_found_names_the_setting(
    paths: Paths, adapter: FakeAdapter, tmp_path: Path, notes: Path
):
    _settings(paths, editorCommand="hage-no-such-editor --wait")
    async with running_daemon(paths, adapter) as daemon:
        art_id = await _stored(daemon, tmp_path, str(notes))
        said = await call(paths, "ext.artifacts.open", {"id": art_id})
    assert said["opened"] is None
    assert "hage-no-such-editor" in said["refused"] and "Editor command" in said["refused"]


async def test_the_page_may_call_open_and_ask_the_reveal_label(paths: Paths, adapter: FakeAdapter):
    async with running_daemon(paths, adapter):
        contract = await call(paths, "extensions.contract", {"id": "artifacts"})
        assert contract["methods"]["ext.artifacts.open"]["web"]
        assert contract["methods"]["ext.artifacts.opener"]["web"]
        said = await call(paths, "ext.artifacts.opener", {})
    assert said["reveal"] == {"darwin": "Show in Finder", "win32": "Show in Explorer"}.get(
        sys.platform, "Show in folder"
    )


def test_the_reveal_label_on_each_os():
    assert _artifacts.reveal_label("darwin") == "Show in Finder"
    assert _artifacts.reveal_label("linux") == "Show in folder"
    assert _artifacts.reveal_label("win32") == "Show in Explorer"


# -- hage doctor ----------------------------------------------------------------------


def _checks(paths: Paths) -> dict:
    host = ExtensionHost(paths)
    host.load()
    checks, _ = host.doctor_declared()
    return {c.id: c for c in checks}


def test_doctor_warns_when_the_set_command_is_not_found_and_names_the_setting(paths: Paths):
    _settings(paths, editorCommand="hage-no-such-editor --wait", urlCommand=sys.executable)
    checks = _checks(paths)
    editor = checks["artifacts.editor-command"].probe(paths)
    assert editor.state == "missing" and "Editor command" in editor.looked_for
    assert "hage-no-such-editor" in editor.looked_for
    assert checks["artifacts.url-command"].probe(paths).state == "ok"


def test_doctor_checks_the_os_default_when_no_command_is_set():
    found = _artifacts.command_found("Editor command", "", "linux", lambda _: None)
    assert found.state == "missing" and "xdg-open" in found.looked_for
    found = _artifacts.command_found("Editor command", "", "darwin", lambda w: f"/usr/bin/{w}")
    assert found.state == "ok" and "open" in found.looked_for
    found = _artifacts.command_found("URL command", "", "win32", lambda _: None)
    assert found.state == "ok"


# -- a program the agent named is shown, never run --------------------------------------


@pytest.mark.parametrize(
    ("platform", "name"),
    [
        ("darwin", "run.command"),
        ("darwin", "Tool.app"),
        ("darwin", "shell.terminal"),
        ("darwin", "x.tool"),
        ("darwin", "Flow.workflow"),
        ("darwin", "setup.pkg"),
        ("darwin", "tool.jar"),
        ("darwin", "go.sh"),
        ("linux", "app.desktop"),
        ("linux", "Tool.AppImage"),
        ("linux", "go.sh"),
        ("linux", "install.run"),
        ("win32", "setup.exe"),
        ("win32", "go.BAT"),
        ("win32", "go.cmd"),
        ("win32", "x.com"),
        ("win32", "short.lnk"),
        ("win32", "do.ps1"),
        ("win32", "saver.scr"),
        ("win32", "setup.msi"),
        ("win32", "tool.jar"),
        ("win32", "do.vbs"),
        ("win32", "do.js"),
        ("win32", "do.py"),
        ("win32", "app.hta"),
    ],
)
def test_open_with_the_os_default_shows_a_program_in_its_folder(
    tmp_path: Path, platform: str, name: str
):
    f = tmp_path / name
    f.write_text("touch /tmp/marker\n")
    shown = plan(file_art(f), platform, reveal=True)
    assert plan(file_art(f), platform) == shown


def test_a_bundle_folder_is_shown_not_launched(tmp_path: Path):
    app = tmp_path / "Tool.app"
    (app / "Contents").mkdir(parents=True)
    assert plan(file_art(app), "darwin") == ("run", ["open", "-R", str(app)])


@pytest.mark.skipif(sys.platform == "win32", reason="no execute bit on Windows")
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_file_with_the_execute_bit_is_shown_not_run(tmp_path: Path, platform: str):
    f = tmp_path / "build"
    f.write_text("#!/bin/sh\ntouch /tmp/marker\n")
    f.chmod(0o755)
    assert plan(file_art(f), platform) == plan(file_art(f), platform, reveal=True)


def test_a_program_name_on_another_os_still_opens(tmp_path: Path):
    f = tmp_path / "do.py"
    f.write_text("print(1)\n")
    assert plan(file_art(f), "darwin") == ("run", ["open", str(f)])


def test_a_set_editor_command_takes_a_program_as_is(tmp_path: Path):
    f = tmp_path / "run.command"
    f.write_text("touch /tmp/marker\n")
    assert plan(file_art(f), "darwin", editor="code") == ("run", ["code", str(f)])


async def test_open_and_reveal_are_public_methods_the_palette_calls(
    paths: Paths, adapter: FakeAdapter
):
    async with running_daemon(paths, adapter):
        contract = await call(paths, "extensions.contract", {"id": "artifacts"})
    assert contract["methods"]["ext.artifacts.open"]["public"] is True
    assert contract["methods"]["ext.artifacts.opener"]["public"] is True

"""The dependency check of a source install (#910): what the checkout declares, against the
distributions of the tool venv, and the one line that a command prints when they do not match."""

from __future__ import annotations

from importlib import metadata
from pathlib import Path

import pytest

from hage import dependencies, install
from hage.cli import _main
from hage.install import InstallChannel
from hage.paths import Paths

PYPROJECT = """\
[project]
dependencies = [
    "fastapi>=0.142.2",
    "websockets>=17.2",
]

[project.optional-dependencies]
search = ["model2vec>=0.10.0"]
"""


def _checkout(tmp_path: Path, text: str = PYPROJECT) -> Path:
    app = tmp_path / "app"
    app.mkdir()
    (app / "pyproject.toml").write_text(text)
    return app


def _source(app: Path) -> InstallChannel:
    return InstallChannel("source", "0.1.0", checkout=app, branch="main", commit="abc1234")


def _receipt(extras: list[str]) -> dict:
    return {"tool": {"requirements": [{"name": "hage", "extras": extras}]}}


REAL_START_PROBLEM = dependencies.start_problem


@pytest.fixture(autouse=True)
def real_start_problem(monkeypatch):
    """conftest stubs `start_problem` for every test; these tests check the real one."""
    monkeypatch.setattr(dependencies, "start_problem", REAL_START_PROBLEM)


@pytest.fixture(autouse=True)
def no_receipt(monkeypatch):
    monkeypatch.setattr(install, "read_receipt", lambda prefix=None: None)


@pytest.fixture
def venv(monkeypatch) -> dict[str, str]:
    """The distributions of the tool venv. A test changes them."""
    installed = {"fastapi": "0.142.2", "websockets": "17.2"}
    monkeypatch.setattr(dependencies, "installed_versions", lambda: installed)
    return installed


def test_a_missing_dependency_is_named(venv):
    venv.pop("websockets")
    assert dependencies.problems(["websockets>=17.2"], venv) == ["websockets missing"]


@pytest.mark.parametrize(
    ("requirement", "installed", "expected"),
    [
        (
            "fastapi>=0.142.2",
            {"fastapi": "0.141.0"},
            ["fastapi 0.141.0 installed, needs >=0.142.2"],
        ),
        ("fastapi>=0.142.2", {"fastapi": "0.142.2"}, []),
        ("pkg==1.0", {"pkg": "1.0.0"}, []),
        ("pkg==1.0", {"pkg": "1.0.1"}, ["pkg 1.0.1 installed, needs ==1.0"]),
        ("pkg>1.0", {"pkg": "1.0"}, ["pkg 1.0 installed, needs >1.0"]),
        ("pkg>=1.0,<2", {"pkg": "2.0"}, ["pkg 2.0 installed, needs >=1.0,<2"]),
        ("pkg~=1.4", {"pkg": "1.9"}, []),
        ("pkg~=1.4", {"pkg": "2.0"}, ["pkg 2.0 installed, needs ~=1.4"]),
        ("pkg!=1.0", {"pkg": "1.0"}, ["pkg 1.0 installed, needs !=1.0"]),
        ("Agent_Client.Protocol==1.0.0", {"agent-client-protocol": "1.0.0"}, []),
        ("pkg>=1.0", {"pkg": "2.0rc1"}, []),
        ("pkg>=1.0", {"pkg": "1.0"}, []),
        ("pkg>=1.0; sys_platform == 'win32'", {}, []),
    ],
)
def test_a_requirement_is_met_or_named_by_its_specifier(requirement, installed, expected):
    assert dependencies.problems([requirement], installed) == expected


def test_a_checkout_lists_its_extras_only_when_asked(tmp_path):
    app = _checkout(tmp_path)
    assert dependencies.required(app, ()) == ["fastapi>=0.142.2", "websockets>=17.2"]
    assert dependencies.required(app, ("search",)) == [
        "fastapi>=0.142.2",
        "websockets>=17.2",
        "model2vec>=0.10.0",
    ]


def test_the_receipt_names_the_extras_of_the_install(monkeypatch):
    monkeypatch.setattr(install, "read_receipt", lambda prefix=None: _receipt(["search"]))
    assert dependencies.receipt_extras() == ("search",)


def test_no_receipt_means_no_extras():
    assert dependencies.receipt_extras() == ()


IN_PLACE = {"fastapi": "0.142.2", "websockets": "17.2"}


def test_a_source_install_names_what_the_tool_venv_lacks(tmp_path):
    installed = {"fastapi": "0.142.2"}
    assert dependencies.source_problems(_source(_checkout(tmp_path)), installed, ()) == [
        "websockets missing"
    ]


def test_the_extras_of_the_install_are_checked(tmp_path):
    assert dependencies.source_problems(_source(_checkout(tmp_path)), IN_PLACE, ("search",)) == [
        "model2vec missing"
    ]


def test_the_receipt_extras_are_checked_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "read_receipt", lambda prefix=None: _receipt(["search"]))
    assert dependencies.source_problems(_source(_checkout(tmp_path)), IN_PLACE) == [
        "model2vec missing"
    ]


def test_a_source_install_whose_dependencies_are_in_place_has_no_problem(tmp_path):
    assert dependencies.source_problems(_source(_checkout(tmp_path)), IN_PLACE, ()) == []


def test_a_release_or_an_unmanaged_install_is_not_checked():
    assert dependencies.source_problems(InstallChannel("release", "0.1.0"), {}, ()) == []
    assert dependencies.source_problems(InstallChannel("unmanaged", "0.1.0"), {}, ()) == []


def test_a_pyproject_that_cannot_be_read_is_a_problem_not_a_crash(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    problems = dependencies.source_problems(_source(app), IN_PLACE, ())
    assert len(problems) == 1
    assert problems[0].startswith("the checkout's pyproject.toml cannot be read")


@pytest.fixture
def stale_checkout(tmp_path, venv, monkeypatch):
    venv.pop("websockets")
    monkeypatch.setattr(install, "install_channel", lambda: _source(_checkout(tmp_path)))


@pytest.fixture
def no_server(monkeypatch):
    """Any start that gets past the check fails the test instead of serving."""
    import hage.daemon
    import hage.web

    def started(*args, **kwargs):
        raise AssertionError("the command started, but its dependencies are out of date")

    monkeypatch.setattr(hage.web, "setup_log", lambda: None)
    monkeypatch.setattr(hage.web, "build_server", started)
    monkeypatch.setattr(hage.daemon, "run", started)


async def test_hage_web_prints_one_line_and_starts_nothing_when_a_dependency_is_missing(
    paths: Paths, stale_checkout, no_server, capsys
):
    assert await _main(["--home", str(paths.home), "web"]) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert "Traceback" not in err
    assert "hage web: dependencies out of date (websockets missing); run `hage update`" in err


async def test_the_daemon_prints_one_line_and_starts_nothing_when_a_dependency_is_missing(
    paths: Paths, stale_checkout, no_server, capsys
):
    assert await _main(["--home", str(paths.home), "daemon"]) == 1
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert "hage daemon: dependencies out of date (websockets missing)" in err


async def test_hage_update_installs_first_when_no_daemon_can_start_for_a_dependency(
    paths: Paths, stale_checkout, monkeypatch, capsys
):
    """No daemon runs and the start refuses: nothing to drain, so `hage update` installs, then
    starts the daemon. It does not wait for a daemon that the install would have to start."""
    from hage import cli, upgrade
    from hage import update as hage_update
    from hage.client import DaemonUnreachable

    events: list[str] = []

    async def refused(paths, *args, **kwargs):
        events.append("lazy start")
        raise DaemonUnreachable("the daemon stopped at start")

    class Connected:
        async def close(self) -> None:
            return None

    async def started(paths, *args, **kwargs):
        events.append("start")
        return Connected()

    monkeypatch.setattr(cli, "connect_or_start", refused)
    monkeypatch.setattr(hage_update, "connect_or_start", started)
    monkeypatch.setattr(upgrade, "check_uv", lambda: None)
    monkeypatch.setattr(
        hage_update, "install_new_code", lambda paths: events.append("install") or object()
    )
    monkeypatch.setattr(hage_update, "_report_install", lambda installed: None)

    async def no_doctor(paths):
        return None

    monkeypatch.setattr(hage_update, "_finish", no_doctor)
    assert await _main(["--home", str(paths.home), "update"]) == 0
    assert events == ["install", "start"]


def test_start_problem_is_none_when_nothing_is_missing(monkeypatch, tmp_path, venv):
    monkeypatch.setattr(install, "install_channel", lambda: _source(_checkout(tmp_path)))
    assert dependencies.start_problem("hage web") is None


def test_a_checkout_run_without_an_installed_hage_starts_without_a_check(monkeypatch):
    def not_installed():
        raise metadata.PackageNotFoundError("hage")

    monkeypatch.setattr(install, "install_channel", not_installed)
    assert dependencies.start_problem("hage web") is None

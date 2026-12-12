"""Seam 3: hage extensions through the CLI: `hage ext`, `hage extensions`, `hage doctor`."""

from __future__ import annotations

import json

import pytest
from conftest import running_daemon
from test_doctor import REQUIRED_BINARIES, bin_dir, home, script  # noqa: F401
from test_extension_daemon import no_builtins, probe  # noqa: F401
from test_extension_load import write_ext

from hage import extension_host
from hage.cli import RemoteError, _main


async def test_hage_ext_calls_a_method_and_lists_them(paths, adapter, capsys):
    probe(paths)
    async with running_daemon(paths, adapter):
        assert (
            await _main(["--home", str(paths.home), "ext", "probe", "echo", '{"text": "c"}']) == 0
        )
        assert json.loads(capsys.readouterr().out) == {"said": "c/cli"}
        assert await _main(["--home", str(paths.home), "ext", "probe"]) == 0
        out = capsys.readouterr().out
    assert "ext.probe.echo" in out and "web" in out and "text" in out


async def test_hage_ext_says_the_daemons_words_on_bad_params(paths, adapter, capsys):
    probe(paths)
    async with running_daemon(paths, adapter):
        with pytest.raises(RemoteError) as exc:
            await _main(["--home", str(paths.home), "ext", "probe", "echo", "{}"])
    assert "text: Field required" in str(exc.value)


async def test_hage_extensions_lists_status_and_the_reason(paths, adapter, capsys):
    probe(paths)
    write_ext(paths.home / "extensions", "user", needs={"gone": 1})
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "extensions"]) == 0
        out = capsys.readouterr().out
        assert await _main(["--home", str(paths.home), "extensions", "--json"]) == 0
        rows = json.loads(capsys.readouterr().out)["extensions"]
    lines = out.splitlines()
    assert any(line.split()[:2] == ["probe", "1"] and "loaded" in line for line in lines)
    assert any(line.split()[:1] == ["user"] and "skipped" in line for line in lines)
    assert "    needs gone, which is not found" in lines
    assert [r["id"] for r in rows] == ["probe", "user"]


async def test_off_on_and_reload_print_what_loaded(paths, adapter, capsys):
    probe(paths)
    write_ext(paths.home / "extensions", "user", needs={"probe": 1})
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "extensions", "off", "probe"]) == 0
        off = capsys.readouterr().out
        assert await _main(["--home", str(paths.home), "extensions", "on", "probe"]) == 0
        on = capsys.readouterr().out
        assert await _main(["--home", str(paths.home), "extensions", "reload"]) == 0
        reload = capsys.readouterr().out
    assert "off: probe" in off and "skipped: user: needs probe, which is off" in off
    assert "loaded: probe, user" in on and "loaded: probe, user" in reload


async def test_doctor_shows_extensions_that_are_not_simply_ok(
    bin_dir, home, tmp_path, monkeypatch, capsys
):  # noqa: F811
    for name in REQUIRED_BINARIES:
        script(bin_dir, name)
    builtins = tmp_path / "builtins"
    monkeypatch.setattr(extension_host, "BUILTINS", builtins)
    write_ext(home / "extensions", "fine")
    write_ext(home / "extensions", "broken", daemon="import nowhere_at_all\n")
    write_ext(home / "extensions", "user", needs={"broken": 1})
    write_ext(
        home / "extensions",
        "checked",
        daemon=(
            "from hage.extension_api import Found, Hage\n"
            "def register(hage: Hage):\n"
            "    hage.doctor.check('tool', lambda: Found('missing', 'tool on PATH'),\n"
            "                      fix='install tool', feature=hage.doctor.Feature(\n"
            "                          'Use the tool', 'nothing uses the tool'))\n"
        ),
    )
    write_ext(
        home / "extensions",
        "quiet",
        daemon=(
            "from hage.extension_api import Found, Hage\n"
            "def register(hage: Hage):\n"
            "    hage.doctor.feature('summaries', 'Quiet summaries', impact='no summaries',\n"
            "                        needs=('claude',))\n"
        ),
    )
    (home / "daemon-settings.json").write_text(json.dumps({"disabledExtensions": ["quiet"]}))
    assert await _main(["--home", str(home), "doctor"]) == 0
    out = capsys.readouterr().out
    group = out[out.index("\nextensions\n") :]
    assert "warn  broken" in group and "import: ModuleNotFoundError" in group
    assert "warn  user" in group and "needs broken, which failed" in group
    assert "off   quiet" in group and "fine" not in group
    assert "the daemon is not running: no handler counts" in group
    checked = out[out.index("\nchecked\n") :]
    assert "warn  Use the tool" in checked and "fix: install tool" in checked
    quiet = out[out.index("\nquiet\n") :]
    assert "off   Quiet summaries" in quiet and "the extension quiet is off" in quiet

    write_ext(builtins, "core-bit", daemon="raise ValueError('built-in broke')\n")
    assert await _main(["--home", str(home), "doctor"]) == 1
    assert "FAIL  core-bit" in capsys.readouterr().out


async def test_doctor_asks_a_running_daemon_for_handler_counts(paths, adapter, capsys, monkeypatch):
    monkeypatch.setattr(extension_host, "EVENT_TIMEOUT", 0.2)
    write_ext(
        paths.home / "extensions",
        "flaky",
        daemon=("def register(hage):\n    hage.on('sweep.done', lambda p: 1 / 0)\n"),
    )
    async with running_daemon(paths, adapter) as daemon:
        await daemon.sweep()
        await daemon.extensions.drain()
        await _main(["--home", str(paths.home), "doctor"])
    group = capsys.readouterr().out.split("\nextensions\n")[1]
    assert "warn  flaky" in group
    assert (
        "1 handler failure since the last load; last: sweep.done handler:"
        " ZeroDivisionError" in group
    )

"""The fix a `hage doctor` row prints names the real remedy for its state (#672): a version above a
tested range is `untested` and needs no install; Herdr that runs no server needs a start."""

from __future__ import annotations

import json

import pytest
from test_not_installed import bin_dir, doctor, home, script  # noqa: F401

from hage import preflight
from hage.paths import Paths

ISSUES = "https://github.com/maxxhuang/hage/issues"


def row(out: str, check: str) -> list[str]:
    """The lines of a feature row from its check line to the next row."""
    lines = out.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip().startswith(f"{check}:"))
    end = next(
        (i for i in range(start + 1, len(lines)) if not lines[i].startswith(" " * 8)), len(lines)
    )
    return lines[start:end]


def feature(diagnosis, feature_id):
    return next(d for d in diagnosis.features if d.feature.id == feature_id)


def test_a_version_above_a_tested_range_is_untested_and_keeps_the_feature_unavailable(
    bin_dir,
    home,  # noqa: F811
):
    script(bin_dir, "claude", 'echo "2.1.999 (Claude Code)"')
    live = feature(preflight.diagnose(Paths(home)), "claude-live-delivery")
    [claude] = [u for u in live.unmet if u.check.id == "claude"]
    assert claude.state == "untested"
    assert claude.reason == "2.1.999 is newer than 2.1.316, the newest version tested"
    assert live.state == "unavailable"


async def test_an_untested_row_says_nothing_is_to_install(bin_dir, home, capsys):  # noqa: F811
    script(bin_dir, "claude", 'echo "2.1.999 (Claude Code)"')
    _, out = await doctor(home, capsys)
    text = "\n".join(row(out, "claude"))
    assert "claude: untested (2.1.999 is newer than 2.1.316, the newest version tested)" in text
    assert "nothing to install" in text and ISSUES in text
    assert "npm install" not in text and "install Claude Code" not in text


@pytest.mark.parametrize(("version", "state"), [("0.6.19", "too old"), ("0.6.21", "broken")])
def test_a_pin_keeps_its_state(bin_dir, home, version, state):  # noqa: F811
    script(bin_dir, "toad", f'echo "toad {version}"')
    pin = feature(preflight.diagnose(Paths(home)), "toad-pin")
    [toad] = [u for u in pin.unmet if u.check.id == "toad"]
    assert toad.state == state


def herdr(folder, running: bool):
    status = json.dumps({"server": {"running": running, "version": "0.9.3"}})
    script(folder, "herdr", f"echo '{status}'")


async def test_herdr_on_path_with_no_server_says_to_start_it(bin_dir, home, capsys):  # noqa: F811
    herdr(bin_dir, running=False)
    _, out = await doctor(home, capsys)
    text = "\n".join(row(out, "herdr"))
    assert "herdr: broken (its server is not running)" in text
    assert (
        "fix: start Herdr: run `herdr` in a terminal, or `herdr server` for a headless server"
        in text
    )
    assert "install Herdr" not in text


async def test_a_missing_herdr_keeps_the_install_text(bin_dir, home, capsys):  # noqa: F811
    _, out = await doctor(home, capsys)
    text = "\n".join(row(out, "herdr"))
    assert "herdr: missing" in text and "fix: install Herdr so that `herdr` is on PATH" in text

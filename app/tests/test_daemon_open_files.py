"""The daemon raises its soft open-file limit at start (#1026)."""

from __future__ import annotations

import logging
import resource

import pytest
from conftest import FakeAdapter, running_daemon

from hage.paths import Paths

WANTED = 4096


@pytest.fixture
def nofile():
    before = resource.getrlimit(resource.RLIMIT_NOFILE)
    yield before[1]
    resource.setrlimit(resource.RLIMIT_NOFILE, before)


def _soft() -> int:
    return resource.getrlimit(resource.RLIMIT_NOFILE)[0]


async def test_a_daemon_raises_a_low_soft_open_file_limit(
    paths: Paths, adapter: FakeAdapter, nofile: int, caplog
):
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, nofile))
    expected = WANTED if nofile == resource.RLIM_INFINITY else min(nofile, WANTED)
    with caplog.at_level(logging.INFO, logger="hage.daemon"):
        async with running_daemon(paths, adapter):
            assert _soft() == expected
    assert any("256" in r.getMessage() and str(expected) in r.getMessage() for r in caplog.records)


async def test_a_daemon_keeps_a_soft_open_file_limit_above_the_one_it_wants(
    paths: Paths, adapter: FakeAdapter, nofile: int
):
    high = 2 * WANTED
    if nofile != resource.RLIM_INFINITY and nofile < high:
        pytest.skip(f"the hard open-file limit {nofile} is below {high}")
    resource.setrlimit(resource.RLIMIT_NOFILE, (high, nofile))
    async with running_daemon(paths, adapter):
        assert _soft() == high

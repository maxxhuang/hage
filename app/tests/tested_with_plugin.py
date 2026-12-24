"""The hooks that feed `tested_with` during a run (#925, #967). conftest registers this module;
the pytester tests load it with `-p`, so both run the same code."""

import pytest
import tested_with


def pytest_configure(config):
    tested_with.ROOT = config.rootpath


def pytest_deselected(items):
    tested_with.DESELECTED.update(i.nodeid for i in items if i.get_closest_marker("real_agent"))


def pytest_collectreport(report):
    tested_with.note_collect(report)


def pytest_collection_finish(session):
    tested_with.SELECTED.update(
        i.nodeid for i in session.items if i.get_closest_marker("real_agent")
    )
    candidates = [*tested_with.SELECTED, *tested_with.DESELECTED]
    unnamed = tested_with.nameless(candidates, tested_with.every_adapter()) if candidates else []
    if unnamed:
        session.shouldfail = (
            "real-agent tests that name no agent (put the agent in the name or the parameter "
            f"id): {', '.join(unnamed)}"
        )


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session):
    # A failed collection check starts no test, in the controller and in xdist workers.
    if session.shouldfail:
        raise session.Failed(session.shouldfail)


def pytest_runtest_logreport(report):
    if "real_agent" in report.keywords:
        tested_with.note(report)

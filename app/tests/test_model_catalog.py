"""The model catalog (#589): codex's `model/list`, the store row, `agent.models` and its
refresh rules, and `hage models`."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest
from conftest import FakeAdapter, call, running_daemon

from hage import models as models_module
from hage.agent_api import CatalogModel, ModelCatalog, OperationUnavailable
from hage.cli import RemoteError, _main
from hage.extensions.codex.adapter import CodexAdapter
from hage.paths import Paths

FAKE = Path(__file__).parent / "fake_codex.py"


def codex(tmp_path: Path) -> CodexAdapter:
    return CodexAdapter(home=str(tmp_path / "codex-home"), command=[sys.executable, str(FAKE)])


# -- codex: model/list --------------------------------------------------------------


async def test_codex_reports_each_models_efforts_and_the_catalog_default(tmp_path):
    catalog = await codex(tmp_path).model_catalog()
    assert catalog.source == "codex model/list"
    # Two pages: the fake answers `nextCursor` after the first model.
    assert catalog.models == (
        CatalogModel("gpt-6.1-sol", "GPT-6.1 Sol", True, ("low", "medium", "high"), "low"),
        CatalogModel("gpt-6-luna", "GPT-6 Luna", False, ("medium", "xhigh"), "medium"),
        CatalogModel("gpt-plain", "GPT Plain", False, None, "medium"),
    )
    assert catalog.efforts == ("low", "medium", "high", "xhigh")


async def test_codex_config_model_is_the_default_over_is_default(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text('model = "gpt-6-luna"\nmodel_reasoning_effort = "high"\n')
    monkeypatch.setenv("HAGE_CODEX_CONFIG", str(config))
    catalog = await codex(tmp_path).model_catalog()
    assert [m.id for m in catalog.models if m.default] == ["gpt-6-luna"]


async def test_a_codex_that_fails_model_list_raises_its_error(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_NO_MODELS", "1")
    try:
        await codex(tmp_path).model_catalog()
    except Exception as exc:  # noqa: BLE001
        assert "not logged in" in str(exc)
    else:
        raise AssertionError("no error")


def test_a_catalog_has_the_json_shape_of_agent_models():
    catalog = ModelCatalog(
        "codex model/list",
        (CatalogModel("a", "A", True, ("low",), "low"), CatalogModel("b", None)),
    )
    assert catalog.to_json() == {
        "source": "codex model/list",
        "efforts": ["low"],
        "models": [
            {"id": "a", "label": "A", "default": True, "efforts": ["low"], "defaultEffort": "low"},
            {"id": "b", "label": "b", "default": False, "efforts": None, "defaultEffort": None},
        ],
    }
    assert ModelCatalog.from_json(catalog.to_json()) == ModelCatalog(
        "codex model/list",
        (CatalogModel("a", "A", True, ("low",), "low"), CatalogModel("b", "b")),
    )


# -- the daemon: agent.models and its refresh rules -----------------------------------


class Catalogued(FakeAdapter):
    """An agent with a list hage can ask for. `gate`, when set, holds each call open."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0
        self.gate: asyncio.Event | None = None
        self.fail: str | None = None
        self.installed = True

    def probe(self) -> None:
        if not self.installed:
            raise OperationUnavailable("fake is not installed")

    async def model_catalog(self) -> ModelCatalog:
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.fail:
            raise OperationUnavailable(self.fail)
        return ModelCatalog(
            "fake list", (CatalogModel("m1", "M One", True, ("low", "high"), "low"),)
        )


async def settled(paths: Paths, agent: str = "fake") -> dict:
    for _ in range(500):
        reply = await call(paths, "agent.models", {"agent": agent})
        if not reply["refreshing"]:
            return reply
        await asyncio.sleep(0.01)
    raise AssertionError("the refresh never ended")


async def test_the_daemon_start_refreshes_and_agent_models_replies_with_the_catalog(paths):
    adapter = Catalogued()
    before = time.time()
    async with running_daemon(paths, adapter):
        reply = await settled(paths)
    assert adapter.calls == 1
    assert reply["agent"] == "fake"
    assert reply["source"] == "fake list"
    assert reply["refreshedAt"] >= before
    assert reply["lastError"] is None
    assert reply["efforts"] == ["low", "high"]
    assert reply["models"] == [
        {
            "id": "m1",
            "label": "M One",
            "default": True,
            "efforts": ["low", "high"],
            "defaultEffort": "low",
        }
    ]


async def test_the_catalog_outlives_a_daemon_restart(paths):
    adapter = Catalogued()
    async with running_daemon(paths, adapter):
        first = await settled(paths)
    adapter.fail = "offline"
    async with running_daemon(paths, adapter):
        again = await settled(paths)
    assert again["models"] == first["models"]
    assert again["refreshedAt"] == first["refreshedAt"]
    assert again["lastError"] == "offline"
    assert again["lastAttemptAt"] >= first["refreshedAt"]


async def test_a_reply_never_waits_for_a_refresh_and_a_second_request_joins_it(paths):
    adapter = Catalogued()
    adapter.gate = asyncio.Event()
    async with running_daemon(paths, adapter):
        empty = await call(paths, "agent.models", {"agent": "fake"})
        joined = await call(paths, "agent.models", {"agent": "fake", "refresh": True})
        adapter.gate.set()
        done = await settled(paths)
    assert (empty["refreshing"], empty["models"], empty["refreshedAt"]) == (True, [], None)
    assert empty["source"] is None and empty["efforts"] == []
    assert joined["refreshing"] is True
    assert adapter.calls == 1
    assert done["models"][0]["id"] == "m1"


async def test_refresh_true_asks_again_and_a_fresh_catalog_is_not_asked_again(paths):
    adapter = Catalogued()
    async with running_daemon(paths, adapter):
        await settled(paths)
        await call(paths, "agent.models", {"agent": "fake"})
        await settled(paths)
        assert adapter.calls == 1
        await call(paths, "agent.models", {"agent": "fake", "refresh": True})
        await settled(paths)
    assert adapter.calls == 2


async def test_a_catalog_older_than_a_day_is_refreshed_and_a_failure_waits_a_day(paths):
    adapter = Catalogued()
    async with running_daemon(paths, adapter) as daemon:
        await settled(paths)
        old = time.time() - 25 * 3600
        daemon.store.save_model_catalog("fake", {"source": "old", "models": []}, old)
        adapter.fail = "offline"
        stale = await call(paths, "agent.models", {"agent": "fake"})
        failed = await settled(paths)
        assert adapter.calls == 2
        await call(paths, "agent.models", {"agent": "fake"})
        await settled(paths)
    assert stale["refreshing"] is True
    assert (failed["source"], failed["refreshedAt"]) == ("old", old)
    assert failed["lastError"] == "offline"
    assert adapter.calls == 2


async def test_a_refresh_that_hangs_times_out(paths, monkeypatch):
    monkeypatch.setattr(models_module, "REFRESH_TIMEOUT", 0.05)
    adapter = Catalogued()
    adapter.gate = asyncio.Event()
    async with running_daemon(paths, adapter):
        reply = await settled(paths)
    assert "timed out" in reply["lastError"]
    assert reply["models"] == []


async def test_the_start_skips_an_agent_with_no_list_or_no_binary(paths):
    absent = Catalogued()
    absent.installed = False
    async with running_daemon(
        paths, FakeAdapter(), adapters={"fake": FakeAdapter(), "gone": absent}
    ):
        none = await call(paths, "agent.models", {"agent": "fake"})
        forced = await call(paths, "agent.models", {"agent": "fake", "refresh": True})
        assert absent.calls == 0
        # Asked for, a missing binary is a failed refresh like any other.
        await call(paths, "agent.models", {"agent": "gone"})
        gone = await settled(paths, "gone")
    assert none == {
        "agent": "fake",
        "source": None,
        "refreshedAt": None,
        "efforts": [],
        "models": [],
        "refreshing": False,
        "lastError": None,
        "lastAttemptAt": None,
    }
    assert forced["refreshing"] is False
    assert gone["lastError"] == "fake is not installed"


async def test_agent_models_refuses_an_unknown_agent(paths):
    async with running_daemon(paths, FakeAdapter()):
        with pytest.raises(RemoteError, match="no agent"):
            await call(paths, "agent.models", {"agent": "nobody"})


async def test_agent_list_says_which_agents_take_a_model(paths):
    async with running_daemon(paths, FakeAdapter()):
        listed = await call(paths, "agent.list")
    assert listed["agents"][0]["models"] is True


# -- hage models ----------------------------------------------------------------------


async def test_hage_models_prints_the_catalog_its_source_and_age(paths, tmp_path, capsys):
    async with running_daemon(paths, FakeAdapter(), adapters={"codex": codex(tmp_path)}):
        assert await _main(["--home", str(paths.home), "models", "codex"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("codex: 3 models from codex model/list, refreshed ")
    assert out[0].endswith(" ago")
    assert out[1:] == [
        "* gpt-6.1-sol  GPT-6.1 Sol  efforts: low medium high (default low)",
        "  gpt-6-luna   GPT-6 Luna   efforts: medium xhigh (default medium)",
        "  gpt-plain    GPT Plain    efforts: not known (default medium)",
        "* the default",
    ]


async def test_hage_models_says_the_last_error_and_an_empty_catalog(paths, capsys):
    adapter = Catalogued()
    adapter.fail = "offline"
    async with running_daemon(paths, adapter):
        assert await _main(["--home", str(paths.home), "models", "fake", "--refresh"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "fake: no models known yet"
    assert out[1].startswith("last refresh failed ")
    assert out[1].endswith(" ago: offline")

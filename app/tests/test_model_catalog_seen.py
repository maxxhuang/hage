"""A session hage drives over ACP fills its agent's model catalog (#591): the `configOptions`
of claude, omp and pi go to `hage.models.seen`, and the daemon merges them into the store."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from conftest import FakeAdapter, call
from test_adapter_extensions import daemon_with
from test_extension_load import write_ext

from hage.agent_api import CatalogModel, ModelCatalog, session_catalog
from hage.extensions.claude.adapter import ClaudeAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter
from hage.models import ModelCatalogs
from hage.paths import Paths

FAKE = Path(__file__).with_name("fake_claude_acp.py")

# What `fake_claude_acp.py --models` offers, as the catalog a `session/new` reply makes.
OFFERED = ModelCatalog(
    "session",
    (
        CatalogModel("default", "Default (Opus)", True, ("low", "medium", "high"), "medium"),
        CatalogModel("opus", "Opus"),
        CatalogModel("haiku", "Haiku"),
    ),
)


class Seen:
    """`hage.models.seen` as an adapter extension passes it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ModelCatalog]] = []

    def __call__(self, agent: str, catalog: ModelCatalog) -> None:
        self.calls.append((agent, catalog))

    @property
    def last(self) -> ModelCatalog:
        return self.calls[-1][1]

    async def until(self, count: int) -> None:
        async with asyncio.timeout(5):
            while len(self.calls) < count:
                await asyncio.sleep(0.02)


def _script(path: Path, body: str) -> str:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
    return str(path)


def claude(seen: Seen, *options: str) -> ClaudeAdapter:
    return ClaudeAdapter(command=sys.executable, args=(str(FAKE), "--models", *options), seen=seen)


def omp(seen: Seen, tmp_path: Path) -> OmpAdapter:
    command = _script(
        tmp_path / "omp", f'exec "{sys.executable}" "{FAKE}" --models --effort-id=thinking'
    )
    return OmpAdapter(command=command, seen=seen)


def pi(seen: Seen, tmp_path: Path) -> PiAdapter:
    command = _script(
        tmp_path / "pi-acp", f'exec "{sys.executable}" "{FAKE}" --models --effort-id=thought_level'
    )
    return PiAdapter(command=command, pi=_script(tmp_path / "pi", "echo 1.1.0"), seen=seen)


async def create(adapter, tmp_path: Path, config: dict[str, str] | None = None):
    return await adapter.create_session(
        cwd=str(tmp_path), mode="auto", on_update=lambda _e: None, config=config
    )


async def resume(adapter, tmp_path: Path, replay: bool = False):
    return await adapter.resume_session(
        agent_session_id="a1",
        cwd=str(tmp_path),
        mode="auto",
        config=None,
        on_update=lambda _e: None,
        replay=replay,
    )


# -- the adapters: what a driven session reports ----------------------------------------


async def test_a_new_claude_session_reports_the_agents_models_and_its_default(tmp_path):
    seen = Seen()
    session = await create(claude(seen), tmp_path)
    await session.stop()
    assert seen.calls == [("claude", OFFERED)]


async def test_a_config_claude_takes_reports_the_new_models_efforts_and_no_default(tmp_path):
    seen = Seen()
    session = await create(claude(seen), tmp_path, {"model": "opus"})
    await session.stop()
    assert seen.calls[0] == ("claude", OFFERED)
    assert seen.last == ModelCatalog(
        "session",
        (
            CatalogModel("default", "Default (Opus)"),
            CatalogModel("opus", "Opus", False, ("low", "medium", "high", "max")),
            CatalogModel("haiku", "Haiku"),
        ),
    )


@pytest.mark.parametrize("replay", [False, True], ids=["resume", "load"])
async def test_a_resumed_claude_session_never_sets_the_default(tmp_path, replay):
    seen = Seen()
    session = await resume(claude(seen), tmp_path, replay)
    await session.stop()
    assert [m.default for _, c in seen.calls for m in c.models] == [False] * 3
    assert seen.last.models[0].efforts == ("low", "medium", "high")


async def test_a_config_option_update_is_reported_with_no_default(tmp_path):
    seen = Seen()
    session = await create(claude(seen), tmp_path)
    try:
        await session.prompt("/model haiku")
        await seen.until(2)
    finally:
        await session.stop()
    # haiku has no effort axis: the agent sends no effort option.
    assert seen.last == ModelCatalog(
        "session",
        (
            CatalogModel("default", "Default (Opus)"),
            CatalogModel("opus", "Opus"),
            CatalogModel("haiku", "Haiku"),
        ),
    )


async def test_an_agent_with_no_config_options_reports_nothing(tmp_path):
    seen = Seen()
    adapter = ClaudeAdapter(command=sys.executable, args=(str(FAKE),), seen=seen)
    session = await create(adapter, tmp_path, {"model": "opus"})
    await session.stop()
    assert seen.calls == []


async def test_a_failing_seen_never_fails_the_session(tmp_path):
    def broken(agent: str, catalog: ModelCatalog) -> None:
        raise RuntimeError("the daemon has stopped")

    adapter = ClaudeAdapter(command=sys.executable, args=(str(FAKE), "--models"), seen=broken)
    session = await create(adapter, tmp_path, {"model": "opus"})
    await session.stop()


@pytest.mark.parametrize("make", [omp, pi], ids=["omp", "pi"])
async def test_omp_and_pi_report_their_models_and_effort_option(make, tmp_path):
    seen = Seen()
    adapter = make(seen, tmp_path)
    session = await create(adapter, tmp_path)
    try:
        assert seen.calls == [(adapter.agent_type, OFFERED)]
        await session.prompt("/model opus")
        await seen.until(2)
    finally:
        await session.stop()
    assert seen.last.models[1] == CatalogModel(
        "opus", "Opus", False, ("low", "medium", "high", "max")
    )
    assert not any(m.default for m in seen.last.models)


@pytest.mark.parametrize("make", [omp, pi], ids=["omp", "pi"])
async def test_an_omp_or_pi_resume_never_sets_the_default(make, tmp_path):
    seen = Seen()
    session = await resume(make(seen, tmp_path), tmp_path)
    await session.stop()
    assert seen.calls and not any(m.default for _, c in seen.calls for m in c.models)


# -- the reported model of a driven session (#598) ---------------------------------------


def reports(frames: list[dict]) -> list[tuple[str, str | None]]:
    return [
        (f["update"]["model"], f["update"]["effort"])
        for f in frames
        if f["update"]["sessionUpdate"] == "reported_model"
    ]


async def test_a_claude_session_reports_its_model_at_start_and_after_a_change(tmp_path):
    frames: list[dict] = []
    session = await claude(Seen()).create_session(
        cwd=str(tmp_path), mode="auto", on_update=frames.append, config={"model": "opus"}
    )
    try:
        assert reports(frames) == [("default", "medium"), ("opus", "medium")]
        await session.set_config_option("effort", "max")
        assert reports(frames)[-1] == ("opus", "max")
        await session.prompt("/model haiku")
        async with asyncio.timeout(5):
            while reports(frames)[-1] != ("haiku", None):
                await asyncio.sleep(0.02)
    finally:
        await session.stop()


@pytest.mark.parametrize("make", [omp, pi], ids=["omp", "pi"])
async def test_omp_and_pi_report_their_model_and_effort(make, tmp_path):
    frames: list[dict] = []
    session = await make(Seen(), tmp_path).create_session(
        cwd=str(tmp_path), mode="auto", on_update=frames.append
    )
    try:
        assert reports(frames) == [("default", "medium")]
        await session.prompt("/model opus")
        async with asyncio.timeout(5):
            while reports(frames)[-1] != ("opus", "medium"):
                await asyncio.sleep(0.02)
    finally:
        await session.stop()


@pytest.mark.parametrize("replay", [False, True], ids=["resume", "load"])
async def test_a_resumed_claude_session_reports_its_model(tmp_path, replay):
    frames: list[dict] = []
    session = await claude(Seen()).resume_session(
        agent_session_id="a1",
        cwd=str(tmp_path),
        mode="auto",
        config=None,
        on_update=frames.append,
        replay=replay,
    )
    await session.stop()
    assert reports(frames) == [("default", "medium")]


def test_a_pane_session_never_feeds_the_catalog(tmp_path):
    seen = Seen()
    claude(seen).pane_start(mode="auto", prompt="hi", config={"model": "opus"})
    omp(seen, tmp_path).pane_start(mode="auto", prompt=None, config={"model": "opus"})
    assert seen.calls == []


# -- the daemon: the merge into the stored catalog --------------------------------------


def catalogs(store) -> ModelCatalogs:
    return ModelCatalogs(store, {"claude": FakeAdapter()})


def stored(store, agent: str = "claude") -> ModelCatalog:
    return ModelCatalog.from_json(store.model_catalog(agent)["catalog"])


def test_claudes_un_pin_effort_row_is_no_effort():
    """claude's effort option starts with `default`, which un-pins the effort; the picker
    offers "Agent default" for it."""
    options = [
        {
            "id": "model",
            "category": "model",
            "currentValue": "opus",
            "options": [{"value": "opus", "name": "Opus"}],
        },
        {
            "id": "effort",
            "category": "thought_level",
            "currentValue": "default",
            "options": [{"value": v, "name": v} for v in ("default", "low", "high")],
        },
    ]
    assert session_catalog(options, default=True) == ModelCatalog(
        "session", (CatalogModel("opus", "Opus", True, ("low", "high")),)
    )


def test_the_model_option_replaces_the_list_and_the_source(store):
    store.save_model_catalog(
        "claude",
        ModelCatalog("a list", (CatalogModel("old", None, True, ("low",), "low"),)).to_json(),
        1.0,
    )
    catalogs(store).seen("claude", OFFERED)
    assert stored(store) == OFFERED
    assert store.model_catalog("claude")["refreshedAt"] > 1.0


def test_a_report_with_no_default_keeps_the_default_and_the_other_models_efforts(store):
    models = catalogs(store)
    models.seen("claude", OFFERED)
    models.seen(
        "claude",
        ModelCatalog(
            "session",
            (
                CatalogModel("default", "Default (Opus)"),
                CatalogModel("opus", "Opus", False, ("low", "max")),
                CatalogModel("sonnet", "Sonnet"),
            ),
        ),
    )
    assert stored(store) == ModelCatalog(
        "session",
        (
            CatalogModel("default", "Default (Opus)", True, ("low", "medium", "high"), "medium"),
            CatalogModel("opus", "Opus", False, ("low", "max")),
            CatalogModel("sonnet", "Sonnet"),
        ),
    )


def test_a_new_default_moves_the_default(store):
    models = catalogs(store)
    models.seen("claude", OFFERED)
    models.seen(
        "claude",
        ModelCatalog(
            "session",
            (CatalogModel("default", "Default (Opus)"), CatalogModel("opus", "Opus", True)),
        ),
    )
    assert [m.id for m in stored(store).models if m.default] == ["opus"]
    # The old default keeps what the agent told of it.
    assert stored(store).models[0].default_effort == "medium"


# -- hage.models.seen: the host call --------------------------------------------------


SEER = (
    "from conftest import FakeAdapter\n"
    "from hage.agent_api import CatalogModel, ModelCatalog\n"
    "class Seer(FakeAdapter):\n"
    "    agent_type = 'seer'\n"
    "def register(hage):\n"
    "    hage.agents.register(Seer(), order=5)\n"
    "    catalog = ModelCatalog('session', (CatalogModel('m1'),))\n"
    "    hage.rpc('own', lambda p, c: hage.models.seen('seer', catalog))\n"
    "    hage.rpc('other', lambda p, c: hage.models.seen('fake', catalog))\n"
)


async def test_hage_models_seen_writes_its_own_agents_catalog_only(paths: Paths, tmp_path: Path):
    builtins = tmp_path / "builtins"
    write_ext(builtins, "seer", api=72, agents=["seer"], daemon=SEER)
    async with daemon_with(paths, builtins):
        await call(paths, "ext.seer.own")
        reply = await call(paths, "agent.models", {"agent": "seer"})
        with pytest.raises(Exception, match="not in the agents"):
            await call(paths, "ext.seer.other")
        assert (await call(paths, "agent.models", {"agent": "fake"}))["models"] == []
    assert reply["source"] == "session"
    assert [m["id"] for m in reply["models"]] == ["m1"]

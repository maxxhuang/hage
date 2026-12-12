"""The model catalogs of omp, pi and agy (#590): each from its own CLI list, read here from
recorded output (`fixtures/models/`, omp 18.20.3, pi 1.1.0, agy 1.5.9)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from hage.agent_api import CatalogModel, OperationUnavailable
from hage.extensions.agy.adapter import AgyAdapter
from hage.extensions.omp.adapter import OmpAdapter
from hage.extensions.pi.adapter import PiAdapter

RECORDED = Path(__file__).parent / "fixtures" / "models"
PI_EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")


def script(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


def omp(tmp_path: Path, roles: dict | None, thinking: str | None = "auto") -> OmpAdapter:
    def config(key: str, value: object) -> str:
        if value is None:
            return f"  {key}) echo 'Unknown setting: {key}' >&2; exit 1 ;;\n"
        reply = json.dumps({"key": key, "value": value, "type": "record", "description": ""})
        return f"  {key}) echo '{reply}' ;;\n"

    body = (
        f'if [ "$1 $2" = "models --json" ]; then cat "{RECORDED / "omp-models.json"}"; exit 0; fi\n'
        'case "$3" in\n'
        + config("modelRoles", roles)
        + config("defaultThinkingLevel", thinking)
        + "esac\n"
    )
    return OmpAdapter(command=script(tmp_path, "omp", body))


def pi(
    tmp_path: Path, settings: dict | None, monkeypatch, listed: str = "pi-list-models.txt"
) -> PiAdapter:
    agent_dir = tmp_path / "pi-agent"
    agent_dir.mkdir()
    if settings is not None:
        (agent_dir / "settings.json").write_text(json.dumps(settings))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(agent_dir))
    body = f'[ "$1" = "--list-models" ] && cat "{RECORDED / listed}"\n'
    return PiAdapter(command="pi-acp", pi=script(tmp_path, "pi", body))


def agy(tmp_path: Path, settings: dict | None) -> AgyAdapter:
    home = tmp_path / "agy-home"
    home.mkdir()
    if settings is not None:
        (home / "settings.json").write_text(json.dumps(settings))
    body = (
        'echo "Fetching available models..." >&2\n'
        f'[ "$1" = "models" ] && cat "{RECORDED / "agy-models.txt"}"\n'
    )
    return AgyAdapter(home=str(home), command=[script(tmp_path, "agy", body)])


# -- omp: `omp models --json` -----------------------------------------------------------


async def test_omp_lists_each_models_thinking_list_and_the_default_role(tmp_path):
    catalog = await omp(tmp_path, {"default": "openai-codex/gpt-6.1-terra:high"}).model_catalog()
    efforts = ("low", "medium", "high", "xhigh", "max")
    assert catalog.source == "omp models --json"
    # `auto` is not one of a model's efforts: no default effort comes from it.
    assert catalog.models == (
        CatalogModel("apple/on-device", "Apple AFM 3 Core Advanced", False, None, None),
        CatalogModel("openai-codex/gpt-6-sol", "GPT-6 Sol", False, efforts, None),
        CatalogModel("openai-codex/gpt-6.1-terra", "GPT-6.1 Terra", True, efforts, "high"),
    )
    assert catalog.efforts == efforts


async def test_omp_default_thinking_level_is_each_models_default_effort(tmp_path):
    catalog = await omp(
        tmp_path, {"default": "openai-codex/gpt-6-sol"}, thinking="medium"
    ).model_catalog()
    assert [(m.id, m.default, m.default_effort) for m in catalog.models] == [
        ("apple/on-device", False, None),
        ("openai-codex/gpt-6-sol", True, "medium"),
        ("openai-codex/gpt-6.1-terra", False, "medium"),
    ]


async def test_omp_with_no_default_role_marks_no_model(tmp_path):
    catalog = await omp(tmp_path, None, thinking=None).model_catalog()
    assert [m.id for m in catalog.models if m.default] == []
    assert len(catalog.models) == 3


async def test_an_omp_that_fails_its_list_raises_its_error(tmp_path):
    adapter = OmpAdapter(command=script(tmp_path, "omp", "echo 'no credentials' >&2; exit 3\n"))
    with pytest.raises(OperationUnavailable, match="no credentials"):
        await adapter.model_catalog()


# -- pi: `pi --list-models` -------------------------------------------------------------


async def test_pi_offers_off_to_max_where_thinking_says_yes_and_off_where_no(tmp_path, monkeypatch):
    settings = {
        "defaultProvider": "openai-codex",
        "defaultModel": "gpt-6-luna",
        "defaultThinkingLevel": "high",
    }
    catalog = await pi(tmp_path, settings, monkeypatch).model_catalog()
    assert catalog.source == "pi --list-models"
    assert [(m.id, m.default, m.efforts, m.default_effort) for m in catalog.models] == [
        ("openai/gpt-4", False, ("off",), None),
        ("openai/gpt-5.3-chat-latest", False, ("off",), None),
        ("openai/gpt-5.3-codex-spark", False, PI_EFFORTS, "high"),
        ("openai/gpt-6-luna", False, PI_EFFORTS, "high"),
        ("openai/gpt-6.1-sol", False, PI_EFFORTS, "high"),
        ("openai-codex/gpt-5.3-codex-spark", False, PI_EFFORTS, "high"),
        ("openai-codex/gpt-6-luna", True, PI_EFFORTS, "high"),
        ("openai-codex/gpt-6.1-sol", False, PI_EFFORTS, "high"),
    ]
    assert catalog.efforts == PI_EFFORTS


async def test_pi_with_no_settings_marks_no_default(tmp_path, monkeypatch):
    catalog = await pi(tmp_path, None, monkeypatch).model_catalog()
    assert [m for m in catalog.models if m.default or m.default_effort] == []
    assert len(catalog.models) == 8


async def test_a_signed_out_pi_says_why_it_lists_no_model(tmp_path, monkeypatch):
    adapter = pi(tmp_path, None, monkeypatch, "pi-list-models-signed-out.txt")
    with pytest.raises(OperationUnavailable, match="No models available. Use /login"):
        await adapter.model_catalog()


# -- agy: `agy models` ------------------------------------------------------------------


async def test_agy_lists_each_suffixed_id_with_no_effort_axis(tmp_path):
    catalog = await agy(tmp_path, {"model": "Gemini 4 Carbon (High)"}).model_catalog()
    assert catalog.source == "agy models"
    assert catalog.models == (
        CatalogModel("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
        CatalogModel("gemini-4-carbon-high", "Gemini 4 Carbon (High)", True),
        CatalogModel("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
        CatalogModel("gemini-3.1-pro-low", "Gemini 3.1 Pro (Low)"),
        CatalogModel("gemini-3.1-pro-high", "Gemini 3.1 Pro (High)"),
    )
    assert catalog.to_json()["efforts"] == []


async def test_agy_with_no_settings_marks_no_default(tmp_path):
    catalog = await agy(tmp_path, None).model_catalog()
    assert [m.id for m in catalog.models if m.default] == []


async def test_an_agy_that_times_out_says_so(tmp_path):
    body = 'echo "Error: timed out waiting for available models" >&2; exit 1\n'
    adapter = AgyAdapter(home=str(tmp_path), command=[script(tmp_path, "agy", body)])
    with pytest.raises(OperationUnavailable, match="timed out waiting for available models"):
        await adapter.model_catalog()


# -- the list process ends with the daemon's timeout ------------------------------------


async def test_a_list_cut_by_the_timeout_leaves_no_process(tmp_path):
    pid_file = tmp_path / "pid"
    adapter = AgyAdapter(
        home=str(tmp_path),
        command=[script(tmp_path, "agy", f'echo $$ > "{pid_file}"\nexec sleep 30\n')],
    )
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(1):
            await adapter.model_catalog()
    assert time.monotonic() - started < 5
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


# -- the real CLIs: their output still parses -------------------------------------------


@pytest.mark.real_agent
@pytest.mark.parametrize("make", [OmpAdapter, PiAdapter, AgyAdapter], ids=["omp", "pi", "agy"])
async def test_a_real_agents_list_gives_a_catalog(make):
    adapter = make()
    try:
        adapter.probe()
    except OperationUnavailable as exc:
        pytest.skip(str(exc))
    async with asyncio.timeout(30):
        catalog = await adapter.model_catalog()
    assert catalog.models
    assert all(m.id and " " not in m.id for m in catalog.models)
    assert sum(m.default for m in catalog.models) <= 1

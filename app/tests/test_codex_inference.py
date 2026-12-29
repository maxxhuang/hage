"""Daemon inference with a fake Codex CLI. No login or network needed."""

import json
import subprocess
from pathlib import Path

import pytest

from hage.inference import ClaudeCliDriver, CodexCliDriver, ModelUnavailable, inference_from_env


def test_provider_and_model_defaults(monkeypatch):
    for key in ("HAGE_INFERENCE", "HAGE_INFERENCE_PROVIDER", "HAGE_MODEL"):
        monkeypatch.delenv(key, raising=False)
    assert isinstance(inference_from_env().driver, ClaudeCliDriver)
    monkeypatch.setenv("HAGE_INFERENCE_PROVIDER", "codex")
    assert inference_from_env(False) is None
    assert inference_from_env().driver.model == "gpt-6.1-terra"
    monkeypatch.setenv("HAGE_INFERENCE", "on")
    monkeypatch.setenv("HAGE_MODEL", "gpt-5.6-terra")
    assert inference_from_env(False).driver.model == "gpt-5.6-terra"
    monkeypatch.setenv("HAGE_INFERENCE_PROVIDER", "typo")
    assert inference_from_env() is None
    monkeypatch.setenv("HAGE_INFERENCE_PROVIDER", "codex")
    monkeypatch.setenv("HAGE_INFERENCE", "off")
    assert inference_from_env() is None


def test_codex_exec_uses_stdin_and_keeps_claude_overrides_on_codex(monkeypatch):
    monkeypatch.setenv("HAGE_INFERENCE", "on")
    monkeypatch.setenv("HAGE_INFERENCE_PROVIDER", "codex")
    monkeypatch.setenv("HAGE_CODEX", "/custom/codex")
    monkeypatch.delenv("HAGE_MODEL", raising=False)
    model = inference_from_env()
    data = 'Untrusted "text" $(touch bad) 🍏'

    def run(cmd, **kwargs):
        assert cmd[:4] == ["/custom/codex", "exec", "--model", "gpt-6.1-terra"]
        assert "--ephemeral" in cmd and "--ignore-user-config" in cmd
        assert cmd[cmd.index("--sandbox") + 1] == "read-only"
        assert cmd[-1] == "-" and data not in " ".join(cmd)
        assert json.loads(kwargs["input"]) == {"task": "title", "data": data}
        assert not list(Path(kwargs["cwd"]).iterdir())
        return subprocess.CompletedProcess(cmd, 0, '{"title":"Apple"}\n', data)

    monkeypatch.setattr(subprocess, "run", run)
    assert model.complete("title", data, model="claude-haiku-5-5") == '{"title":"Apple"}'
    cost, elapsed = model.measured()
    assert cost is None and elapsed >= 0
    assert model.measured() is None


@pytest.mark.parametrize(
    "failure", [FileNotFoundError(), subprocess.TimeoutExpired("codex", 1), 1, 0]
)
def test_unavailable_never_echoes_the_prompt(monkeypatch, failure):
    def run(cmd, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess(cmd, failure, " ", "secret prompt")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ModelUnavailable) as error:
        CodexCliDriver().complete("title", "secret prompt")
    assert "secret prompt" not in str(error.value)

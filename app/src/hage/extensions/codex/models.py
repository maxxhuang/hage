"""codex's model catalog: app-server `model/list` (codex 0.169.0, no thread and no login
needed). Each model has its own efforts; the default is `config.toml` `model`, else the
model codex marks `isDefault`."""

from __future__ import annotations

import tomllib
from typing import Any

from hage.agent_api import CatalogModel, ModelCatalog

from . import hook as codex_hook

SOURCE = "codex model/list"


def configured_model() -> str | None:
    try:
        model = tomllib.loads(codex_hook.config_path().read_text()).get("model")
    except OSError, tomllib.TOMLDecodeError:
        return None
    return model if isinstance(model, str) and model else None


def catalog(listed: list[dict[str, Any]], configured: str | None) -> ModelCatalog:
    ids = [str(m.get("id") or m.get("model")) for m in listed]
    # A configured model that codex does not list is still codex's default: none is marked.
    default = configured or next(
        (i for i, m in zip(ids, listed, strict=True) if m.get("isDefault")), None
    )
    models = []
    for model_id, model in zip(ids, listed, strict=True):
        efforts = [
            e["reasoningEffort"]
            for e in model.get("supportedReasoningEfforts") or []
            if isinstance(e, dict) and e.get("reasoningEffort")
        ]
        models.append(
            CatalogModel(
                model_id,
                model.get("displayName") or None,
                model_id == default,
                tuple(efforts) or None,
                model.get("defaultReasoningEffort") or None,
            )
        )
    return ModelCatalog(SOURCE, tuple(models))

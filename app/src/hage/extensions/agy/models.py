"""agy's model catalog: `agy models` (agy 1.5, from the server, one `<id>\t<label>` line per
model). Each id carries its effort (`gemini-4-argon-high`), so a model has no effort axis.
The default is `settings.json` `model`, which names a label."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hage.agent_api import CatalogModel, ModelCatalog, list_output

SOURCE = "agy models"


async def catalog(command: list[str], home: str) -> ModelCatalog:
    listed = await list_output([*command, "models"])
    default = _settings(home).get("model")
    models = []
    for line in listed.splitlines():
        model_id, tab, label = line.partition("\t")
        model_id, label = model_id.strip(), label.strip()
        if tab and model_id:
            models.append(CatalogModel(model_id, label or None, default in (model_id, label)))
    return ModelCatalog(SOURCE, tuple(models))


def _settings(home: str) -> dict[str, Any]:
    try:
        settings = json.loads(Path(home, "settings.json").read_text())
    except OSError, ValueError:
        return {}
    return settings if isinstance(settings, dict) else {}

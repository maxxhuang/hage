"""pi's model catalog: `pi --list-models` (pi 1.1, a text table; pi refreshes its catalog by
its own rules). A model whose `thinking` column says yes takes every pi effort, else `off`
only. The defaults are `settings.json` `defaultProvider`/`defaultModel` and
`defaultThinkingLevel`."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from hage.agent_api import CatalogModel, ModelCatalog, OperationUnavailable, list_output

SOURCE = "pi --list-models"
EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
AGENT_DIR = "~/.pi/agent"


async def catalog(pi: str) -> ModelCatalog:
    table = (await list_output([pi, "--list-models"])).splitlines()
    if not table or table[0].split()[:2] != ["provider", "model"]:
        # A signed-out pi exits 0 with a message in place of the table.
        said = next((line.strip() for line in table if line.strip()), "no output")
        raise OperationUnavailable(f"pi --list-models: {said}")
    settings = _settings()
    provider, model = settings.get("defaultProvider"), settings.get("defaultModel")
    default = f"{provider}/{model}" if provider and model else None
    effort = settings.get("defaultThinkingLevel")
    models = []
    for row in table[1:]:
        cells = row.split()
        if len(cells) < 5:
            continue
        model_id = f"{cells[0]}/{cells[1]}"
        efforts = EFFORTS if cells[4] == "yes" else ("off",)
        models.append(
            CatalogModel(
                model_id,
                None,
                model_id == default,
                efforts,
                effort if effort in efforts and effort != "off" else None,
            )
        )
    return ModelCatalog(SOURCE, tuple(models))


def _settings() -> dict[str, Any]:
    agent_dir = os.environ.get("PI_CODING_AGENT_DIR") or os.path.expanduser(AGENT_DIR)
    try:
        settings = json.loads((Path(agent_dir) / "settings.json").read_text())
    except OSError, ValueError:
        return {}
    return settings if isinstance(settings, dict) else {}

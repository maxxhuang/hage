"""omp's model catalog: `omp models --json` (omp 18.20, from omp's own 24-hour catalog cache),
each model's `thinking` list as its efforts. The default model is the `modelRoles.default`
setting, whose `:level` suffix is that model's default effort; `defaultThinkingLevel` is the
default effort of every other model that offers it (`auto` is not an effort)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from hage.agent_api import CatalogModel, ModelCatalog, OperationUnavailable, list_output

SOURCE = "omp models --json"


async def catalog(command: str) -> ModelCatalog:
    listed, roles, thinking = await asyncio.gather(
        list_output([command, "models", "--json"]),
        _setting(command, "modelRoles"),
        _setting(command, "defaultThinkingLevel"),
    )
    try:
        models = json.loads(listed)["models"]
    except (ValueError, KeyError, TypeError) as exc:
        raise OperationUnavailable(f"omp models --json: not the expected JSON ({exc})") from exc
    role = roles.get("default") if isinstance(roles, dict) else None
    default, _, role_effort = role.partition(":") if isinstance(role, str) else ("", "", "")
    return ModelCatalog(SOURCE, tuple(_model(m, default, role_effort, thinking) for m in models))


def _model(model: dict[str, Any], default: str, role_effort: str, thinking: Any) -> CatalogModel:
    model_id = str(model.get("selector") or f"{model.get('provider')}/{model.get('id')}")
    efforts = tuple(e for e in model.get("thinking") or () if isinstance(e, str)) or None
    is_default = model_id == default
    wanted = role_effort if is_default and role_effort else thinking
    return CatalogModel(
        model_id,
        model.get("name") or None,
        is_default,
        efforts,
        wanted if efforts and wanted in efforts else None,
    )


async def _setting(command: str, key: str) -> Any:
    """A setting's value, or None when omp does not say."""
    try:
        return json.loads(await list_output([command, "config", "get", key, "--json"]))["value"]
    except OperationUnavailable, ValueError, KeyError, TypeError:
        return None

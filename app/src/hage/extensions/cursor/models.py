"""cursor-agent's model catalog: `cursor-agent --list-models` (cursor-agent 2026.11.22, a list of
`<id> - <label>` lines after a heading). The default is the line whose label says `(default)`.
Efforts are not in this list: the ACP reply names a model's effort option (see `session.py`).
"""

from __future__ import annotations

import asyncio
import os
import re

from hage.agent_api import CatalogModel, ModelCatalog, OperationUnavailable

SOURCE = "cursor-agent --list-models"
LINE = re.compile(r"^(\S+) - (.+)$")
DEFAULT_LABEL = "(default)"


def parse(listed: str) -> ModelCatalog:
    models = []
    for line in listed.splitlines():
        found = LINE.match(line.strip())
        if found is None:
            continue
        model_id, label = found.group(1), found.group(2).strip()
        models.append(CatalogModel(model_id, label, label.endswith(DEFAULT_LABEL)))
    return ModelCatalog(SOURCE, tuple(models))


async def catalog(command: str, config_dir: str) -> ModelCatalog:
    """Run with hage's own config folder, as the sessions hage starts are (`session.py`)."""
    env = {**os.environ, "CURSOR_CONFIG_DIR": config_dir}
    try:
        proc = await asyncio.create_subprocess_exec(
            command,
            "--list-models",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        raise OperationUnavailable(f"{command}: {exc.strerror or exc}") from exc
    out, err = await proc.communicate()
    if proc.returncode != 0:
        said = [line.strip() for line in err.decode(errors="replace").splitlines() if line.strip()]
        raise OperationUnavailable(
            f"{command} --list-models exited {proc.returncode}" + (f": {said[-1]}" if said else "")
        )
    return parse(out.decode(errors="replace"))

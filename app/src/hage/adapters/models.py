"""The model catalog (`GLOSSARY.md`): the models, and the efforts of each, that an agent last
reported. hage never writes one itself (ADR 0007)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .base import OperationUnavailable
from .transcripts import lines_backwards

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CatalogModel:
    """One model. `efforts` is `None` when not known, or when the model has no effort axis.
    `default` only as the agent reports it."""

    id: str
    label: str | None = None
    default: bool = False
    efforts: tuple[str, ...] | None = None
    default_effort: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label or self.id,
            "default": self.default,
            "efforts": list(self.efforts) if self.efforts is not None else None,
            "defaultEffort": self.default_effort,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CatalogModel:
        efforts = data.get("efforts")
        return cls(
            str(data["id"]),
            data.get("label"),
            bool(data.get("default")),
            tuple(efforts) if efforts is not None else None,
            data.get("defaultEffort"),
        )


@dataclass(frozen=True)
class ModelCatalog:
    """What `AgentAdapter.model_catalog()` returns. `source` says where it came from, in
    words a person reads ("codex model/list")."""

    source: str
    models: tuple[CatalogModel, ...] = ()

    @property
    def efforts(self) -> tuple[str, ...]:
        """The union of every model's efforts, first seen first: what a picker offers for a
        model whose own efforts are not known."""
        seen: dict[str, None] = {}
        for model in self.models:
            seen.update(dict.fromkeys(model.efforts or ()))
        return tuple(seen)

    def default_of(self, key: str, config: Mapping[str, str]) -> str | None:
        """The agent's default `key` (`model` or `effort`): the default model, or the default
        effort of the stated model (else of the default model)."""
        default = next((m for m in self.models if m.default), None)
        if key == "model":
            return default.id if default else None
        model = config.get("model")
        found = next((m for m in self.models if m.id == model), None) if model else default
        return found.default_effort if found else None

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "efforts": list(self.efforts),
            "models": [m.to_json() for m in self.models],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ModelCatalog:
        return cls(
            str(data["source"]), tuple(CatalogModel.from_json(m) for m in data.get("models") or ())
        )


async def list_output(argv: Sequence[str]) -> str:
    """The stdout of an agent's list command (`omp models --json`). A failed run raises
    `OperationUnavailable` with the last line the command wrote to stderr; a cancel (the
    daemon's timeout) kills the process."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise OperationUnavailable(f"{argv[0]}: {exc.strerror or exc}") from exc
    try:
        out, err = await proc.communicate()
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode != 0:
        said = [line.strip() for line in err.decode(errors="replace").splitlines() if line.strip()]
        raise OperationUnavailable(
            f"{' '.join([os.path.basename(argv[0]), *argv[1:]])} exited {proc.returncode}"
            + (f": {said[-1]}" if said else "")
        )
    return out.decode(errors="replace")


@dataclass(frozen=True)
class ReportedModel:
    """The **reported model** (`GLOSSARY.md`): what the agent says one session runs. `effort`
    is None when the agent reports none. `model` is None only from a record reader
    (`reported_model`) for a record that names the effort alone."""

    model: str | None
    effort: str | None = None


# The update a session sends on its `on_update` sink to report its model. The daemon keeps it
# on the session row; it is not journaled and reaches no watcher.
REPORTED_MODEL = "reported_model"


def reported_update(reported: ReportedModel) -> dict[str, Any]:
    return {"sessionUpdate": REPORTED_MODEL, "model": reported.model, "effort": reported.effort}


def reported_in(options: Iterable[Any] | None, effort_key: str = "effort") -> ReportedModel | None:
    """The `currentValue` of the model and effort options of ACP `configOptions`. claude's
    effort `default` (un-pinned) is no effort known."""
    found = [o if isinstance(o, dict) else _dumped(o) for o in options or ()]
    model = _option(found, "model", "model")
    if model is None or not model.get("currentValue"):
        return None
    effort = _option(found, "thought_level", effort_key)
    value = effort.get("currentValue") if effort else None
    return ReportedModel(
        str(model["currentValue"]), str(value) if value and value != "default" else None
    )


def json_records_backwards(path: str) -> Iterator[dict[str, Any]]:
    """The records of a JSONL file from its end; a line that is not a JSON object is skipped."""
    for line in lines_backwards(path):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def newest_reported(
    path: str, reader: Callable[[dict[str, Any]], ReportedModel | None]
) -> ReportedModel | None:
    """A pane or foreign session's reported model, from the end of its JSONL file: the newest
    record that names a model, and the newest that names an effort."""
    return newest_reported_in(json_records_backwards(path), reader)


def newest_reported_in(
    records: Iterable[dict[str, Any]], reader: Callable[[dict[str, Any]], ReportedModel | None]
) -> ReportedModel | None:
    """`newest_reported` over records given newest first, for a store that is no JSONL file."""
    model = effort = None
    for record in records:
        found = reader(record)
        if found is None:
            continue
        model, effort = model or found.model, effort or found.effort
        if model and effort:
            break
    return ReportedModel(model, effort) if model else None


# `hage.models.seen(agent, catalog)`, as an adapter extension hands it to its adapter.
ModelsSeen = Callable[[str, ModelCatalog], None]


# claude's first effort row: it un-pins the effort, and is no effort itself.
UNPIN = "default"


def session_catalog(
    options: Iterable[Any] | None, effort_key: str = "effort", *, default: bool = False
) -> ModelCatalog | None:
    """The catalog in a session's ACP `configOptions`, or None with no `model` option. Only
    the current model gets efforts: the effort option lists that model's. `default` marks
    the current model and its effort as the agent's defaults (a `session/new` reply that
    came before hage stated any config)."""
    found = [o if isinstance(o, dict) else _dumped(o) for o in options or ()]
    model = _option(found, "model", "model")
    if model is None:
        return None
    effort = _option(found, "thought_level", effort_key)
    current = model.get("currentValue")
    efforts = (
        tuple(str(o["value"]) for o in _choices(effort) if o["value"] != UNPIN) if effort else None
    )
    current_effort = effort.get("currentValue") if effort else None
    return ModelCatalog(
        "session",
        tuple(
            CatalogModel(
                str(o["value"]),
                o.get("name"),
                default and o["value"] == current,
                efforts if o["value"] == current else None,
                current_effort
                if current_effort != UNPIN and default and o["value"] == current
                else None,
            )
            for o in _choices(model)
        ),
    )


class SessionModels:
    """Feeds what a driven ACP session reports to `hage.models.seen`: the `configOptions`
    of each reply, and each `config_option_update`; and the session's reported model to its
    `on_update` sink. A pane or read-only session never comes here. A failure is logged,
    never raised: the session works on without its report."""

    def __init__(self, agent: str, seen: ModelsSeen | None, effort_key: str = "effort") -> None:
        self._agent = agent
        self._seen = seen
        self._effort_key = effort_key

    def reply(
        self,
        reply: Any,
        *,
        new: bool = False,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        """`new` only for a `session/new` reply that came before hage stated any config."""
        options = getattr(reply, "config_options", None)
        self._report(options, new)
        self._tell(options, on_update)

    def watch(
        self, on_update: Callable[[dict[str, Any]], None]
    ) -> Callable[[dict[str, Any]], None]:
        def sink(frame: dict[str, Any]) -> None:
            update = frame.get("update") or {}
            if update.get("sessionUpdate") == "config_option_update" and not frame.get("replay"):
                self._report(update.get("configOptions"), False)
                on_update(frame)
                self._tell(update.get("configOptions"), on_update)
                return
            on_update(frame)

        return sink

    def _report(self, options: Any, new: bool) -> None:
        if self._seen is None or not options:
            return
        try:
            catalog = session_catalog(options, self._effort_key, default=new)
            if catalog is not None:
                self._seen(self._agent, catalog)
        except Exception as exc:  # noqa: BLE001 - a catalog never fails a session
            log.warning("%s model catalog not reported: %s", self._agent, exc)

    def _tell(self, options: Any, on_update: Callable[[dict[str, Any]], None] | None) -> None:
        if on_update is None or not options:
            return
        try:
            reported = reported_in(options, self._effort_key)
        except Exception as exc:  # noqa: BLE001 - a report never fails a session
            log.warning("%s reported model not read: %s", self._agent, exc)
            return
        if reported is not None:
            on_update({"update": reported_update(reported)})


def _dumped(option: Any) -> dict[str, Any]:
    return option.model_dump(by_alias=True, exclude_none=True, mode="json")


def _option(options: list[dict[str, Any]], category: str, id_: str) -> dict[str, Any] | None:
    selects = [o for o in options if o.get("type", "select") == "select"]
    return next(
        (o for o in selects if o.get("category") == category),
        next((o for o in selects if o.get("id") == id_), None),
    )


def _choices(option: dict[str, Any]) -> list[dict[str, Any]]:
    """The values of a select option; a grouped option is flattened."""
    out: list[dict[str, Any]] = []
    for o in option.get("options") or ():
        out.extend((o.get("options") or ()) if "group" in o else (o,))
    return out

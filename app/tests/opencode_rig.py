"""A rig for the tests of OpenCode's control path (#1013): an adapter that drives
`fake_opencode_acp.py` over real stdio, and the log of what that process was sent and saw."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.session import OpencodeSession

FAKE = Path(__file__).with_name("fake_opencode_acp.py")
WAIT = 20.0


async def until(found: Callable[[], Any], what: str) -> Any:
    """Waits on an observable condition, never on a fixed time."""
    async with asyncio.timeout(WAIT):
        while not (value := found()):
            await asyncio.sleep(0.02)
    return value


@dataclass
class Rig:
    root: Path
    adapter: OpencodeAdapter
    frames: list[dict[str, Any]] = field(default_factory=list)
    sessions: list[OpencodeSession] = field(default_factory=list)

    @property
    def log(self) -> Path:
        return self.root / "acp.log"

    def entries(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e.get("method") == method]

    def fact(self, name: str) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e.get("fake") == name]

    def prompts(self) -> list[str]:
        return [
            "".join(b.get("text", "") for b in e["params"]["prompt"])
            for e in self.sent("session/prompt")
        ]

    def said(self) -> list[str]:
        return [
            f["update"]["content"]["text"]
            for f in self.frames
            if f["update"].get("sessionUpdate") == "agent_message_chunk"
        ]

    async def create(
        self,
        mode: str | None = "default",
        config: dict[str, str] | None = None,
        standing: str | None = None,
        gate: Callable[..., Any] | None = None,
        cwd: str | None = None,
    ) -> OpencodeSession:
        work = cwd or str(self.root / "work")
        os.makedirs(work, exist_ok=True)
        session = await self.adapter.create_session(
            cwd=work,
            mode=mode,
            on_update=self.frames.append,
            config=config,
            on_permission=gate,
            standing=standing,
            hage_session_id="hage-1",
        )
        self.sessions.append(session)
        return session


def make_rig(root: Path, *options: str) -> Rig:
    root.mkdir(parents=True, exist_ok=True)
    command = root / "opencode"
    flags = " ".join(f'"{o}"' for o in (f"--log={root / 'acp.log'}", f"--state={root / 'state'}"))
    extra = " ".join(f'"{o}"' for o in options)
    command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" {flags} {extra} "$@"\n')
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    adapter = OpencodeAdapter(store=str(root / "user" / "opencode.db"), command=str(command))
    adapter.hage_home = root / "hage"
    return Rig(root, adapter)

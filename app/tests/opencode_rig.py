"""An adapter that drives `fake_opencode_acp.py` over real stdio, and the log of what the fake
was sent and saw."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import stat
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hage.adapters.models import ModelsSeen
from hage.agent_api import process_table
from hage.extensions.opencode.adapter import OpencodeAdapter
from hage.extensions.opencode.session import OpencodeSession

FAKE = Path(__file__).with_name("fake_opencode_acp.py")
WAIT = 20.0


async def until(found: Callable[[], Any], what: str) -> Any:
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

    def running(self) -> list[int]:
        """The pids of this rig's fake acp processes that are still alive, by the pid each wrote
        into the log and its command line under this rig's folder."""
        started = {entry["pid"] for entry in self.fact("env")}
        return [
            proc.pid
            for proc in process_table()
            if proc.pid in started and str(self.root) in " ".join(proc.argv)
        ]

    def hold(self, *agent_session_ids: str) -> None:
        """Puts the sessions in hage's OpenCode store, as OpenCode would have written them."""
        store = self.adapter.home.store
        store.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(store)) as db:
            db.execute("create table if not exists session_v2 (id text primary key)")
            db.executemany(
                "insert or ignore into session_v2 values (?)", [(i,) for i in agent_session_ids]
            )
            db.commit()

    async def close(self) -> None:
        """Stops every session of the rig, and fails when a fake acp process outlives that."""
        for session in self.sessions:
            await session.stop()
        try:
            await until(lambda: not self.running(), "the fake acp processes to end")
        finally:
            for pid in self.running():
                os.kill(pid, signal.SIGKILL)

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


def make_rig(root: Path, *options: str, seen: ModelsSeen | None = None) -> Rig:
    root.mkdir(parents=True, exist_ok=True)
    command = root / "opencode"
    flags = " ".join(f'"{o}"' for o in (f"--log={root / 'acp.log'}", f"--state={root / 'state'}"))
    extra = " ".join(f'"{o}"' for o in options)
    command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" {flags} {extra} "$@"\n')
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    adapter = OpencodeAdapter(
        store=str(root / "user" / "opencode.db"), command=str(command), seen=seen
    )
    adapter.hage_home = root / "hage"
    return Rig(root, adapter)

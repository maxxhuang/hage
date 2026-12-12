"""claude's cross-session socket as a channel that only queues (ADR 0003).

hage sends only `priority: "later"` frames into claude's own queue; it never sends `hold`,
asserts no permission mode and reads no `.key` file. A plain delivery is silent: receipts come
only on claude's hold path, on hage's own socket in claude's socket folder, named by the
daemon's pid as claude requires.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hage.agent_api import Check, Fix, Found, Paths, is_default_home

REGISTRY = "~/.claude/sessions"
# Where the channel reads claude's registry, and so which sockets it can reach.
REGISTRY_ENV = "HAGE_CLAUDE_SESSIONS"
PEER_PROTOCOL = 1
# The versions measured live (#391). The feature changed about 30 times in 2.1.224 to 2.1.292.
VERSIONS = ((2, 1, 285), (2, 1, 316))
HELD = "held"
# Receipts that say the message is not in claude, and will not be.
FAILED = ("expired", "denied", "refused", "dropped")
SEND_TIMEOUT = 2.0
TAG = "cross-session-message"
CHECK = "claude-channel"

_VERSION = re.compile(r"\d+(?:\.\d+)+")


def versions_text() -> str:
    low, high = (".".join(map(str, v)) for v in VERSIONS)
    return f"{low} to {high}"


def in_range(version: Any) -> bool:
    found = _VERSION.search(version) if isinstance(version, str) else None
    release = tuple(int(n) for n in found.group(0).split(".")) if found else None
    return release is not None and VERSIONS[0] <= release <= VERSIONS[1]


def registry(home: Path) -> Path | None:
    """None in a home other than the default with no override: a test home never sends
    into the live machine's claude sessions."""
    if found := os.environ.get(REGISTRY_ENV):
        return Path(found)
    return Path(os.path.expanduser(REGISTRY)) if is_default_home(home) else None


def entry(folder: Path | None, pid: int) -> dict[str, Any] | None:
    """claude's registry file for the process, else None."""
    return _read_json(folder / f"{pid}.json") if folder else None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    return found if isinstance(found, dict) else None


def refusal(found: dict[str, Any] | None) -> str | None:
    """Why this claude process has no channel, else None."""
    if found is None:
        return "no registry file"
    if found.get("peerProtocol") != PEER_PROTOCOL:
        return f"unknown peer protocol {found.get('peerProtocol')!r}"
    if not in_range(found.get("version")):
        return f"claude {found.get('version')} is outside {versions_text()}"
    socket = found.get("messagingSocketPath")
    if not isinstance(socket, str) or not Path(socket).is_socket():
        return "no messaging socket"
    return None


def envelope(text: str) -> str:
    """The name shows as `Message from @hage`. A closing tag in the body is escaped, so the
    envelope stays whole."""
    body = text.replace(f"</{TAG}", f"<\\/{TAG}")
    return f'<{TAG} from-name="hage">\n{body}\n</{TAG}>'


def frame(text: str, msg_id: str, reply_to: str) -> bytes:
    return (
        json.dumps(
            {
                "type": "user",
                "message": {"role": "user", "content": envelope(text)},
                "from": f"uds:{reply_to}",
                "msg_id": msg_id,
                "msgV": 1,
                "uuid": str(uuid.uuid4()),
                "priority": "later",
            }
        )
        + "\n"
    ).encode()


def receipt(line: bytes) -> tuple[str, str] | None:
    """`(msg_id, status)` of a `peer_message_status` frame, else None."""
    try:
        found = json.loads(line)
    except ValueError:
        return None
    if (
        not isinstance(found, dict)
        or found.get("type") != "control"
        or found.get("action") != "peer_message_status"
    ):
        return None
    status, msg_id = found.get("status"), found.get("orig_msg_id")
    if status == "expired" and found.get("status_detail") == "refused":
        status = "refused"
    if not isinstance(msg_id, str) or status not in (HELD, "delivered", *FAILED):
        return None
    return msg_id, status


def from_this_daemon(record: dict[str, Any]) -> bool:
    """A transcript `user` record of a message this daemon sent: claude records the peer's
    verified pid, and the envelope's name (measured #391)."""
    origin = record.get("origin") if record.get("type") == "user" else None
    return (
        isinstance(origin, dict)
        and origin.get("kind") == "peer"
        and origin.get("name") == "hage"
        and origin.get("verifiedPeerPid") == os.getpid()
    )


# -- hage doctor ----------------------------------------------------------------------


def doctor_check() -> Check:
    """The running claude sessions have a usable socket. The version on PATH is the
    `claude` check, with this range; each send checks the version of its own process."""
    fix = Fix(
        f"run claude {versions_text()}, with no --bare or --restricted; set"
        f" {REGISTRY_ENV} in a test home",
        override=REGISTRY_ENV,
    )
    return Check(CHECK, "file", fix, _doctor)


def _doctor(paths: Paths) -> Found:
    folder = registry(paths.home)
    if folder is None:
        return Found(
            "not applicable",
            f"claude's registry ({REGISTRY_ENV})",
            reason=f"a test home reaches no claude session; set {REGISTRY_ENV}",
        )
    looked_for = f"messaging sockets of the claude sessions in {folder}"
    entries = [e for e in map(_read_json, sorted(folder.glob("*.json"))) if e]
    usable = sum(1 for e in entries if refusal(e) is None)
    if not entries:
        return Found("ok", looked_for, "no claude session runs")
    found = f"{usable} of {len(entries)} claude sessions have a usable socket"
    if usable == 0:
        return Found(
            "broken",
            looked_for,
            found,
            reason="no running claude session has a usable messaging"
            f" socket (claude {versions_text()} with its socket open)",
        )
    return Found("ok", looked_for, found)


# -- the channel ----------------------------------------------------------------------


class ClaudeChannel:
    """Sends into live claude processes by pid, and gives each receipt to `on_receipt` with
    the key the send was made under. A send that fails turns the channel off for that
    process."""

    def __init__(self, home: Path, on_receipt: Callable[[Any, str], None]) -> None:
        self._home = home
        self._on_receipt = on_receipt
        self._listeners: dict[Path, asyncio.Server] = {}
        self._sent: dict[str, Any] = {}
        self._off: set[int] = set()

    async def send(self, pid: int, text: str, key: Any) -> str | None:
        """None when sent, else why not."""
        if pid in self._off:
            return "a send failed"
        found = entry(registry(self._home), pid)
        if (reason := refusal(found)) or found is None:
            return reason
        socket = Path(found["messagingSocketPath"])
        msg_id = str(uuid.uuid4())
        try:
            reply_to = await self._listen(socket.parent)
            async with asyncio.timeout(SEND_TIMEOUT):
                _, writer = await asyncio.open_unix_connection(str(socket))
                try:
                    writer.write(frame(text, msg_id, str(reply_to)))
                    await writer.drain()
                finally:
                    writer.close()
        except (OSError, TimeoutError) as exc:
            self._off.add(pid)
            return f"a send failed: {exc}"
        self._sent[msg_id] = key
        return None

    async def _listen(self, folder: Path) -> Path:
        path = folder / f"{os.getpid()}.sock"
        if folder not in self._listeners:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
            self._listeners[folder] = await asyncio.start_unix_server(
                self._receipts, path=str(path)
            )
            path.chmod(0o600)
        return path

    async def _receipts(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                found = receipt(line)
                if found is None or found[0] not in self._sent:
                    continue
                msg_id, status = found
                key = self._sent[msg_id] if status == HELD else self._sent.pop(msg_id)
                self._on_receipt(key, status)
        except OSError, ValueError:
            pass
        finally:
            writer.close()

    async def close(self) -> None:
        for folder, server in self._listeners.items():
            server.close()
            with contextlib.suppress(OSError):
                (folder / f"{os.getpid()}.sock").unlink()
        self._listeners.clear()

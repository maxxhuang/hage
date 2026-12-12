"""Newline-delimited JSON-RPC 2.0 over an asyncio stream pair.

The daemon speaks this to its clients; it is deliberately the same shape as the
protocol the daemon speaks to agents, so updates forward outward unchanged.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

# asyncio's 64 KB default is far too small: a single available_commands_update
# frame carrying a user's whole skill list exceeds it. The ACP SDK defaults its
# own stdio buffer to 50 MB for the same reason.
STREAM_LIMIT = 50 * 1024 * 1024

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# Sent by the daemon, read by hage web; the rest of its codes are in daemon.py.
SESSION_NOT_FOUND = -32001
UNAVAILABLE = -32003
# A session the daemon is resuming: live, its agent not up yet.
SESSION_RESUMING = -32014


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def request(id_: int | str, method: str, params: dict[str, Any] | None = None) -> bytes:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        body["params"] = params
    return _encode(body)


def notification(method: str, params: dict[str, Any] | None = None) -> bytes:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    return _encode(body)


def result(id_: Any, value: Any) -> bytes:
    return _encode({"jsonrpc": "2.0", "id": id_, "result": value})


def error(id_: Any, code: int, message: str, data: Any = None) -> bytes:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return _encode({"jsonrpc": "2.0", "id": id_, "error": err})


def _encode(body: dict[str, Any]) -> bytes:
    return (json.dumps(body, separators=(",", ":")) + "\n").encode()


async def read_message(reader: asyncio.StreamReader) -> dict[str, Any] | None:
    """Return the next message, or None at clean end of stream."""
    line = await reader.readline()
    if not line:
        return None
    return json.loads(line)

"""ACP error detail reporting and omp resume with a user-selected model/effort."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from acp import RequestError

from hage.agent_api import OperationUnavailable, acp_error_text
from hage.extensions.omp.adapter import OmpAdapter

RETIRED = "openai-codex/retired-model"
ACTIVE = "openai-codex/active-model"

# Minimal ACP stdio server that behaves like `omp acp`: it reads the transcript's last
# `model_change` record and rejects `session/resume` / `session/load` with JSON-RPC -32603
# when that model is retired.
FAKE_OMP_ACP = """\
import json, os, sys
from pathlib import Path

log_path = Path(sys.argv[1])
retired = sys.argv[2]

def last_model(session_id: str) -> str | None:
    root = Path(os.path.expanduser("~/.omp/agent/sessions"))
    for p in root.glob(f"*/*_{session_id}.jsonl"):
        model = None
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("type") == "model_change":
                model = rec.get("model")
        return model
    return None

for raw in sys.stdin:
    if not raw.strip():
        continue
    msg = json.loads(raw)
    with log_path.open("a") as fh:
        fh.write(json.dumps(msg) + "\\n")
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        reply = {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": 1,
            "agentCapabilities": {"loadSession": True},
        }}
    elif method in ("session/resume", "session/load"):
        sid = msg["params"]["sessionId"]
        m = last_model(sid)
        if m == retired:
            reply = {"jsonrpc": "2.0", "id": mid, "error": {
                "code": -32603,
                "message": "Internal error",
                "data": {"details": f"Could not restore model {retired}"},
            }}
        else:
            reply = {"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}}
    elif method == "session/set_mode":
        reply = {"jsonrpc": "2.0", "id": mid, "result": {}}
    elif method == "session/set_config_option":
        reply = {"jsonrpc": "2.0", "id": mid, "result": {"configOptions": []}}
    else:
        continue
    sys.stdout.write(json.dumps(reply) + "\\n")
    sys.stdout.flush()
"""


def _setup_omp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[OmpAdapter, Path, Path]:
    monkeypatch.setenv("HOME", str(tmp_path))
    sdir = tmp_path / ".omp" / "agent" / "sessions" / "-workspace-billing-api"
    sdir.mkdir(parents=True)
    transcript = sdir / "2026-11-01T00-00-00-000Z_sess-retired-1.jsonl"
    lines = [
        {
            "type": "session",
            "version": 3,
            "id": "sess-retired-1",
            "timestamp": "2026-11-01T00:00:00.000Z",
            "cwd": str(tmp_path),
        },
        {
            "type": "model_change",
            "id": "leaf0001",
            "parentId": None,
            "timestamp": "2026-11-01T00:00:01.000Z",
            "model": RETIRED,
            "resolvedModelIsFallback": False,
        },
    ]
    transcript.write_text("\n".join(json.dumps(r) for r in lines) + "\n")

    server = tmp_path / "fake_omp_acp.py"
    server.write_text(FAKE_OMP_ACP)
    log = tmp_path / "requests.ndjson"
    wrapper = tmp_path / "omp"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{server}" "{log}" "{RETIRED}"\n')
    wrapper.chmod(0o700)
    return OmpAdapter(command=str(wrapper)), transcript, log


def test_acp_error_text_surfaces_request_error_details() -> None:
    err = RequestError(-32603, "Internal error", {"details": f"Could not restore model {RETIRED}"})
    assert acp_error_text(err) == f"Could not restore model {RETIRED}"

    with_context = RequestError(-32602, "Invalid params", {"details": "missing cwd"})
    assert acp_error_text(with_context) == "Invalid params: missing cwd"

    plain = RequestError(-32603, "Internal error", None)
    assert acp_error_text(plain) == "Internal error"

    str_data = RequestError(-32603, "Internal error", "session locked")
    assert acp_error_text(str_data) == "session locked"


async def test_omp_resume_without_model_choice_reports_detail_and_leaves_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, transcript, _log = _setup_omp(tmp_path, monkeypatch)
    before = transcript.read_text()

    with pytest.raises(OperationUnavailable) as raised:
        await adapter.resume_session(
            agent_session_id="sess-retired-1",
            cwd=str(tmp_path),
            mode="auto",
            config=None,
            on_update=lambda _u: None,
        )

    msg = str(raised.value)
    assert f"Could not restore model {RETIRED}" in msg
    assert "choose another model" in msg
    assert transcript.read_text() == before


@pytest.mark.parametrize("replay", [False, True], ids=["resume", "load"])
async def test_omp_resume_with_selected_model_and_effort_recovers_from_retired_model(
    replay: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, transcript, log = _setup_omp(tmp_path, monkeypatch)
    before_lines = transcript.read_text().splitlines()

    session = await adapter.resume_session(
        agent_session_id="sess-retired-1",
        cwd=str(tmp_path),
        mode="auto",
        config={"model": ACTIVE, "effort": "high"},
        on_update=lambda _u: None,
        replay=replay,
    )
    try:
        assert session.config == {"model": ACTIVE, "effort": "high"}
    finally:
        await session.stop()

    after_lines = transcript.read_text().splitlines()
    assert after_lines[:-1] == before_lines
    appended = json.loads(after_lines[-1])
    assert appended["type"] == "model_change"
    assert appended["parentId"] == "leaf0001"
    assert appended["model"] == ACTIVE

    stated = [
        (r["params"]["configId"], r["params"]["value"])
        for r in map(json.loads, log.read_text().splitlines())
        if r.get("method") == "session/set_config_option"
    ]
    assert stated == [("model", ACTIVE), ("thinking", "high")]

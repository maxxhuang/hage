"""A scripted ACP client for `opencode acp`, for the walks of the verify skill.

Usage: opencode_acp_client.py <control-dir> <cwd> <model> <prompt> [<prompt> ...]

It starts `$OC acp` (default `opencode`) in the caller's environment, makes one session, selects
the model and sends each prompt in turn. Ask n (`session/request_permission`, from 1) is answered
only when `<control-dir>/answer.<n>` holds an option id. An ask OpenCode withdraws
(`$/cancel_request`) stays unanswered unless `HV_ANSWER_AFTER_CANCEL` is set. With
`HV_ELICIT=1`, the client declares form elicitation and OpenCode sends a Question as
`elicitation/create`: form n (from 1) is answered when `<control-dir>/form.<n>` holds `accept=<value>`
(the value of the first field), `decline` or `cancel`. With
`HV_HOLD=<seconds>`, it waits up to that long after the last prompt for `<control-dir>/release`.

Each step is one JSON line in `<control-dir>/acp.jsonl`: `pid`, `ready`, `ask`, `answered`, `form`, `form-answered`,
`cancel`, `update`, `notification`, `holding`, `prompt-done`, `exit`. Every line OpenCode sends is
in `<control-dir>/raw.jsonl`.
"""

import json
import os
import subprocess
import sys
import threading
import time

control, cwd, model, prompts = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
os.makedirs(control, exist_ok=True)
log_path = os.path.join(control, "acp.jsonl")
lock = threading.Lock()
pending = {}
asks = {}
count = [0]
forms = [0]
next_id = [0]


def note(step, **fields):
    with lock, open(log_path, "a") as f:
        f.write(json.dumps({"t": round(time.time(), 3), "step": step, **fields}) + "\n")


proc = subprocess.Popen(
    [os.environ.get("OC", "opencode"), "acp"],
    cwd=cwd,
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=open(os.path.join(control, "acp.err"), "w"),
    text=True,
    bufsize=1,
)


def send(message):
    with lock:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()


def call(method, params, wait=600):
    next_id[0] += 1
    i = next_id[0]
    event = threading.Event()
    pending[i] = [event, None]
    send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
    event.wait(wait)
    return pending[i][1]


def read_control(path):
    """An empty file may be read between its create and its write: poll again."""
    try:
        return open(path).read().strip()
    except OSError:
        return ""


def answer_when_told(number, message):
    path = os.path.join(control, f"answer.{number}")
    option = ""
    while not option:
        if asks[number]["cancelled"] and not os.environ.get("HV_ANSWER_AFTER_CANCEL"):
            return
        time.sleep(0.1)
        option = read_control(path)
    send(
        {
            "jsonrpc": "2.0",
            "id": message["id"],
            "result": {"outcome": {"outcome": "selected", "optionId": option}},
        }
    )
    note("answered", n=number, option=option)


def answer_form(number, message):
    path = os.path.join(control, f"form.{number}")
    text = ""
    while not text:
        time.sleep(0.1)
        text = read_control(path)
    if text.startswith("accept="):
        keys = list((message["params"].get("requestedSchema") or {}).get("properties", {}))
        result = {"action": "accept", "content": {keys[0] if keys else "q0": text[7:]}}
    else:
        result = {"action": text}
    send({"jsonrpc": "2.0", "id": message["id"], "result": result})
    note("form-answered", n=number, reply=text)


def reader():
    raw = open(os.path.join(control, "raw.jsonl"), "a")
    for line in proc.stdout:
        raw.write(json.dumps({"t": round(time.time(), 3), "line": line.rstrip("\n")[:600]}) + "\n")
        raw.flush()
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" in message and "method" not in message and message["id"] in pending:
            pending[message["id"]][1] = message
            pending[message["id"]][0].set()
        elif message.get("method") == "session/request_permission":
            count[0] += 1
            n = count[0]
            asks[n] = {"cancelled": False, "id": message["id"]}
            tool = message["params"].get("toolCall", {})
            note(
                "ask",
                n=n,
                options=[o.get("optionId") for o in message["params"].get("options", [])],
                title=tool.get("title"),
            )
            threading.Thread(target=answer_when_told, args=(n, message), daemon=True).start()
        elif message.get("method") == "elicitation/create":
            forms[0] += 1
            params = message.get("params") or {}
            note(
                "form",
                n=forms[0],
                mode=params.get("mode"),
                text=params.get("message"),
                fields=list((params.get("requestedSchema") or {}).get("properties", {})),
            )
            threading.Thread(target=answer_form, args=(forms[0], message), daemon=True).start()
        elif message.get("method") == "$/cancel_request":
            params = message.get("params") or {}
            target = params.get("requestId", params.get("id"))
            for n, ask in asks.items():
                if ask["id"] == target:
                    ask["cancelled"] = True
                    note("cancel", n=n)
        elif message.get("method") == "session/update":
            update = (message.get("params") or {}).get("update") or {}
            note("update", kind=update.get("sessionUpdate"), status=update.get("status"))
        elif "method" in message and "id" not in message:
            note("notification", method=message["method"])
        elif "method" in message and "id" in message:
            send(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": "not supported"},
                }
            )


threading.Thread(target=reader, daemon=True).start()
note("pid", pid=proc.pid)
call(
    "initialize",
    {
        "protocolVersion": 1,
        "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False},
            **({"elicitation": {"form": {}}} if os.environ.get("HV_ELICIT") else {}),
        },
    },
)
made = call("session/new", {"cwd": cwd, "mcpServers": []})
session = made["result"]["sessionId"]
chosen = call(
    "session/set_config_option", {"sessionId": session, "configId": "model", "value": model}
)
note("ready", session=session, model_ok=bool(chosen and "result" in chosen))
for text in prompts:
    done = call(
        "session/prompt",
        {"sessionId": session, "prompt": [{"type": "text", "text": text}]},
        wait=float(os.environ.get("HV_PROMPT_WAIT", "300")),
    )
    note("prompt-done", prompt=text, reply=json.dumps(done)[:200] if done else None)
if os.environ.get("HV_HOLD"):
    note("holding")
    until = time.time() + float(os.environ["HV_HOLD"])
    while time.time() < until and not os.path.exists(os.path.join(control, "release")):
        time.sleep(0.2)
proc.stdin.close()
try:
    proc.wait(15)
except subprocess.TimeoutExpired:
    proc.terminate()
    proc.wait(10)
note("exit", code=proc.returncode)

"""A scripted OpenAI-compatible chat model for OpenCode walks: no real model is called.

Usage: opencode_fakemodel.py <logfile> [<marker> ...]. It binds a free port on 127.0.0.1 and
prints it on the first line of stdout. Rules on the last user message of a request that offers
tools: `RUN:<cmd>` answers one `shell` tool call; `ASK:` answers one `question` tool call; after a
tool result it answers `done: <output head>`; `PLAN:` answers a `todowrite` call (two todos, one
`in_progress`, one `pending`), then a `skill` call for `probe-skill`, then the text `plan done`; any
other request gets the text `ok`. Each log line
lists, in `seen`, the markers that the request's system text contains.
"""

import http.server
import json
import re
import socketserver
import sys
import time

LOG = sys.argv[1]
MARKERS = sys.argv[2:]
count = [0]


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x.get("text", "") for x in content if isinstance(x, dict))
    return ""


def seen_in_system(body):
    system = "\n".join(
        text_of(m.get("content")) for m in body.get("messages", []) if m.get("role") == "system"
    )
    return [marker for marker in MARKERS if marker in system]


PLAN_TODOS = [
    {"content": "load probe skill", "status": "in_progress"},
    {"content": "reply", "status": "pending"},
]


def plan_step(msgs, body):
    """The scripted call of a `PLAN:` turn, by the tool results since the last user message."""
    if not body.get("tools"):
        return None
    start = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1)
    if "PLAN:" not in text_of(msgs[start].get("content") if start >= 0 else ""):
        return None
    done = sum(1 for m in msgs[start + 1 :] if m.get("role") == "tool")
    steps = [
        ("tool", "todowrite", {"todos": PLAN_TODOS}),
        ("tool", "skill", {"id": "probe-skill"}),
    ]
    return steps[done] if done < len(steps) else ("text", "plan done")


def decide(body):
    msgs = body.get("messages", [])
    last = msgs[-1] if msgs else {}
    if (step := plan_step(msgs, body)) is not None:
        return step
    if last.get("role") == "tool":
        return ("text", "done: " + text_of(last.get("content"))[:300].replace("\n", " | "))
    users = [m for m in msgs if m.get("role") == "user"]
    said = text_of(users[-1].get("content")) if users else ""
    if "ASK:" in said and body.get("tools"):
        q = {
            "question": "Which color do you prefer, red or blue?",
            "header": "Color",
            "options": [
                {"label": "Red", "description": "Choose red"},
                {"label": "Blue", "description": "Choose blue"},
            ],
        }
        return ("tool", "question", {"questions": [q]})
    run = re.search(r"RUN:(.+)", said)
    # A side call (the title) offers no tools; it gets text.
    if run and body.get("tools"):
        return ("tool", "shell", {"command": run.group(1).strip()})
    return ("text", "ok")


def clip(text):
    return text if text.startswith("<system-update>") else text[:200]


def log_line(body, decision):
    users = [clip(text_of(m.get("content"))) for m in body.get("messages", []) if m.get("role") == "user"]
    offered = ",".join(sorted(t.get("function", {}).get("name", "?") for t in body.get("tools") or []))
    return {
        "t": time.time(),
        "n": count[0],
        "decision": decision,
        "model": body.get("model"),
        "offered": offered,
        "users": users,
        "seen": seen_in_system(body),
    }


def chunk(cid, delta, finish=None):
    return {
        "id": cid,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": "scripted",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "scripted", "object": "model"}]})
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_POST(self):
        size = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(size) or b"{}")
        count[0] += 1
        decision = decide(body)
        with open(LOG, "a") as f:
            f.write(json.dumps(log_line(body, decision)) + "\n")
        cid = f"chatcmpl-hv{count[0]}"
        if decision[0] == "tool":
            call = {
                "index": 0,
                "id": f"call_hv{count[0]}",
                "type": "function",
                "function": {"name": decision[1], "arguments": json.dumps(decision[2])},
            }
            parts = [
                chunk(cid, {"role": "assistant", "tool_calls": [call]}),
                chunk(cid, {}, "tool_calls"),
            ]
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
            finish = "tool_calls"
        else:
            parts = [
                chunk(cid, {"role": "assistant", "content": decision[1]}),
                chunk(cid, {}, "stop"),
            ]
            message = {"role": "assistant", "content": decision[1]}
            finish = "stop"
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        if body.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            tail = {**chunk(cid, {}), "choices": [], "usage": usage}
            for part in [*parts, tail]:
                self.wfile.write(b"data: " + json.dumps(part).encode() + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        out = {
            "id": cid,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "scripted",
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": usage,
        }
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


server = Server(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()

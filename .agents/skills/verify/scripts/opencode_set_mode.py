"""Changes the mode of a live session through hage's ACP proxy, as an ACP client such as Toad does.

Usage: opencode_set_mode.py <vh> <hage session id> <mode>. It runs `<vh> hage acp-proxy <id>`,
attaches (`session/new`), sends `session/set_mode` and prints one line: `ok <mode>` when the proxy
answered with no error, else `error ...`. Exit 0 on `ok`, 1 otherwise.
"""

import json
import subprocess
import sys

REPLY_WAIT = 30


def main() -> int:
    vh, session, mode = sys.argv[1:4]
    proxy = subprocess.Popen(
        [vh, "hage", "acp-proxy", session],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )

    def call(request_id: int, method: str, params: dict) -> dict:
        frame = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        proxy.stdin.write(json.dumps(frame) + "\n")
        proxy.stdin.flush()
        while line := proxy.stdout.readline():
            message = json.loads(line)
            if message.get("id") == request_id and "method" not in message:
                return message
        return {"error": "the proxy closed its output"}

    try:
        call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        attached = call(2, "session/new", {"cwd": "/", "mcpServers": []})
        sid = (attached.get("result") or {}).get("sessionId")
        reply = call(3, "session/set_mode", {"sessionId": sid, "modeId": mode})
        if "error" in reply:
            print(f"error {reply['error']}")
            return 1
        print(f"ok {mode}")
        return 0
    finally:
        proxy.stdin.close()
        try:
            proxy.wait(timeout=REPLY_WAIT)
        except subprocess.TimeoutExpired:
            proxy.terminate()


sys.exit(main())

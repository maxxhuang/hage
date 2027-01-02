# Page socket

Each hage web page holds one WebSocket to hage web, `/api/page/ws` (#839, ADR 0014). The page's
rpc calls, the extension events and the journal follows go on it, so a slow poll holds none of the
browser's six HTTP connections, and a Conversation tab's open does not wait behind the polls.
While no socket is open, the page uses the HTTP routes (`POST /api/rpc`, `GET /api/events`,
`GET /api/sessions/<id>/journal`).

## Sub-features

- `page-socket-calls`: a call on the socket gets the status and body that `POST /api/rpc` gives,
  a refused method (403) and a daemon error (502) included; the page throws the same error.
  A call with no `method` gets status 422, and the socket stays open. A fault that `POST /api/rpc`
  answers with a bare 500 comes as `{"id":…,"status":500,"body":{}}`. At most 6 calls of one
  socket run at once.
- `page-socket-guard`: another Origin, a wrong Host, and a wrong or missing token in the first
  message are refused (HTTP 403 at the handshake, or close 1008). A socket that sends no token
  within 10 s is also closed with 1008.
- `page-socket-streams`: the extension events and a journal follow come on the socket;
  `{"unfollow":<key>}` ends one follow. A follow of a session that is not live and has no journal gets one line
  `{"error":"daemon-error","code":-32003,"message":"session … is not live"}`; a stopped session
  with a journal replays it and ends with `{"line":{"end":{…,"ended":true}}}` (measured 2027-01-01). A closed
  socket leaves no watch in the daemon; a `hage web` stop ends the socket at once.
- `page-socket-drop`: a call in flight when the socket drops fails as "hage web is not answering"
  and is not sent again; the page opens a new socket with a backoff and uses HTTP meanwhile.
  The backoff is 500, 1000, 2000, 5000, then 10000 ms, and starts again after a `ready`. An open
  follow ends with `{error: "bridge-gone", message: "the stream broke"}`.
- `page-socket-slow-polls`: with the polls slowed to 6 s, an open's slowest open-critical request
  (the open POST, the frame document, its assets) takes at most 1 s, and ready stays within
  about 2 s of a run with no delay.

## How to get to it (user POV)

Open hage web. Nothing on the page shows the socket. In Chrome DevTools, Network, filter `WS`:
the page holds `/api/page/ws`, and its Messages show the calls. Open a session's Conversation
tab on a busy machine: Toad shows without a wait for the polls.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- `page-socket-calls`, `page-socket-guard`, `page-socket-streams`: the pytest file
  `app/tests/test_page_socket.py` drives a real `hage web` on a port with `websockets`. Its guard
  tests send another Origin, no Origin, and a wrong or missing token; no test sends a wrong Host.
  The page side, with a fake WebSocket, is `app/tests/js/page-socket.test.js`.
- `page-socket-drop`: only `just test-js page-socket` drives it (a drop fails the calls in flight
  as `bridge-gone` and sends none of them again; the reconnect backoff).
- By hand: run `source "$HV_ROOT/instance.env"` for `PORT` and `TOKEN`, make a codex session and
  prompt it once. With `"$PY"` (the app venv has `websockets`), connect to
  `ws://127.0.0.1:$PORT/api/page/ws` with `origin="http://127.0.0.1:$PORT"`. Send `{"token":…}`:
  the reply is `{"ready": true}`. Send `{"subscribe":"events"}` to get the extension events;
  no event comes before it. `{"id":1,"method":"session.list","params":{"tempCwd":"show"}}` gets
  `{"id":1,"result":…}`; `{"id":2,"method":"nope.x"}` gets
  `{"id":2,"status":403,"body":{"detail":"nope.x is not forwarded by hage web"}}`; a call with no
  `method` gets `{"id":…,"status":422,…}` and the socket stays open; `{"follow":7,"sessionId":<sid>,"since":0}` gets
  `{"follow":7,"line":…}` lines. The same connect with `origin="http://evil.example"` fails with
  HTTP 403, and a first message `{"token":"guess"}` closes the socket with 1008.
- `page-socket-slow-polls`: run `source "$HV_ROOT/instance.env"` for `PORT` and `EVIDENCE`. Make five fake codex sessions with one turn each
  (`"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name x1`, then
  `"$VH" hage prompt <sid> "echo:hi"`). Start two proxies from the skill folder, each in its own
  background job, and keep their exact PIDs (`lsof -nP -iTCP:<port> -sTCP:LISTEN`):
  `uv run --no-project --with aiohttp python scripts/slow_polls_proxy.py <p0> "$PORT" 0` and
  `uv run --no-project --with aiohttp python scripts/slow_polls_proxy.py <p6> "$PORT" 6`. The
  6 s proxy delays `^/api/(rpc|sessions/|events)` and each message the page sends on its socket, except the
  first `{"token":…}` message, which it passes at once.
  An optional 4th argument replaces that path pattern. `SLOW_MESSAGE` (a regex) slows only the
  socket messages that match it, and `SLOW_UNLESS` (a regex) lets a matching message pass.
  Then alternate, a fresh session each run:
  `node scripts/conversation_slow_polls.mjs <p0|p6> "$HV_ROOT/chrome-<n>" <sid> > "$EVIDENCE/slow-<n>.txt"`.
  An optional 4th argument sets the idle wait in ms (default 8000). Its last line gives `readyMs`, `slowestOpenMs`, `heldAtIdle` (must be empty), `socketCalls`
  (the page's calls by method) and `httpRpc`. Stop the proxies by their PIDs before `"$VH" down`.
- Reference values: #839 measured ready 28 s and an open request of 6.1 s on the 6 s proxy before
  the socket, 0.45 s and 25 ms after. The repository history has no commit from before #839, so
  a before run cannot be made from it.

## Gotchas

- The proxy rewrites Origin and Host to hage web's port, so the socket's guard passes through it.
- A first poll can go over HTTP: the page sends calls on the socket only after `{ready: true}`.
- A `hage web` restart gives a new token. The stopping web closes the old page's socket with
  1001 (`page_socket.py:88`); the page's reconnect sends the old token and is closed with 1008,
  and is not opened again. Its HTTP 403 reloads the page, as before.
- Node's built-in `WebSocket` sends no Origin, so hage web refuses it. Use Python `websockets`
  with `origin=` to drive the socket by hand.

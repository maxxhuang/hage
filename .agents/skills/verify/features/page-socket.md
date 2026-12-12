# Page socket

Each hage web page holds one WebSocket to hage web, `/api/page/ws` (#839, ADR 0014). The page's
rpc calls, the extension events and the journal follows go on it, so a slow poll holds none of the
browser's six HTTP connections, and a Conversation tab's open does not wait behind the polls.
While no socket is open, the page uses the HTTP routes (`POST /api/rpc`, `GET /api/events`,
`GET /api/sessions/<id>/journal`).

## Sub-features

- `page-socket-calls`: a call on the socket gets the status and body that `POST /api/rpc` gives,
  a refused method (403) and a daemon error (502) included; the page throws the same error.
- `page-socket-guard`: another Origin, a wrong Host, and a wrong or missing token in the first
  message are refused (HTTP 403 at the handshake, or close 1008).
- `page-socket-streams`: the extension events and a journal follow come on the socket; a closed
  socket leaves no watch in the daemon; a `hage web` stop ends the socket at once.
- `page-socket-drop`: a call in flight when the socket drops fails as "hage web is not answering"
  and is not sent again; the page opens a new socket with a backoff and uses HTTP meanwhile.
- `page-socket-slow-polls`: with the polls slowed to 6 s, an open's slowest open-critical request
  (the open POST, the frame document, its assets) takes at most 1 s, and ready stays within
  about 2 s of a run with no delay.

## How to get to it (user POV)

Open hage web. Nothing on the page shows the socket. In Chrome DevTools, Network, filter `WS`:
the page holds `/api/page/ws`, and its Messages show the calls. Open a session's Conversation
tab on a busy machine: Toad shows without a wait for the polls.

## Driving it with vh

- `page-socket-calls`, `page-socket-guard`, `page-socket-streams`: the pytest file
  `app/tests/test_page_socket.py` drives a real `hage web` on a port with `websockets`; the page
  side, with a fake WebSocket, is `app/tests/js/page-socket.test.js`.
- `page-socket-slow-polls`: make five fake codex sessions with one turn each
  (`"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name x1`, then
  `"$VH" hage prompt <sid> "echo:hi"`). Start two proxies from the skill folder, each in its own
  background job, and keep their exact PIDs (`lsof -nP -iTCP:<port> -sTCP:LISTEN`):
  `uv run --no-project --with aiohttp python scripts/slow_polls_proxy.py <p0> "$PORT" 0` and
  `uv run --no-project --with aiohttp python scripts/slow_polls_proxy.py <p6> "$PORT" 6`. The
  6 s proxy delays `^/api/(rpc|sessions/|events)` and each message the page sends on its socket.
  Then alternate, a fresh session each run:
  `node scripts/conversation_slow_polls.mjs <p0|p6> "$HV_ROOT/chrome-<n>" <sid> > "$EVIDENCE/slow-<n>.txt"`.
  Its last line gives `readyMs`, `slowestOpenMs`, `heldAtIdle` (must be empty), `socketCalls`
  (the page's calls by method) and `httpRpc`. Stop the proxies by their PIDs before `"$VH" down`.
- A before run: put the page scripts of the base commit in place
  (`git checkout <base> -- app/src/hage/web/static/fleet.js app/src/hage/web/static/ext-host.js`;
  hage web serves them from disk), run one 6 s probe, then put yours back. #839 measured
  ready 28 s and an open request of 6.1 s before, 0.45 s and 25 ms after.

## Gotchas

- The proxy rewrites Origin and Host to hage web's port, so the socket's guard passes through it.
- A first poll can go over HTTP: the page sends calls on the socket only after `{ready: true}`.
- A `hage web` restart gives a new token: the old page's socket closes with 1008 and is not
  opened again; its HTTP 403 reloads the page, as before.
- Node's built-in `WebSocket` sends no Origin, so hage web refuses it. Use Python `websockets`
  with `origin=` to drive the socket by hand.

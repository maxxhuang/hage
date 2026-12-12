---
status: accepted
---

# The page talks to hage web on one WebSocket

A browser keeps at most six HTTP/1.1 connections per host. All tabs of
`http://127.0.0.1:<port>` and the same-origin Toad frame share them. The page held them with its
`rpc()` polls, its `/api/events` stream (one for each tab) and its journal follows, each for as
long as the daemon took to answer: 1-8 s on a loaded machine. A Conversation tab's open POST and
its frame document and assets then waited for a free connection. With the polls slowed to 6 s,
an open took 25-39 s to be ready, against 4.6-7.8 s with no delay, while hage web served the open
in under 0.3 s ([#839](https://github.com/maxxhuang/hage/issues/839)).

So each page opens one WebSocket to hage web, `/api/page/ws`, the **page socket**. Browsers keep
WebSockets in a separate pool. The socket carries:

- **rpc calls**: `{id, method, params}`. The reply is `{id, result}`, or `{id, status, body}` with
  the status and body that `POST /api/rpc` gives for the same call. One function serves both
  routes, so the page maps an error the same way on both.
- **The extension events**: after `{subscribe: "events"}`, the `/api/events` lines.
- **Journal follows**: `{follow, sessionId, since, lastTurn}` and `{unfollow}`; each journal line
  comes as `{follow, line}`, the last `{end}` or `{error}` too.

Rules:

- The guard is the one of `/conversation/{key}/ws`: the Host and the Origin must be hage web's
  own. A browser socket cannot set `X-Hage-Token`, so the first message carries the token. A
  wrong or missing token closes the socket (1008). hage web says `{ready: true}` when the token
  is good, and the page sends nothing else before that.
- Each call runs as its own task. At most six calls of one socket run at once; the others wait in
  hage web. A held stream ends when hage web stops. A closed socket cancels its calls and streams.
- A call in flight when the socket closes fails as `bridge-gone`. The page never sends it again,
  because `session.prompt` is not idempotent. The page opens a new socket with a backoff.
- While no socket is ready, and where `WebSocket` does not exist, the page uses the HTTP routes
  as before. An HTTP events stream gives way to the socket when the socket is ready.
- The HTTP routes stay: they are the fallback, and `$VH rpc` and the tests use them.

## Considered Options

- **HTTP/2.** One connection would carry all requests. Rejected: uvicorn serves no HTTP/2, and a
  browser speaks HTTP/2 only over TLS, which a loopback server with no certificate does not have.
- **Fewer or slower polls.** Rejected as the fix: one held `/api/events` for each tab, plus journal
  follows, can fill the pool with no poll at all.
- **A second host name for the polls** (`localhost` next to `127.0.0.1`). Rejected: the token and
  the page's storage are per origin, and the Host guard would allow a second name for all routes.

## Consequences

- No held request of the page takes one of the six connections, so an open waits for no poll. In
  the slow-poll repro (6 s), an open is ready in about 0.45 s, the same as with no delay.
- A dropped socket ends each journal follow with `bridge-gone`, as a broken stream did, and the
  follower starts again. The events stream starts again with `extensions.ready`, which fetches
  every snapshot again.
- The `hage` object of a page half does not change: `hage.core.call` and `hage.core.follow` use
  the socket under the same contract.

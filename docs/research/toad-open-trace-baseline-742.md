# A cold-open baseline from the open trace (#742)

Date: 2026-11-28. Map: #558, cold-start design (ADR 0012). Trace: `hage.open_trace`, turned on
with `HAGE_TRACE_OPENS=1` for `hage web` (see `app/README.md`, "The open trace").

The question: where does a cold open of a Toad view spend its time, and what can each build
ticket of the cold-start design (#743 hage-web-owned views, #745 spare, #746 latest-first paint)
save?

The answer, in short (the real-transcript run is in "Real transcripts" below):

- **Real transcripts** (copies of three real codex transcripts, no compaction): a cold switch in
  one tab is ready in **0.99 s** (small), **2.15 s** (mid, tool-heavy) and **1.04 s** (large,
  93.9 MB) p50 when the session's server is still up, and 2.1-2.9 s, 3.8 s and 1.5 s when a
  new server starts. A reload or a new page load right after the view was on show costs the
  same: 0.93-1.01 s, and 2.45-2.49 s for mid.
- **The slowest step on a real session is Toad's paint of the replay**: 1.46 s p50 (2.15 s max)
  for the tool-heavy mid session (251 updates, trimmed at the replay limit), more than the new
  server's listen wait (0.41 s). On the other real sessions it is 0.16-0.28 s. The daemon's
  replay of the 93.9 MB transcript took 6 ms p50 (85 ms max).
- The fixed cost to Toad's first paint is about 0.6 s when the server is up and about 1.0 s
  when it starts, on every size.

The synthetic run, first:

- A cold open is ready (Toad takes input) in **1.14 s** (small), **1.39 s** (mid) and **1.68 s**
  (large) at p50. Max 3.29, 1.65 and 2.83 s. The recent text shows in 17 to 49 ms p50 (118 ms
  max). Both targets of the map (recent text < 0.5 s, ready < 2 s) are met at p50; the 1 s
  stretch goal is not.
- Most of it is a **fixed cost**: click to Toad's first paint is 0.99 to 1.06 s p50 on all three
  sizes. The **size cost** (replay request to the last paint) is 0.10, 0.32 and 0.75 s p50.
- The **slowest step** is the wait for a new `toad --serve` to listen: 0.41 s p50 (0.84 s max).
  hage web polls the port every 0.2 s, so 0.2 to 0.4 s of it is the server's start and up to
  0.2 s is the poll. Next are the Toad app's imports (0.21 to 0.26 s), its first paint after the
  imports (0.25 s) and the proxy start (0.11 s). For the large session, Toad's paint of the
  replay (0.47 s p50, 0.81 s max) is second.

## Method

- Instance: the `verify` skill, `vh up --env HAGE_TRACE_OPENS=1`, from branch `742-open-trace`
  (a31f488a, on `558-733-742-integ`). Its own `HOME` and `HAGE_HOME`, fake codex, real Toad
  0.6.20 (on `PATH`), headless Google Chrome. The live `~/.hage` daemon was not used.
- Sessions: three fake-codex sessions that hage drove, with no compaction. **Synthetic, not
  copies of real sessions**: the `verify` rules refuse a session the instance did not create and
  forbid a copy of live data. Small: 3 `echo:` turns (2 KB journal). Mid: 15 × `output:300` and
  15 × `echo:` (67 KB). Large: 60 × `output:2000`, 100 × `output:5000` and one `echo:`
  (6.8 MB). The replay (from the latest compaction, limit 250) sent 10, 91 and 252 updates.
- Opens: `.agents/skills/verify/scripts/conversation_trace.mjs`, one browser tab, **Kept
  conversations** set to 1, so each switch ends the view before it and each open is cold.
  Order small, mid, large, five rounds (15 opens, interleaved). After each record, 20 s of wait,
  so the server of a session had ended its 30 s idle grace before its next open: every open
  started a new server (`server: new` in all 15). The first open of each session has reason
  `never-opened`, the other four `evicted-count`.
- Each open: open the Conversation tab (`openPanel`), wait for Toad's `#hage:ready`, type one
  key and Backspace. The record joins the marks of the page, hage web, the Toad app and the
  proxy; all 15 have `missing: []`.
- Machine: macOS 27.2, arm64, 12 cores, 48 GB. Shared with other agent sessions: load average
  20 to 35 at the start, 9 to 28 at the end. The numbers are not isolated from that load.

## Numbers

Each step in ms, p50 and max of 5 opens. A step is the time between two marks (see `STEPS` in
`app/src/hage/open_trace.py`).

| Step | Marks | small p50 | small max | mid p50 | mid max | large p50 | large max |
|---|---|---|---|---|---|---|---|
| toWeb | post → webPost | 8 | 8 | 8 | 21 | 9 | 49 |
| rowFor | webPost → rowFor (`session.list`) | 5 | 5 | 5 | 25 | 26 | 40 |
| attach | rowFor → attach (`session.attach`) | 4 | 5 | 5 | 7 | 4 | 5 |
| serverListen | spawn → listens | **408** | **841** | **407** | **415** | **410** | **617** |
| request | post → replied (whole POST) | 425 | 853 | 425 | 469 | 444 | 711 |
| recent | click → recentShown | 17 | 68 | 26 | 73 | 49 | 118 |
| iframeLoad | iframe → iframeLoad | 48 | 205 | 52 | 70 | 51 | 84 |
| socketOpen | iframeLoad → socketOpen | 5 | 7 | 3 | 5 | 3 | 6 |
| appStart | webSocket → appStart (app's Python) | 58 | 222 | 57 | 72 | 57 | 96 |
| appImports | appStart → appImports | 209 | 593 | 262 | 320 | 251 | 424 |
| appPaint | appImports → appPaint | 246 | 571 | 248 | 335 | 246 | 410 |
| proxyStart | appPaint → proxyStart | 106 | 533 | 112 | 139 | 109 | 185 |
| proxyAttach | proxyStart → proxyAttach (`session.attach`) | 1 | 3 | 1 | 1 | 1 | 2 |
| marksWait | proxyAttach → marksReady (`_marks_ready`) | 0 | 1 | 0 | 0 | 0 | 0 |
| replay | replayRequest → replayReply | 1 | 3 | 3 | 4 | 101 | 171 |
| paint | firstPainted → told (`#hage:ready`) | 24 | 70 | 149 | 198 | 468 | 813 |
| toReady | told → ready (page) | 0 | 1 | 0 | 0 | 0 | 1 |
| **total** | click → ready | **1144** | **3292** | **1392** | **1652** | **1675** | **2826** |
| fixed | click → appPaint | 989 | 2482 | 1058 | 1234 | 1061 | 1738 |
| sized | replayRequest → lastPainted | 99 | 543 | 318 | 476 | 751 | 1218 |

- `ask.pending` answers about 1 ms after the replay; the page sent the first keystroke to Toad
  8 to 18 ms after ready (`firstKey`, the browser's mark; the driver types as soon as the view is
  ready). These runs had no mark for when Toad took the key. The trace now has one, `keyTaken`
  (Toad's prompt got the key, marked by the Toad patch); it was not measured here.
- The large replay streams while Toad paints, so Toad's first replayed paint comes before the
  proxy's `replayReply` mark (about 48 ms earlier).
- The max of small is the first open of the run (3.29 s): the app's imports and the proxy start
  were 2 to 5 times slower than in the other opens, a cold disk cache.
- Kept-view memory (`views.jsonl`, median of 27 to 30 samples): server 72 MB, app 100 / 110 /
  135 MB, proxy 39 to 40 MB. Input-to-paint latency (key to the next screen bytes) was 17 to
  49 ms for the first key of a ready view, from a second short run with the fixed latency report
  (3 opens; the first run's report dropped its samples, fixed in this branch).

## The split: fixed and size cost

Of the p50 total, the fixed cost (click to Toad's first paint) is 86 % (small), 76 % (mid) and
63 % (large). Within it, the largest parts:

| Part | p50 ms | Owner |
|---|---|---|
| `toad --serve` start and listen (incl. the 0.2 s poll) | 408 | hage web, textual-serve |
| Toad app imports (Toad, Textual) | 209-262 | Toad app |
| Toad app first paint after its imports | 246-248 | Toad app |
| `hage acp-proxy` start (Python, hage imports) | 106-112 | proxy |
| Toad app Python start after the socket | 57-58 | textual-serve |
| iframe load (textual-serve page, xterm.js) | 48-52 | browser |
| hage web `session.list`, `session.attach`, POST | 17-39 | hage web |

The size cost is Toad's paint of the replay (24 / 149 / 468 ms) and, for the large session, the
daemon's replay (101 ms).

## Real transcripts

### Method

- A second `vh` instance, same branch and code as the run above (e42df548), with the open trace
  on. Three real codex transcripts, picked by size and with no compaction record, were copied
  read-only into the instance's scratch `CODEX_HOME`. Nothing in the live `~/.hage` was read or
  copied, and no live session was touched (the live daemon PID was the same at `up` and
  `down`).
- Each copy is the rollout of a session the instance created (fake codex), so the `verify` guard
  needed no change. The session was then stopped, its scratch journal removed and the session
  resumed, so its journal starts after the copied transcript, as for a resumed session whose
  transcript predates its journal. One `echo:` turn came after it.
- Sizes: small 0.69 MB (211 records), mid 6.9 MB (3,153 records, 300 tool calls), large 93.9 MB
  (391 records, 78 tool calls with large outputs). The replay sent 92, 251 (trimmed at the
  limit) and 134 updates.
- One browser tab, Kept conversations 1. The three real sessions and the three synthetic ones
  interleaved, 5 rounds (30 cold switches), with 2 s between opens. A session came back after
  five other opens, so 4 of its 5 opens found its server in the idle grace (`server: reused`).
- Then one round of a reload and of a new page load (a new tab to the page) right after each
  session's view was on show (reasons `reload` and `new-tab`, server reused): 12 opens.
- Load average 13 to 9 during this run. An earlier run of the same real sessions at load 10 to
  60 (another job saturated the machine) gave 4 to 9 times longer times; it is in the notes, not
  here. Its paint step grew the most (mid: 13.8 s p50).

### Numbers

Cold switches in one tab: ready (click → `ready`), in ms, by server state.

| Session | Server reused: n, p50, max | New server: n, p50, max |
|---|---|---|
| real small | 3, 940, 985 | 2, 2137, 2872 |
| real mid | 4, 2146, 2246 | 1, 3786 |
| real large | 4, 1038, 1102 | 1, 1451 |
| synthetic small | 3, 726, 761 | 2, 1385, 1620 |
| synthetic mid | 4, 902, 934 | 1, 1633 |
| synthetic large | 4, 1224, 1413 | 1, 1638 |

Steps of the real sessions (p50 / max of 5 switches; the new-server open is in the max).

| Step | real small | real mid | real large |
|---|---|---|---|
| serverListen (new server only) | 510 / 613 | 411 | 409 |
| request (post → replied) | 24 / 622 | 15 / 431 | 18 / 424 |
| recent | 34 / 82 | 27 / 36 | 29 / 31 |
| iframeLoad | 35 / 138 | 42 / 72 | 33 / 76 |
| appStart | 61 / 112 | 56 / 89 | 60 / 61 |
| appImports | 209 / 444 | 206 / 347 | 213 / 216 |
| appPaint | 258 / 452 | 248 / 418 | 249 / 251 |
| proxyStart | 105 / 242 | 105 / 171 | 108 / 109 |
| replay | 41 / 67 | 11 / 23 | 6 / 6 |
| firstPaint | 88 / 104 | 42 / 75 | 66 / 86 |
| **paint** | 156 / 641 | **1464 / 2148** | 280 / 298 |
| **total** | **985 / 2872** | **2166 / 3786** | **1046 / 1451** |
| fixed (click → appPaint) | 588 / 1815 | 581 / 1371 | 589 / 992 |
| sized (replayRequest → lastPainted) | 398 / 948 | 1940 / 2305 | 393 / 453 |

Reload and new page load right after the view was on show (one each, ms to ready):

| Session | reload | new page |
|---|---|---|
| real small | 925 | 940 |
| real mid | 2486 | 2450 |
| real large | 1012 | 1005 |
| synthetic small / mid / large | 738 / 3778 / 1244 | 805 / 1435 / 1207 |

The synthetic mid reload (3.78 s) had a slow page load (iframe load 1.0 s, app imports 0.93 s);
it is one sample.

- Kept-view memory of the real sessions (median of the samples): app 99-133 MB (mid the
  highest), proxy 31-34 MB, server 69 MB.

### What the real run changes

- The cost that grows with history is not the transcript's bytes but the number of updates and
  tool cards Toad builds: the 93.9 MB transcript replays 134 updates and paints in 0.28 s; the
  6.9 MB tool-heavy one replays 251 and paints in 1.46 s.
- For a tool-heavy real session, the paint is the slowest step and most of its time to ready.
- A reload or a new tab costs a full cold open (0.9-2.5 s): hage keeps nothing across a page
  load.

## Expected gain of each build ticket

Estimates from the steps above, at p50, real sessions first. Not measured yet; each ticket
measures its own gain with this trace.

- **Latest-first paint (#746).** It moves the prompt ready mark from the last painted update to
  the last screenful. It saves most of the paint step: about **1.2-1.4 s** on the tool-heavy
  real session (paint 1.46 s p50, 2.15 s max), 0.1-0.3 s on the other real sessions, and
  0.1-0.5 s on the synthetic ones. On a real tool-heavy session this is the largest single gain;
  under machine load the paint grows the most (13.8 s p50 at load 10 to 60).
- **Spare Toad view (#745).** A spare is a started `toad --serve`, app and proxy, bound by
  `session/load` at the next cold open. With the session's server still up it takes out the
  app's start, imports and first paint and the proxy start: about **0.6 s** (fixed cost 0.58-0.60 s
  p50 on every size). With a new server it also takes out the listen wait: about **1.0 s**.
  Both are above the 0.4 s rule. What stays: the POST, the iframe and socket (about 40 ms,
  unless the spare is also a parked frame), the attach and replay, and the paint. Expected ready
  time on the real sessions: about 0.4 s (small, large) and 1.6 s (mid; about 0.3 s with
  latest-first paint too). The web Toad sends `session/new` today, and the proxy attaches there;
  a spare binds with `session/load`, which the proxy also answers, so that path needs its own
  check.
- **hage web owns kept conversations (#743).** A reload or a new tab right after a view was on
  show costs a full cold open today: **0.93-1.01 s** (real small and large) and **2.45-2.49 s**
  (real mid). With hage web owning the view it reattaches with a full redraw, which this trace
  does not measure yet; the gain is that cold open less the redraw. It does not change a switch
  past the count in one tab (`evicted-count`).
- **Refill of free slots (#744)** and **recycling (#747)**: no direct gain on a cold open. A
  refilled slot turns the open of a recently used session into a kept one (the same 0.9-2.5 s).
  The view samples give #747 its start RSS (app 99-135 MB, proxy 31-40 MB, server 69-72 MB) and
  a first latency number.
- **Not on the map, small:** hage web polls the new server's port every 0.2 s (`_ready`). A
  50 ms poll would save up to about 0.15 s of each open that starts a server.

## Limits

- The first run uses synthetic fake-codex sessions. The real run uses three codex transcripts
  only (no claude, omp or pi transcript), behind a fake codex: the agent's own process does not
  take part in a view open. Its replay scan was cached after the first open (#631); a first scan
  of a large transcript with no compaction was measured at 0.06 to 2.6 s in #653 and #730.
- One machine with shared load; 5 cold switches per session, one reload and one new page load
  each. In the real run most switches found the server up; one or two per session started it.
- `appStart` is when the app's `sitecustomize` runs, a few ms after its process starts.
  `proxyStart` is when the proxy builds its `Proxy`, after its imports.
- Input-to-paint latency is the time from a key to the next screen bytes from Toad; other
  screen output in that time counts as the paint.

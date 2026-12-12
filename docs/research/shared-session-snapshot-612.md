# One shared session snapshot for all extensions (#612)

Date: 2026-11-21. Code: origin/main `32230c7d`. All file:line citations are on that commit.

The question: is #612 worth building? #612 keeps the full session snapshot
(`Daemon.extension_sessions(None)`) for about 2 s and gives the same rows to each extension that
asks in that window. The aim was to cut the `prose: sweep.done handler did not end in 5 s`
stalls in the daemon log.

The answer, in short:

- One full snapshot of the live store (1,587 rows) costs 110-222 ms (medians of two runs, load
  average 23-42 on 12 cores). That is far below 5 s.
- The timed snapshot callers make 4 builds a minute: about 0.4-0.9 s of event-loop time a
  minute, 0.7-1.5 %. #612 can remove 1 of the 4 (prose reuses the build of inferred). That
  saves 0.2-0.4 % of loop time.
- The 5 s stall is not the snapshot. inferred builds the same snapshot for the same
  `sweep.done`, just before prose. Since #606 (2026-11-17), inferred passed 5 s 0-1 times a day,
  and prose 21-41 times a day.
- A narrow read removes both `sweep.done` snapshots, not only one of them, with no shared-row
  and staleness risk. `hage.sessions.brief` costs 3-6 ms on the same store. It lacks only
  `transcript` (both consumers) and `agentTitle` (prose).

**Recommendation: do not build #612.** Move prose `swept` and inferred `swept` to a narrow read
(`brief` with `transcript` and `agentTitle` added) in the style of #613. Let #614 find the real
cause of the prose 5 s.

## Callers of the full snapshot

All extension reads go through `_ExtensionCore.sessions` (`app/src/hage/daemon.py:683-684`) to
`Daemon.extension_sessions` (`daemon.py:2354`). With `session_id=None` it builds
`_session_form` (`daemon.py:2363`) for every row of `_seen_rows` (`daemon.py:2351`). The call
runs on the event loop: `Backend.sessions` (`app/src/hage/extension_host.py:736-742`) goes through
`ExtensionHost.on_loop` (`extension_host.py:1647`). The extension thread waits for it.

Search: `grep -rn "sessions.list()\|extension_sessions" app/src/hage` (tests left out).

| Caller | Trigger | Fields it uses |
|---|---|---|
| prose `swept` (`app/src/hage/extensions/prose/daemon.py:123-131`) | each `sweep.done` | `id`, `transcript`, `agentTitle` |
| inferred `swept` (`app/src/hage/extensions/inferred/daemon.py:220-227`) | each `sweep.done` | `id`, `archived`, `transcript`, `live`, `lastActivityAt` (`inferred/daemon.py:254-271`, `350-390`) |
| session-node `Prs.tick` (`app/src/hage/extensions/session-node/daemon.py:165-178`) | every 30 s (`PR_TICK`, `session-node/daemon.py:26`) | `id`, `cwd`, `archived`, `live`, `lastActivityAt`; #613 moves it to `brief` |
| assistant `sessions.py:256`, `sessions.py:291` | on demand (`queue`, `record` commands) | `taskId`, `name` |
| prose `tick` (`prose/daemon.py:153-157`) | every 2 s (`TICK`) | only on its first run, through `swept`; later ticks use `sessions.get` |

No other code calls `extension_sessions(None)`. `daemon.py:4934` reads one session. The fleet
page poll `session.list` (`_rpc_session_list`, `daemon.py:5570`) builds its own rows and is not
in the scope of #612.

## Cost of one snapshot

Method: `/tmp/hage612-scripts/bench_live_snapshot.py` (not committed). It copies `~/.hage/hage.db`
(with `-wal` and `-shm`) to a scratch `HAGE_HOME`, builds a `Daemon` in-process with the five
real adapters and the real record trees (read only), and never serves. Two runs, 9 and 15
calls. The machine had load average 23-42 on 12 cores, with other agents' tests running. No
session was live in the copy, so per-row liveness work is a little lower than on the live
daemon.

| Read | Run 1 median (min-max) | Run 2 median (min-max) |
|---|---|---|
| `extension_sessions(None)`, 1,587 rows | 221.8 ms (162.9-663.8) | 109.8 ms (103.7-266.2) |
| `extension_session_brief(None, [])`, 1,587 rows | 5.9 ms | 3.1 ms |
| `extension_sessions(one id)` | 0.08 ms | 0.04 ms |
| `Store.list()` alone | 32.0 ms | 17.7 ms |
| `copy.deepcopy` of the snapshot | 10.6 ms | 5.7 ms |
| shallow copy (`[dict(r) for r in rows]`) | 0.35 ms | 0.19 ms |
| `session.list` RPC (fleet poll), separate run | 159.0 ms (151.5-352.7) | |

The store copy: 1,587 rows (claude 1,106, agy 245, omp 170, codex 49, pi 17), 29 archived, 15
with no transcript path. The snapshot is 1.09 MB as JSON.

What one snapshot reads (one run under cProfile, cumulative ms, inflated by the profiler):
`_not_resumable` 102 (one scan of the record trees for the per-call `on_disk` index, then
per-row checks), `missing_references` 69 (SQLite queries for each row), `Store.list` 39,
`_attention` 16, `_retained_label` 8, `_agent_title` 5 (adapter `reported_title`, a file read
for some agents), `_liveness` 4, `row_ext` 3. There is no git call and no journal read. The cost
is SQLite rows plus one directory scan, all on the event loop.

## Share of event-loop load

Timed builds a minute on origin/main:

- inferred `swept` and prose `swept`: 1 each per `sweep.done`. The sweep sleeps 60 s
  (`SWEEP_INTERVAL`, `daemon.py:137`) and then sweeps (`_sweep_forever`, `daemon.py:1183-1193`),
  so the period is 60 s plus the sweep time.
- session-node `Prs.tick`: 2 a minute.

That is 4 builds, 0.44-0.89 s a minute at the medians above: 0.7-1.5 % of loop time. For scale,
the fleet page polls `session.list` every 2 s while visible (`POLL_MS`,
`app/src/hage/web/static/fleet.js:7`; 10 s when hidden). At 159 ms a call that is about 8 % of
loop time for one visible page. #612 does not touch that path.

## The stalls in daemon.log

Command: `grep -a -- "handler did not end in" ~/.hage/daemon.log`, grouped by day, extension and
event. `daemon.log` covers 2026-11-11 to 2026-11-21 17:18 (354 lines).

| Day | prose `sweep.done` | inferred `sweep.done` | others |
|---|---|---|---|
| 11-14 | 1 | 0 | assistant `turn.*` 2 |
| 11-15 | 2 | 0 | assistant 3, prose `turn.ended` 1 |
| 11-16 | 85 | 65 | assistant 34, inferred `turn.ended` 3, prose `turn.ended` 2 |
| 11-17 | 21 | 0 | assistant 11, prose `turn.ended` 1 |
| 11-18 | 27 | 0 | assistant `ask.opened` 1 |
| 11-19 | 26 | 0 | |
| 11-20 | 41 | 1 | assistant 1, prose `session.found` 1 |
| 11-21 (to 17:18) | 23 | 1 | assistant 1 |

The log gives no duration. It writes the line when the 5 s limit passes
(`EVENT_TIMEOUT`, `extension_host.py:68`; `_handle`, `extension_host.py:1714-1727`). The handler
thread runs on after that, because a pool thread cannot be stopped. With about 1,440 sweeps a
day, prose passes 5 s on 1.5-3 % of them. The stalls come in groups: on 2026-11-21 at 17:13,
17:15, 17:16 and 17:17, each about 5 s after a sweep.

Why this rules out the snapshot as the cause:

1. The order of the handlers. Handlers of one event run one after the other
   (`_handle`, `extension_host.py:1714-1717`). All extension events go through one worker
   (`_work`, `extension_host.py:1180-1194`). The order is (`order`, load rank, seq)
   (`extension_host.py:491`). Built-in extensions load by id (`_order`,
   `extension_host.py:1280-1283`), so inferred runs just before prose.
2. inferred builds the same snapshot, on the same `sweep.done`, a few hundred ms earlier. Before
   #606 it passed 5 s 65 times on 11-16 (the loop was busy with the Running tier's snapshot
   every second). After #606 it passed 5 s 0-1 times a day.
3. One snapshot costs 0.1-0.66 s in the measurements above.

So the prose 5 s is prose's own work after its snapshot. `swept` calls `_refresh` for every
listed session (`prose/daemon.py:131`). For each session `_refresh_one` (`prose/daemon.py:181`)
does a `stat`, and:

- for each session with no transcript path (15 on the live copy), a `sessions.get` hop to the
  loop (`prose/daemon.py:187-191`);
- for each changed transcript, a `sessions.get` hop, two `transcript_of` hops
  (`extension_host.py:787`), a 64 KiB head read and a 256 KiB tail read in the thread
  (`prose/daemon.py:224-228`, `HEAD_BUDGET` and `TAIL_BUDGET`);
- `hage.state.put` (SQLite) and `session.set` for a changed row.

Each loop hop waits behind the work on the loop at that moment, for example a 159 ms
`session.list`. The 2 s prose `tick` runs the same `_refresh` in another pool thread at the same
time.

### Breakdown measured by #614

Session map558-614 measured prose `swept` in an isolated daemon (1,500 rows, 15 without a path
as on live, 10 writers, a sweep every 20 s; bench `app/tests/bench_prose_tick.py` on branch
`prose-tick-614`, not pushed):

| Load | prose `swept` | `sessions.list` part |
|---|---|---|
| idle loop | p50 114 ms, max 181 ms, 0 late handlers | 71 ms (62 %) |
| a thread holds the GIL 30 % | p50 135 ms | |
| a thread holds the GIL 60 % | p50 151 ms, max 2.8 s | avg 292 ms |
| a thread holds the GIL 100 % | prose `tick` p50 21 s, max 30 s (own CPU 90 ms) | |

prose's own `_refresh` (1,485 stats, about 8 changed reads, about 23 `sessions.get`) is about
40 ms on an idle loop. At 100 % GIL load, about 7.5 s is the stat loop (1,485 stats at about
5 ms each behind the GIL) and the rest is daemon calls that wait on the starved loop. So the
live 5 s overruns are GIL and loop starvation that stretch about 1,500 syscalls and about 40
loop round-trips. They are not the snapshot build. A shared snapshot saves at most about
70-90 ms per caller per sweep on an idle loop and does not remove the warning.

More from the same bench: each sweep makes about 46 `on_loop` calls (1 `list`, about 23 `get`,
about 8 `transcript_of` twice), plus about 40 `session.set` and 8 `state.put`. Under starvation
each stat waits about 5 ms for the GIL and each loop round-trip about 140 ms. At 100 % GIL load a
`swept` over 5 s is common (13 s seen). `ExtensionHost._handle` awaits each `sweep.done` handler
in turn with 5 s each, so inferred and prose run one after the other, not at the same time. The
live log has inferred late at 17:13:51 and prose late at 17:13:57. When inferred is slow, prose
asks for its snapshot more than 2 s after inferred did, so a 2 s window would miss the one
dedupe it could make exactly when the loop is under load.

## How much a 2 s window would dedupe

- prose after inferred, same `sweep.done`: inferred `swept` returns after its snapshot and one
  `stat` per transcript under its lock (`inferred/daemon.py:254-271`). The model work runs in its
  own threads. So the prose call comes well inside 2 s. A window dedupes this build: 1 a minute.
- `Prs.tick` against a sweep build: the 30 s timer (`_tick`, `extension_host.py:1157-1173`) sleeps
  after each tick, and a tick runs `git` and `gh` processes, so its phase drifts against the
  sweep. A tick falls in the 2 s after a sweep build about 2/60 of the time: about 0.07 builds a
  minute. #613 removes this caller.
- assistant on-demand reads: rare, not counted.

Net: about 1 build of 4 a minute, 110-222 ms a minute, 0.2-0.4 % of loop time. After #613 the
window would cut 2 builds a minute to 1. The prose stall would not change, because the build that
the window removes is not the slow part.

## Alternatives

| Option | Loop time saved a minute | Risk | Work |
|---|---|---|---|
| (a) #612 shared 2 s window | ~110-222 ms (1 build) | shared rows, staleness across a sweep (below) | cache in core, test, measurement |
| (b) prose and inferred `swept` on a narrow read | ~200-430 ms (2 builds, less ~10-20 ms for 2 reads) | none for shared rows; new API level | add `transcript`, `agentTitle` to `brief` (or a new read), change two callers |
| (c) no change | 0 | none | none |

Notes on (b):

- `brief` (`extension_session_brief`, `daemon.py:4530-4550`) gives `id`, `agent`, `cwd`,
  `archived`, `live`, `liveness`, `lastActivityAt`. inferred needs `transcript` in addition.
  prose needs `transcript` and `agentTitle`. `transcript` is a row column (`r.transcript_path`),
  so it adds nearly no cost. `agentTitle` calls the adapter's `reported_title`
  (`_agent_title`, `daemon.py:2425-2433`): about 5 ms for all rows in the profile above. prose
  uses it only as the fallback title (`prose/daemon.py:219-222`), and the prose row field
  `title` is prose's own. prose could also take it from `sessions.get` for a changed session
  only, which it calls already (`prose/daemon.py:200-204`).
- prose `swept` has an optional `event` and also runs from `tick` and `found` when
  `_sessions` is None (`prose/daemon.py:123`, `133-136`, `153-155`). The narrow read covers
  those paths too.
- With (b) and #613, no timed caller of the full snapshot is left, so (a) has nothing to dedupe.
- (b) changes the extension API (the extension API level rule in `AGENTS.md`). #613 uses `brief`
  as it is at level 82 and adds no level, so (b) takes its own new level on its own branch.

## Risks of shared rows (if #612 is built anyway)

- Mutation. No built-in consumer writes into a row dict (checked prose, inferred, session-node,
  assistant). But inferred keeps the row dict in its queue (`inferred/daemon.py:269`) and reads it
  later in a worker thread (`inferred/daemon.py:292`, `350-390`). A shared dict would then live
  past the window. `session_form_for` (`extension_host.py:556-562`) gives the same dict for API
  level 20 and up, and a new dict below 20. A shallow copy per caller costs 0.19-0.35 ms; a deep
  copy 5.7-10.6 ms. The rows hold nested dicts (`retained`), so only a deep copy or a frozen
  form is safe against a future consumer that writes.
- Staleness across a sweep. The sweep changes `live_pids` and liveness just before
  `sweep.done` (`daemon.py:1290-1318`). If `Prs.tick` builds 1.9 s before a sweep, prose and
  inferred would get rows from before the sweep. The cache must be dropped on each sweep (key it
  on `swept_at`), and also on archive, adopt, forget and liveness changes, or a caller can see a
  state change late by up to 2 s. `sessions.get` stays fresh, and the `found` handlers use it
  (`prose/daemon.py:133-141`, `inferred/daemon.py:213-218`).
- Memory: one 1.09 MB snapshot kept for 2 s. Not material.

## Recommendation

**Do not build #612.** It saves 0.2-0.4 % of loop time, and it does not touch the prose 5 s
stall that motivated it. It adds a cache with invalidation and shared-row rules.

Do instead:

1. Finish #614. Its measurement (above) shows that the prose `swept` 5 s is GIL and loop
   starvation that stretches prose's per-session stats and loop round-trips. The fix belongs
   there: fewer stats and fewer round-trips for each sweep, and less GIL load from other threads.
2. Move prose `swept` and inferred `swept` to a narrow read: `brief` plus `transcript` (and
   `agentTitle` for prose, or take it from `sessions.get` when prose reads a changed session).
   This adds fields to `brief`, so it takes a new API level on its own branch (#613 stays on
   level 82). Then close #612 as not needed.
3. Note for a separate ticket: the fleet page `session.list` poll (159 ms every 2 s for one
   visible page, about 8 % of loop time) is a larger load on the loop than all timed extension
   snapshots together.

## Open questions

- The live snapshot cost with live sessions: the copy had no live session. A live-daemon sample
  needs sudo (`knowledge/hage-daemon-performance.md`) and was not done.
- The real handler durations: the log gives only "more than 5 s". A log line with the duration
  when a late handler ends would show the spread.
- Does a late prose `swept` overlap the next `sweep.done`? The thread runs on after the 5 s
  limit, and the groups of stalls a minute apart suggest it can.

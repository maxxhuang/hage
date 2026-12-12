# More processes for a Toad view open under load

Date: 2026-11-20.

The question: when the machine is under heavy load, a Toad Conversation view takes a long time to
show its content. Can hage put the work into more processes (or threads, if they give more
compute), started and supervised by the root process, to make this faster?

The answer, in short:

- Most of the work of a view open already runs in its own processes. Each browser WebSocket
  starts a Toad app process, and that Toad starts its own `hage acp-proxy` process. The Toad
  process is where the largest cost is (Toad start and Textual widget work, about 0.8 s plus
  1.5-2 s on a heavy history, from earlier research). More processes cannot make that one Toad
  faster.
- The daemon part is one CPU-bound step: the first scan of a large agent transcript. It runs in a
  thread, but it holds the GIL, so it stalls the daemon's event loop. A process pool removes the
  stall (measured) but does not make the scan itself faster, and it adds a 1.6-2.1 s worker start.
- A cheaper change removes almost all of the scan: find the latest compaction with a byte search
  from the end of the file, and parse only from there. On a 117 MB claude transcript this gave
  the same 609 replay updates in 0.07-0.10 s against 1.7-2.5 s (measured).
- When the machine is saturated (load 30 to 140 on 12 cores), more processes do not get more CPU.
  The OS scheduler is the limit, not the GIL.

Recommendation: build the backward compaction search first. Move the journal load off the event
loop. Keep a process pool as a second step, only for scans that have no compaction to start from.

## Prior work (not proposed again)

| Change | Result | Source |
|---|---|---|
| #543, #606, #612-#614: full session snapshots off the event loop | `session.list` 2161 to 105 ms; loop lag p99 68-82 to 3-5 ms | `knowledge/hage-daemon-performance.md` |
| #559 lazy closed-tool details, #561 batched replay paint | time to last line 5.22 to 2.40 s; browser 2348 to 1780 ms | `knowledge/toad-session-loading-performance.md` |
| #560, #562, #563, #564: input hold, recent-text preview, kept views, panel switch | preview text in 45-65 ms; warm switch 173 to 17 ms | same |
| #605, #631: LRU of replay scans, append-only read on a repeat open | 107 MB transcript: first open 1,686 ms, next 7 ms and 1 ms | same |
| #607 titles-only tool bodies | measured, not built: about 20-25 ms of a 1.5-2 s open | `docs/research/toad-titles-only-replay.md` |
| #611 one Toad log per session | stops 5.5 GB of log growth | same |

The first open of a large transcript still parses all of it. #605 made only the repeat opens
cheap (`knowledge/toad-session-loading-performance.md`, section "Evaluation of #605, #606, #607").

## The code path of a view open

Processes, from the browser to the transcript:

1. `hage web` is its own process (`app/src/hage/cli.py:926`, `_web` at `cli.py:42`). It is not
   the daemon. It starts one textual-serve server process per session:
   `Conversations._start` (`app/src/hage/web/conversation.py:333`) runs
   `toad acp <proxy> --serve` through `launch` (`web/conversation.py:124`).
2. textual-serve starts one Toad app process for each WebSocket (`AppService` at
   `textual_serve/server.py:329`, `create_subprocess_shell` at `textual_serve/app_service.py:94`,
   in the installed `batrachian-toad` tool environment).
3. That Toad starts `python -m hage acp-proxy <session>` as its ACP agent
   (`app/src/hage/toad.py:154`, `cli.py:930`). The proxy calls `session.watch` on the daemon
   with `fromCompaction`, `fold` and `limit` 250 (`app/src/hage/acp_proxy.py:383`).
4. At the same time the page asks `GET /api/sessions/{id}/recent` (`web/__init__.py:813`). It
   also calls `session.watch` with `fromCompaction`, with a 5 s timeout (`RECENT_WAIT`,
   `web/__init__.py:82`).
5. In the daemon, `_rpc_session_watch` (`app/src/hage/daemon.py:5809`):
   - `self.journal.read` (`daemon.py:5841`) loads and parses the whole journal file
     (`journal.py:113`, `_load` at `journal.py:167`). **On the event loop.**
   - `_transcript_before` (`daemon.py:5896`) shares one in-flight read per key between the
     proxy and the preview (`_replay_reads`), and calls `_replay_scan` (`daemon.py:5940`).
   - `_replay_scan` calls `adapter.read_session` in the default thread pool
     (`run_in_executor(None, ...)`, `daemon.py:5952`) in 64 MB steps
     (`TRANSCRIPT_REPLAY_BUDGET`, `daemon.py:204`) to the end of the file, and keeps the tail
     from the latest compaction (`_replay_tail`, `daemon.py:352`). The result is kept in an LRU
     of 10 (`REPLAY_SCANS`, `daemon.py:209`).
   - `read_session` is `FileSource.read` (`adapters/files.py:148`), which is `read_delta`
     (`adapters/transcripts.py:131`): one `readline` and one `json.loads` per record
     (`transcripts.py:185`), then the agent's normalizer (claude: `claude_updates`).
   - `folded`, `_latest_updates` (`daemon.py:399`) and one `send` per update with JSON encode
     (`daemon.py:5860`) run on the event loop.
6. The proxy converts each update and writes it to Toad's stdin. Toad parses, mounts widgets and
   paints.

Where each kind of work runs today:

| Work | Kind | Where |
|---|---|---|
| Transcript scan (`read_delta`, `json.loads`, normalize) | CPU, with some file I/O | daemon, default thread pool, holds the GIL |
| Journal load (`journal._load`), up to `JOURNAL_LIMIT_MB` 20 | CPU (JSON) | daemon, **event loop** |
| Fold, cut, encode and send of 250-700 updates | CPU, small | daemon, event loop |
| Extension handlers (prose, inferred sweeps) | mixed | daemon, `ThreadPoolExecutor(8)` (`extension_host.py:75`, `:1087`), same GIL |
| Proxy convert and write | CPU, small (about 9 ms for 4 MB, #607) | `acp-proxy` process |
| Toad start, JSON, widgets, CSS, layout | CPU, largest | Toad process, one per view |

Interpreter: `requires-python = ">=3.14"` (`app/pyproject.toml:11`). The project venv and the
Toad tool venv are both CPython 3.14.3 with the GIL (`sysconfig Py_GIL_DISABLED` is 0).
`multiprocessing.get_start_method()` is `spawn` (macOS). The machine is an Apple M4 Pro, 12 cores
(8 performance, 4 efficiency).

## Measurements

All runs used read-only copies in `/tmp`: one 117.3 MB claude transcript (52,569 records, 29
compactions, the latest at byte 111.9 M) and the largest hage journal (23.3 MB, 311 entries). No
daemon, no session and no `~/.hage` process was touched. The load average was 30 to 40 on 12
cores during all runs (agent work and test runs from other sessions), so the wall times spread.
The scripts were throwaway and are not in the repo; the method is in "Reproduce".

Where the time of a first scan goes (stdlib, three runs):

| Phase | Time |
|---|---|
| read and decode lines | 0.26-0.28 s |
| `json.loads` of 52,569 records | 0.80-1.80 s |
| `claude_updates` normalize | 0.09-0.20 s |
| Full `_replay_scan` equivalent, wall (5 runs) | 1.74-2.53 s, median 1.95 s |
| Same, CPU | 1.10-1.28 s, median 1.22 s |

`json.loads` is 70-80% of the scan. The kept replay is 609 updates, 1.40 MB as JSON.

GIL effect on the event loop. A 5 ms ticker on the loop while the scan runs in a thread or in a
process pool worker (warm). Three rounds each:

| Variant | Wall | Loop lag p99 | Loop lag max |
|---|---|---|---|
| 1 scan, thread | 1.89-3.12 s | 90-122 ms | 98-191 ms |
| 1 scan, process | 1.65-3.73 s | 19-26 ms | 22-41 ms |
| 2 scans at once, threads | 5.46-7.33 s | 93-168 ms | 161-240 ms |
| 2 scans at once, processes | 3.49-4.31 s | 28-34 ms | 41-51 ms |

A process worker keeps the loop responsive (p99 about 4-5 times lower). It does not make one scan
faster. Two scans at once gain from two processes only when free cores exist: in a separate run,
two full parses in two processes took 6.2 s against 2.9 s for one, so at that moment the machine
gave no extra core.

Process pool costs:

| Cost | Measured |
|---|---|
| Start one `spawn` worker, no hage import | 507 ms |
| Start one worker that imports `hage.daemon` | 2,126 ms |
| Import `hage.daemon` in a new interpreter | 1.48-2.40 s |
| Import only `hage.adapters.transcripts` and the claude normalizer | 1.25 s (it pulls `acp` and pydantic through `hage.agent_api`, `agent_api.py:16`) |
| Pickle round trip of the kept 609 updates (1.30 MB) | 1.7 ms |
| Pickle round trip of all 16,845 updates (23.9 MB) | 178 ms |
| A task on a warm worker | 0.44 ms |

So a worker must return only the kept tail and the cursor, not all updates, and it must start
before the first open.

Subinterpreters (`InterpreterPoolExecutor`, Python 3.14): a pool started in 69 ms, but the scan
failed: `ImportError: module pydantic_core._pydantic_core does not support loading in
subinterpreters`. The transcript reader imports pydantic through `hage.agent_api`.

Faster JSON: `orjson` 3.13.0 against stdlib `json.loads` on the same 52,569 lines, three pairs:
0.72-1.30 s against 1.95-2.89 s (about 2-3 times faster under this load). Not a hage dependency
today.

Backward search for the latest compaction: `mmap.rfind(b'"subtype":"compact_boundary"')`, back to
the line start, then `read_delta` from that offset and `_replay_tail`:

| Step | Time |
|---|---|
| `rfind` over 117 MB | 6.7-36.4 ms |
| Parse from 111.9 MB to the end | 0.063-0.095 s |
| Result against the full scan | 609 and 609 updates, identical JSON |

That is about 20 times less work, and no loop stall worth a pool.

Journal load on the loop: the 23.3 MB journal took 0.10-0.45 s to read and parse; `folded` took
1-2 ms. 117 journals, 289 MB in total. Each open of such a session blocks the event loop for that
time, for every other client too.

## Options

### a. A daemon-owned `ProcessPoolExecutor` for the scan

- Fact: the arguments and the result are pickled; a worker that ends abruptly raises
  `BrokenProcessPool`; 3.14 adds `terminate_workers()` and `kill_workers()`
  ([concurrent.futures](https://docs.python.org/3.14/library/concurrent.futures.html)).
- Fact: macOS uses `spawn` by default since 3.8, because `fork` can crash when system libraries
  start threads ([multiprocessing](https://docs.python.org/3.14/library/multiprocessing.html)).
  A worker re-imports its modules: 1.6-2.1 s measured.
- Gain (measured): loop lag p99 during a scan 90-170 ms down to 20-35 ms. Scan time: none on a
  saturated machine; two parallel scans finish faster when free cores exist.
- Cost: about 1.6-2.1 s per worker start, and 50-100 MB per idle worker (inferred from the
  imports; not measured). The `_replay_scans` cache and the cursor stay in the daemon; only
  `(path, cursor, budget)` goes in and `(updates tail, cursor)` comes out (1.7 ms pickle).

### b. One worker subprocess per view, supervised by the daemon

Already done in effect: each view has its own Toad process and its own `acp-proxy` process. A
third per-view process for the scan would pay the 1.6-2.1 s start on every cold open, which is
as large as the scan it removes. It also duplicates the scan for two views of one session, which
`_replay_reads` now shares. Not recommended.

### c. Split `hage web` from the daemon

Already split: `hage web` and `hage daemon` are separate processes (`cli.py:920`, `cli.py:926`).
Nothing to do.

### d. Threads and free-threading

- `json.loads` and the normalizer are Python and C code that hold the GIL. The measured loop lag
  with a thread scan shows that. File reads and `sqlite3` release the GIL while they wait, but
  they are a small part here (read and decode 0.27 s of about 1.2 s CPU).
- More threads in the daemon add no compute with the GIL.
- Free-threaded 3.14t: the build exists; single-thread overhead is about 1% on macOS aarch64; an
  extension module that does not declare support turns the GIL back on with a warning
  ([free-threading HOWTO](https://docs.python.org/3.14/howto/free-threading-python.html)).
  `pydantic-core` 2.50.5 and `websockets` 17.4 publish `cp314t` macOS wheels on PyPI (checked
  with the PyPI JSON API). Not checked: uvicorn's optional C deps, every extension's thread
  safety, and hage's own shared state (the daemon's dicts and the extension host assume the GIL).
  High risk for a gain the backward search gets at no risk.

### e. Subinterpreters (`InterpreterPoolExecutor`)

Not viable now: measured `ImportError` for `pydantic_core`. It would need a reader module that
does not import `acp` or pydantic. Arguments and results are pickled as with processes
([concurrent.futures](https://docs.python.org/3.14/library/concurrent.futures.html)).

### f. Not concurrency

- **Backward compaction search** (not done; the current code reads forward to the end in 64 MB
  steps, `daemon.py:5940`): 0.07-0.10 s against about 2 s, identical result, measured.
- **Journal load off the loop** (not done; `daemon.py:5841` is synchronous): removes a 0.1-0.45 s
  stall on the loop for each open of a large journal. A cache of the parsed journal by size and
  mtime would also remove the repeat cost (inferred).
- **orjson**: 2-3 times faster `json.loads`, a new compiled dependency. Smaller gain than the
  backward search, and it still holds the GIL.
- **Precomputed replay on disk** (persist `_replay_scans`): helps the first open after a daemon
  restart only. Less useful once the scan is 0.1 s.

## Recommendation

1. **Backward compaction search, per adapter** (expected: first open of a large compacted
   transcript about 2 s to about 0.1 s; measured on one claude file).
   - Add an optional adapter method, for example `latest_compaction_offset(path) -> int | None`.
     claude searches for `"subtype":"compact_boundary"` (`extensions/claude/transcripts.py:93`);
     codex, agy, omp and pi have their own compaction records (`extensions/codex/transcripts.py:90`,
     `extensions/agy/transcripts.py:126`).
   - Parse the candidate line and accept it only if its normalizer returns a compaction; else
     search further back. This guards against the text inside a tool result.
   - `_replay_scan` starts its first read at that offset with a cursor for it, then runs
     `_replay_tail` as now. The `_replay_scans` cache and append-only repeats stay as they are.
   - Fall back to the forward scan when the adapter has no method or finds no compaction.
   - Add the method to `docs/agents/adding-a-coding-agent.md` (a per-agent fact).
2. **Journal load off the loop**: run `journal.read` in `asyncio.to_thread` in
   `_rpc_session_watch`. Expected: no loop stall of 0.1-0.45 s per open of a large journal
   (measured load time; the stall removal is inferred).
3. **Then, only if a measurement still shows loop stalls from scans without a compaction** (full
   history, a terminal Toad from the start, sessions that never compacted): a small process pool.
   - Owner: a new `app/src/hage/scan_pool.py`, created in `daemon.run` (`daemon.py:6125`), 1-2
     workers, `max_tasks_per_child` unset, started at daemon start so the 1.6-2.1 s import is not
     on a view open.
   - The worker function takes `(agent, path, cursor, budget)` and imports only the adapter's
     reader. It returns `ReadResult` with the updates tail cut by `_replay_tail`.
   - On `BrokenProcessPool`: log it, make a new pool, and run that one scan in the thread pool
     (today's path). The view still opens.
   - On daemon stop: `shutdown(cancel_futures=True)`, then `kill_workers()` after a short wait.
     If the daemon dies, a worker is expected to end when its call queue pipe closes; this is
     inferred, not tested, so the build must test it and must not leave orphan workers.
   - Add a doctor check or a log line for the pool's state (concern list in
     `docs/agents/cross-cutting-concerns.md`).

Expected gain, all items: the daemon part of a cold open of a large compacted session drops from
about 2 s to about 0.1-0.2 s, and the event loop stays responsive for other clients. The Toad
part (about 0.8 s start plus widget work) does not change; it already runs in its own process,
and on a saturated machine nothing in hage gives it more CPU.

Risks:

- A compaction marker string inside a non-compaction record. The parse-and-check step covers it.
- An agent that rewrites its file in place (omp). The cursor checks in `read_delta`
  (`transcripts.py:131`) still apply.
- The pool (item 3) adds memory per worker and a supervision path that must be tested with a
  killed worker.

Measured: all numbers in "Measurements". Inferred: worker memory, the journal stall removal, the
gain on agents other than claude, and the end-to-end view-open time (not measured in a browser).

## Open questions

- How often does a heavy session have no compaction? Then only item 3 helps.
- Is the remaining delay under load mostly Toad (CPU starved by the machine) or the daemon? A
  browser timing with the backward search built would tell.

## Reproduce

Copy a large transcript to `/tmp` and, with `app/.venv/bin/python`:

- Time `read_delta(path, cursor, claude_updates, TRANSCRIPT_REPLAY_BUDGET)` in a loop with
  `_replay_tail(..., size, True)` until `truncated` is false (the `_replay_scan` loop).
- For the loop lag, run that function with `run_in_executor` in a `ThreadPoolExecutor` and in a
  warm `ProcessPoolExecutor` while a task measures `asyncio.sleep(0.005)` overshoot.
- For the backward search, `mmap.rfind` the marker, `rfind(b"\n")` to the line start, build a
  `Cursor(offset, st_ino, st_size, head_hash(path, head_window(offset)))`, `read_delta` from
  it, `_replay_tail`, and compare `json.dumps(sort_keys=True)` with the full scan.

Do not commit a copied transcript or journal: they hold private data.

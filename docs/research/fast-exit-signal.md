# Research: a fast exit signal for a foreign session's process

Date: 2026-10-11. Issue: maxxhuang/hage #157 (map #127). Feeds #156 (hand over a live session)
and the one-writer guard of #145.

Versions: claude 2.1.285, omp 17.4.0, pi 0.80.3, agy 1.3.3, macOS (Darwin 25.6.0).

Evidence tags: **[M]** measured on this machine; **[D]** documented (man page or vendor docs);
**[R]** read in hage's source; **[I]** inferred.

## Answer

1. **hage already sees an exit within ~2 s once it has the pid.** `Daemon._watch_pids_forever`
   runs `kill(pid, 0)` on every known pid each `PID_CHECK_INTERVAL` = 2 s
   (`app/src/hage/daemon.py`, `_drop_exited`) **[R]**. The 60 s sweep is not the exit bound. It
   is the bound on **learning the pid** of a session that started after the last sweep.
2. **kqueue `EVFILT_PROC` / `NOTE_EXIT` works on a process that is not hage's child** **[M]**,
   also on a root-owned pid (registration accepted). It fires at the exit itself (0.3 ms after
   SIGTERM on a `sleep`). The daemon's asyncio loop can wait on it: put the kqueue fd in
   `loop.add_reader` **[M]**. `kill(pid, 0)` cannot see a zombie as gone: with a parent that did
   not reap for 3 s, kqueue fired after 1 ms and `kill(pid, 0)` said "alive" for 3.0 s **[M]**.
3. **claude: a resume right after the process exit is safe.** The exit `last-prompt` record is
   written 1.7 to 1.9 s **before** the pid goes away, and nothing writes the transcript after
   the exit (6 s watched) **[M]**. But the heartbeat `~/.claude/sessions/<pid>.json` is removed
   **before** that write (5 ms before it), so heartbeat removal and `claude agents --json` are
   **not** exit signals. Wait for the process.
4. **agy's `presence/<id>.lock` is a kernel advisory lock** (a `flock`-type lock: `F_GETLK`
   reports a write lock with `l_pid = -1`; `flock(LOCK_SH|LOCK_NB)` gets `EAGAIN`) **[M]**. The
   kernel frees it at exit; the file stays on disk. So `F_GETLK` on the file is a liveness test
   with no `lsof` and no pid, and it does not take the lock.
5. **Recommended single mechanism:** one kqueue `NOTE_EXIT` watch per pid that hage learns,
   in place of the 2 s `kill(pid, 0)` poll. For a hand-over, find the pid fresh at the click
   (per agent, below), send SIGTERM, and await `NOTE_EXIT`.

## 1. kqueue on a foreign process

**[D]** `man 2 kqueue`, `EVFILT_PROC`: "If a process can normally see another process, it can
attach an event to it." `NOTE_EXIT`: "The process has exited." `NOTE_EXITSTATUS`: "The process
has exited and its exit status is in filter specific data. Valid only on child processes and to
be used along with NOTE_EXIT."

**[M]** Probes (`select.kqueue`, Python 3.14):

| Probe | Result |
|---|---|
| Watch a `sleep` that another process started; that parent kills it and reaps after 3 s | `NOTE_EXIT` 0.001 s after the kill, `data = 0xf` (signal 15). `kill(pid, 0)` "alive" until the reap, 3.007 s |
| Register on a root-owned pid (`launchd` child, pid 547) | registration accepted (not waited on) |
| asyncio: kqueue fd in `loop.add_reader`, watch a grandchild (`sh -c 'sleep 30 & …'`) | `('exit', 15)` 0.3 ms after SIGTERM |
| Register on a pid that has already exited | `ProcessLookupError` (ESRCH) |

- `NOTE_EXITSTATUS` returned the wait status on non-child processes in every run (table in §2),
  against the man page's "valid only on child processes" **[M]**. It gives hage the
  `exited-clean` / `exited-crashed` split of [Liveness](../../GLOSSARY.md) for foreign
  sessions, which `kill(pid, 0)` cannot. Do not depend on it until it is re-checked on another
  macOS version **[I]**.
- A registration that raises ESRCH is an exit already done. A kqueue watch binds to the
  process at registration, so pid reuse can only fool hage **before** it registers: check the
  start time at that point (claude's heartbeat has `procStart` and `startedAt`; else
  `ps -o lstart= -p <pid>`) **[M]** (fields), **[I]** (the check).

## 2. Measured exit timings

Method: each agent ran as a TUI under a pty. A launcher process was its parent and reaped it at
once, like a terminal shell. A separate watcher process (not the parent) held a kqueue
`NOTE_EXIT` watch, polled `kill(pid, 0)` and polled the session files every 5 ms. claude, omp,
pi and agy each got one cheap prompt ("Reply with the single word ok"; claude on haiku) so a
session record existed. Times are seconds.

| Agent | End | Signal → `NOTE_EXIT` | `data` | `kill(pid,0)` after kqueue | Files at exit |
|---|---|---|---|---|---|
| claude | SIGTERM | 2.184 | `0x8f00` (exit 143) | 0.000 | heartbeat removed −1.917; transcript `last-prompt` + `cost-state` −1.912 |
| claude | `/exit` | 2.211 | `0x0` | 0.000 | heartbeat rewritten −2.199, removed −1.800; transcript writes −1.794 to −1.682 |
| claude | SIGHUP | 2.122 | `0x8100` (exit 129) | 0.000 | heartbeat removed −1.858; transcript −1.852 |
| claude | SIGINT (one) | 2.136 | `0x0` | 0.000 | heartbeat removed −1.875; transcript −1.863 |
| claude | SIGKILL | 0.013 | `0x9` | 0.000 | none: heartbeat stays, no exit `last-prompt` |
| omp | SIGTERM | 0.117 | `0x8f00` | 0.000 | `session_exit` (`sigterm`, `signal`) −0.111 |
| omp | `/exit` | 0.238 | `0x0` | 0.000 | `session_exit` (`dispose`, `normal`) −0.214 |
| omp | SIGKILL | 0.009 | `0x9` | 0.006 | none |
| pi | SIGTERM | 0.060 | `0x0` | 0.000 | none |
| pi | `/quit` | 0.175 | `0x0` | 0.000 | none |
| pi | SIGKILL | 0.007 | `0x9` | 0.000 | none |
| agy | SIGTERM | 0.065, 0.069 | `0x0` | 0.000 | conversation `.db` checkpointed, `-wal`/`-shm` removed, −0.065; lock file unchanged |
| agy | SIGKILL | 0.008 | `0x9` | 0.000 | none; `-wal` stays |

("−x" = x seconds before `NOTE_EXIT`.) After `NOTE_EXIT`, no watched file changed in the 6 s
that followed, in any run **[M]**. claude's MCP and helper children (6 per process) were gone
after its exit **[M]**.

Notes:

- claude's ~2.1 s shutdown is spent **after** its last transcript write. This machine's claude
  starts several MCP servers; the time may differ with fewer **[I]**.
- `kill(pid, 0)` matched kqueue to ≤6 ms here only because the parent reaps at once. The 2 s
  poll adds 0 to 2 s on top **[R]**.
- omp was run with `--no-extensions`, pi with `--no-extensions --session-dir <scratch>`, so
  the live daemon's extension socket was not used. The extension's drop is already measured at
  ≤0.02 s after `/quit`, `/exit` or SIGKILL (`docs/agents/adding-a-coding-agent.md`, "Exit
  bound", 2026-10-10).
- pi 0.80.3 wrote **no** exit record at SIGTERM or `/quit` (3 of 3 runs). omp writes
  `session_exit` without any extension, so it is omp core **[M]**.

## 3. claude: the `last-prompt` race

- [acp-two-writers](acp-two-writers.md): the CLI resumes from the `leafUuid` of the last
  `last-prompt` record, and claude writes one after each turn and again at exit **[R]**.
- **[M]** In all four graceful ends the count of `last-prompt` records went from 3 to 4, and
  the record was written 1.68 to 1.91 s before `NOTE_EXIT`. A process cannot write after
  `NOTE_EXIT`, and no child survived it. So **a resume that starts after `NOTE_EXIT` reads the
  final record**.
- **[M]** The heartbeat is removed first (−1.80 to −1.92 s), then the transcript is written
  (6 to 12 ms later). `claude agents --json` lists processes from the same heartbeats (it
  gives the same `pid`, `sessionId`, `status` fields, 0.135 s per call) **[M]**, so it drops
  the session before the write too **[I]**. A resume started on heartbeat removal can race the
  exit write. Use the process.
- **[M]** SIGKILL writes no exit `last-prompt`. The after-turn one stays, so a resume continues
  from the last finished turn. A turn that was running is cut. SIGKILL also leaves
  `sessions/<pid>.json` and its `.key`; in this run they were gone about a minute later
  (who removed them was not seen).
- Before the trust dialog is answered, claude writes no heartbeat **[M]**. The dialog's default
  is "No, exit".

## 4. How hage knows the pid of a foreign session

| Agent | Route today [R] | At the moment of a hand-over [M] |
|---|---|---|
| claude | sweep: `~/.claude/sessions/<pid>.json` (`recognize_process`), every 60 s | glob `~/.claude/sessions/*.json` for the `sessionId`, then `kill(pid,0)` and `procStart`: 0.024 s for 29 files. No `ps` or `lsof` |
| omp | extension `hold` (`pid` at `session_start`, `held_pids`); else the sweep's `lsof` of the held transcript, or argv `--resume=` | the extension's pid; else `lsof -t <transcript>` (a single-file `lsof` took 0.27 s here). Before the first prompt there is no transcript, so nothing to resume |
| pi | extension `hold` only; pi never holds its file open | the extension's pid. Without the extension there is no route |
| agy | sweep: `lsof` for a held `presence/*.lock`; argv `--conversation`; also the hook's `parentPid` (`hook_parent_is_agent`), but only when a hook fires | `F_GETLK` on `presence/<id>.lock` says live or not with no pid (µs, does not take the lock). For the pid: `lsof -t <lock>` (0.27 s), or the hook's `parentPid` |

The presence lock exists only after the first prompt; agy also shows a trust dialog in a new
folder (default "Yes") **[M]**. The lock file is never deleted at exit, so its existence says
nothing (264 lock files for a few live agy processes on this machine) **[M]**.

**Gap that matters for the guard [R]:** `live_pids` is rebuilt only by the sweep. A terminal
that resumes a session in the minute after a sweep is not in it, so a guard that reads
`live_pids` can miss a live writer. Look it up fresh, as in the right column.

## 5. Recommendation

One mechanism: **a kqueue `NOTE_EXIT` watch per known pid**, owned by the daemon's event loop.

- Register when hage learns a pid: the sweep, the extension `hold`, agy's hook `parentPid`, and
  the fresh lookup of §4. ESRCH at registration means the process is gone.
- It replaces `_watch_pids_forever` and its 2 s `kill(pid, 0)` poll: about 0 latency, no
  zombie blind spot, and an exit status. The extension hold stays: it names the session and
  its pid, which kqueue cannot.
- Hand-over: look up the pid fresh (§4), register the watch, send SIGTERM, await `NOTE_EXIT`
  with a timeout, then resume. Do not resume on heartbeat removal, on `claude agents`, or on
  a lock file's absence.

## 6. What this changes for #156

- The wait for the exit is short: claude 2.1 to 2.2 s after SIGTERM, SIGHUP, SIGINT or
  `/exit`; omp, pi and agy under 0.25 s **[M]**. A hand-over can wait in the request with a
  spinner; it does not need the 60 s sweep.
- SIGTERM ends all four cleanly, with their exit records (claude `last-prompt`, omp
  `session_exit`, agy WAL checkpoint). Prefer it to SIGKILL, which loses those and cuts a
  running turn. Keep SIGKILL as a fallback after a timeout **[M]**.
- The guard must look the pid up at the click (§4), not trust the last sweep **[R]**.
- pi without hage's extension has no pid route, so hage cannot hand it over or guard it **[R]**.
- With `NOTE_EXITSTATUS`, hage can tell a user's `/exit` (status 0) from a signal.

## Method and cleanup

- Read: `app/src/hage/daemon.py` (sweep, `_watch_pids_forever`, `_hold`, `hook.permission`),
  `discovery.py`, `hook_shim.py`, the four adapters; `man 2 kqueue`, `man 2 fcntl`; earlier
  notes [acp-two-writers](acp-two-writers.md), [acp-foreign-sessions](acp-foreign-sessions.md),
  [agy-column](agy-column.md).
- Ran: 5 claude, 3 omp, 3 pi, 3 agy throwaway TUI sessions in
  `$(getconf DARWIN_USER_TEMP_DIR)hage157/`, plus 5 runs that ended at a trust dialog, before a
  prompt, or at a setup error. Every end was sent to an exact pid the launcher started and that `ps` showed as
  the agent. On the user's live agy process: `lsof -t` and `F_GETLK` on its lock only
  (read-only; `flock(LOCK_SH|LOCK_NB)` failed with `EAGAIN`, so no lock was taken).
- Side effects removed: the claude project folder of the scratch dir and each session's
  `session-env/` and `transcript-uploader/` entry; the omp sessions folder of the scratch dir;
  agy `brain/`, `annotations/`, `conversations/*.db*` and `presence/*.lock` of the two
  conversations; one stale claude `.key`; the pi sessions (in the scratch dir); the scratch
  dir; the 10 rows the live hage daemon adopted (`hage forget`, so 10 tombstones remain).
- Side effects left: 6 lines in `~/.claude/history.jsonl`, 2 in agy `history.jsonl`, agy
  `conversation_summaries.db` rows, claude's and agy's trust entries for the scratch folder
  (files the live agents write; not edited). A claude `SessionStart` hook on this machine
  uploads transcripts; the 5 claude transcripts may have been uploaded.

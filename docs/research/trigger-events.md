# The events hage can see for a trigger

Research for ticket [#165](https://github.com/maxxhuang/hage/issues/165), part of the map
[#163](https://github.com/maxxhuang/hage/issues/163) (Notes, todos and triggers). Read only: the
source and its tests at `3d56594`. Paths are under `app/src/hage/` unless they start with `tests/`
(that is `app/tests/`). No daemon or agent was started or changed.

Terms are from `GLOSSARY.md`: **derived** (hage sets it from evidence: a file, a process check),
**reported** (the agent says it about itself), **Drives**, **Ask**, **Liveness**, **Activity**.
"Created" is a session hage started (`origin = created`); "foreign" is one hage adopted.

## Short answer

1. **hage has no event bus.** Each event below exists only as a point in the code: a store write,
   a future that resolves, a hook RPC, or a timer. The one stream is `LiveSession.publish`
   (`daemon.py:258`), and only sessions hage drives have one. A trigger needs **new code in all
   cases**: one internal place where the daemon emits a typed event. The table says where the
   emit point is and how much more work each event needs.
2. **The fast, reliable events are the app's own acts and the agent's own reports to hage**:
   ask raised, ask answered, a created session's turn end and exit, session created, task
   changed. These have no lag (same call).
3. **Everything about foreign sessions rides on two clocks**: the **sweep** every 60 s
   (`daemon.py:68`, `SWEEP_INTERVAL`) and the **pid check** every 2 s (`daemon.py:71`). A
   foreign turn end is seen up to about 60 s late, and a foreign exit is seen within 2 s only
   if the sweep (or a hook) already knew the pid.
4. **There is no clock tick and no idle detector.** Both are new code. Idle can be derived from
   data hage already keeps (`last_activity_at`, the turn rows).
5. **A daemon restart loses in-memory events.** Pid drops, held-connection drops and futures are
   not stored. Events that are rows in the store (turns, asks, task events, exits hage watched)
   can be found again after a restart by a scan of the store.

## The table

Latency is from the moment the thing happens to the moment the daemon has it in memory or in
the store. "Emit point" is where a trigger hook would go.

| event | created sessions | foreign sessions | source | latency | derived / reported | emit point | new code |
|---|---|---|---|---|---|---|---|
| **Ask raised** (permission or question) | yes: ACP gate (claude, omp); agy hook | yes, where a hook is installed: claude `PermissionRequest`, agy `PreToolUse`, omp extension (observe only) | ACP `session/request_permission`; hook RPC `hook.permission` | none (same call) | reported | `_gate_for` `daemon.py:752`; `_rpc_hook_permission` `daemon.py:1116` | emit only |
| **Ask answered** (in hage) | yes | yes | `ask.answer` RPC | none | app's own act | `_rpc_ask_answer` `daemon.py:912` | emit only |
| **Ask ended elsewhere / cancelled / unreachable** | yes | yes | ACP `$/cancel_request`, turn end, exit; hook events (claude `PostToolUse*`, `PermissionDenied`; agy `PostToolUse`, `Stop`, `PreInvocation`; omp `tool_approval_resolved`); deadline timer; hook drop | none to ~1 s (`DROP_WAIT`, `adapters/claude_hook.py:52`); deadline 10–3000 s (`daemon.py:76`) | reported (agent's own record), or derived (process gone) | store calls `end_elsewhere`, `cancel_ask`, `mark_unreachable` (`store.py:735-799`) | emit only; many call sites, so emit from the store |
| **Turn end** | yes: the prompt future resolves with the agent's `stopReason` | yes, derived from the transcript by `TurnIndex` | ACP / stream-json reply; transcript scan | created: none. Foreign: up to ~60 s (sweep) plus the scan | created: reported. Foreign: derived from a reported marker (claude `end_turn`, omp/pi `stopReason`); agy end is **inferred** and can reopen | `_turn_ended` `daemon.py:872` / `daemon.py:2025`; `TurnIndex.scan` → `store.save_turns` (`turns.py:263-275`) | emit; for foreign, a diff of turn rows (open → closed) |
| **Turn start** | yes: `session.prompt` | yes, by `TurnIndex` | RPC; transcript scan | created: none. Foreign: ~60 s | created: app's own act. Foreign: derived | `_rpc_session_prompt` `daemon.py:2013`; `TurnScan._start` (`turns.py:151`) | emit |
| **Session exit** | yes: ACP process `wait()` → `session_exit` (`adapters/acp_client.py:123`); agy `_die` (`adapters/agy_session.py:195`); app stop → `exited-clean` | partly: pid gone from `live_pids` (2 s check), or omp/pi held connection drops (instant). **Not stored**; liveness reads `unknown` | process wait; `kill(pid, 0)`; socket drop; omp `session_exit` record in the transcript | created: none. Foreign: ≤2 s once the pid is known; the pid is known only after a sweep (≤60 s) or a hook | derived (process fact). omp's transcript record is reported | `_exited` `daemon.py:820`; `_rpc_session_stop` `daemon.py:2038`; `_drop_exited` `daemon.py:462`; `_hold` `daemon.py:1409` | emit; foreign exit also needs a record (today it is only a pid removed from a dict) |
| **Session started / adopted** | yes: `session.new` (with `parentId` and `forked` for a spawn) | yes: adopted at the sweep (≤60 s), or at once by a hook (claude/agy ask, omp/pi `session_start`) | RPC; `ps` + `lsof` + file scan; hook | created: none. Foreign: ≤60 s, or none with a hook | created: app's own act. Foreign: derived (process, files) | `store.create_session` `daemon.py:1901`; `_adopt` `daemon.py:579`; `_session_for_hook` `daemon.py:1527` | emit |
| **Session resumed** | yes | no (foreign is never resumable, `daemon.py:2377`) | RPC / implicit on prompt | none | app's own act | `_resume` `daemon.py:2090` | emit |
| **Task changed** (created, renamed, described, roots, launch cwd, archived, unarchived, deleted, session assigned / unassigned) | n/a | n/a (rule filing at adopt time also writes `assigned`) | store `task_event` table | none | app's own record (human or rule; `by` says which) | `store.record_task_event` `store.py:1084` | emit only; the rows are already a log |
| **Session described / archived / forgotten** | yes | yes | RPC | none | app's own act | `_rpc_session_describe` `daemon.py:1792`, `_rpc_session_archive` `daemon.py:1782`, `_rpc_session_forget` `daemon.py:2175` | emit; not in `task_event` today |
| **Activity / last activity changed** | yes | yes | transcript tail timestamp (`last_wrote`, `adapters/transcripts.py:181`) at the sweep | ≤60 s | derived | `store.set_activity` `daemon.py:596`, `daemon.py:1545` | emit; noisy, better as an input to idle |
| **Idle for N minutes** | — | — | not observed | — | would be derived | none | **new**: a timer plus a rule over `last_activity_at`, liveness and open turn |
| **Clock tick** (cron, daily) | — | — | not observed | — | — | none | **new**: a scheduler in the daemon |

## Notes per event

### Ask raised and ended

- Created claude and omp sessions ask over ACP. The gate stores the ask and publishes
  `permission_requested` to watchers (`daemon.py:749-789`). There is no timeout
  (`daemon.py:251-252`).
- Created agy sessions have no ACP gate (`gated_over_acp = False`, `adapters/agy.py:62`), so their
  asks come through agy's hook like a foreign one (`daemon.py:1093-1100`).
- Foreign asks need `hage hook install` per agent. claude installs `PermissionRequest` plus the
  async observers `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PostToolBatch`,
  `PermissionDenied` (`adapters/claude_hook.py:41-45`, `:458-462`). agy installs `PreToolUse`,
  `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop` (`adapters/agy_hook.py:57-61`). omp's
  extension sends `tool_approval_requested/resolved` and the `ask` tool's start and end
  (`adapters/hage_extension.ts:121-148`); hage only observes these (`adapters/omp_hook.py:49-60`).
  pi has no gate (`adapters/pi_hook.py:1-7`).
- The `ask` table already holds `created_at`, `state`, `answered_at`, `ended_by`, `result`
  (`store.py:41-56`, later columns), so "an ask opened" and "an ask closed" can also be found by a
  store scan after a restart.
- The `blocked-on-you` attention is derived at read time from open asks (`daemon.py:2418`).
- A trigger may never answer an ask (map #163, Out of scope). These events are safe as *inputs*.

### Turn end

- **Created**: `session.prompt` awaits `live.agent.prompt()` and gets the agent's stop reason;
  `_turn_ended` runs as a done callback (`daemon.py:2013-2027`, `:872-884`). Exact and instant,
  but only for turns hage sent, which for a created session is every turn (one writer at a
  time). Pinned by `tests/test_daemon_rpc.py:123`.
- **Foreign**: `TurnIndex.sweep` scans the transcripts of live sessions after each sweep, and one
  last time after a session stops being live, which closes its open turn as `session stopped`
  (`turns.py:282-292`, `:59-64`). Pinned by `tests/test_turn_index.py:63`. Per agent markers
  (`adapters/transcripts.py`): claude `interrupted` and `completed` (`:312`, `:332`), omp and pi
  `stopReason` (`:533`; pi uses `omp_updates`, `adapters/pi.py:89`), agy `inferred` (`:703`), a
  **soft** end that later agent work can reopen (`turns.py:32`, `:134-143`). See
  `docs/research/turn-boundaries-per-agent.md` for the per agent rules.
- A cheaper foreign turn end exists for agy today: its `Stop` hook already reaches the daemon
  (`adapters/agy_hook.py:61`, `:164-165`) but is used only to end asks (`daemon.py:1344`). claude
  has a `Stop` hook too, but hage does not install it (`adapters/claude_hook.py:44`). Both would
  give a reported, near-instant turn end for foreign sessions. Whether omp's extension API has a
  turn-end event is not checked here.
- A turn end is not visible while the turn waits on an ask: no agent writes a marker then.

### Session exit

- **Created**: `AcpClient.watch_exit` sends `session_exit` when the process ends
  (`adapters/acp_client.py:123-129`); the sink calls `_exited`, which ends open asks and stores
  `exited-crashed` (`daemon.py:797-800`, `:820-830`). agy does the same from `_die`
  (`adapters/agy_session.py:195-208`). `session.stop` stores `exited-clean`
  (`daemon.py:2038-2072`; `tests/test_daemon_rpc.py:188`).
- **Foreign**: no exit is stored. `_drop_exited` removes a dead pid from `live_pids` every 2 s
  (`daemon.py:457-469`) and ends the waits of its asks; omp and pi extensions hold a socket whose
  drop does the same at once, also on SIGKILL (`daemon.py:1409-1423`;
  `tests/test_pi_liveness.py:107`, `:117`). Liveness then reads `unknown`, by rule
  (`daemon.py:2425-2439`). A trigger "on foreign exit" needs this point to emit, and the event is
  "the process hage saw is gone", not "the session ended cleanly".
- The pid of a foreign session is known only after a sweep (`daemon.py:520`), a claude or agy
  hook that names its parent (`daemon.py:1107-1110`, `hook_parent_is_agent`,
  `adapters/agy.py:64`), or an omp/pi hold. Before that, an exit is seen only as the next sweep
  not finding the process.
- After a daemon restart, rows still `alive` become `unknown` (`store.py:621-639`). Exits during
  the downtime are lost as events.

### Session started

- Created and spawned: `session.new` writes the row first, with `parent_id` and `forked`
  (`daemon.py:1870-1971`). This is the natural "a session was spawned" event, with Lineage.
- Foreign: `_adopt` at the sweep, with a 7-day window (`daemon.py:65`, `:579-617`), or
  `_session_for_hook` at once, with no window (`daemon.py:1527-1564`). Adoption is the moment
  hage *finds* the session, not the moment it started.

### Task changed

- Every task edit and every session assignment writes a `task_event` row with a kind, a detail
  and `at` (`store.py:77-85`, `:917-1046`, `:1084`). Rule filing writes `assigned` with
  `detail = rule` (`daemon.py:648-664`). This is already an append-only log, so a trigger can
  read it after a restart.

### Idle, activity and the clock

- `last_activity_at` is the newest record's own timestamp, the mtime only as a fallback
  (`adapters/transcripts.py:181-200`). It is refreshed at each sweep, for sessions in the 7-day
  window. The store keeps "a timestamp, never an adjective"; stale or working is computed at read
  time (`store.py:451-457`).
- So "idle for N minutes" can be derived from `last_activity_at` plus "no open turn" plus "no
  open ask", with a resolution of the sweep (60 s). Nothing computes it today. It needs a timer.
- The daemon's only timers are the sweep and the pid check (`daemon.py:445-460`). The web UI
  polls `session.list` every 2 s (10 s when hidden) (`web/static/fleet.js:7-8`, `:183`); it is a
  client, not an event source. A clock trigger needs a scheduler in the daemon.

## What each event needs (new code)

| need | events |
|---|---|
| **Emit only** (the fact is already in hand at one point) | ask raised, ask answered, created turn end and start, created exit, session created or spawned, resumed, task changed, session described / archived / forgotten |
| **Emit plus a store diff** (the fact is a row change found by a scan) | foreign turn end and start (open → closed turn rows), ask ended elsewhere (many writers; emit from the store) |
| **Emit plus a new record** | foreign exit (today only a dict entry is removed) |
| **New observation, optional** | foreign turn end by hook: install claude `Stop`; use agy's `Stop` that is already installed. Removes the ~60 s lag |
| **New mechanism** | idle for N minutes (timer + rule), clock tick (scheduler), catch-up after a daemon restart for events that are not rows |

## Reliability, in short

- **Exact**: app's own acts (answer, create, stop, task edits); created sessions' turn end and
  exit; asks raised through a gate or a hook.
- **Good, but late**: foreign turn end (≤60 s, marker based for claude, omp, pi); foreign exit
  (≤2 s once a pid is known).
- **Soft**: agy turn end (inferred, can reopen); foreign session start (seen at adoption, not at
  birth); foreign exit before the pid is known.
- **Absent**: idle, clock. Also any event while the daemon is down.

# Native fork, per agent, for a spawned child

Research for ticket [#142](https://github.com/maxxhuang/hage/issues/142), part of the map
[#127](https://github.com/maxxhuang/hage/issues/127) (the cockpit). It adds to
[session-fork.md](session-fork.md), which says which surfaces exist. This file says how they
behave in the cases a spawned child needs: a parent that is mid-turn, a parent that another process
holds, ACP against the CLI, and whether hage can drive the result.

Measured on 2026-10-10 on Max's machine, in temp directories under the scratchpad only. No live
session was read or changed. The temp sessions were deleted after the run.

Tags: **(measured)** is a run on the real binary; **(source)** is read from the shipped code.

| Binary | Version | Path |
|---|---|---|
| claude | 2.1.285 | `/opt/homebrew/bin/claude` |
| claude-agent-acp | **0.89.1**, Agent SDK 0.3.293 | `/opt/homebrew/lib/node_modules/@agentclientprotocol/claude-agent-acp` (this is the `claude-agent-acp` on `PATH` that hage spawns; [session-fork.md](session-fork.md) read 0.79.0 from the npx cache) |
| omp | 17.4.0 | `~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent` |
| pi | 0.80.3 | `/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent` |
| agy | 1.3.3 | `~/.local/bin/agy` |

The probes used hage's own ACP client (`app/src/hage/adapters/acp_client.py`) and the pinned
Python SDK (`agent-client-protocol`), so the calls are the calls hage would send.

## Summary

| | claude | omp | pi | agy |
|---|---|---|---|---|
| Fork of a mid-turn parent | Not refused. Copies what is on disk now: a running tool call stays as a `tool_use` with no result, or the new prompt stays with no answer. A **fork point** cuts it at the last complete turn (ACP only) **(measured)** | Same process: **refused** ("busy"). Other process (foreign): not refused; copies what is on disk now, with the running tool call open **(measured)** | Not refused; copies the whole file **(measured: copy; source: no check)** | No fork outside the TUI |
| Fork of a foreign parent | Works, ACP and CLI. A pure file copy, no lock **(measured)** | Works, ACP and CLI. ACP finds the file by id across all session dirs **(measured)**. One silent failure, see [omp: an empty fork](#omp-an-empty-fork-that-reports-success) | Works (CLI) **(measured)** | — |
| ACP `session/fork` returns | `{sessionId}` only. The fork is **not** open on the connection: `session/prompt` and `session/set_mode` fail until `session/resume` **(measured)** | `{sessionId, modes, configOptions}`. The fork is **open** on the connection: prompt at once **(measured)** | no ACP | no ACP |
| CLI fork | `claude -p --resume <id> --fork-session [--session-id <uuid>] "<prompt>"`: needs a prompt, so it costs one model turn **(measured)** | `omp -p --fork=<id\|path> "<prompt>"` **(measured)** | `pi --fork <path\|id> [--session-id <id>]` **(source)** | none |
| Driveable by hage (created origin) | Yes: fork, then `session/resume` on the same connection, then state the mode. Prompt, cancel, resume all worked **(measured)** | Yes: prompt and cancel worked on the fork without a resume **(measured)** | No: pi has no control surface | No |
| Link to the parent in the fork | ACP: each record has `forkedFrom: {sessionId, messageUuid}`, title `"<parent title> (fork)"`. CLI: **no link** **(measured)** | Header `parentSession: <parent id>` **(measured)** | Header `parentSession: <parent path>` **(source)** | — |
| Parent written by the fork | No **(measured, sha1)** | No in the normal case; see the empty-fork case | No **(source)** | — |

## Question 1: a live parent that is mid-turn

Neither agent forks "from the last complete turn" on its own. Each copies what its transcript holds
at the time of the call. The difference is what a turn in progress leaves on disk.

### claude

- **(measured)** Parent: `claude -p` runs a foreground Bash call (`time.sleep(45)`). Fork at the
  time when the transcript holds the `tool_use` and no `tool_result`. Both ACP `session/fork` and
  CLI `--resume <id> --fork-session` succeed. The fork holds the `tool_use`. On the first turn of
  the fork, claude adds a synthetic `tool_result`
  `"[Tool call interrupted: the session ended before this call's result was recorded]"` and an
  assistant record `"No response requested."`. The model then says that it does not know the
  output. The parent runs on and finishes its turn with the real output.
- **(measured)** Parent: an ACP session in the same `claude-agent-acp` process, while it streams a
  long reply. `session/fork` succeeds. The fork ends with the new user prompt and no answer: claude
  writes an assistant block only when the block is complete.
- **(measured)** A session that has no turn yet cannot be forked: `Session <id> not found in project
  directory`. There is no transcript before the first turn.
- **(measured) Fork point.** `claude-agent-acp` reads `_meta.jetbrains.air.fork`
  (`{version: 1, messageId}`) and passes it to the SDK as `upToMessageId` (source:
  `dist/fork-session.js`). `messageId` is the assistant record's `message.id` (`msg_…`) or a record
  `uuid` (`messageIdForGrouping` in `dist/acp-agent.js`). With the `message.id` of the last
  `stop_reason: end_turn` record, the fork ended at that reply and left out the turn in progress.
  In the Python SDK, extra keyword arguments to `fork_session()` become `_meta`, so the call is
  `fork_session(session_id=…, cwd=…, jetbrains={"air": {"fork": {"version": 1, "messageId": …}}})`.
  An unknown id gives `invalid params`, not a full copy. This `_meta` key belongs to JetBrains AIR,
  not to the ACP spec, so it can change without notice.
- The end-of-turn marker that finds the cut is the one hage already reads
  ([turn-boundaries](turn-boundaries-per-agent.md)).

### omp

- **(measured) Same process: refused.** An `omp acp` process that runs a prompt on the session
  refuses `session/fork` with `ACP session fork is unavailable while a prompt is in progress`
  (source: `#resolveForkSourceSessionPath` in `src/modes/acp/acp-agent.ts`). After a cancel the
  fork succeeds.
- **(measured) Before the first prompt: allowed.** A fresh `session/new` session forked with no
  error, although the code has a "before it is persisted" check.
- **(measured) Other process: not refused.** When the session is not open in this `omp acp`
  process, omp finds the stored file by id and forks from it. Parent: `omp -p` runs a bash call
  (`time.sleep(45)`). ACP fork and `omp -p --fork=<id>` both succeed and hold the open tool call.
  On the next turn omp tells the model: `Previous session ended while 1 tool call remained pending:
  bash … The prior OMP process exited before recording tool result(s).` The model said that the
  command was interrupted.
- hage runs each app-created omp session in its own `omp acp` process. A fork from a new process
  is therefore the foreign path, not the refused path, also for a session hage drives.

### pi

- **(measured)** `pi -p --fork <id>` of a live parent copied the parent's records and wrote a new
  header with `parentSession: <parent path>`. The model turn did not run (the provider's usage
  limit was reached), so the model's view of an open tool call is not measured.
- **(source)** `SessionManager.forkFrom` copies every record of the file
  (`dist/core/session-manager.js`). It refuses an empty or headerless file. There is no busy check.
  pi's RPC mode has `fork` with an `entryId`, which is a fork point, but hage has no pi control
  surface.

### agy

No change from [agy-column.md](agy-column.md): `agy --help` (1.3.3) has no fork flag, and `/fork`
exists only in the TUI.

## Question 2: a foreign parent

- **claude (source + measured).** The fork is the Agent SDK's `forkSession()`: it reads the
  transcript, gives each record a new uuid, and writes a new file (`sdk.d.ts`). No process, no
  lock, no model call: 0.01 s. The parent's file was unchanged (sha1). It needs the `cwd` of the
  parent's project directory, else `not found in project directory`.
- **omp (measured).** ACP `session/fork` looks the id up across all session directories
  (`SessionManager.listAll()`), opens it in a throwaway session, and calls `fork()`. It ignores
  `--session-dir`; only the default root is searched. 0.7 to 0.9 s.
- **pi (measured).** CLI only, by id or path.

### omp: an empty fork that reports success

**(measured, two of two runs)** An ACP fork of a live foreign omp parent returned a normal
`{sessionId, …}`, but the fork had **none** of the parent's messages, and its header named a
throwaway session as `parentSession`. omp also wrote a two-line stub (a header with a new id) at
the path where the parent's file had been. The parent's own records were safe in another
directory.

- **(source)** Why the fork is empty: `SessionManager.#setSessionFile` treats a missing or empty
  file as "start fresh at this path" and writes a header there (`src/session/session-manager.ts`,
  near line 1363). So if the source path is gone when omp opens it, the fork forks an empty
  session and says nothing.
- **(measured)** Why the path was gone: in both runs the parent's file moved during the turn, from
  `--private-tmp-…--` to `-tmp-…` (macOS `/tmp` is a link to `/private/tmp`, and omp wrote the
  parent's `cwd` as `/tmp/…`). It happened only when the fork's `cwd` (`/private/tmp/…`) was not
  the parent header's `cwd`. With the header's `cwd`, the same mid-turn fork was correct, and an
  idle parent forked correctly with either `cwd`. The cause of the move is not traced.
- **What hage must do with omp**: pass the parent header's `cwd` exactly, and check the fork. Its
  header `parentSession` must be the parent's id. A different value means the fork is empty.

## Question 3: ACP `session/fork` against the CLI flag

| | claude ACP | claude CLI | omp ACP | omp CLI |
|---|---|---|---|---|
| Model turn needed | no | **yes** (`-p` needs a prompt) | no | yes with `-p` |
| Fork id known before | no (in the reply) | yes, `--session-id <uuid>` **(measured)** | no (in the reply) | no `--session-id` flag |
| Fork point | yes, `_meta.jetbrains.air.fork` | no | no | no |
| Parent link written | `forkedFrom` on each record | none | `parentSession` | `parentSession` |
| Mid-turn parent | copies disk | copies disk | same process: refused; else copies disk | copies disk |
| After the call | `session/resume` before prompt | a finished `-p` turn; hage resumes it by id | open on the connection | a finished `-p` turn |

For both agents ACP is the better path: no model turn, and a parent link. For claude it is also
the only path to a fork point.

## Question 4: is the fork a session hage can drive

**claude: yes.** **(measured)** On the same connection: `session/fork` → `session/resume(fork id)` →
`session/set_mode` → `session/prompt` (the reply knew the parent's codename) → `session/cancel`
(stop reason `cancelled`) → `session/prompt` again. Before the resume, `session/prompt` and
`session/set_mode` on the fork id fail with `Internal error`. After the resume, the transcript shows
`/model` set to the host's model, which is the same re-attach behaviour that
`ClaudeAdapter.resume_session` already handles by stating mode and config again. So a claude
fork is the existing re-attach path with a fork call first, and hage records it as `created`. Later
restarts use the plain vendor resume (`claude --resume <fork id>`).

**omp: yes.** **(measured)** `session/fork` returns `modes` and `configOptions`, and the fork takes
`session/prompt` and `session/cancel` at once, with no resume. The gate is on the process argv
(`--config=<omp_gate.yml>` or `--approval-mode=yolo`), so a fork made in a process that hage
started with that argv has hage's gate.

**pi, agy: no.** Neither has a surface that hage drives (see the Control table in
[adding-a-coding-agent.md](../agents/adding-a-coding-agent.md)).

## What this means for the charted rule

The map says: "Mid-turn: fork from the last complete turn if the agent can, else refuse ('busy')."

- **claude can**, through the ACP fork point. hage finds the last `end_turn` record's `message.id`
  in the parent transcript and passes it. Without a fork point, a mid-turn fork carries an open tool
  call or an unanswered prompt into the child.
- **omp cannot** cut at a turn. The CLI and ACP surfaces have no fork point. A fork from another
  process does not refuse, but it carries the open tool call. To follow the rule, hage must see
  that the parent is mid-turn (its own turn state, or the transcript's last record) and refuse.
- **pi, agy**: no fork that hage can drive; the child starts blank.

## Not measured

- pi's model reply to an open tool call in a fork (provider usage limit).
- Why omp moved the live parent's file in the `/tmp` test; whether this can happen outside a
  linked directory.
- A claude fork of a parent that has live subagents. The SDK says only that file-history
  snapshots are not copied.

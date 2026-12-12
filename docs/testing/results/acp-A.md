# Ask lifecycle results: surface A (ACP gate, `hage new`)

Date: 2026-10-03. Scenarios: `docs/testing/ask-lifecycle-scenarios.md`.
Code under test: worktree `~/Data/hage-asktest` at `515f964` (no edits).

## Set-up

- Daemon: `~/Data/hage-asktest/app/.venv/bin/python -m hage daemon`, started from
  `$SCRATCH/A` with `HAGE_HOME=hage-home-A` (relative path, see "missing" below for why).
  `HAGE_CLAUDE_ACP=~/.npm/_npx/523186a76b483a0d/node_modules/.bin/claude-agent-acp`.
- Agents: `claude-agent-acp` 0.79.0 over Claude Code 2.1.285, model `haiku`; `omp acp` 17.4.0,
  default model (codex). Every session was created with an explicit mode
  (`--mode default` = gated; `acceptEdits` / `auto` for S7).
- Project dirs: `$SCRATCH/A/projA-claude`, `$SCRATCH/A/projA-omp` (own git repos).
- `projA-claude/.claude/settings.local.json` sets `disableAllHooks: true`. Without it, the user-level
  `PermissionRequest` hook in `~/.claude/settings.json` points at the **live** daemon socket and
  fires in the ACP-created session, so a test ask would reach the live store.
- Measurement: a poller on `session.list` + `ask.pending` every 0.2 s (`attention`, `liveness`,
  pending ids). For S20, the same poller went through `hage web --port 63625` (`/api/rpc`). The real
  page polls every 2 s (`POLL_MS = 2000`), so add up to 2 s for what a human sees.
- Shim processes: surface A has no hook shim. Instead I checked the agent processes (children of the
  daemon) before and after each run. "Delay" below is from the trigger (a hage command or a kill) to
  hage's store change. On surface A, hage itself decides, so its change comes before the agent's own
  record (`tool_result`).

## Summary

| Agent | Scenario | Verdict | Measured delay | Evidence |
|---|---|---|---|---|
| claude | S1 allow once | PASS | 0.07 s | `answered`, `cli`, `allow_once`; outcome `completed`; `s1.txt` created |
| claude | S2 deny | PASS | 0.20 s | `answered`, `reject_once`; outcome `failed` "User refused permission"; no file |
| claude | S3 allow always | PASS (with a note) | n/a | `ln -sf …` repeat: no second ask, ran in 70 ms. `printf always > s3.txt` repeat: claude asked again, although its own label covered the call |
| claude | S7 policy allows | PASS | n/a | `ls -la` and `acceptEdits` Write: 0 asks. `touch` (user allow-list) raised a real ask, which claude itself asked for |
| claude | S8 policy denies | NOT RUN | – | claude 2.1.285 did not apply a project `deny` rule (also not in plain `claude -p`). User settings are off-limits |
| claude | S13 subagent | PASS | <1 s | ask on the root session, `_meta.claudeCode.parentToolUseId` set; allowed, ran |
| claude | S14 interrupt (`hage cancel`) | PASS | 0.06 s (store) / 0.28 s (poll) | `cancelled` "the session was interrupted"; `stopReason=cancelled`; no file |
| claude | S15 agent exits | **FAIL** | never (>50 s) | `kill -9` on claude-agent-acp: ask stays `pending`, session `live !blocked-on-you`; late `hage allow` **accepted** and recorded `answered/cli/allow_once` |
| claude | S16 daemon stops | PASS (deviations) | until restart | store stays `pending` while the daemon is down. After restart: `lost` (not `unreachable`), `answered_at` NULL. Agent processes exited |
| claude | S19 `hage stop` | PASS | 0.06 s / 0.25 s | `cancelled` "the session was stopped"; session `exited-clean`; no file |
| claude | S20 web view | PASS | open 0.17 s, close 0.2 s (+≤2 s page poll) | `attention` from `/api/rpc session.list` |
| claude | S21 long idle | PASS | n/a | pending for 5 min 31 s; then allowed, tool ran |
| claude | X2 claude withdraws its ask (`$/cancel_request`) | **FAIL** | never (>30 s) | inner `claude` killed: claude-agent-acp sent `$/cancel_request`, hage replied "Method not found"; ask stuck; late allow recorded a false decision |
| claude | X1 second prompt while ask open | PASS | n/a | claude queues the prompt; ask stays pending and answerable; both turns end after allow |
| omp | S1 allow once | PASS | ~0.1 s | `answered`, `allow_once`; outcome `completed`; `s1.txt` created |
| omp | S2 deny | PASS | ~0.2 s | `answered`, `reject_once`; outcome `failed`; late allow refused "already answered" |
| omp | S3 allow always | PASS | n/a | `--always` refused (`StandingGrantTooWide`); ask stays pending; then allow once ran |
| omp | S7 policy allows | PASS | n/a | write tool (ungated) and `--mode auto` bash: 0 asks |
| omp | S8 policy denies | PASS | n/a | after `deny --always`, the next bash call was rejected by omp with 0 asks |
| omp | S13 subagent | **FAIL** | – | the subagent's `bash` ran with **no ask at all**; `s13.txt` created; 0 asks in the store |
| omp | S14 interrupt (`hage cancel`) | PASS | 0.08 s / 0.25 s | `cancelled` "the session was interrupted"; no file |
| omp | S15 agent exits | **FAIL** | never (>25 s) | `kill -9` on `omp acp`: ask stays `pending`, session `live !blocked-on-you`; late allow recorded `answered/cli/allow_once` |
| omp | S16 daemon stops | PASS (deviations) | until restart | as for claude: `lost`, `answered_at` NULL |
| omp | S19 `hage stop` | PASS | 0.07 s / 0.37 s | `cancelled` "the session was stopped"; no file |
| omp | S20 web view | PASS | open 0.18 s, close <0.2 s (+≤2 s page poll) | `/api/rpc` |
| omp | S21 long idle | PASS | n/a | pending for 5 min 14 s; then allowed, tool ran |
| omp | OX1 second prompt while ask open | **FAIL** | never (>50 s) | omp cancels the first turn (`stopReason=cancelled`) and runs the second; ask stays `pending`; late allow recorded a false decision; tool never ran |

## Per-scenario detail

Timestamps are epoch seconds (1791016xxx = 2026-10-03 ~16:3x local).

### claude

**S1.** Prompt: `printf hello > s1.txt`. Ask `a_c6c2311ce583` created 466.374. The poller showed
`blocked-on-you` at 466.556. `hage allow` at 482.047. Row: `state=answered, answered_by=cli,
chosen_kind=allow_once, answered_at=482.101`, outcome `{"status":"completed","rawOutput":"(Bash
completed with no output)"}`. `none` at 482.120. Transcript: `tool_use` 08:34:26.305Z,
`tool_result` 08:34:42.385Z. `pending` before: the ask; after: nothing. Agent processes: unchanged.

**S2.** Ask `a_352cdb8db8da`. `hage deny` at 527.882, `none` at 528.078. Row: `answered/cli/reject_once`,
outcome `failed`, `rawOutput "User refused permission to run tool"`, `_meta.nonExecutionKind:
"permission-rule"`. Transcript `tool_result` "User refused permission to run tool". `s2.txt` was
not created. A later `hage allow` gave `ask a_352cdb8db8da is already answered`.

**S3.** (a) `printf always > s3.txt`. The `allow_always` label was "Yes, and allow access to
projA-claude/ and printf always * commands". `hage allow --always` → `allow_always
(allow-with-updates)`. The same command again raised a new ask (`a_65d99b177e32`), which I allowed
once. Claude did not honour its own suggested scope for a command with a redirect. This is not a
hage fault, but hage shows the label as a promise. (b) `ln -sf s1.txt s3link`. The label was "Yes,
and don't ask again for ln -sf s1.txt s3link commands". After `--always`, the repeat ran with no
ask (`tool_use` 08:37:01.362Z → `tool_result` 08:37:01.431Z). Nothing was written to settings
files, so the grant lives only in the session.

**S7.** `ls -la`: 0 asks, ran. New session `--mode acceptEdits`, Write `s7c.txt`: 0 asks, file
created. `touch s7.txt` raised an ask that offered only `allow_once, reject_once`, although
`Bash(touch:*)` is in the user allow-list. Claude made that decision, so the ask was real. hage
was correct to show it.

**S8.** NOT RUN. `Bash(uname:*)` (also `Bash(uname *)`, `Bash(uname)`) in the project's
`.claude/settings.local.json` and `.claude/settings.json` did not stop `uname -a`. This was true
through hage and also through a plain `claude -p --permission-mode default` (transcript
`2279e101…`: `tool_result` shows the uname output, `permission_denials: []`). The only reliable
place for a deny rule is user or managed settings, and the rules for this test do not let me
change those. claude-agent-acp gives hage no way to pass `--settings`.

**S13.** Ask `a_a13d2c321d16` came from a general-purpose subagent. The row names the root
session `s_2561376a8b26`. `tool_call._meta.claudeCode.parentToolUseId = toolu_017N27LL…`. hage
does not show that the call came from a subagent (`hage pending` / `show` do not print it). The
allow was recorded and outcome `completed`. `s13link` was created.

**S14.** Ask `a_0c25e0e6336f`. `hage cancel` at 844.852. The row became `cancelled`, note "the
session was interrupted", `answered_at=844.908`, `outcome` NULL. The poller showed `none` at
845.126. The prompt returned `stopReason=cancelled` at 844.953. `s14.txt` was not created. A late
allow gave `ask … is already cancelled: the session was interrupted`.

**S15. FAIL.** Ask `a_90cf820c377a`. `kill -9` on claude-agent-acp pid 28754 (child of my daemon) at
940.137. The inner `claude` also exited. `hage prompt` failed with `ConnectionError: Connection
closed` at 940.157. After 50 s the ask was still `pending`, `attention=blocked-on-you`, and
`hage ls` said `live !blocked-on-you`. Then `hage allow` returned `allow_once (allow-once)`, exit 0.
The row became `answered, cli, allow_once`, outcome NULL. `s15.txt` does not exist. The daemon log
shows the reply failed (`ConnectionResetError: Connection lost` in an acp background task). So hage
recorded that a human decided through hage for a process that was already dead. Then `hage stop`
failed with `ConnectionResetError` and left the row at `alive/resumable`.

**S16.** Ask `a_f5cb140ac9ab`. `kill -TERM` on the daemon at 1037.905. The agent processes (node +
inner claude) exited, and `hage prompt` got `daemon closed the connection`. While the daemon was
down, the store row stayed `pending` (shutdown cancels only hook asks, not ACP asks). After
restart, `reconcile_orphans` set it to `state=lost`, note "the daemon exited while this ask was
outstanding", `answered_at` NULL. The scenario expects `unreachable` with reason "daemon stopped".
`hage pending` showed nothing, and a late allow was refused (`already lost`). The session became
`unknown/resumable`, although the daemon stopped the agent itself. A SIGKILL variant
(`a_6f4e6704e63b`) gave the same result, and the agents exited on stdin EOF.

**S19.** Ask `a_ed2321a9f10f`. `hage stop` at 1076.978. The row became `cancelled`, "the session was
stopped", `answered_at=1077.035`. The poller showed `attention=none liveness=exited-clean` at
1077.230. The agent process was gone. No file was created.

**S20.** Ask `a_a3b7f8fb49b7` created 1128.107. The web poll showed `blocked-on-you` at 1128.271.
After allow at ~1459.5, the web showed `none` at 1459.619.

**S21.** The same ask stayed pending from 1128.1 to 1459.5 (5 min 31 s). No clock closed it. After
allow, the tool ran (`s20.txt`) and the turn ended `end_turn`.

**X1 (extra: second prompt while ask open).** Ask `a_5fcc14da815b`. A second `hage prompt`
was sent while the ask was open. claude-agent-acp queued it ("non-interrupting delivery" while a
permission is open). The ask stayed pending. After allow, turn 1 completed and then turn 2
completed.

**X2 (extra: claude decides without hage). FAIL.** Ask `a_e5087de653c0`. I killed only the
inner `claude` (pid 85475; the node parent stayed alive) at 1667.872. claude-agent-acp aborted the
permission signal and sent `$/cancel_request` (its code: `requestPermissionFromClient`, "the SDK
sends `$/cancel_request`, and our local abort race settles even if the client ignores it"). The
daemon log has `Unhandled error while handling notification method=$/cancel_request …
RequestError: Method not found`. The prompt failed ("The Claude Agent process exited
unexpectedly"). After 30 s the ask was still `pending` / `live !blocked-on-you`. Then `hage allow`
was accepted and recorded `answered/cli/allow_once`, but `x2.txt` was never created. So the research
note is wrong for claude when it says "hage's client is the only decider" on surface A:
claude-agent-acp can withdraw its own request.

### omp

**S1.** Ask `a_d582003ae249` (offered `allow_once, allow_always, reject_once, reject_always`; the tool
name is shown as `-`, because omp's toolCall carries no `name`). Allowed, outcome `completed`, file
created. The poller showed `none` at 1189.107.

**S2.** Ask `a_993ca12440fb`. `reject_once`, outcome `failed` ("Tool call rejected by user").
`s2.txt` was not created. A late allow was refused ("already answered").

**S3.** Ask `a_5913efe851ee`. `hage allow --always` → exit 1: "omp stores a standing grant per tool,
not per call: allowing this execute call always would allow every later execute call …". The row
stayed `pending`. `allow` (once) then ran the call. The message says "execute" (the ACP `kind`)
where omp's tool is `bash`.

**S7.** Write tool `s7.txt`: 0 asks, file created (omp never gates a plain write). New session
`--mode auto` (`--approval-mode=yolo`), bash `printf auto > s7b.txt`: 0 asks, file created.

**S8.** `deny --always` on ask `a_821978f8ae36` (`reject_always`). The next bash call
(`printf r > s8b.txt`) was rejected by omp itself ("Command rejected.", `tool_call_update failed`)
with 0 new asks. Note: omp keys `reject_always` on the tool name too, so one "always deny" blocks
every later bash call in the session.

**S13. FAIL (gate gap).** Prompt: delegate `printf sub > s13.txt` to a subagent through the task
tool. The subagent ran `bash` (`~/.omp/agent/sessions/…/01a100f4…/CreateSubFile.jsonl`:
`tool_execution_start` 08:50:06.255Z, `toolResult` 08:50:06.267Z, `isError:false`). The store has 0
asks for the session, and `s13.txt` exists. omp wraps a tool for the ACP gate only when that
session has a client bridge (`session-tools.ts` `#wrapToolForAcpPermission`). Subagent sessions
appear not to have one. hage still says `gate=partial: omp gates bash, delete and move`.

**S14.** Ask `a_d52c57b2c6c5`. `hage cancel` at 1524.452. The row became `cancelled` at 1524.536,
and the poller showed `none` at 1524.706. No file. (My first try cancelled before the ask was
raised, because omp first reads its `knowledge/` wiki.)

**S15. FAIL.** Ask `a_ed473bb6ae62`. `kill -9` on `omp acp` pid 86879 at 1738.976. Its child
`codex app-server` also exited. After 25 s the ask was still `pending` / `live !blocked-on-you`.
`hage allow` was accepted and recorded `answered/cli/allow_once`, but no file was created. `hage
stop` then failed with `ConnectionResetError`, and the row stayed `alive/resumable`.

**S16.** Ask `a_dda90bb55c38`. SIGTERM on the daemon at 1885.183. The omp process exited. The row
stayed `pending` until restart, then became `lost` with `answered_at` NULL. The session became
`unknown/resumable`.

**S19.** Ask `a_ea3f0928d071`. `hage stop` at 1786.110. The row became `cancelled` "the session was
stopped" at 1786.178, and the poller showed `exited-clean` at 1786.479. The omp process was gone.

**S20/S21.** Ask `a_29b827002352` created 1547.519. The web showed `blocked-on-you` at 1547.698. The
ask was pending for 5 min 14 s. After allow at ~1861.4, the web showed `none` at 1861.510, and the
tool ran (`s20.txt`).

**OX1 (extra: omp decides without hage). FAIL.** Ask `a_94c733ab7913` was pending at 1960.08.
A second `hage prompt` was sent at 1960.77. omp cancelled turn 1 at once (`stopReason=cancelled` at
1960.857) and finished turn 2 (`end_turn` at 1969.68). omp's permission wrapper races the request
against the tool's abort signal and returns `ToolAbortError("Permission request cancelled")`. It
does not tell the client (omp does not send `$/cancel_request`). In hage, the ask stayed `pending`
and the session `live !blocked-on-you` for over 50 s. `hage allow` was then accepted and recorded
`answered/cli/allow_once`, and the tool never ran.

## Missing from the scenarios

1. **A second prompt while an ask is open** (steering). omp cancels the turn under the ask
   (OX1), and claude queues the prompt (X1). This needs a row for surface A.
2. **The agent withdraws its own request** (`$/cancel_request`, or a local abort race). claude-agent-acp
   does this on any SDK abort; X2 forced it with a crash of the inner process. The
   claude-side `autoDenyWindow` / `autoDenyAfterMs` (safety-check dialogs and the denial-limit
   fallback, seen in the CLI strings) could do the same. I did not measure whether it applies to
   the `--permission-prompt-tool stdio` path.
3. **S17 (late answer after the question ended) must also cover surface A.** It is the step that
   turns S15 / X2 / OX1 into a false record.
4. **The turn ends while an ask is still pending** (`session/prompt` returns or raises). This is
   the general backstop case. Today nothing closes asks when a turn ends.
5. **Gate coverage in subagents.** S13 assumes an ask is raised. It must also check "the tool ran
   with no ask" (omp S13).
6. **omp `reject_always` is per tool**, the mirror of `allow_always`. hage lets it through by
   design, but no scenario records its scope.
7. **S16 between stop and start**: what the store says while the daemon is down, plus the SIGKILL
   variant. The expected state name differs between surfaces (`unreachable` for H; A gives `lost`).
8. **`hage stop` on a session whose agent is already dead** (fails, see bugs).
9. **Isolation notes for the test plan**:
   - User-level hooks in `~/.claude/settings.json` (the live hage `PermissionRequest` shim) also
     fire in ACP-created claude sessions of a *test* daemon, and they point at the live socket.
     Put `disableAllHooks: true` in the project's `.claude/settings.local.json`.
   - The live daemon's sweep adopts every test session as a foreign row in `~/.hage`. I could not
     prevent this. It adopted my sessions `993e8bb2…` and `0947ef04…` as `s_1fa57bb3c25a` and
     `s_6cb3211f7791`, with no asks.
   - A test daemon also runs fleet inference (`claude -p --model claude-sonnet-5 …`) over all
     foreign sessions on the machine. This costs money and reads other sessions.
   - The scratchpad path makes `HAGE_HOME/daemon.sock` 125 bytes, over the 100-byte limit. Use a
     relative `HAGE_HOME` from a short cwd.
   - The scratchpad is shared by the parallel test agents and macOS is case-insensitive. A helper
     named `h` collided with the H agent's `H/` directory. Use a sub-directory per agent.
   - S7/S8 for claude need user-level rules. Project rules were not applied in this run, and
     claude-agent-acp gives no `--settings` pass-through.
10. **S15 says "session not live"**, but hage has no process-exit watcher for ACP sessions, so that
    check needs its own row.

## Other bugs found

1. **(High) No backstop closes an ACP ask when the agent stops waiting.** This one root cause gives
   S15, X2 and OX1. The daemon does not handle `$/cancel_request` (the Python ACP SDK answers
   "Method not found"), does not watch the agent process exit, and does not cancel `live.asks`
   when `session/prompt` returns or raises. A fix: when `agent.prompt()` returns (any stop reason)
   or raises, cancel every ask of that session that is still open, with a reason. Also route
   `$/cancel_request` and watch the process exit.
2. **(High) `_waiting_future` accepts an answer for a dead connection.** The future is not done, so
   `ask.answer` records `answered_by=cli` and a kind, and returns success, while the reply cannot
   be delivered (the daemon log shows `ConnectionResetError`). This is the false claim that the
   scenarios file calls worse than #42.
3. **`hage stop` on a session whose agent died fails** with `ConnectionResetError`. The live entry
   is already popped, so `mark_exited` never runs, and the row reads `alive/resumable` afterwards.
4. **`hage stop` on a session that is not live** (for example `unknown` after a daemon kill)
   overwrites its liveness with `exited-clean` / "stopped by the app", an exit hage never watched.
5. **Daemon shutdown does not close ACP asks** (only `hook_asks`). The store says `pending` while
   the daemon is down. On restart they become `lost` with `answered_at` NULL, so
   `recently_resolved` never lists them, and `_report_missed` ignores the `lost` state anyway.
   Also, the sessions the daemon stopped itself are recorded as `unknown` instead of a watched exit.
6. **The hook status is wrong for a non-default `HAGE_HOME`.** `_ours()` matches the marker
   comment, so `hage ls` on the test home says "claude: installed but the shim is missing —
   reinstall". The installed hook targets `~/.hage`, and following the advice would point the
   user's real hook at the test daemon.
7. **omp gate note is incomplete.** `gate=partial: omp gates bash, delete and move` is false for
   subagent tool calls (omp S13).
8. **The omp `StandingGrantTooWide` text names the ACP kind** ("every later execute call") because
   omp sends no `name`. The tool is `bash`.
9. **`hage pending` / `show` hide subagent origin.** The claude ask carries
   `_meta.claudeCode.parentToolUseId`, but hage prints nothing about it.
10. **Agent-side notes (not hage):** claude asked again for a call that its own `allow_always`
    label covered (`printf always > s3.txt`). Claude asked for `touch` although the user
    allow-list has `Bash(touch:*)`. omp wrote `KNOWLEDGE.md` and a `knowledge/` dir in the project
    through ungated writes (known).
11. **Environment:** the live daemon PID 67917 named in the task was not running when the test
    started. I did not touch any live process.

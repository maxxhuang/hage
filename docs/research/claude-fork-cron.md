# claude: how a session-only cron comes back on resume, and how to stop it in a fork

Research for ticket [#199](https://github.com/maxxhuang/hage/issues/199), part of the map
[#127](https://github.com/maxxhuang/hage/issues/127). It feeds
[#200](https://github.com/maxxhuang/hage/issues/200) (a forked claude child drops its parent's
`/loop`). The bug is [#197](https://github.com/maxxhuang/hage/issues/197). The fork path is in
[native-fork.md](native-fork.md).

Measured on 2026-10-15 on Max's machine. All sessions were new sessions made for this research,
in a scratch directory under the scratchpad. No other transcript was read. Each process was
stopped by its exact PID. The crons were session-only, so they ended with their processes.
The scratch sessions were deleted after the run.

Tags: **(measured)** is a run on the real binary; **(source)** is read from the shipped code
(the JavaScript in the binary); **(docs)** is the official documentation.

| Binary | Version | Used by |
|---|---|---|
| `claude` | 2.1.285 | a pane child (`claude --resume <fork>`), the CLI |
| `claude` in `@anthropic-ai/claude-agent-sdk-darwin-arm64` | **2.1.293** | `claude-agent-acp` 0.89.1, so every claude session that runs in hage |

The two paths use different claude versions. Both are covered below.

## Summary

| # | Question | Answer |
|---|---|---|
| 1 | Which records rebuild the cron | Two records, paired by the tool-use id: the assistant `tool_use` named `CronCreate` (its `input.cron`, `input.prompt`) and the user `tool_result` record whose **record-level** `toolUseResult` is `{id, recurring, durable: false, …}`. Not `scheduled_task_fire`, not `queue-operation`. 2.1.293 also reads an `attachment` of type `session_cron_carry`. A later `CronDelete` `tool_use` with the same `input.id` stops the rebuild **(source + measured)** |
| 2 | A supported switch | Yes: `CLAUDE_CODE_DISABLE_CRON=1` (documented). It stops the rebuild, over the CLI and over ACP **(measured)**. But it is per process and removes the cron tools and `/loop` for the whole process. No CLI flag, no setting |
| 3 | Edit the forked copy | Delete the `toolUseResult` key on the `CronCreate` result record. `message.content`, `uuid` and `parentUuid` stay the same. The fork resumes, the model still knows the job, and no cron comes back **(measured)** |
| 4 | ACP route | Yes. A fork that hage makes over ACP and opens with `session/resume` rebuilds the cron and runs it: two scheduled turns in 110 s. hage's ACP client gets **no** `session/update` for them **(measured)** |

**Recommended mechanism: transcript edit**, in `ClaudeAdapter.fork_session`, between
`session/fork` and `session/resume`. Reason below in [Recommendation](#recommendation).

## Question 1: the records that rebuild the cron

### Code (source)

On resume, claude scans the loaded messages once (2.1.285: function `hi`, 2.1.293: `iAr`) and then
calls the cron step (2.1.285: `vi`, 2.1.293: `ms` + `lAr`). The scan does this:

- For each `type: "assistant"` record, for each `message.content[]` block with
  `type: "tool_use"`:
  - `name === "CronCreate"`: keep `{toolUseId: block.id, input: block.input, createdAt:
    Date.parse(record.timestamp)}`.
  - `name === "CronDelete"` and `input.id` is a string: add `input.id` to `deletedCronIds`. The
    scan does not look at the result of this call.
- For each `type: "user"` record whose `message.content` is a list and whose **record-level**
  `toolUseResult` is an object: for each `tool_result` block that is not `is_error`, map
  `tool_use_id` to that `toolUseResult`.
- 2.1.293 only: an `attachment` record with `attachment.type: "session_cron_carry"` adds each
  item of `attachment.tasks` (`{id, cron, prompt, createdAt, recurring}`) as a call with
  `durable: false`. claude writes this record itself to carry live crons; the model never sees it
  (its renderer gives `[]`).

The cron step then rebuilds each call when all of these are true:

1. The feature is on: `!CLAUDE_CODE_DISABLE_CRON && gate("tengu_kairos_cron", default true)`.
2. The call has a mapped `toolUseResult` with a string `id`.
3. `toolUseResult.durable !== true` (durable jobs live in `.claude/scheduled_tasks.json`).
4. The `id` is not in `deletedCronIds` and is not live already.
5. `input.cron` and `input.prompt` are strings.
6. Recurring (`toolUseResult.recurring !== false`): younger than `recurringMaxAgeMs` (7 days,
   docs). One-shot: the next fire time is not past.

Then it logs `resume: resurrected <n> session cron task(s)`. 2.1.285 keeps `lastFiredAt` empty,
so a recurring job that missed fires runs at once when the scheduler starts. 2.1.293 sets
`lastFiredAt` to now, so the first fire waits for the next slot.

The docs say the same at a high level: "When you resume a session with `claude --resume` or
`claude --continue`, Claude Code restores the tasks scheduled with `CronCreate`" and "A
self-paced `/loop` isn't restored"
([scheduled tasks](https://code.claude.com/docs/en/scheduled-tasks#limitations)). A self-paced
`/loop` uses `ScheduleWakeup`; 2.1.293 restores a wakeup only for a background job
(`CLAUDE_JOB_DIR`), so a fork does not get it **(source)**.

### Record shapes (measured, 2.1.285, `claude -p`)

The assistant record (other keys left out):

```json
{"type": "assistant", "uuid": "d83bbc15-…", "parentUuid": "02572246-…",
 "timestamp": "2026-10-15T11:08:03.584Z",
 "message": {"id": "msg_011Cg3v9…", "role": "assistant", "stop_reason": "tool_use",
   "content": [{"type": "tool_use", "id": "toolu_01FzBCV2…", "name": "CronCreate",
                "input": {"cron": "* * * * *", "prompt": "Reply with the single word PING.",
                          "recurring": true}}]}}
```

The user record that holds the result. `toolUseResult` is beside `message`, not in it:

```json
{"type": "user", "uuid": "dea36276-…", "parentUuid": "d83bbc15-…",
 "sourceToolAssistantUUID": "d83bbc15-…",
 "message": {"role": "user", "content": [{"type": "tool_result",
   "tool_use_id": "toolu_01FzBCV2…",
   "content": "Scheduled recurring job 0e6ed837 (Every minute). Session-only (not written to disk, dies when Claude exits). Auto-expires after 7 days. Use CronDelete to cancel sooner."}]},
 "toolUseResult": {"id": "0e6ed837", "humanSchedule": "Every minute", "recurring": true,
                   "durable": false}}
```

`/loop 5m …` makes the model call the same `CronCreate` tool, so it writes the same two records.

A fire in the TUI writes `{"type": "system", "subtype": "scheduled_task_fire", "taskId", "cron",
"prompt", …}`. A fire over ACP (SDK, 2.1.293) writes no system record; it writes
`queue-operation` `enqueue` (content = the prompt) and a `type: "user"` record with
`"turnOrigin": "scheduled"`, `"promptSource": "system"`, `"isMeta": true`. The rebuild reads none
of these.

### Measured

| Run | Result |
|---|---|
| Parent `claude -p` calls `CronCreate '* * * * *'` (job `0e6ed837`). ACP fork, then TUI `claude --resume <fork> --debug-file …` | `resume: resurrected 1 session cron task(s)`, then `[ScheduledTasks] firing 0e6ed837 (recurring)` at once |
| CLI fork (`-p --resume <parent> --fork-session`) whose turn calls `CronDelete 0e6ed837` (result `Cancelled job 0e6ed837.`, so `-p --resume` rebuilt it too). Then TUI resume | no `resurrected` line; `scheduler start() — enabled=false, hasTasks=false` |

So a later `CronDelete` in the transcript stops the rebuild. In the code, the `tool_use` alone is
enough; its result is not read.

## Question 2: a supported switch

- **`CLAUDE_CODE_DISABLE_CRON=1`** is documented: "Set `CLAUDE_CODE_DISABLE_CRON=1` in your
  environment to disable the scheduler entirely. The cron tools and `/loop` become unavailable,
  and any already-scheduled tasks stop firing"
  ([scheduled tasks](https://code.claude.com/docs/en/scheduled-tasks#disable-scheduled-tasks)).
  In the code it is the first test of the feature gate (2.1.285 `yH()`, 2.1.293 `Fk()`), and the
  rebuild returns at once when the gate is off **(source)**.
  - **(measured)** TUI `claude --resume <plain fork>` with the variable: no `resurrected` line, no
    scheduler start. The same fork without the variable: `resurrected 1`, and it fires.
  - **(measured)** ACP: `claude-agent-acp` started with the variable in its environment, fork and
    `session/resume`, 100 s: 0 scheduled turns (the same steps without it: 2 in 110 s). So the
    SDK passes the variable to its claude process.
- It is **per process**. The records stay in the fork, so a later `claude --resume <fork>`
  without the variable rebuilds the parent's cron again (measured: the same fork, with and
  without).
- It is **all or nothing**. The child cannot use `/loop` or the cron tools while the variable is
  set. #197 decided that a person who wants a loop in the child types `/loop` in it. With the
  variable, that does not work.
- No CLI flag: `claude --help` (2.1.285) has no line with "cron". No setting key: a search of the
  binary's strings found no settings key for cron. `tengu_kairos_cron` is a server feature gate, not a user
  setting **(source)**.
- Not a supported switch: `CLAUDE_CODE_RESUME_SOURCE_ALIVE` (`<sessionId>|<boundaryAt>|<parentSessionId>`).
  claude sets it for its own background-session forks. With it, the resume scan reads only
  records after `boundaryAt`, so no cron comes back. It is not documented, and it also changes
  other resume steps (file-history copy, a "this session began as a fork" note) **(source, not
  measured)**. Do not use it.

## Question 3: edit the forked copy

The edit: in the fork's transcript, on each `type: "user"` record whose `tool_result` answers a
`CronCreate` `tool_use` and whose `toolUseResult.durable` is not `true`, **delete the
`toolUseResult` key**. For 2.1.293 and later, also set `attachment.tasks` to `[]` on each
`session_cron_carry` attachment. Change nothing else.

Why this edit:

- The rebuild needs `toolUseResult.id` (step 2 above). Without it, the call is skipped.
- `toolUseResult` is record metadata. The model gets `message.content`, which is not changed, so
  the conversation that the model sees is the same.
- `uuid`, `parentUuid` and the record order are not changed, so the chain is safe. It is also
  safe for other readers that hage has (they read `message`).
- A fork is a new file with new uuids (`forkSession()`), so the edit never touches the parent.

Measured (script `strip.py` in the scratch directory, 30 lines):

| Run | Result |
|---|---|
| ACP fork → edit (1 record) → `session/resume` → 110 s | 0 scheduled turns, 0 `enqueue` records |
| TUI `claude --resume <edited fork> --debug-file …` | no `resurrected` line; `scheduler start() — enabled=false, hasTasks=false` |
| `claude -p --resume <edited fork> "What job id did your CronCreate call return earlier …?"` | `Job ID 0e6ed837 with prompt "Reply with the single word PING."`, so the model still has the history. No `resurrected` line |
| Chain check after these runs | the walk from the last assistant record by `parentUuid` reaches the root through 50 records, and passes the edited record |

Edge cases (source):

- A `CronCreate` in a sidechain (subagent) record: the scan reads all loaded records, so the edit
  must also look at all records, not only the main chain. The script does.
- The cron rebuilds only when a `CronCreate` record and its result are both present. A fork cut
  by a fork point (busy parent) before the result has no rebuild to stop.

## Question 4: the ACP route

hage's `ClaudeAdapter.fork_session` (`app/src/hage/adapters/claude.py`) does `session/fork`
(with `_meta.jetbrains.air.fork` for a busy parent), then `session/resume` on the same
connection. A pane child gets the same fork first (`_fork_and_let_go` in `app/src/hage/daemon.py`),
then hage stops the ACP process and the pane runs `claude --resume <fork id>`.

**(measured)** The same steps from a script that uses hage's `AcpClient` and `spawn`, on the
parent with job `0e6ed837`, then 110 s idle:

- The fork ran the parent's cron: two turns at 11:10:02 and 11:11:02, each a `queue-operation`
  `enqueue` of `Reply with the single word PING.`, a user record with `turnOrigin: scheduled`,
  and an assistant reply `PING`. The model was the SDK default (Opus), not the parent's.
- hage's ACP client got one `session/update` in the whole run (at resume). The two scheduled turns
  sent **none**. So a child in hage runs the parent's loop in the background, it costs tokens, and
  hage does not see it.
- So both a child in hage and a pane child need the fix. For a pane child, the ACP process lives
  for the fork and the linger only; 2.1.293 waits for the next slot, so a fire in that short time
  is not likely, but the pane's `claude --resume` then rebuilds and fires at once (Question 1).

With the edit between `session/fork` and `session/resume`, the ACP fork ran 0 scheduled turns,
and the later TUI resume rebuilt nothing (Question 3).

## Recommendation

Use the **transcript edit**, done by hage in `ClaudeAdapter.fork_session`, after
`session/fork` returns and before `session/resume`:

1. Find the fork's file: `<SESSIONS_ROOT>/<project dir of parent.cwd>/<fork id>.jsonl`. It is
   complete when `session/fork` returns (a file copy, see [native-fork](native-fork.md)).
2. Collect the ids of all `tool_use` blocks named `CronCreate` in assistant records.
3. On each user record with a `tool_result` for one of these ids and a `toolUseResult` that is
   not `durable: true`: delete `toolUseResult`. On each `session_cron_carry` attachment: set
   `tasks` to `[]`.
4. Write a temp file and rename it over the fork's file.

This puts the fix at the fork step, so a child in hage and a pane child both get it, as #197
asked. It is permanent for the fork: every later resume, by hage or by a person, has no cron.
The child can still use `/loop`, because the cron tools stay on.

Why not the other options:

- **`CLAUDE_CODE_DISABLE_CRON=1`** is the supported switch, but it does not meet #197's rules:
  it removes `/loop` from the child, and it must be set on every process that resumes the fork
  (a person's own `claude --resume <fork>` would bring the cron back). Keep it as a fallback if a
  later claude version changes the record shape. Then hage can set it on the fork's first
  process only and accept that `/loop` is off there.
- **First-turn `CronDelete`** works (Question 1, measured), but it costs a model turn, it must
  know the job ids, and it races the first fire: 2.1.285 fires a missed recurring job at once when
  the TUI starts.

The shape is not a public contract (`toolUseResult` is internal). hage should check it in the
real-agent fork test: a parent with a `CronCreate`, a fork, and `resume: resurrected` must not
appear, or no `turnOrigin: scheduled` record in a short wait. Note the version split: the pane
uses the installed `claude`, and hage's ACP path uses the SDK's own claude.

## Not measured

- A `/loop 5m` typed in the TUI. The test used a direct `CronCreate` call. The docs say that
  `/loop` with an interval "converts it to a cron expression, schedules the job", with
  `CronCreate` as the tool, and #197 saw the same `taskId` fire in real `/loop` forks.
- A `session_cron_carry` record on disk. No test session wrote one. It is in 2.1.293 only, and
  when claude writes it is not traced. The handling above is from source.
- A durable job (`durable: true`). It lives in `.claude/scheduled_tasks.json` of the project, not
  in the session, so a fork in the same folder shares it. #197 is about session-only jobs.

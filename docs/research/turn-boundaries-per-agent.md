# Turn boundaries per agent

Research for ticket [#90](https://github.com/maxxhuang/hage/issues/90), part of the map
[#89](https://github.com/maxxhuang/hage/issues/89) (Activity history). Measured 2026-10-05 on
Max's machine, against the real transcripts on disk. Read only: no transcript was changed and no
model was called. Code citations are at `f38a1b7`, paths under `app/src/hage/`.

The terms are from `GLOSSARY.md`: a **Turn** starts at a message the human wrote and ends when the
agent finishes answering; a human message sent before that end is **steering** and joins the turn.

Tags: **(measured)** is a count on this corpus; **(source)** is read from the agent's shipped code.

## Corpus

| agent | version | files read | records |
|---|---|---|---|
| claude | 2.1.223 (most), 2.1.270 to 2.1.285 | 544 main transcripts, 148 subagent files | 114.5K |
| omp | `@oh-my-pi/pi-coding-agent` 17.4.0 | 142 main sessions, 137 subagent files | 66K |
| pi | `@earendil-works/pi-coding-agent` 0.80.3 | 4,661 main files (type census on a seeded sample of 600) | — |
| codex | 0.124 to 0.154 | 110 rollouts (50 of them are imported claude sessions), `thread_turns` | — |
| agy | 1.2.17 | 110 conversations (`transcript_full.jsonl`) | 44,482 |

**pi is not a human fleet.** 3,605 of the 4,661 pi sessions are a scheduled health check (one
prompt each). The pi numbers below are given with and without those runs.

## Summary table

| | human-written signal | end-of-turn marker | steering | non-human prompts marked? | normalizer |
|---|---|---|---|---|---|
| claude | `origin.kind: "human"` (with gaps) | `stop_reason: end_turn` (dedupe on `message.id`); `system/turn_duration` CLI only | `queue-operation` + `attachment/queued_command` | yes: `origin.kind`, `isMeta`, `isCompactSummary`, `scheduled_task_fire` | drops all |
| omp | `attribution: "user"` on `role: user` | `stopReason` `stop` / `aborted` / final `error` | `steering: true` | yes: `custom_message.customType`, roles | drops all; `developer` becomes agent text |
| pi | none | `stopReason` only | none (position only) | no | drops all |
| codex | `item_completed` with `item.type: UserMessage` | `task_complete` / `turn_aborted`; `thread_turns.status` | none (second UserMessage in the same `turn_id`) | yes: roles and tags | no adapter |
| agy | `USER_INPUT` + `USER_EXPLICIT` | **none**; infer from a `PLANNER_RESPONSE` with no `tool_calls` | none (position only) | yes: `SYSTEM_MESSAGE`, `EPHEMERAL_MESSAGE` | no adapter |

No agent writes a marker for a turn that waits on a permission ask, and no agent writes one when
its process is killed hard. omp writes `session_exit` for a clean exit and for most signals.

## claude

**1. Human-written signal.** `type: "user"`, text content, `origin.kind: "human"`, with
`promptSource: "typed"` (CLI) or `"sdk"` (ACP). 925 records **(measured)**.

```json
{"type":"user","origin":{"kind":"human"},"promptSource":"typed","entrypoint":"cli","version":"2.1.273","message":{"content":"write a file to os tmp folder with the content: <...>"}}
```

Two gaps. A slash command the human typed has no `origin` before 2.1.273 (103 records with
`<command-message>` text; 69 with `origin.kind: "human"` from 2.1.273). `claude -p` runs
(`entrypoint: "sdk-cli"`) have no `origin`, only `promptSource: "sdk"` and `turnOrigin: "sdk"`
(368). A rule that holds over the whole corpus:

- `type == "user"`, not `isMeta`, not `isCompactSummary`, has a text block (a tool result is a
  `tool_result` block only), and one of:
  - `origin.kind == "human"`;
  - no `origin`, text starts with `<command-message>`, and the previous record is not
    `system/scheduled_task_fire`;
  - no `origin` and `promptSource == "sdk"`.

**2. End of turn.** `assistant.stop_reason`: `tool_use` 24,373, `end_turn` 3,222,
`stop_sequence` 45, null 7. `system` subtypes: `stop_hook_summary` 2,711, `turn_duration` 2,325,
`scheduled_task_fire` 1,265, `away_summary` 421, `local_command` 46, `compact_boundary` 21
**(measured)**.

```json
{"type":"system","subtype":"turn_duration","durationMs":<n>,"entrypoint":"cli"}
```

- `turn_duration` is **not** a reliable marker. Only `entrypoint: "cli"` writes it; ACP and `-p`
  sessions never do. It is also missing from 176 CLI human turns that ended with `end_turn`
  (116 on 2.1.223, 41 on 2.1.273). It looks complete from 2.1.285 only.
- `end_turn` is the better marker, but it repeats: one API message is split into one record per
  content block and each copies `stop_reason`. 248 turns have two `end_turn` records with the
  same `message.id`. Dedupe on `message.id`.
- **Interrupted**: a `type: user` record with `interruptedMessageId` and the text
  `[Request interrupted by user]` (or `… for tool use]`). Of 28 interrupted human turns, 18 got a
  `turn_duration` after it and 10 got nothing.

  ```json
  {"type":"user","interruptedMessageId":"msg_<...>","message":{"content":[{"type":"text","text":"[Request interrupted by user]"}]}}
  ```
- **Waiting on an ask** (permission or `AskUserQuestion`): no marker. The last record is an
  assistant with `stop_reason: "tool_use"` and no `tool_result`. `durationMs` does not count the
  wait (wall time 21.9 min against `durationMs` 4.2 min in one turn).
- **Crashed or killed**: no marker. 10 human turns end at EOF with no close (7 of them
  interrupted). 332 `-p` sessions have a prompt and no assistant record.

**3. Steering.** `queue-operation`: `enqueue` 2,423, `dequeue` 2,085, `remove` 336, `popAll` 1.
A message typed during a turn is `enqueue` (text truncated), then `remove`. The full text lands in
an attachment, not in a `type: user` record:

```json
{"type":"attachment","attachment":{"type":"queued_command","prompt":"also check '<path>' to understand …","commandMode":"prompt","origin":{"kind":"human"}}}
```

118 human turns got steering this way; 25 more got a human `type: user` record before
`end_turn`. A message typed during a turn but delivered after it is `enqueue`, `dequeue`, then a
`type: user` with `promptSource: "queued"` (10). That one starts a new turn.

**4. Non-human prompts.**

| prompt | count | marked by |
|---|---:|---|
| `/loop` wakeup | 1,261 | `system/scheduled_task_fire` (`cron`, `prompt`) before a `type: user` with `<command-message>` text and `origin: null`; `turnOrigin: "scheduled"` from 2.1.285 |
| task notification | 329 | `origin.kind: "task-notification"`, `promptSource: "system"`, `<task-notification>` text |
| skill expansion | 1,576 | `isMeta: true`, text "Base directory for this skill: …" |
| slash command output | 111 | `<local-command-stdout>`; `<local-command-caveat>` with `isMeta` |
| bash mode | 7 | `<bash-input>` / `<bash-stdout>` text |
| compaction summary | 21 | `isCompactSummary: true`, `isVisibleInTranscriptOnly: true` |
| peer message, subagent hand-back | 44 | `origin.kind: "peer"`, `isMeta` |
| teammate prompt | 105 | `<teammate-message>` text, no `origin`, `agentName`, `teamName` |
| auto-continuation | 2 | `origin.kind: "auto-continuation"` |
| hook output, system reminders | 45K+ | never `type: user`: `attachment` records (`hook_success` 28,176, `hook_additional_context` 3,084, `hook_system_message` 1,167, `total_tokens_reminder` 13,018) |
| subagent first prompt | 148/148 | `isSidechain: true`, `agentId`, `origin: null`, in `subagents/*.jsonl` |

```json
{"type":"system","subtype":"scheduled_task_fire","cron":"*/2 * * * *","prompt":"/check-build-queue"}
```

**5. Turn lengths.** Human turns closed by `turn_duration`, n=787. Records are all JSONL lines;
attachments are a large share.

| | p50 | p90 | p99 | max | over default |
|---|---:|---:|---:|---:|---:|
| records | 48 | 175 | 647 | 1,069 | 70.5% > 30 |
| wall minutes | 1.6 | 8.7 | 211 | 1,564 | 8.9% > 10 |
| `durationMs` minutes | 1.6 | 7.3 | 34.8 | — | 6.6% > 10 |

All turns, `/loop` wakeups included (n=2,047): p50 18 records and 0.3 min; 28.6% over 30 records.

**Normalizer.** `claude_updates` (`adapters/transcripts.py:244-287`) keeps none of these signals:

- `:253-258` maps every user text block to `user_message_chunk`: skill bodies, wakeups, task
  notifications, compaction summaries and interrupt markers look the same as a typed message.
  `origin`, `isMeta`, `isCompactSummary`, `promptSource` and `turnOrigin` are not carried, and
  `_stamped` (`:211-220`) adds only the timestamp.
- `:269-285` drops `stop_reason` and `message.id`.
- `:287` drops `system` (`turn_duration`, `scheduled_task_fire`, `compact_boundary`),
  `queue-operation` and `attachment`. So the steering text in `queued_command` is lost.
- On the live ACP path, `stopReason` goes only to the caller of `prompt()`
  (`adapters/claude.py:102-108`, `daemon.py:1191-1192`). It is not in the update stream.

## omp

**1. Human-written signal.** `type: message`, `role: "user"`, `attribution: "user"`.
`attribution` is on all 1,023 user messages; its type is `"user" | "agent"`
(`pi-ai/src/types.ts:107`, **source**). Tool results, compaction and branch summaries have their
own role or type. `attribution: "agent"` marks the subagent first prompt (136/136,
`task/executor.ts:1908`) and parent IRC messages into a subagent (101). One false positive: a
`[budget notice]` with `attribution: "user"` in a subagent file.

```json
{"type":"message","message":{"role":"user","content":[{"type":"text","text":"What exact shell command did you run earlier? …"}],"attribution":"user"}}
```

**2. End of turn.** No turn-end record. The signal is `assistant.stopReason`
(`stop|length|toolUse|error|aborted`, `types.ts:822`): `toolUse` 20,568, `stop` 714, `error` 120,
`aborted` 74 **(measured)**.

- `error` does not always end a turn: 40 errors carry `retryRecovery.status: "recovered"`, and
  an `error` is followed by another `error` 23 times and by a `toolUse` 14 times. Only an `error`
  with no retry after it is an end.
- **Interrupted**: `aborted`. In 20 cases a `steering: true` user message follows at once: the
  steer caused the abort.
- **Waiting on an ask**: an `ask` tool call, then `tool_execution_start`, and no `toolResult`
  until the human answers. Nothing marks the wait. 98 asks waited p50 1.6 min, p90 25 min.
- **Exit**: `custom/session_exit` with `kind` `normal` (`dispose` 235, `manual` 26), `signal`
  (`sighup` 20, `sigterm` 10) or `fatal` (`uncaught_exception` 14). Only 6 main turns are open at
  EOF.
- **Auto-continuation after `stop`, with no human**: a `developer` message ("You stopped with N
  incomplete todo item(s)") follows a `stop` 38 times; `goal-continuation` once.

```json
{"type":"message","message":{"role":"assistant","content":[{"type":"thinking"},{"type":"text"}],"stopReason":"aborted","errorMessage":"Interrupted by user"}}
```

**3. Steering.** `steering: true` on a user message (`session/agent-session.ts:6036-6044`,
**source**). A follow-up has no flag (`:6028-6035`) and is delivered only when the agent goes
idle, so it starts a new turn. A steer lands after the `toolResult` of the batch in progress:
113 of 139 come after `toolUse`, 20 after `aborted`, 5 after `stop`. Of 108 human messages that
joined an open turn, 102 have the flag.

```json
{"message":{"role":"user","content":[{"type":"text","text":"and what is the pr link"}],"steering":true,"attribution":"user"}}
```

**4. Non-human prompts.** All marked, by `custom_message.customType` (with `display`,
`attribution`) or by a role other than `user`:

| prompt | count | marked by |
|---|---:|---|
| skill or slash expansion | 76 | `skill-prompt`, `display: true`, `attribution: "user"`, text "[IMPORTANT: The user has invoked the … skill"; follows `stop` 45 times, so it is the only record of a human-started turn |
| background job done | 61 | `async-result`, `<system-notice>` |
| agent IRC | 104 | `irc:incoming` |
| system reminders | 167 + 39 | `mid-run-todo-nudge` (`display: false`), `todo-error-reminder`, `resolve-reminder`; `developer` role with `<system-reminder>` (`attribution: "agent"`) |
| extension context | 189 | `llm-kb`, `llm-kb.digest` |
| other | — | `xdev-mount-notice`, `thinking-loop-redirect`, `goal-mode-context`, `goal-continuation`, `launch-completion`, `ttsr_injection`; `fileMention` role (an @-file), `bashExecution` role (a typed `!` command) |
| subagent first prompt | 136/136 | `attribution: "agent"` plus a `session_init.task` record |

**5. Turn lengths.** 747 closed turns in the main sessions; `stop`, final `error` and `aborted`
close a turn; steers join.

| | p50 | p90 | p99 | max | over default |
|---|---:|---:|---:|---:|---:|
| records | 23 | 166 | 513 | 2,407 | 45.4% > 30 |
| minutes | 1.4 | 13.5 | 149 | 633 | 14.5% > 10 |

**Normalizer.** `omp_updates` (`adapters/transcripts.py:301-376`):

- `:335-376` never reads `stopReason`, the only end-of-turn signal.
- `:352-363` drops `attribution` and `steering`. Subagent prompts, IRC messages and steers all
  become a plain `user_message_chunk`.
- `:332` drops every type other than `message`, `title` and two `custom` types: so
  `custom_message` (including the human-started `skill-prompt`), `compaction`, `branch_summary`
  and `ttsr_injection` are lost.
- **`:360` maps every role other than `user` to `agent_message_chunk`**: the `developer` role
  (system reminders, todo nudges) reads as text the agent wrote. This is a provenance bug today.
- `fileMention` and `bashExecution` have no `content`, so they give nothing.
- Kept: `session_exit` (`:321-329`), `tool_execution_start` (`:310-320`), `toolResult` (`:338-350`).

## pi

pi has the same layout as omp, but a different package and fewer marks.

**1. Human-written signal.** None. `role: user` has no `attribution`, `steering` or `synthetic`
key. Scheduled prompts, a Ralph loop prompt ("# Ralph Agent Instructions", 21) and `/exit` (19)
are plain user text. Skill expansions (`<skill name=…>`, 79) and @-files (`<file name=…>`, 37)
are inline text.

```json
{"message":{"role":"user","content":[{"type":"text","text":"summarize progress.txt to progress-summarized.txt"}],"timestamp":<n>}}
```

**2. End of turn.** `stopReason` only. Sample of 600 files: `toolUse` 6,073, `stop` 728, `error`
22, `aborted` 1; the full corpus has `length` 2. An `error` is followed by `toolUse` 53 times, a
retry. **No exit record**: 257 sessions are open at EOF, on a `toolResult` (168) or an assistant
`toolUse` (84). No ask tool exists.

**3. Steering.** No flag: a steer and a follow-up are the same plain user message
(`dist/core/agent-session.js:949-961` and `:965-977`, **source**). Only the position tells: all
222 steers come right after a `toolResult`, not after a `stop`.

**4. Non-human prompts.** Not marked (see 1). The only `custom_message` is `llm-kb-context`
(`display: false`).

**5. Turn lengths.**

| | n | records p50 / p90 / p99 / max | > 30 | minutes p50 / p90 / p99 / max | > 10 min |
|---|---:|---|---:|---|---:|
| all | 5,453 | 22 / 32 / 84 / 324 | 12% | 1.4 / 2.4 / 13 / 75 | 1.6% |
| without the scheduled runs | 1,873 | 12 / 54 / 104 / — | 23.8% | 0.8 / 6.4 / 17.9 / — | 4.4% |

**Normalizer.** The same `omp_updates` (`adapters/pi.py`, `FileSource(..., normalize=omp_updates)`),
so the same drops apply. pi has fewer signals to lose.

## codex

hage has **no codex adapter** (`adapters/` holds `claude`, `omp`, `pi`; "codex" appears only in
`web/static/fleet.js`). So hage keeps none of these signals today.

**1. Human-written signal.** `event_msg` / `item_completed` with `item.type: "UserMessage"`
(418). Do not use `response_item` with `role: user` (507): it also holds harness text
(`<environment_context>` 43, `<recommended_plugins>` 22, `# AGENTS.md instructions` 9,
`<user_shell_command>` 6, `<subagent_notification>` 6, `<turn_aborted>` 3). `role: developer`
(160) holds `<permissions…>`, `<skills_instructions>` and similar. None of this became a
UserMessage. Every non-plain UserMessage came from an imported claude session. 0.124+ writes no
`event_msg user_message`.

```json
{"type":"event_msg","payload":{"type":"item_completed","turn_id":"019dd3d9…","item":{"type":"UserMessage","content":[{"type":"text","text":"use cli to check if I have a postgresql server…"}]}}}
```

**2. End of turn.** The strongest of the five. A turn opens with `task_started{turn_id}` and
closes with `task_complete{turn_id, last_agent_message}` (411; 6 also carry `error`, all
spend-cap) or `turn_aborted{reason: "interrupted", duration_ms}` (7).
`thread_turns.status` (400 rows): `completed` 389, `failed` 6, `interrupted` 4, `inProgress` 1.

```json
{"type":"event_msg","payload":{"type":"turn_aborted","turn_id":"019dd961…","reason":"interrupted","duration_ms":1532769}}
```

- **Crashed**: no close. The one `inProgress` row is a turn whose next `task_started` came one
  minute later; the row stays `inProgress`. A crash shows only as a new `task_started` before a
  close.
- **Waiting on an ask**: not on disk; it shows as `inProgress`.
- 218 of 400 rows have a null `started_at` or `duration_ms` (legacy migration).

**3. Steering.** No marker. A second UserMessage arrives in the same `turn_id`, after a
`function_call_output`: 7 steered turns. `queue_1.sqlite` has 0 rows.

**4. Non-human prompts.** A subagent prompt is not user role: the subagent rollout has
`source.subagent.thread_spawn{parent_thread_id, depth, agent_nickname, agent_role}`, replays the
parent's records, then has `inter_agent_communication_metadata{trigger_turn: true}`. A parent
woken by a child gets a `<subagent_notification>` user-role item, not a UserMessage: 6 parent
turns start with no UserMessage. No hook records; `goals_1.sqlite` is empty.

**5. Turn lengths.** Native turns (imports and replays out), n=223 closed, 2 open. codex writes
about two records per item (`response_item` and `item_completed`) plus `token_count`, so its
record counts are about 2x the others.

| | p50 | p90 | p99 | max | over default |
|---|---:|---:|---:|---:|---:|
| records | 29 | 164 | 392 | 581 | 48% > 30 |
| minutes | 0.54 | 5.3 | 45 | 488 | 2.7% > 10 |

**What an adapter needs**: `task_started` and `task_complete` / `turn_aborted` as start and end;
human text from UserMessage only; close an open turn at the next `task_started`; drop replayed
records.

## agy

hage has **no agy adapter** (see [agy-column](agy-column.md)).

**1. Human-written signal.** `type: USER_INPUT`, `source: USER_EXPLICIT` (510); it is the only
source of `USER_INPUT`. Every one is wrapped in `<USER_REQUEST>…</USER_REQUEST>` plus
`<ADDITIONAL_METADATA>`. A slash command stays as typed; there is no expansion record.

```json
{"step_index":0,"source":"USER_EXPLICIT","type":"USER_INPUT","status":"DONE","created_at":"2026-10-01T03:41:09Z","content":"<USER_REQUEST>\nPlease run /triage-flaky-tests …"}
```

Census (`type`, `source`, `status`): `PLANNER_RESPONSE MODEL DONE` 19,656; `GENERIC MODEL DONE`
15,557; `GENERIC MODEL RUNNING` 2,712; `GENERIC MODEL ERROR` 41; `SYSTEM_MESSAGE SYSTEM DONE`
2,951; `EPHEMERAL_MESSAGE SYSTEM_SDK DONE` 2,526; `CHECKPOINT SYSTEM DONE` 510; `ERROR_MESSAGE
SYSTEM DONE` 18. This replaces the older four-type list in the wiki.

**2. End of turn.** **No structural marker.** The closest is a `PLANNER_RESPONSE` with no
`tool_calls`: it is the record before the next human message in 390 turns, and the last record at
EOF in 107, of 510. 9 turns have none. Interrupted and crashed turns leave nothing specific, only
`ERROR_MESSAGE` and `GENERIC status: ERROR` records. A permission wait leaves no trace.

**3. Steering.** No marker. 10 `USER_INPUT` records arrive mid-work, after a tool call or
result. A steer cannot be told from an interrupt.

**4. Non-human prompts.** `SYSTEM_MESSAGE` (2,951): "The following is a <SYSTEM_MESSAGE> not
actually sent by the user… sender=<conv>/task-N", a background task done. **867 of them wake an
agent that had already finished**: work with no human message. `EPHEMERAL_MESSAGE` /
`SYSTEM_SDK` (2,526): plugin and hook injection (`[llm-kb PASS]…`). `CHECKPOINT`: the compaction
summary. No separate subagent conversations: all 110 files start with `USER_INPUT`.

**5. Turn lengths.** From `USER_INPUT` to the first final `PLANNER_RESPONSE`, n=501.

| | p50 | p90 | p99 | max | over default |
|---|---:|---:|---:|---:|---:|
| records | 24 | 127 | 473 | 966 | 44% > 30 |
| minutes | 1.1 | 6.3 | 29 | 98 | 5.4% > 10 |

If a turn runs to the next human message instead, the background wakes stretch it: p90 17 min,
p99 422 min, max 5,064 min, 15% over 10 min.

**What an adapter needs**: an inferred end of turn; human text from `USER_EXPLICIT` only;
`SYSTEM_MESSAGE` as its own kind, never as user text.

## What this changes in map #89

1. **The 30-record default is not a "long turn" threshold.** It is below the median human turn
   for claude (p50 48, 70.5% over) and near the median for omp (23), codex (29) and agy (24),
   where 44-48% go over. Record counts also do not compare across agents: claude counts
   attachments, codex writes two records per item. The 10-minute default puts 3-15% of turns
   over, which fits "long". A records threshold near p90 (about 130-175) or minutes only would
   match the intent.
2. **"The agent's own structural end-of-turn marker" exists for only two agents.** codex
   (`task_complete` / `turn_aborted`) and claude (`end_turn`, deduped on `message.id`;
   `turn_duration` is CLI-only and has gaps) have one. omp and pi have only `stopReason`, where
   `error` can be retried. agy has none, and the end must be inferred.
3. **No agent marks a crash or a permission wait** (omp marks a clean exit). A turn can stay
   open. The map needs a rule: the next human message that is not steering, or the next
   `task_started`, closes the open turn. A turn waiting on an ask is correctly open.
4. **Work with no human message is common.** claude `/loop` wakeups (1,261), agy wakes after a
   finished turn (867), codex `<subagent_notification>` turns (6), omp todo-nudge continuations
   (38). "A turn starts at a message the human wrote" leaves this work in no turn. The map must
   say if it gets its own entry, joins the previous turn, or is hidden.
5. **A human-started turn can have no human-typed record.** An omp `skill-prompt` is the only
   record after `stop` 45 times; an old claude slash command has no `origin`. The Request must
   read these too.
6. **Steering is not always a user record.** claude puts the steer text in
   `attachment/queued_command`. pi, codex and agy have no flag; only the position (after a tool
   result, before the final answer) tells. An omp steer just after `aborted` should join the
   aborted turn.
7. **pi cannot tell a human from a scheduled prompt.** Its history entries are inferred from
   text that may not be human.
8. **The normalized stream must carry new fields before any of this works.** Every normalizer
   drops the end-of-turn signal and the provenance. A build ticket needs at least: a provenance
   field on `user_message_chunk` (human, steering, scheduled, notification, skill, compaction,
   subagent), a turn-end update with its reason, and the steering text from claude attachments.
   The omp `developer` role must stop being agent text (`transcripts.py:360`).

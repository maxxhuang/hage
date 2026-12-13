# agy `-p` stream-json as a session control path

> Research for ticket [#98](https://github.com/maxxhuang/hage/issues/98), part of map
> [#95](https://github.com/maxxhuang/hage/issues/95). Measured on this machine on
> 2026-10-06 against `agy 1.2.17`. Builds on `docs/research/agy-column.md` (branch
> `research/agy-column`, agy 1.2.16).

Each fact has a tag:

- **[M]** measured here. The probe (`p2` … `p15`) is in "Probes" at the end.
- **[S]** read from the binary: a string from `strings -n 6 ~/.local/bin/agy`. Many are
  agy's own changelog, which is in the binary. A changelog line says what the authors
  intended. It is not a measurement.
- **[P]** a prior measurement in `agy-column.md` (agy 1.2.16). Not measured again.

hage code is cited at commit `e5eb170`.

## Summary

**Verdict: yes for create, prompt, resume and stop. Cancel works only by a restart.**
One `agy` process holds one conversation and runs one turn for each stdin line. A
signal ends the whole process. Then `--conversation <id>` resumes the conversation in a
new process. The interrupted text stays in the conversation.

| Question | Answer |
|---|---|
| Argv | `agy --input-format stream-json --output-format stream-json --mode plan --sandbox -p=` **[M]** |
| Stdin line | `{"event":"user","message":{"content":"…"}}` or `content: [{"type":"text","text":"…"}]` **[M]** |
| Conversation id | in `init`, emitted at start-up before any prompt (about 1 s) **[M]** |
| Several prompts on one process | yes; the process stays alive between turns **[M]** |
| 2nd prompt during a turn | it waits in a queue; it does not steer **[M]** |
| Cancel one turn | no stdin event. SIGINT or SIGTERM ends the process: `result` `ERROR` `interrupted`, exit 1 **[M]** |
| After a cancel | the partial reply stays in the transcript as a `DONE` step; resume sees it **[M]** |
| End by stdin EOF | runs all queued prompts, then exit 0 **[M]** |
| Resume | `--conversation <id>` with stream-json input works; `step_index` continues **[M]** |
| `transcript.jsonl`, `presence/<id>.lock` | written; lock held for the life of the process, also between turns **[M]** |
| `history.jsonl` | not written **[M]** |
| Output events | `init`, `step_update`, `result`; 4 `step_type` values seen **[M]** |
| `--print-timeout` | per turn; it emits an early `result` and does not stop the turn. Do not use it **[M]** |
| Permission gate | none: `permission_mode: always-proceed`, and a tool ran without a question in `--mode plan --sandbox` **[M]** |

## 1. Auth

- **[M]** In the first session of this research, all headless runs stopped at
  `Authentication required` (exit 1, `result` `error: "authentication failed or timed
  out"`). agy had been updated to 1.2.17 on 2026-10-05. After the user logged in once in
  the TUI, `agy -p 'Reply with the single word OK…' --output-format stream-json --mode
  plan --sandbox` worked.
- **[M]** agy authenticates before it reads stdin. Lines written at t=0 got no answer
  during the auth failure.
- So for hage: an agy update can need a new interactive login. Then every hage-made agy
  session fails at once with exit 1 and that error `result`. hage must show it as a
  condition, not retry.

## 2. Argv

- **[M]** `-p` needs a value. A bare `-p` at the end gives `flag needs an argument: -p`,
  exit 2. `agy -p --input-format …` takes `--input-format` as the prompt and exits 2.
- **[M]** `-p=` (an empty value) works with `--input-format stream-json`. All prompts then
  come from stdin.
- **[M]** `--help`: `--input-format … requires --output-format stream-json`.
- **[M]** `--mode plan` puts `/plan ` before each prompt in the transcript:
  `content: "<USER_REQUEST>\n/plan Reply with …"`.

## 3. Stdin line format

- **[M]** Both forms run a turn:
  - `{"event":"user","message":{"content":[{"type":"text","text":"Reply with OK"}]}}`
  - `{"event":"user","message":{"content":"Reply with OK"}}`
- **[M]** The discriminator is `event` (not `type`, as in `claude -p`).
- **[M]** `{"event":"foo"}`: stderr `warning: ignoring unsupported stream input message
  event "foo"`. The process goes on.
- **[M]** Fatal lines. Each emits an error `result`, and the process exits 1. Queued
  prompts after it do not run:
  - a line that is not JSON: `failed to decode stream input: invalid character …`
  - `{"event":"user"}`: `stream input "user" message is missing the "message" field`
- **[M]** A turn that the model service refuses ends the same way: an error `result`
  (`Spend cap breached for project: …`), then the process exits about 0.1 s later. Seen in hage's
  journal on 2026-12-13, twice.
- **[S]** `stream input "user" message has no content`. A line with `content: []` was
  sent after a fatal line, so its effect is not measured.
- **[S]** `user` is the only input event. There is no `interrupt`, `cancel` or control
  event in 1.2.17.

## 4. Several prompts on one process

- **[M]** `p2`: two prompts, the second sent 3 s after the first `result`. The process
  stayed alive between them. Each turn gave its own `result`. `step_index` went 0–1,
  then 2–3.
- **[M]** `p3`, `p15`: a second prompt sent while turn 1 ran. agy wrote nothing for it
  until turn 1 ended. Then it emitted its `user_input` step and ran it as turn 2. So a
  prompt waits in a queue. It does not steer the running turn.
- **[M]** `result.num_turns` counts turns in this process (1, 2, …). `result.usage` and
  `result.duration_seconds` add up over the process, not per turn. The per-turn numbers
  are on the `step_update` `agent_response` `DONE` event.
- **[M]** After a resume, `result.duration_seconds` was 103.8 s and 54.8 s for a 3 s
  turn (`p8`, `p14`). The value seems to include time from the earlier process. Do not
  use it as a turn duration.

## 5. Cancel

- **[M]** SIGINT during a turn (`p4` at 3 s, `p9` at 6 s, `p12` while text streamed):
  stderr `error: interrupted`, then
  `{"event":"result","result":{…,"status":"ERROR","error":"interrupted","response":"<the text so far>",…}}`.
  The process exits 1 within about 0.7 s.
- **[M]** SIGTERM during a turn (`p5`): the same `interrupted` result, exit 1.
- **[M]** SIGINT while idle between turns (`p10`): `error: stream input cancelled:
  context canceled`, an error `result`, exit 1.
- **[M]** There is no way to stop one turn and keep the process. A cancel is the end of
  the process.

What the transcript shows after a cancel **[M]**:

- Cancel before any output (`p4`): only the `USER_INPUT` step.
- Cancel after thinking, before text (`p5`, `p9`): a `PLANNER_RESPONSE` with only
  `thinking`, `status: DONE`.
- Cancel while text streamed (`p12`): a `PLANNER_RESPONSE` whose `content` is the text
  streamed so far (1 to 78), `status: DONE`. Nothing marks it as interrupted.
- A resume (`p14`) asked "what was the last number you wrote?". The answer was `78`. So
  the partial reply is part of the conversation that the model sees.

## 6. End of the process

- **[M]** stdin EOF while idle: exit 0, no extra event (`p2`, `p7`).
- **[M]** stdin EOF while a turn runs and another waits (`p15`): agy runs both, emits
  both `result` events, then exits 0.
- **[M]** EOF with no prompt at all (`p7`): `init` was emitted, the conversation was made
  (a `brain/<id>/` dir and a lock file, no transcript), exit 0, no `result`.

Exit codes:

| Code | When | Tag |
|---|---|---|
| 0 | EOF after all turns; also EOF with no turn | [M] |
| 1 | signal (`interrupted`, `stream input cancelled`), bad stdin line, auth failure | [M] |
| 2 | bad argv | [M] |
| 3 | a turn ended on a model or agent error (`AGY_ERROR:` line on stderr) | [S] |

- **[S]** Changelog: "multi-turn `stream-json` sessions still warn and continue" after a
  model error in one turn.

## 7. Resume

- **[M]** `agy --input-format stream-json --output-format stream-json --mode plan
  --sandbox --conversation <id> -p=` (`p8`, `p14`). `init` had the same
  `conversation_id`. `step_index` went on from the last step. The model saw the earlier
  turns.
- **[M]** A resumed process prints only new steps. There is no replay of history. For
  `replay=True`, hage must read `transcript.jsonl`.
- **[M]** Both resumes (each after an interrupt) added a `system_message` step before the
  model reply: `[Notice] All your subagents and background tasks have been stopped due to
  server restart. … If resuming work, please check on status and restart as needed.` It
  is in the transcript as `type: SYSTEM_MESSAGE`. Not measured: if it also comes after a
  clean EOF.

## 8. Files on disk

- **[M]** `brain/<id>/.system_generated/logs/transcript.jsonl` is written for each turn,
  in the same format as a TUI session (`step_index`, `source`, `type`, `status`,
  `created_at`, `content`, `thinking`, token fields).
- **[M]** `presence/<id>.lock` is held (`103u`) in every `lsof` sample of `p2`: during
  turn 1, idle between turns, and during turn 2. The transcript was never held open.
  `conversations/<id>.db` was held, as for a TUI session.
- **[M]** `history.jsonl` is opened read-only (`35r`) and not written. None of the 12
  probe conversation ids is in it. The 2 lines it gained during the research belong to
  a live TUI session (`d861945f`).
- So hage's read-only discovery would see a hage-made agy session by its lock and
  transcript, but not its `cwd` from `history.jsonl`. hage knows the cwd because it
  spawned the process.
- **[S]** Changelog: headless runs skip the model call that makes a conversation title.

## 9. Output event schema

Every line has `event` and one body under a key with the same name **[M]** (all probes):

```
{"event":"init","conversation_id":…,"init":{"cwd":…,"permission_mode":"always-proceed","tools":[…59 names…]}}
{"event":"step_update","step_update":{"conversation_id","step_index","state","step_type",
    "text_delta"?, "tool_name"?, "tool_info"?:{"name","parameters","output"?},
    "duration_seconds"?, "usage"?}}
{"event":"result","result":{"conversation_id","status","response","error"?,
    "duration_seconds","num_turns","usage"}}
```

- `usage` (both): `input_tokens`, `output_tokens`, `thinking_tokens`,
  `cache_read_tokens`, `total_tokens`.
- `state`: `ACTIVE`, `DONE`. `status`: `SUCCESS`, `ERROR`.
- `step_type` seen: `user_input`, `agent_response`, `tool`, `system_message`. The
  changelog says it is a closed vocabulary **[S]**. Other values were not seen.
- `agent_response` streams as many `ACTIVE` events with `text_delta`, then one `DONE`
  with `duration_seconds` and `usage`. A response that only leads to a tool call has no
  `text_delta`.
- `tool` (`p13`): an `ACTIVE` event with `tool_name` and `tool_info.parameters`, then
  `DONE` with `tool_info.output`.
- `init.tools` lists 59 tools, including `run_command`, `write_to_file`, `ask_permission`.
- Error `result` values seen: `interrupted`, `stream input cancelled: context canceled`,
  `failed to decode stream input: …`, `stream input "user" message is missing the
  "message" field`, `authentication failed or timed out`.
- **[S]** On a model error, stderr also gets `AGY_ERROR: {…}` with status, code,
  retryability and `error_id`.

## 10. `--print-timeout`

- **[M]** `p11`, `--print-timeout 8s`, three prompts: ONE, "count to 400", THREE.
  - The limit is per turn. Turn 2 started at 4.6 s. At 12.5 s stderr said `[agy] print
    timeout after 8s with turn in progress; returning partial output`, and agy emitted a
    `result` with `status: SUCCESS` and the text up to 261.
  - The turn did not stop. It ran to 400. The next `result`, for THREE, had
    `response: "\n262 … 400\nTHREE\n"`: the tail of turn 2 plus the reply to turn 3.
  - The process did not exit. It exited 0 at EOF.
- So with stream-json input, `--print-timeout` gives a false `SUCCESS` and mixes the text
  of two turns. hage must not pass it, and must build a turn's text from `text_delta`
  events, not from `result.response`.

## 11. Permission gate

- **[M]** `init.permission_mode` was `always-proceed` in every probe, also with
  `--mode plan --sandbox`.
- **[M]** `p13` asked for one `list_dir` call. The model ran `run_command` `ls -la` and
  `ls -la probe` with no question and no stdin round trip.
- **[S]** Changelog: headless runs soft-deny the tools that need a confirmation, and
  report them as `denied_actions`.
- So there is no approval in the loop. hage cannot answer a permission ask over this
  path. Ticket #73 owns the approval surface.

## 12. ACP adapter feature vs stream-json

The ACP adapters are `app/src/hage/adapters/claude.py` and `omp.py`. The seam is
`app/src/hage/adapters/base.py` (`Capabilities`, `AgentSession`, `AgentAdapter`).

| ACP adapter feature | stream-json equivalent | Gap |
|---|---|---|
| `create_session(cwd, mode)` → `session/new` | spawn the argv of section 2 in `cwd`; id from `init.conversation_id` at about 1 s | none |
| `prompt(text)` → `session/prompt`, returns a stop reason | write one `{"event":"user",…}` line; wait for the next `result` | `result.status` (`SUCCESS`/`ERROR`) replaces the stop reason; prompts queue, so match `result`s in order |
| `cancel()` → `session/cancel`; the process lives on | SIGINT (or SIGTERM), then `resume_session` | **gap**: cancel ends the process; queued prompts are lost; the partial reply stays in history |
| `stop()` | close stdin; agy runs queued prompts, then exits 0 | to stop at once, send a signal |
| `resume_session(id)` → `session/resume` | new process with `--conversation <id>` | agy adds a `system_message` step; `result.duration_seconds` is wrong |
| `resume_session(replay=True)` → `session/load` | none; only new steps are printed | replay from `transcript.jsonl` |
| `set_mode` → `session/set_mode` | `--mode` on argv only | fixed at spawn (like `omp`'s gate); a change needs a restart |
| `set_config_option` (model, effort) | `--model`, `--effort` on argv only | fixed at spawn |
| `session/update` stream | `step_update` events | a new normalizer to ACP vocabulary: `text_delta` → message chunk, `tool` → tool call |
| `request_permission` → `PermissionGate` | none: `always-proceed` | **gap**: no approval in the loop (#73) |
| `resume_linger` | the transcript is closed after each write; exit takes about 0.7 s | not measured beyond that |
| Read-only discovery | lock and transcript yes; `history.jsonl` no | cwd comes from hage |

## 13. A `schedule` holds stdout back (#264, #545)

- **[M]** agy 1.4.3, 2026-10-20: a prompt that calls `schedule` with `*/1 * * * *` and
  MaxIterations 2. stdout: at 13.1 s the `schedule` step `ACTIVE`; then nothing; at 106.8 s the
  step `DONE` (`duration_seconds` 96), the reply after the call, the cron's system messages and
  replies; at 123.2 s the last reply and `result` (`response` holds every reply).
- **[M]** stdout keeps step order, so the open step holds back all later steps. The transcript
  gets each step when it is done (in session `3e7c151e-…` the reply came 4 s after the call, and
  each cron run 15 min apart).
- **[M]** A cancel restarts agy, and the restart stops the cron ("background tasks have been
  stopped due to server restart").
- **[M]** agy fired two triggers of a `*/15` cron in the same second (07:14:59.99Z, 07:15:00.00Z).
- **[M]** agy 1.5.5, 2026-11-11 (#545): the
  `schedule` step is `DONE` at once and `result` ends the turn. The cron then runs every 2 min
  between turns, and the transcript gets its steps 187–239 (15:04:54–15:28:59). stdout sends none
  of them until the next stdin line: all came at 15:28:43, the second the next prompt was sent.
  The same burst came at 15:03:05 for the prompt before.
- **[I]** So `AgySession` reads `transcript.jsonl` every 2 s for the life of the process, from its
  size at spawn. Each step shows from the source that has it first; the other source's copy is
  dropped by `step_index`. A step between turns thus shows with no turn, and the burst after the
  next prompt adds nothing to the new turn. The daemon calls `AgySession.catch_up()` before it
  marks a turn start, so a step written less than 2 s before the prompt also shows before the
  turn. A transcript that is smaller than the read offset is read again from its start.
- **[M]** Residual: a background `run_command` between turns has a `RUNNING` result record, and
  agy writes no later record for that step (agy 1.2.17: 1,877 `RUNNING` records, none with a
  second record, [agy-column](agy-column.md)). Its end is a file in `messages/` (`jobs.py`). So
  the planner record opens the call card at once, and only stdout's `DONE` closes it, in the burst
  after the next prompt, inside that turn.
- **[M]** In 1.5.5 the `IsDaemon` argument of `schedule` decides. 2026-11-11, `-p` stream-json
  through hage, `*/1 * * * *`, MaxIterations 1:
  - Without `IsDaemon` (`test_an_agy_reply_behind_a_running_schedule_shows_before_the_turn_ends`):
    the call holds the turn, as on 1.4.3. From the turn start: `schedule` at 8.6 s, the reply
    after it at 17.9 s (from the transcript), the cron's end at 48.9 s, its reply at 52.4 s, and
    `turn_ended` at 52.6 s. With no MaxIterations, the turn did not end in 240 s.
  - With `IsDaemon` true
    (`test_an_agy_cron_run_between_turns_shows_once_and_outside_any_turn`): the turn ends about
    10 s after the call. The cron runs at the next minute, 35 s later; its two system messages
    show 2 s after that and its reply 6 s after that, 41 s after `turn_ended` and 93 s before
    the next prompt. The session that showed #545 used `*/2 * * * *` with `IsDaemon` true.
  - The `tool_call` `rawInput` on stdout has only `CronExpression` and `Prompt`, not `IsDaemon`
    or `MaxIterations`; agy kept both (the run stopped after one iteration).
  - The cron's system message quotes its prompt in a `user_message_chunk`, so a check for the
    reply must look at `agent_message_chunk` only.

## Probes

The driver is a short Python script, not committed. It spawns the argv, writes timed
stdin lines, sends signals to its own child PID only, and logs stdout, stderr and an
`lsof -p` sample with timestamps. Each run was under `timeout 90`, in `scratch-agy-sj/`
in the worktree, with `--mode plan --sandbox -p=`, and harmless prompts.

| Probe | What | Conversation |
|---|---|---|
| p2 | two prompts in sequence, EOF, `lsof` | `2e547a34` |
| p3 | 2nd prompt during turn 1; bad JSON line | `0c428d80` |
| p4 | SIGINT at 3 s | `4e50e95a` |
| p5 | SIGTERM at 3 s | `a53c042d` |
| p6 | unknown event; `user` without `message` | `b31b482a` |
| p7 | no prompt, EOF at 4 s | `88525020` |
| p8 | resume `4e50e95a` | `4e50e95a` |
| p9 | SIGINT at 6 s | `a3858ad8` |
| p10 | SIGINT while idle | `9e4b2e38` |
| p11 | `--print-timeout 8s`, three prompts | `e70cd859` |
| p12 | SIGINT 1 s after the first `text_delta` | `50abce75` |
| p13 | one read-only tool call | `e409ee04` |
| p14 | resume `50abce75`, ask for the last number | `50abce75` |
| p15 | two prompts, EOF while turn 1 runs | `88e939e5` |

## Safety

- No signal or stdin went to any agy process that the research did not start. The 7
  live TUI sessions were not touched.
- The only tool calls were `ls -la` in the scratch dir (`p13`).
- The conversation SQLite, `~/.gemini/config`, auth files and agy logs were not read.

## Open

- Whether `system_message` comes after a resume that follows a clean EOF.
- Two processes on one conversation id at the same time (not tried).
- Exit code 3 and `AGY_ERROR` (no model error happened).

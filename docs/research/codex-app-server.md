# `codex app-server` as a session control path

> Research for ticket [#376](https://github.com/maxxhuang/hage/issues/376), part of map
> [#374](https://github.com/maxxhuang/hage/issues/374). Measured on this machine on
> 2026-10-30 against `codex-cli 0.164.0` (`/opt/homebrew/bin/codex`, model `gpt-6.1-sol`,
> ChatGPT Plus account). Source read at tag `rust-v0.164.0` (commit `6aaac69`). Builds on
> `docs/research/codex-agy-ask-surfaces.md` (#73, read in codex 0.154.0 source, no turn could
> run then because of a spend cap).

Each fact has a tag:

- **[M]** measured here on 2026-10-30, codex 0.164.0. The probe (`p1` … `p4`) is in
  "Probes" at the end.
- **[S]** read from source, codex 0.164.0 (`rust-v0.164.0`, `6aaac69`), on 2026-10-30. Paths:
  `P/` = `codex-rs/app-server-protocol/src/protocol/`, `A/` = `codex-rs/app-server/src/`.
- **[Sch]** read from the schema that the binary writes:
  `codex app-server generate-json-schema [--experimental] --out <dir>` (0.164.0).

No quota or spend-cap error came in any run. The 5-hour window went from 7 % to 21 % used
(`account/rateLimits/read`).

## Summary

**Verdict: yes. `codex app-server` is good enough for an app-created codex session, and it is
better than agy's path.** One process speaks JSON-RPC 2.0 (newline-delimited, no `jsonrpc`
check) over stdio. One process can hold many threads. It has per-turn interrupt, resume by
id, fork by id (with a cut point), a true steer, an approval gate with a "question ended"
signal, codex questions, standing developer text, a skills list and token usage.

Facts that change or sharpen the plan:

1. **A prompt during a turn is a steer, never a queue** [M]. `turn/start` on a busy thread
   joins the running turn and returns the running turn's id. `turn/steer` does the same with
   a precondition (`expectedTurnId`). There is no FIFO queue in the stable API
   (`thread/queue/*` is experimental).
2. **`turn/interrupt` ends the turn at once, but not its running command** [M]. The command
   (a "unified exec" process, a direct child of the app-server) keeps on running after
   `turn/completed {status: "interrupted"}`, and its `item/completed` comes later with the old
   turn id. It ends when it ends, or when the app-server exits.
3. **`turn/interrupt` on an idle thread does not fail** [M]. It gets no reply until the
   **next** turn ends. Then it replies `{}`; the next turn is not interrupted. hage must not
   send it while idle (as with agy: "cancel while idle does nothing").
4. **`approvalsReviewer: "user"` is needed only for `on-request`** [M]. With this machine's
   `approvals_reviewer = "auto_review"`, an `untrusted` ask still came to the client. An
   `on-request` escalation went to the auto-reviewer, and the client got only
   `item/autoApprovalReview/started|completed`. So hage sends `"user"` always.
5. **A late answer is dropped silently** [M]. No reply, no error, no event; the command does
   not run. hage must refuse a late answer from its own state.
6. **Fork writes a thin rollout** [M]. The child's `session_meta` has `forked_from_id` and
   `history_base {thread_id, end_ordinal_exclusive, end_byte_offset}`: the parent's history is
   **not copied**. A rollout reader must follow `history_base` into the parent file.
7. **The rollout `source` is `"vscode"`** [M][S]. Only `originator` (= `clientInfo.name` of
   the first `initialize`) tells hage's own threads apart.
8. **Herdr's `PermissionRequest` hook in `~/.codex/hooks.json` runs on app-server threads**
   before the request reaches the client [M]. A hage codex hook would do the same, so the
   daemon must decline a hook ask on a thread that has an app-server gate (as
   `gated_over_acp`).

Nothing blocks the plan: per-turn interrupt, fork by id and the gate are all reachable.

| Question | Answer |
|---|---|
| Argv | `codex app-server` (default `--listen stdio://`); `-c key=value` overrides config per process; `--strict-config` exists [M] |
| Handshake | `initialize {clientInfo: {name, title, version}, capabilities: {experimentalApi}}` → `{userAgent, codexHome, platformFamily, platformOs}` in 0.14 s; then the `initialized` notification [M] |
| Thread id at start | yes: `thread/start` reply `result.thread.id` (a UUIDv7), 0.14 s after `initialize`, before any turn; `thread/started` follows [M] |
| Many threads per process | yes (`thread/loaded/list`) [M] |
| Turn start | `turn/start {threadId, input: [{type: "text", text, text_elements: []}]}` → `result.turn.id` at once; `turn/started` follows [M] |
| Turn end | `turn/completed {turn: {id, status: completed \| interrupted \| failed, error, durationMs}}` [M] |
| Cancel | `turn/interrupt {threadId, turnId}` → `{}`, then `turn/completed` `interrupted` within 0.004 s [M]; a running command lives on (fact 2) |
| Resume by id | `thread/resume {threadId}` in a new process; history and developer text kept [M] |
| Fork by id | `thread/fork {threadId, lastTurnId?}`; child id at once, `forkedFromId` set; the cut is inclusive [M] |
| Prompt during a turn | steer (fact 1) [M] |
| Gate | `item/commandExecution/requestApproval`, `item/fileChange/requestApproval` [M]; `item/permissions/requestApproval`, `mcpServer/elicitation/request` [Sch] |
| Question ended | `serverRequest/resolved {threadId, requestId}` [M] |
| codex question | `item/tool/requestUserInput` in Plan mode (`collaborationMode`, experimental) [M] |
| Standing text | `developerInstructions` on `thread/start`; kept on resume and fork [M] |
| Slash commands | none over the app-server; `skills/list` gives 147 skills here [M] |
| Usage | `thread/tokenUsage/updated` (tokens, context window); no cost field [M][S] |
| Stop | stdin EOF → the process exits 0 [M] |

## 1. Process and handshake

- **[M]** `codex app-server --help` (0.164.0) shows subcommands `daemon`, `proxy`,
  `generate-ts`, `generate-json-schema`, and flags `-c`, `--enable`, `--disable`,
  `--listen <stdio://|unix://|ws://|off>`, `--strict-config`, `--print-startup-config`. The
  top line says `[experimental]`.
- **[M]** `initialize` replied in 0.14 s; `thread/start` 0.14 s later. The first turn then
  waits for the `sessionStart` and `userPromptSubmit` hooks (about 2 s here: Herdr, Orca,
  hindsight and llm-kb hooks) and MCP server start-up, which runs in the background
  (`mcpServer/startupStatus/updated`).
- **[M]** The `initialize` reply carries `codexHome`. The first notification is
  `remoteControl/status/changed {status: "disabled"}`.
- **[S]** `capabilities.experimentalApi` is per connection. Without it, an experimental
  method or a set experimental field fails with "<reason> requires experimentalApi
  capability"; experimental notifications are dropped, and experimental fields
  (`availableDecisions`, `additionalPermissions`) are removed from approval requests.
- **[M]** Close of stdin: the app-server exits with code 0 (every probe).
- **[M]** The global `~/.codex/AGENTS.md` loads (`instructionSources` in the `thread/start`
  reply), and the global hooks run (`hook/started` / `hook/completed` for `sessionStart`,
  `userPromptSubmit`, `preToolUse`, `permissionRequest`, `postToolUse`, `stop`). On this
  machine the llm-kb hook made the model read `knowledge/kb.index` and write `KNOWLEDGE.md`
  in the scratch cwd. A hage session gets the user's codex setup, as a TUI would.
- **[M]** A shared app-server daemon socket now exists
  (`~/.codex/app-server-control/app-server-control.sock`, created 18:16 today; #73 found
  none). The map puts the daemon out of scope. hage starts its own process.

## 2. Threads

- **[M]** `thread/start` params used: `cwd`, `approvalPolicy`, `approvalsReviewer`,
  `sandbox`, `developerInstructions`, `ephemeral`. The reply has `thread` (`id`,
  `sessionId` = `id`, `path` = the rollout path, `originator`, `source`, `cliVersion`,
  `status`), `model`, `reasoningEffort`, `approvalPolicy`, `approvalsReviewer`, `sandbox`
  (`{type: "readOnly", networkAccess: false}`), `instructionSources`.
- **[S]** Other stable `thread/start` fields: `model`, `modelProvider`, `serviceTier`,
  `config` (a map of config overrides), `serviceName`, `baseInstructions`, `threadSource`,
  `sessionStartSource`.
- **[M]** A non-ephemeral thread writes its rollout under
  `~/.codex/sessions/YYYY/MM/DD/rollout-…-<id>.jsonl` at `thread/start`, before any turn.
  `ephemeral: true` writes none [S].
- **[M]** `thread/read {threadId, includeTurns: true}` works but sends a
  `deprecationNotice`: page with `thread/turns/list` and `thread/items/list` instead.

### Resume

- **[M]** A new app-server process, `thread/resume {threadId, approvalPolicy,
  approvalsReviewer, sandbox, cwd, excludeTurns: true}` → the thread, `status: idle`. A
  turn after it recalled both secret words of the two earlier turns, and still followed the
  developer text (not sent again).
- **[M]** The resumed thread's `cwd` came back as `/private/tmp/cxas/ws` (the real path), not
  `/tmp/cxas/ws`. hage must compare real paths.
- **[S]** `history` and `path` are experimental. Resume of a thread that runs in the same
  process joins it and sends its pending server requests again to the new connection
  (`A/request_processors/thread_lifecycle.rs:962`).

### Fork

- **[M]** `thread/fork {threadId, lastTurnId: <turn 1>}` (parent idle, not loaded in this
  process) → a new thread id at once, `forkedFromId` = the parent. A turn on the fork knew
  only turn 1's word: the cut is inclusive of `lastTurnId`. Without `lastTurnId` the fork
  takes the whole thread.
- **[M]** The fork writes its rollout at once (no turn needed). Its `session_meta` has
  `forked_from_id`, `forked_from_ordinal_exclusive` and
  `history_base {thread_id, end_ordinal_exclusive, end_byte_offset}`. The parent's records are
  not in the child file.
- **[M]** `thread/list` shows the fork with `forkedFromId: null`; only the fork reply and
  `session_meta` carry the link.
- **[S]** `beforeTurnId` and `path` are experimental. A fork of a running parent was not
  measured.

## 3. Turns

- **[M]** `turn/start` returns the turn id at once (`status: inProgress`). The input echo is
  `item/started` + `item/completed` of type `userMessage`. Text streams as
  `item/agentMessage/delta`; the full text is in `item/completed` (`agentMessage`, `phase`
  `commentary` or `final_answer`).
- **[S]** `turn/start` also takes `approvalPolicy`, `approvalsReviewer`, `sandboxPolicy` (a
  full policy, not a mode), `model`, `effort`, `cwd`, `outputSchema`, `summary` for "this
  turn and subsequent turns".

### Prompt during a turn

- **[M]** While turn 1 ran `sleep 47`, a second `turn/start` replied at once with **turn 1's
  id** (`startedAt: null`). `turn/steer {expectedTurnId: <turn 1>}` replied `{turnId}`.
  `turn/steer` with a wrong id: error `-32600` "expected active turn id `wrong-id` but found
  `…`". `turn/steer` while idle: error `-32600` "no active turn to steer".
- **[M]** Both steered texts were echoed as `userMessage` items 2.6 s later, while the
  command still ran. The model saw them after the tool ended: one turn, one
  `turn/completed`, reply "first done. MANGO KIWI".
- **[S]** `turn/start` steers through `start_or_steer_turn` (`turn_processor.rs:661`); it
  fails only on a review or compact turn. `turnTrigger` "is ignored when this request steers
  an already-active turn" [Sch].

### Interrupt

- **[M]** `turn/interrupt {threadId, turnId}` during `sleep 47`: reply `{}`, then
  `thread/status/changed idle` and `turn/completed {status: "interrupted"}` in the same
  millisecond, 0.004 s after the call. The `sleep` was still alive 1 s later. Its
  `item/completed` (`commandExecution`, `completed`, `exitCode: 0`, old turn id) came about
  45 s later, after the turn had ended. The rollout records `turn_aborted
  {reason: "interrupted"}`, and later that `item_completed`.
- **[M]** `turn/interrupt` on an idle thread (the turn already ended): no reply in 10 s. A
  new turn then ran to `completed` ("after."), and the waiting interrupt replied `{}` at that
  turn's end, in the same millisecond as its `turn/completed`.
- **[S]** A pending interrupt is answered on the next `TurnAborted` or `TurnComplete`
  (`respond_to_pending_interrupts`, `A/bespoke_event_handling.rs:193, 1221`).
- **[S]** To stop a left-over command: `thread/backgroundTerminals/terminate` (experimental).
  Not measured. Relevant to background jobs (#369).

## 4. The gate (approvals)

### Policies, sandbox and reviewer

- **[Sch]** `approvalPolicy`: `untrusted`, `on-request`, `never`, or
  `{granular: {sandbox_approval, rules, mcp_elicitations, request_permissions?,
  skill_approval?}}` (granular is experimental). `sandbox`: `read-only`, `workspace-write`,
  `danger-full-access`. `approvalsReviewer`: `user`, `auto_review` (`guardian_subagent` is an
  old alias); "Defaults to `user`".
- **[M]** `untrusted` + `read-only`: codex asked before `touch` and also once before
  `zsh -lc 'cat knowledge/kb.index'`. `on-request` + `read-only`: reads ran in the sandbox
  with no ask; `touch` asked, with `reason` "Allow creating probe-accept.txt as requested?".
  `never` + `read-only`: no ask; `sleep` ran.
- **[M]** Reviewer omitted: the thread reply said `approvalsReviewer: "auto_review"` (from
  `config.toml`). With `untrusted`, the `touch` ask still came to the client. With
  `on-request` + `auto_review`, the client got `item/autoApprovalReview/started` and
  `…/completed {review: {status: "approved", riskLevel: "low", rationale}}`, and no request.
  With `on-request` + `user`, the request came to the client.
- **[S]** If the auto-reviewer gives no decision, a user request follows.

A mapping for hage's modes (proposal, not measured beyond the rows above):

| hage mode | `approvalPolicy` | `sandbox` | gate |
|---|---|---|---|
| default (gated) | `on-request` | `workspace-write` | escalations and writes outside the workspace ask; `approvalsReviewer: "user"` |
| strict | `untrusted` | `workspace-write` | every command not on codex's safe list asks |
| auto | `never` | `workspace-write` | no gate |

### Requests and answers

- **[M]** `item/commandExecution/requestApproval` (request `id` is an integer, from 0, per
  connection): `{kind: "command", threadId, turnId, itemId, startedAtMs, environmentId,
  command, cwd, commandActions, reason?, proposedExecpolicyAmendment, availableDecisions}`.
  `item/started` for the same `itemId` (`commandExecution`, `inProgress`) and
  `thread/status/changed {activeFlags: ["waitingOnApproval"]}` come in the same millisecond.
- **[M]** `availableDecisions` was `["accept", {acceptWithExecpolicyAmendment: …},
  "cancel"]`, but `decline` also worked. hage cannot take the option list from this field
  alone. `acceptForSession` was not measured.
- **[M]** `item/fileChange/requestApproval` params: `{threadId, turnId, itemId, startedAtMs,
  reason: null, grantRoot: null}` only. The diff is in the `item/started` (`fileChange`,
  `changes: [{path, kind, diff}]`) for the same `itemId`, just before it.
- **[M]** Answers and results:

| Answer | `serverRequest/resolved` | item | turn |
|---|---|---|---|
| `{decision: "accept"}` | same ms | `item/completed` `completed`, `exitCode: 0` | goes on |
| `{decision: "decline"}` | same ms | `item/completed` `declined` | goes on; the model said "rejected by the approval system" |
| `{decision: "cancel"}` | same ms | `item/completed` `declined` | `turn/completed` `interrupted` in 0.01 s |
| `{decision: "accept"}` (fileChange) | same ms | `item/completed` `completed` | goes on |

- **[M]** `turn/interrupt` while a request is open: `turn/completed interrupted`, then
  `serverRequest/resolved` for the request in the same millisecond, with no answer from
  hage. No `item/completed` for the command. Then a late `{decision: "accept"}` for that id:
  no reply, no error and no event in 5 s; `thread/read` was fine; the file was not created.
- **[S]** `serverRequest/resolved` goes to every connection subscribed to the thread, also
  when the turn starts, completes or aborts (`abort_pending_server_requests`). A malformed
  answer counts as a deny. A late answer is logged ("could not find callback") and dropped
  (`A/outgoing_message.rs:484-507`).
- **[M]** Herdr's `permissionRequest` hook ran (and was silent) before each request. Its run
  id holds the same `itemId` (`permission-request:1:…/hooks.json:exec-<id>`).

### codex questions

- **[M]** `turn/start` with `collaborationMode: {mode: "plan", settings: {model,
  reasoning_effort: "low", developer_instructions: null}}` (experimental) and a prompt that
  asks for it: `item/tool/requestUserInput {threadId, turnId, itemId, questions: [{id,
  header, question, isOther: true, isSecret: false, options: [{label, description}]}],
  isBlocking: true, autoResolutionMs: null}`, with `activeFlags: ["waitingOnUserInput"]`.
  Answer `{answers: {<question id>: {answers: ["blue"]}}}` → `serverRequest/resolved` →
  the turn went on and replied "Blue.".
- **[M]** `collaborationMode/list` (experimental): `Plan` (`plan`, effort `medium`) and
  `Default`.
- **[S]** In Default mode the question tool is off (#73).

## 5. Standing text, commands, usage

- **[M]** `developerInstructions` on `thread/start` ("end every reply with the word
  BANANA") held for every turn, after `thread/resume` and on a fork, with no resend. The
  rollout stores it as a `developer` message (`developer_instructions`), not in
  `session_meta`. So hage's `standing_route` for codex can be this field.
- **[S]** `baseInstructions` replaces codex's base prompt. Not measured; not needed.
- **[M]** `skills/list {cwds: [cwd]}`: 147 skills (`user` 142, `system` 5), each `{name,
  description, path, scope, enabled, pluginId, interface?}`. There is no list of built-in
  slash commands: they are TUI client features. A `/name` sent in `turn/start` is plain
  model text [S].
- **[M]** `thread/tokenUsage/updated {threadId, turnId, tokenUsage: {total, last:
  {totalTokens, inputTokens, cachedInputTokens, cacheWriteInputTokens, outputTokens,
  reasoningOutputTokens}, modelContextWindow: 475000}}` after each model call. No cost.
- **[M]** `account/rateLimits/read` and `account/rateLimits/updated`: `usedPercent`,
  `windowDurationMins` (300 and 10080), `resetsAt`, `credits`, `spendControlReached`,
  `planType`. `account/usage/read` gives daily token buckets for the account.
- **[S]** A quota stop comes as `error` with `codexErrorInfo: "usageLimitExceeded"` and
  `turn/completed status: "failed"` (#73, measured on 0.154.0).
- **[M]** A turn over the context window (0.172.0, signed in, `gpt-6.1-sol`, 900,000 CJK
  characters, 2026-11-27, #748): `thread/tokenUsage/updated` with `totalTokens: 475000` and
  `inputTokens: 0`, then `error {error: {message: "Codex ran out of room in the model's context
  window. Start a new thread or clear earlier history before retrying.", codexErrorInfo:
  "contextWindowExceeded", additionalDetails: null}, willRetry: false}` and `turn/completed
  status: "failed"` with the same `error`, about 5.6 s after `turn/started`. No tokens billed.
- **[M]** An input over 1,048,576 characters never starts a turn: `turn/start` replies with
  JSON-RPC error `-32602`, `"Input exceeds the maximum length of 1048576 characters."`, `data:
  {input_error_code: "input_too_large", max_chars, actual_chars}`.
- **[M]** Model and effort refusals on `turn/start` (0.172.0, signed in with a ChatGPT account,
  2026-11-27, #749). Each fails the turn in about 5 s (24 s for the 403), with the same `error`
  on `turn/completed`:
  - `model: "gpt-nonsense"`: `The 'gpt-nonsense' model is not supported when using Codex with a
    ChatGPT account.`, `codexErrorInfo: "modelNotFound"`.
  - `effort: "minimal"` on `gpt-6.1-sol`: the message is the API's JSON error, `Unsupported
    value: 'minimal' is not supported with the 'gpt-6.1-sol' model. Supported values are:
    'low', 'medium', 'high', 'xhigh', and 'max'.`, `param: "input[8].reasoning.effort"`, `code:
    "unsupported_value"`, status 400; `codexErrorInfo: "other"`.
  - `effort: "bogus"`: `unexpected status 403 Forbidden: This reasoning level isn't available
    for the selected model in your workspace. …`, `codexErrorInfo: {"httpConnectionFailed":
    {"httpStatusCode": 403}}` (an object, not a string).
  - `effort: "ultra"` on `gpt-6-luna` (absent from its `model/list` efforts): no error; the turn
    completes and `thread/settings/updated` reports `effort: "medium"`. `ultra` on
    `gpt-6.1-sol` (listed) also completes, though the 400 above lists no `ultra`.
- **[S]** The `codexErrorInfo` names in the 0.172.0 binary: `contextWindowExceeded`,
  `usageLimitExceeded`, `serverOverloaded`, `modelNotFound`, `badRequest`, `unauthorized`,
  `httpConnectionFailed`, `internalServerError`, `responseStreamDisconnected`,
  `responseTooManyFailedAttempts`, `sandboxError`, `threadRollbackFailed`,
  `activeTurnNotSteerable`, `cyberPolicy`, `other`.

## 6. What the rollout shows (read path)

- **[M]** `session_meta` of an app-server thread: `originator: "hage-probe"` (our
  `clientInfo.name`), `source: "vscode"`, `cli_version`, `cwd`, `history_mode:
  "paginated"`, `base_instructions`. Records carry an `ordinal`.
- **[M]** Record types seen: `session_meta`, `turn_context`, `world_state`,
  `response_item` (`message`, `reasoning`, `custom_tool_call`, `custom_tool_call_output`,
  `additional_tools`), `event_msg` (`task_started`, `thread_settings_applied`,
  `item_completed`, `token_count`, `task_complete`, `turn_aborted`), `token_usage_record`.
- **[M]** Approval requests and questions are not in the rollout (as #73 found). An
  interrupted command's `item_completed` can come after `turn_aborted`, with the old turn id.
- **[S]** `originator` is process-global: the first `initialize` wins. So hage marks its
  threads with its own `clientInfo.name` (for example `hage`) and reads it back from
  `session_meta.originator`.

## 7. What a `CodexSession` needs (from `AgySession`)

| `AgySession` | `CodexSession` over the app-server |
|---|---|
| one process per session, `--conversation <id>` | one process per session (or one per daemon); `thread/start` / `thread/resume {threadId}` |
| id from `init` | id from the `thread/start` reply |
| prompt = one stdin line; queued FIFO | `turn/start`; during a turn it steers, so hage queues itself if it wants FIFO |
| cancel = SIGINT + restart | `turn/interrupt {threadId, turnId}`; only while a turn runs; kill left-over commands separately if wanted |
| stop = stdin EOF / SIGTERM | stdin EOF (exit 0) |
| no gate (hook only) | gate: answer `requestApproval` / `requestUserInput`; close on `serverRequest/resolved`; refuse late answers |
| skills by `agy -p /skills` | `skills/list` |
| no standing text | `developerInstructions` |
| no fork | `thread/fork {threadId, lastTurnId}` |

## Not measured

- `acceptForSession`, `acceptWithExecpolicyAmendment`, network amendments,
  `item/permissions/requestApproval`, `mcpServer/elicitation/request`.
- A crash or SIGKILL of the app-server during a turn, then resume.
- A fork of a running parent; two clients on one thread (shared daemon).
- `baseInstructions`; `thread/backgroundTerminals/*`.
- A quota error on 0.164.0 (none came).

## Probes

All in `/tmp/cxas` (outside the repo), cwd `/tmp/cxas/ws`. A small Python asyncio JSON-RPC
client (`bin/asc.py`) started `codex app-server` as a child, logged every line with a time,
and closed stdin at the end. No change to `~/.codex/config.toml` or `~/.codex/hooks.json`;
no `-c` override was needed. Only PIDs that the probes started were touched (each ended by
stdin EOF, exit 0).

- `p1`: handshake, `thread/start`, one turn (`untrusted`, `read-only`).
- `p2 gate` (`untrusted` and `on-request`): accept, decline, cancel. `p2 late`: interrupt
  with an open request, then a late accept. `p2 noreviewer`, `p2 autoreview`: reviewer
  routing. `p2 patch`: a file-change approval.
- `p3 steer`: second `turn/start` and `turn/steer` during `sleep 47`. `p3 interrupt`:
  interrupt during `sleep 47`, interrupt while idle, next turn. `p3 remember`, `resume`,
  `fork`: developer text, resume by id, fork by id with `lastTurnId`. `p3 lists`:
  `skills/list`, `collaborationMode/list`, `model/list`, `account/*`, `thread/list`,
  `hooks/list`.
- `p4`: Plan-mode `request_user_input`, answered.

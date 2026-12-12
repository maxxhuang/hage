# codex and agy on the ask surfaces

> Research for ticket [#73](https://github.com/maxxhuang/hage/issues/73), part of map
> [#60](https://github.com/maxxhuang/hage/issues/60). Date: 2026-10-08.
> Versions on this machine: `codex-cli 0.154.0`, `agy 1.3.1`.
> Builds on `docs/research/permission-decided-elsewhere.md` (branch
> `task/ask-lifecycle-tests`), `docs/research/agy-approvals.md` (#96) and the #99 decision.

Each fact has a tag:

- **[M]** measured here. The probe is given.
- **[S]** read in source: codex at tag `rust-v0.154.0` (github.com/openai/codex, commit
  `6b9826e`), paths relative to `codex-rs/`; or agy's embedded manual and changelog
  (`strings ~/.local/bin/agy`, `agy changelog`).
- **[I]** inferred from [M] and [S]. Not measured.

## Answer

| Agent | Session | Surface | "Question ended" signal |
|---|---|---|---|
| codex | foreign (TUI, `exec`), hage hook installed | **hook (decides first)** on `PermissionRequest` | hage's own reply. On a turn abort or a hook timeout codex kills the shim (SIGKILL to its process group), so the daemon sees socket EOF |
| codex | foreign, codex dialog after a silent hook | **observe only** at best, and only inferred: no event says that the dialog opened | `PostToolUse` (`tool_use_id`, success only), `Interrupt`, `Stop`. A declined call sends no event of its own |
| codex | foreign, no hage hook | **none visible**: codex asks, but hage cannot see it. Approval requests are not written to the rollout file | none |
| codex | foreign, question (`request_user_input`) | **none visible**: the tool has no hook payload. By default the tool exists only in Plan mode | none |
| codex | app-created (`codex app-server`, JSON-RPC, not ACP) | **app-server gate** (new surface, like the ACP gate) | `serverRequest/resolved {threadId, requestId}`; the outcome is in `item/completed` |
| agy | foreign and app-created `-p`, hage hook installed | **hook (decides first)** on `PreToolUse` (#99, unchanged). Since #115 the default ask list is empty, so by default this is **no gate** for tools | hage's own reply. On Esc, on a kill of agy, and on a hook timeout, agy kills the shim: socket EOF |
| agy | foreign, `ask_question` | **observe only** (#99, unchanged) | `PostToolUse` with the same `stepIdx` (answer or skip). After an interrupt **no** hook event follows **[M]**; the next turn's `PostInvocation` or `Stop` is the first one |
| agy | agy's own tool dialog | not reachable here: the policy is `always-proceed`, and the policy is a global setting only | not measured |

**codex has no ask that races the dialog.** The hook decides before the dialog and before
auto-review, and codex kills the hook when the turn ends. So no codex hook ask can be
stranded. That is the S4–S12 class on claude.

## 1. codex 0.154.0

### 1.1 Hooks

- **[S]** `core/src/tools/approvals.rs` `request_approval`: "Approval precedence is:
  1. Hooks 2. If StrictAutoReview || Guardian enabled, then Guardian. Else, user." The user
  dialog or the auto-review (Guardian) runs only when `run_permission_request_hooks`
  returns no decision.
- **[S]** `PermissionRequest` fires only for a call that needs approval (it is called from
  `request_approval`, which runs inside the tool handler). Compare agy: `PreToolUse` fires for
  every call. So a codex hook needs no "ask list".
- **[S]** `PreToolUse` runs before the tool handler (`core/src/tools/registry.rs`), so
  before `PermissionRequest`. `PreToolUse` has `tool_use_id`. `PermissionRequest` has no
  `tool_use_id` (`hooks/schema/generated/permission-request.command.input.schema.json`:
  `session_id`, `turn_id`, `cwd`, `tool_name`, `tool_input`, `permission_mode`, `model`,
  `transcript_path`, optional `agent_id`, `agent_type`). Pairing is as for claude: by
  `session_id + turn_id + tool_name + tool_input`.
- **[S]** Reply (`permission-request.command.output.schema.json`):
  `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"|"deny","message":…}}}`.
  `updatedInput`, `updatedPermissions` and `interrupt: true` make the hook fail closed.
  Empty stdout is "no decision". Exit code 2 with stderr is a deny
  (`hooks/src/events/permission_request.rs` `parse_completed`).
- **[S]** All matching handlers run at the same time (`FuturesUnordered`,
  `hooks/src/engine/dispatcher.rs`). Any deny wins, else any allow, else no decision
  (`resolve_permission_request_decision`). So the user's other `PermissionRequest` hooks
  (here: an Orca hook, 10 s) cannot override a hage deny, and they do not stop a hage wait.
- **[S]** The default handler timeout is **600 s** (`normalize_command_hook`,
  `hooks/src/engine/discovery.rs`; `Interrupt` and `SessionEnd` are clamped short). On a
  timeout the result is an error, so **no decision**, and codex goes on to the dialog or to
  auto-review.
- **[S]** Each hook runs in its own process group (`process_group(0)`) with
  `kill_on_drop(true)`. When the future is dropped (turn abort) or times out,
  `ProcessTreeGuard::drop` sends **SIGKILL to the group**
  (`hooks/src/engine/command_runner.rs`, `utils/pty/src/process_group.rs`).
- **[S]** `PostToolUse` runs only when the tool succeeded (`registry.rs`: `success` false →
  no payload). A declined call and a command that failed send no `PostToolUse`.
- **[S]** Hook events: `SessionStart`, `SessionEnd`, `PreToolUse`, `PermissionRequest`,
  `PostToolUse`, `PreCompact`, `PostCompact`, `UserPromptSubmit`, `SubagentStart`,
  `SubagentStop`, `Stop`, `Interrupt` (schemas in `hooks/schema/generated/`). `Interrupt`
  runs on a turn abort (`core/src/tasks/mod.rs`, `run_turn_interrupt_hooks`).
- **[S]** Hooks load from each config layer: `hooks.json` beside the layer's
  `config.toml`, or a `[hooks]` table in it (`discover_handlers`). An unmanaged hook runs
  only when its hash is trusted, or with `--dangerously-bypass-hook-trust`.
- **[M]** On an app-server thread, the hooks in `~/.codex/hooks.json` and in plugins
  ran: the client got `hook/started` and `hook/completed` notifications for
  `sessionStart` and `userPromptSubmit` (probe `a1-accept`, section 1.4).

### 1.2 What a codex hook means for hage

- **[I]** On a foreign session the surface is **hook (decides first)**, as for agy, with
  one difference: codex asks the hook only about calls that need approval.
- **[I]** "Question ended": the shim's own end. hage answers → the shim prints and exits.
  Turn abort (Esc, `turn/interrupt`, a new prompt that aborts) → codex SIGKILLs the shim →
  the daemon sees EOF. Timeout (600 s unless `timeout` is set) → the same kill, then codex
  shows its own dialog or asks auto-review. A hage install must set a `timeout` that matches
  hage's wait rule.
- **[I]** After a silent hook or a timeout, hage does not know who decides. On this
  machine `~/.codex/config.toml` has `approvals_reviewer = "auto_review"`, so the
  auto-review decides, not a person. With `"user"`, the TUI dialog opens. No hook event
  says which. If hage wants to show "waiting on you" there, it must read
  `approvals_reviewer` and the session's `permission_mode`, and close the observed ask on
  `PostToolUse` (same `tool_use_id` as the `PreToolUse`), `Interrupt`, `Stop`, or the next
  `PreToolUse`.
- **[S]** codex does **not** write approval requests or `request_user_input` to the
  rollout file: `rollout/src/policy.rs` `should_persist_event_msg` lists
  `ExecApprovalRequest`, `ApplyPatchApprovalRequest`, `RequestPermissions`,
  `RequestUserInput` and `ElicitationRequest` as transient. `TurnAborted`,
  `TurnStarted` and `TurnComplete` are written. So a transcript reader cannot see that a
  foreign codex waits at a dialog.
- **[S]** The codex question tool (`request_user_input`) has no `pre_tool_use_payload`
  (only `apply_patch`, `mcp`, `exec_command`, `write_stdin` and code-mode `wait` have one).
  By default it is available only in Plan mode (`ModeKind::allows_request_user_input`
  is `Plan`; the Default-mode flag `default_mode_request_user_input` is "under
  development"). So hage cannot see a foreign codex question.

### 1.3 The app-server (app-created sessions)

- **[S]/[M]** `codex app-server` speaks JSON-RPC over stdio. `codex app-server
  generate-json-schema --out <dir>` writes the schema (run here). Server requests:
  `item/commandExecution/requestApproval`, `item/fileChange/requestApproval`,
  `item/permissions/requestApproval`, `item/tool/requestUserInput` (a Question),
  `mcpServer/elicitation/request`. Notifications include `serverRequest/resolved`,
  `item/started`, `item/completed`, `item/autoApprovalReview/started|completed`,
  `turn/started`, `turn/completed`.
- **[S]** Command approval decisions: `accept`, `acceptForSession`,
  `acceptWithExecpolicyAmendment`, `applyNetworkPolicyAmendment`, `decline` ("the agent
  will continue the turn"), `cancel` ("the turn will also be immediately interrupted")
  (`CommandExecutionRequestApprovalResponse.json`).
- **[S]** `serverRequest/resolved {threadId, requestId}` goes to every connection that is
  subscribed to the thread (`resolve_pending_server_request`,
  `app-server/src/request_processors/thread_lifecycle.rs`). It is sent after a client
  answers (`on_*_response` in `bespoke_event_handling.rs`), and also when
  `TurnStarted`, `TurnComplete` or `TurnAborted` aborts the pending requests
  (`abort_pending_server_requests`, error reason "turn transition").
- **[S]** A thread-scoped request goes to all subscribed connections
  (`send_request_to_connections`). The first answer wins.
- **[S]** A late answer (no pending callback) is dropped with only a server log line
  `could not find callback` (`notify_client_response`, `outgoing_message.rs`). The client
  gets no error. So hage must refuse a late answer itself, from `serverRequest/resolved`.
- **[S]** Per-thread `approvalPolicy` (`untrusted`, `on-request`, `never`, or `granular`)
  and `approvalsReviewer` are in `thread/start` and `turn/start`. hage must send
  `approvalsReviewer: "user"`. Else this machine's `auto_review` decides and hage sees
  only `item/autoApprovalReview/*`.
- **[I]** The global hooks also run in an app-server session (see [M] in 1.1). If hage
  installs a codex hook, the daemon must decline a hook ask where the session has an
  app-server gate, the same as `gated_over_acp`.
- **[S]** A plain `codex` TUI with no `-c` overrides joins a shared local app-server
  daemon if its socket `$CODEX_HOME/app-server-control/app-server-control.sock` answers
  (`app_server_target_for_launch`, `tui/src/lib.rs`). Else it embeds its own app-server.
  **[M]** No such socket exists on this machine now. **[I]** With a shared daemon, hage
  could subscribe to a foreign TUI thread and see its approvals and their
  `serverRequest/resolved`. Not measured. It stays fog.

### 1.4 What was measured, and why not more

- **[M]** Probe `a1-accept`: a Python JSON-RPC client started `codex app-server` in a
  scratch dir, sent `initialize`, `thread/start` (`approvalPolicy: "untrusted"`,
  `approvalsReviewer: "user"`, `sandbox: "read-only"`, `ephemeral: true`) and
  `turn/start` ("run `touch probe-a1-accept.txt`"). `turn/started` and the hook
  notifications came. Then the turn failed: `error` "You hit your spend cap set by the
  owner of your workspace", `codexErrorInfo: "usageLimitExceeded"`, `turn/completed`
  with `status: "failed"`. **No model turn can run on this account now**, so no approval
  request was raised. The app-server answer, decline, interrupt and late-answer runs were
  not done.
- A codex hook probe was not run. It needs hook trust: either a trusted hash in the
  user's `~/.codex/config.toml` or `--dangerously-bypass-hook-trust`. The first changes
  the user's global config. The second was refused by this session's safety rules. So
  every codex hook fact above is [S].
- Rerun plan (when the spend cap allows): the `asclient.py` modes `accept`, `decline`,
  `cancel`, `interrupt`, `late`; then, with a trusted hook, a hook that sleeps while the
  turn is interrupted (expect SIGKILL, no trap output), a hook with `timeout: 3` (expect a
  dialog or auto-review after 3 s), and a silent hook with `approvals_reviewer = "user"`
  in the TUI (Yes / No / Esc; record `PostToolUse`, `Interrupt`, `Stop`).

## 2. agy 1.3.1

All runs: a scratch workspace with a probe hook in `<ws>/.agents/hooks.json` (a
`PreToolUse`, `PostToolUse`, `PostInvocation` and `Stop` logger). `-p` runs used
`--output-format stream-json`. TUI runs used `tmux -L r73` and `timeout -s KILL 600 agy`.

- **[M]** `permission_mode` is still `always-proceed` (stream-json `init`, runs `p1`–`p3`).
  The Tool Execution Policy is a global setting only **[S]** (manual: "Global Settings …
  Tool Execution Policy"; `agy --help` has no policy flag). So agy's own tool dialog was
  not reached, and was not measured.
- **[M]** `force_ask` from the hook, `-p` (run `p2`): the call ran (`DONE`), as on 1.2.17.
  No `denied_actions`.
- **[M]** A hook that fails (exit 126, file not executable; run `p1`) **blocks** the call:
  tool `ERROR`, `TOOL_ERROR` "JSON hook … failed: command failed: exit status 126". The
  turn went on.
- **[M]** **Hook timeout** (`timeout: 3`, the hook sleeps; run `p3`): after about 3.2 s
  the call is **blocked**: tool `ERROR`, "command failed: signal: killed". No
  `PostToolUse`; `PostInvocation` came at once. The model retried twice, with the same
  result. So on a timeout agy kills the hook and denies the call. It does **not** fall back
  to its own policy.
- **[M]** **Esc while the hook waits** (TUI, run `t1`): while the hook slept, the TUI
  showed `● Running (echo r73-t1)` and `Running command...`, with no sign of a hook. Esc
  ended the hook process within 6 s, and the hook's TERM, INT and HUP traps wrote
  nothing (so it was killed, most likely by SIGKILL). The TUI showed `Ran (echo r73-t1)
  failed` and `Interrupted · What should Antigravity CLI do instead?`. **No**
  `PostToolUse`, `PostInvocation` or `Stop` came after it.
- **[M]** SIGTERM to the agy process (exact PID) while the hook waits (run `t2`): the
  hook ended too, and its traps wrote nothing.
- **[M]** SIGKILL to the agy process (exact PID, run `t3`): the hook ended too. In this
  run the tmux pane closed with agy, so the run does not show what ended the hook.
- **[I]** For hage's agy shim this means: on Esc, on a kill of agy, and on a hook timeout,
  the shim dies and the daemon sees EOF. That is the only signal on interrupt. An
  **observed** `ask_question` has no live shim, so an interrupt leaves it open until the
  next turn's `PostInvocation` or `Stop`.
- **[S]** "Resolved by another client" strings exist for tool confirmations and
  questions (#96). Not measured: it needs `--remote-control` and a second client.

## 3. Proposed scenario rows

For `docs/testing/ask-lifecycle-scenarios.md`. New surface ids, in words as in Part 2 of
`docs/agents/adding-a-coding-agent.md`: **P** = hook (decides first) (codex, agy);
**G** = app-server gate (codex app-created). Add to the Surfaces table:

| Id | Surface | Agents | Who can answer |
|---|---|---|---|
| **P** | Hook that decides first, on a foreign session (and agy `-p`) | codex (`PermissionRequest`), agy (`PreToolUse`, only tools on hage's list) | hage only while the hook waits; the agent's dialog or policy only after the hook is silent, times out, or is killed |
| **G** | app-server gate on an app-created codex session | codex | hage, and any other client subscribed to the thread |

Rows:

| # | Scenario | Surfaces | Expected in hage |
|---|---|---|---|
| S28 | Allow / deny in hage on a hook that decides first | P | `answered`, the tool runs / does not run; the shim exits; no dialog opens (codex: no `PostToolUse` after a deny; agy: tool `ERROR` "denied by pre-tool hook") |
| S29 | The human interrupts the turn (Esc) while the hook waits | P | within T: not `pending`, `cancelled` with reason "turn interrupted"; the shim is gone (agy measured: killed, no `PostToolUse`/`PostInvocation`/`Stop`; codex [S]: SIGKILL to the shim's group) |
| S30 | The agent process is killed while the hook waits | P | within T: not `pending`, session not live; no shim left (agy measured for SIGTERM and SIGKILL) |
| S31 | The hook timeout fires before hage answers | P | within T: not `pending`, `unreachable`, note "hook timeout". agy: recorded as **denied** (agy blocks the call, measured). codex: the decision moves to the dialog or auto-review, `ended_by` unknown until `PostToolUse` |
| S32 | The daemon is down; the shim cannot connect | P | the shim prints nothing at once; agy and codex go on under their own policy; nothing is recorded |
| S33 | A tool not on hage's agy list | P | no ask, no **waiting on you** (the default list is empty since #115) |
| S34 | codex: a call that its policy or rules allow | P | no `PermissionRequest`, no ask |
| S35 | Observed agy question, then the human interrupts the turn | O | within T of the next turn's first hook event (`PostInvocation`/`Stop`): not `pending`; state the bound, because no event fires at the interrupt |
| S36 | Accept / decline / cancel in hage on an app-server request | G | `answered`; `serverRequest/resolved` arrives; `item/completed` status `completed` / `declined`; `cancel` also ends the turn |
| S37 | `turn/interrupt` (hage cancel) while a request is open | G | `serverRequest/resolved` with no hage answer → `cancelled`, reason "turn interrupted"; a late `hage allow` is refused (codex itself drops it silently) |
| S38 | A second client answers first (shared daemon) | G | `ended-elsewhere`, `ended_by` = other client; outcome from `item/completed` |
| S39 | `item/tool/requestUserInput` (codex question, Plan mode) | G | a Question: `hage answer`; closes on `serverRequest/resolved` |
| S40 | The user's `approvals_reviewer = "auto_review"` | G, P | G: hage sets `approvalsReviewer: "user"`, so a request reaches hage. P after a silent hook: no **waiting on you** (auto-review decides) |
| S41 | A foreign codex session with no hage hook stops at its dialog | none | hage cannot see it; S27's banner must not claim "nothing is waiting" for codex sessions it cannot observe (name the gap) |

## 4. Build work that follows (for tickets)

- **codex adapter** (map #60 or a new map): a read-only adapter first (sessions, rollout),
  then (a) an app-server control surface for app-created sessions (JSON-RPC, not ACP:
  `thread/start`, `turn/start`, `turn/interrupt`, the five server requests,
  `serverRequest/resolved`, `approvalsReviewer: "user"`), and (b) a `PermissionRequest`
  hook installer with a set `timeout`, `gated_over_acp`-like decline on app-server
  sessions.
- **agy fail rule correction** (small, docs plus maybe code): Part 2 says that after the
  3600 s hook timeout "agy's own policy decides". Measured: agy **blocks** the call. The
  daemon should record that end as a deny by timeout, not as "the policy decided".
- **agy interrupt**: a hook ask ends on shim EOF (already handled by the daemon's EOF
  path, to verify); an observed `ask_question` stays open after an interrupt until the
  next turn. Either install `PreInvocation` to close stale observed asks at the next turn,
  or accept and state the bound.
- **Rerun** (not build): the codex app-server and hook probes when the spend cap allows;
  agy's own tool dialog when Max sets `request-review` (the #96 rerun plan).

## Safety

- No app code was changed. No global agent config was changed: `~/.codex/config.toml`,
  `~/.codex/hooks.json` and `~/.gemini/config/hooks.json` were only read. agy probes used
  a workspace `.agents/hooks.json` in the scratchpad. In the TUI run, agy's folder-trust
  dialog for the scratch workspace was answered "Yes", which agy stores in its own
  settings.
- The live hage hook in `~/.gemini/config/hooks.json` also fired for the probe sessions
  (it observes; the agy ask list is empty). The live daemon may list these agy
  conversations as foreign sessions: `2e20d7ce…`, `058c74b6…`, `2b2a6a7b…`, `3cd2f72b…`,
  `6612657c…`.
- Every process was started under `timeout -s KILL`. Kills were sent only to exact,
  verified PIDs that this research started (agy 1830, agy 3426). The tmux server `r73`
  is gone. The user's agy processes (71205, 45775) and codex app-server (78884) were not
  touched. The codex app-server child of `a1-accept` (PID 91837) ended when its parent
  ended.

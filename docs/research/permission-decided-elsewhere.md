# Research: a signal that a permission ask was decided elsewhere

Date: 2026-10-03. Issues: maxxhuang/hage #42, #53.

**Problem.** For a foreign `claude`, hage installs a `PermissionRequest` hook. The
shim at `~/.hage/claude-permission-request.py` sends the ask to the daemon and
waits. If the permission is decided somewhere else (the human answers the
terminal dialog, or auto mode decides), the ask can stay `pending` for a long
time. We need an event that says "this ask is closed", and the outcome
(allowed, denied, abandoned).

Evidence tags:

- **documented**: the vendor's docs say so.
- **read-in-source**: read in the installed binary or source. The path and
  offset are given.
- **measured**: seen in an experiment on this machine.
- **unknown**: not checked, or not decidable.

## 1. Claude Code 2.1.285

Binary: `/opt/homebrew/bin/claude` links to
`/opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe`. It is
a Bun-compiled Mach-O. I read it with `strings -n 6` into the scratchpad file
`cc_strings.txt`. The offsets below are character offsets in that dump.

Official reference (not re-fetched for this note): https://code.claude.com/docs/en/hooks

### 1.1 Hook events in this version (read-in-source, offset ~320718)

The events are: `PreToolUse`, `PostToolUse`, `PostToolUseFailure`,
`PostToolBatch`, `Notification`, `UserPromptSubmit`, `UserPromptExpansion`,
`SessionStart`, `SessionEnd`, `Stop`, `StopFailure`, `SubagentStart`,
`SubagentStop`, `PreCompact`, `PostCompact`, `PreModelSwitch`,
`PostModelSwitch`, `PermissionRequest`, `PermissionDenied`, `Setup`,
`TeammateIdle`, `TaskCreated`, `TaskCompleted`, `Elicitation`,
`ElicitationResult`, `ConfigChange`, `WorktreeCreate`, `WorktreeRemove`,
`InstructionsLoaded`, `CwdChanged`, `FileChanged`, `DirectoryAdded`,
`MessageDisplay`.

No event is named "permission resolved" or "dialog answered".

### 1.2 Payload fields of the tool events (read-in-source, offsets 21942528 to 21944805)

| Event | `tool_use_id` | Other tool fields |
|---|---|---|
| `PreToolUse` | **yes** | `tool_name`, `tool_input` |
| `PermissionRequest` | **no** | `tool_name`, `tool_input`, `permission_suggestions` |
| `PermissionDenied` | yes | `tool_name`, `tool_input`, `reason` |
| `PostToolUse` | yes | `tool_name`, `tool_input`, `tool_response`, `duration_ms` |
| `PostToolUseFailure` | yes | `tool_name`, `tool_input`, `error`, `is_interrupt`, `duration_ms` |
| `PostToolBatch` | per call | `tool_calls: [{tool_name, tool_input, tool_use_id, tool_response}]` |

- `PermissionRequest` lacks `tool_use_id`, but the runner has it. The builder
  `zDe(...)` passes `toolUseID:n` to the hook runner `LC`. It does not put it
  into `hookInput`.
- All payloads also carry the common fields `session_id`, `transcript_path`,
  `cwd`, `permission_mode` and `prompt_id` (**measured**: these are the key
  lists of the logged payloads).

`PostToolBatch` gets `tool_response` from the batch's `tool_result` blocks.
For a denied call, that is the rejection text (offset ~39897565 area, and
**measured**).

### 1.3 PermissionDenied fires only for auto-mode classifier denials (read-in-source, offset ~21256483)

The call site `Zwr(...)` is guarded by
`decisionReason.type==="classifier" && decisionReason.classifier==="auto-mode"`.
A human "No" at the dialog does **not** fire `PermissionDenied` (**measured**,
see 1.6).

### 1.4 What happens to the hook process when the dialog is answered (read-in-source)

- Interactive path, offset ~39932388. The hook runs fire-and-forget beside the
  dialog: `(async()=>{ ... let j=await r.runHooks(...) ... if(!j||!A())return; ... })()`.
  When the dialog wins first, the hook result is only ignored. Nothing kills the
  hook.
- The abort signal the hook gets is the turn-wide
  `toolUseContext.abortController.signal` (`zDe(..., n.abortController.signal)`).
  It is not a per-dialog signal. So the hook process is killed only when the
  turn aborts or Claude exits.
- `cancelAndAbort` (offset ~39897565) aborts the controller only when
  `Lkn({feedback,contentBlocks,isSubagent})` is true. That is, it aborts on a
  reject with **no** feedback, in the main agent. A reject **with** feedback
  does not abort.
- There is no "cancel on resolve" option in the hook config. The command-hook
  schema has `timeout` ("Timeout in seconds for this specific command"),
  `async` ("runs in background without blocking"), `once`, `statusMessage`
  and `shell` (offset ~10262190).
- The default timeout is `Wa=600000` ms, which is 10 minutes. hage sets
  `"timeout": 86400` (`app/src/hage/adapters/claude_hook.py:51`, and
  `~/.claude/settings.json`). So the shim can be held for up to 24 h.
- Auto mode has an ask with an auto-deny deadline: `autoDenyAfterMs` and
  `autoDenyResolution`, in `oGt`/`EGt`. This can close an open dialog with no
  human input, and it does not abort the hook (read-in-source). Not measured.

### 1.5 Interactive pty experiment method (measured)

- Scratch dir: `scratchpad/ccexp/`. I used
  `--setting-sources project --settings ccexp/settings.json --model haiku`
  (Sonnet for the auto run).
- `--setting-sources project` keeps the real `~/.claude/settings.json` hook
  (hage's shim) out of the session. So the live daemon got no asks.
- Every hook is `hooklog.py <Event>`. It appends the payload keys,
  `tool_use_id` and the pid to `events.jsonl`. The `PermissionRequest` hook
  logs signals and sleeps 150 s.
- `drive.py` runs `claude` in a pty, sends the prompt, waits for the
  "Do you want to proceed?" dialog, answers it, and then calls `pgrep` on the
  hook 20 s later.

### 1.6 Results (measured)

| Answer at dialog | Hook process | Hook events after the ask (same `tool_use_id`) |
|---|---|---|
| `1. Yes` | **alive** 20 s later; SIGTERM only at `/exit` | `PostToolUse` (+1.8 s), `PostToolBatch` (tool output), `Stop` |
| `2. No` (no feedback) | **SIGTERM at once** (1.2 s after the ask; the turn aborts) | none: no `PostToolBatch`, no `Stop`, no `PermissionDenied`, no `PostToolUseFailure` |
| `Esc` | **SIGTERM at once** | none |
| `No` + Tab + feedback | **alive** 20 s later; SIGTERM only at `/exit` | `PostToolBatch` with `tool_response` = "The user doesn't want to proceed with this tool use. The tool use was rejected ...", then `Stop` |
| `--permission-mode auto`, safe command | no `PermissionRequest` at all | `PreToolUse` then `PostToolUse` |

- In every run, `PreToolUse` came about 40 ms before `PermissionRequest`. The
  two had the same `session_id`, `prompt_id`, `tool_name` and `tool_input`. So a
  `PermissionRequest` can be matched to a `tool_use_id`.
- When Claude exits, it sends SIGTERM to a hook that is still running.
- The daemon already handles the abort case. When the shim dies, the socket
  drops, and `_park` calls `_unreachable` (`app/src/hage/daemon.py:771-813`).
  So the hole is only in the rows where the hook is **alive**: "Yes",
  "No + feedback", and auto decisions that do not abort.

## 2. OpenAI Codex CLI 0.154.0 (`/opt/homebrew/Caskroom/codex/0.154.0/bin/codex`)

- **Hooks exist** (documented, https://learn.chatgpt.com/docs/hooks). They are
  `stable` in `codex features list` (measured).
  - Events: `SessionStart`, `SessionEnd`, `PreToolUse`, `PermissionRequest`,
    `PostToolUse`, `PreCompact`, `PostCompact`, `UserPromptSubmit`,
    `SubagentStart`, `SubagentStop`, `Stop`, `Interrupt`.
  - There is no `PermissionDenied` and no post-failure event (documented).
  - The default timeout is 600 s (documented).
- **`PermissionRequest` has no `tool_use_id`** (read-in-source, the embedded
  schema `permission-request.command.input`). It has `turn_id`.
  `PreToolUse` and `PostToolUse` require `tool_use_id`.
- **The hook decides first** (read-in-source,
  `codex-rs/core/src/tools/approvals.rs` `request_approval`). The comment says
  "Approval precedence is: 1. Hooks 2. ... Guardian. Else, user".
  - The TUI dialog and auto-review run only after the hook returns no
    decision. So nothing can decide while the hook waits.
  - On turn abort, the hook is dropped with `kill_on_drop(true)`
    (`codex-rs/hooks/src/engine/command_runner.rs`). Read-in-source, not
    measured.
- **App-server protocol** (read-in-source, plus
  `codex app-server generate-json-schema` measured):
  - Requests: `item/commandExecution/requestApproval`,
    `item/fileChange/requestApproval`, `item/permissions/requestApproval`.
  - `serverRequest/resolved {threadId, requestId}` goes to every subscribed
    connection after any client answers, and on turn start, complete or
    abort.
  - The outcome is in `item/completed` (`declined` / `completed` / `failed`).
- Unknown: whether a plain `codex` TUI uses the shared app-server daemon by
  default, so that a second client could watch it.

## 3. oh-my-pi `omp` 17.4.0 and `pi` 0.80.3

- **omp has a matched pair of extension events** (read-in-source,
  `~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent/src/extensibility/extensions/types.ts:882-898`;
  documented, CHANGELOG.md:3698):
  - `tool_approval_requested {sessionId, toolCallId, toolName, reason?, approvalMode}`
  - `tool_approval_resolved {sessionId, toolCallId, toolName, approved, reason?}`
- **`resolved` fires on every exit from the gate** (read-in-source,
  `src/extensibility/extensions/wrapper.ts:279-341`):
  - TUI approve: `approved:true`.
  - Deny: `approved:false, "denied by user"`.
  - Selector throws or aborts: `approved:false` with the error.
  - No UI: `approved:false, "no interactive UI available"`.
- **Auto decisions open no gate.** Under yolo, per-tool allow or policy deny,
  `approvalCheck.required` is false, so no ask is raised. The stuck-ask bug
  cannot happen (read-in-source).
- Both events fire only if a handler is registered (`hasApprovalHandlers`).
- After them, `tool_result` and `tool_execution_end` carry `toolCallId`.
- Unknown: if Esc or an interrupt while the selector is open rejects the
  select, because the tool `signal` is not passed to `uiContext.select`
  (`wrapper.ts:332`). Process death emits nothing, so keep the pid liveness
  check.
- Side note, for ticket 07: `src/modes/controllers/extension-ui-controller.ts:741-760`
  (`#raceCollabDialog`) races the local approval dialog against a collab
  "guest" answer. This may be a remote-answer path (read-in-source, not
  investigated).
- **pi has no approval gate** (documented,
  `/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent/docs/containerization.md:3`:
  "Pi runs with all permissions by default"). Its events are `tool_call`,
  `tool_result` and `tool_execution_*`, all with `toolCallId`. A gate exists
  only if an extension builds one.

## 4. Antigravity CLI `agy` 1.2.15 (`~/.local/bin/agy`) and ACP

- **Premise correction: hage does not talk to `agy` over ACP**
  (read-in-source). `app/src/hage/adapters/` has no `agy` adapter. `agy` has no
  ACP:
  - `agy --help` has no acp entry.
  - The binary has zero `session/request_permission` or `$/cancel_request`
    strings.
  - The ACP client in hage serves `claude-agent-acp` and `omp acp`.
- **agy hooks** (read-in-source, the embedded `hooks.json` docs in the binary):
  - Events: `PreToolUse` (decision: allow / deny / ask / force_ask),
    `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop`. There is no
    permission event.
  - The hooks are synchronous. The default timeout is 30 s.
  - Payloads carry `conversationId`, `transcriptPath`, and `stepIdx` on the
    tool events.
- **Measured with `agy -p`** in a throwaway workspace:
  - `PreToolUse` and `PostToolUse` share `conversationId + stepIdx`.
  - After `deny`, `PostToolUse` does not fire, and `Stop` fires.
  - Unknown: an interactive approve or reject at the TUI after `ask`.
- **ACP spec** (documented):
  - https://agentclientprotocol.com/protocol/tool-calls: the permission
    outcomes are `selected` and `cancelled`.
  - https://agentclientprotocol.com/protocol/prompt-turn: on `session/cancel`,
    the client must answer pending permission requests with `cancelled`.
  - The base spec has no "resolved elsewhere" notification.
  - https://agentclientprotocol.com/rfds/request-cancellation:
    `$/cancel_request {requestId}` (error -32800) lets the agent withdraw its
    own `request_permission`.
  - The installed Python SDK `agent_client_protocol-1.0.0rc1` does not route
    it (`acp/router.py:179-182`; `acp/meta.py:49` only names it).
  - omp ignores it and never sends it (`dist/cli.js:18741`). So for ACP
    sessions that hage creates, hage's client is the only decider. The bug
    does not apply there.

## Recommendation

| Agent | Best "decided elsewhere" signal | Key | Removes the #42 transcript heuristic? |
|---|---|---|---|
| claude | Observing hooks: `PostToolUse`, `PostToolUseFailure`, `PermissionDenied`, `PostToolBatch` (`async: true`). The shim's socket drop covers aborts (already in place). | `tool_use_id`, learned from `PreToolUse` and matched to `PermissionRequest` by `session_id + prompt_id + tool_name + tool_input` | **Yes.** Allow → `PostToolUse`. Deny with feedback → `PostToolBatch` with the rejection text. Auto deny → `PermissionDenied`. Abort → socket EOF. Backstop: `Stop` or `UserPromptSubmit` in the same session closes any ask still pending. |
| codex | Not needed for the hook path: the hook decides first and is killed on abort. For app-server sessions: `serverRequest/resolved` + `item/completed`. | `turn_id`, `tool_use_id`; `requestId` | Yes (not needed) |
| omp | Extension `tool_approval_resolved` | `toolCallId` | Yes. Keep pid liveness for crashes. |
| pi | No gate, so no ask can be stranded. | `toolCallId` | Not applicable |
| agy | No ACP and no permission event. Pair `PreToolUse` with `PostToolUse` by `conversationId + stepIdx`; a later `PreToolUse`, `PostInvocation` or `Stop` with no `PostToolUse` means denied or abandoned. | `conversationId + stepIdx` | Mostly. Allow is exact. Deny is inferred from the event order. The interactive case is not measured. |

**Notes for the claude fix:**

- Register the observing hooks as `async: true` so that they add no latency to
  tool calls.
- Treat `PostToolBatch` as the catch-all. It lists every call in the batch with
  its `tool_use_id` and result text, whether allowed or rejected with feedback.
- It is possible to match on `session_id + tool_name + tool_input` from
  `PostToolBatch` alone, without the `PreToolUse` step. Two parallel calls with
  the same input would be ambiguous, but closing either one is correct.
- The outcome of a "Yes" is a fact: the tool ran. A deny is a fact too: there
  is rejection text in `tool_response`. Neither is an inference.
- The 24 h `timeout` on the shim entry then stops being the only way an ask
  closes. The shim stays blocked until Claude exits, but the daemon can mark
  the ask resolved and let the connection go.

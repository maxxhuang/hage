# `cursor-agent acp` as a session control path

> Research for ticket [#782](https://github.com/maxxhuang/hage/issues/782), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Measured on macOS on 2026-11-30 against
> `cursor-agent 2026.11.22-e9042b2` (`~/.local/bin/cursor-agent`, signed in, team account). The
> ACP server code was read in the installed bundle of the same version.

Each fact has a tag:

- **[M]** measured here on 2026-11-30, `cursor-agent 2026.11.22-e9042b2`, with real small turns.
  The probe script is described in "Probes" at the end.
- **[S]** read from the installed bundle, same version:
  `~/.local/share/cursor-agent/versions/2026.11.22-e9042b2/206.index.js`, which holds the modules
  `src/acp/*.ts` (the paths below name those modules). The ACP SDK in the bundle is
  `@agentclientprotocol/sdk` 0.14.1.
- **[D]** read in Cursor's docs on 2026-11-30: <https://cursor.com/docs/cli/acp>,
  <https://cursor.com/docs/cli/reference/parameters>,
  <https://cursor.com/docs/cli/reference/permissions>.

Every probe ran with `CURSOR_CONFIG_DIR` and `CURSOR_DATA_DIR` set to scratch folders, so no
live Cursor config file changed. No quota, plan-limit or sign-in error came in any run.

## Summary

**Verdict: yes. `cursor-agent acp` is good enough as the control path for app-created Cursor
sessions, with the omp precedent.** It is a standard ACP agent (protocol version 1) on stdio,
newline-delimited JSON-RPC 2.0. It creates, prompts, cancels and loads sessions, sends a
standard `session/request_permission`, and has live tool-call status, modes and a model catalog.

Facts that change or sharpen the plan:

1. **A model or effort change is global and persistent** [M][S]. `session/set_config_option`
   (or `session/set_model`) changes the current model of the whole process (every session in it)
   and writes it to `cli-config.json` in the config folder (`model`, `selectedModel`,
   `modelParameters`, `modelSelectionHistory`, `hasChangedDefaultModel`, `maxMode`). The next
   process, and the user's CLI, start on that model. `session/load` sets the loaded session's
   last model as the global model again. hage must not change the model of a driven session
   against the user's live config folder without a decision (see "Decisions for Max").
2. **No fork and no resume** [M]. `session/resume` and `session/fork` give `-32601 Method not
   found`. Resume is `session/load`, which replays the history before it replies.
3. **ACP sessions and CLI chats are two separate stores** [M][S]. ACP keeps a session in
   `<config>/acp-sessions/<id>/`; the CLI keeps a chat in `<config>/chats/<md5(cwd)>/<id>/`.
   `session/load` of a CLI chat id fails ("Session not found"). `cursor-agent --resume <acp-id>`
   does not fail: it starts a **new, empty** CLI chat with the same id. So hage cannot hand an
   ACP session over to a terminal, or take a terminal chat into ACP, by id.
4. **The conversation is on disk from the first prompt** [M]. `session/new` writes only
   `meta.json`; `store.db` comes with the first prompt. A `session/load` before the first prompt
   fails with `-32602` "Session not found". So `has_conversation` is "first prompt", as codex.
5. **A prompt during a turn cancels the turn** [M][S], as omp: the first `session/prompt` replies
   `cancelled`, the second runs as a new turn. No queue, no steer.
6. **`session/cancel` stops the running shell command** [M]: the shell child is gone at once and
   the command does not finish. The prompt replies `cancelled` in about 3 ms. The cancelled tool
   call gets **no** final `tool_call_update`; it stays `in_progress`.
7. **Cursor's flags that set approval do not all reach ACP** [M]. `--force` / `--yolo` before
   `acp` turn off every ask. `--auto-review`, `--sandbox=enabled` and `--mode=plan` have no
   effect: a shell command still asks "Not in allowlist", and the session starts in `agent`. A
   mode is set over ACP with `session/set_mode` (`agent`, `plan`, `ask`).
8. **A missing answer waits with no limit; a late answer is ignored** [M]. Cursor sends no
   withdrawal (`$/cancel_request`) when the turn is cancelled under an open ask.
9. **`allow-always` writes to Cursor's config** [S]: it adds the command, path or MCP tool to
   the permission allowlist of `cli-config.json`. hage must not choose it for the user, or must
   keep its standing grant on its own side.
10. **Cursor has no question tool in an ACP session** [M]. In `agent` and `plan` mode the model
    said it has no AskQuestion tool. Plan approval (`CreatePlan` in `plan` mode) reaches the
    client as a blocking `cursor/create_plan` request. It can become a Question ask (concern 20).
11. **Cursor hooks run in an ACP session, but only the tool hooks** [M]: `preToolUse`,
    `beforeShellExecution`, `afterShellExecution`, `postToolUse`. `sessionStart`, `sessionEnd`,
    `beforeSubmitPrompt`, `stop` and `afterAgentResponse` did not fire. The project hooks file
    under ACP is `<data>/projects/<slug>/.cursor/hooks.json`, **not** `<cwd>/.cursor/hooks.json`.
12. **No standing-text field** [S]. `session/new` reads only `cwd` and `mcpServers`. An
    `AGENTS.md` in the cwd reaches the model [M]; a `sessionStart` hook does not fire under ACP.
13. **A tool call id can contain a newline** [M] (for a GPT model:
    `"call_<hex>\nctc_<hex>"`). hage must key on the full string and not split lines.

Nothing blocks the plan. The model decision is the one new question.

## 1. Process and handshake

- Start: `cursor-agent [root flags] acp` [M][D]. `acp` is a hidden command ("advanced, hidden
  command" [D]). Root flags go **before** `acp`; the action reads them (`--force`, `--yolo`,
  `--workspace`, `--worktree`, `--trust`, `--api-key`, `--endpoint`) [S] (`index.js`, the `acp`
  command action).
- Workspace trust [M] (cursor-agent 2026.12.15-99da7c2, 2026-12-23, #1057): with no trust flag,
  `session/new` in a folder that Cursor has not trusted fails `-32600` "Workspace Trust Required:
  <folder> is not trusted. ... start the ACP server with --trust, --yolo, or -f". hage starts a
  gated process (`default`, `plan`) with `--trust` and an ungated one with `--force`.
- `initialize` replies in 0.3 s [M]:

  ```json
  {"protocolVersion": 1,
   "agentCapabilities": {"loadSession": true, "mcpCapabilities": {"http": true, "sse": true},
     "promptCapabilities": {"audio": false, "embeddedContext": false, "image": true},
     "sessionCapabilities": {"list": {}}},
   "authMethods": [{"id": "cursor_login", "name": "Cursor Login", "description": "..."}]}
  ```

  No `agentInfo`. If the client sends `clientCapabilities.subagents` (or `_meta.subagents`),
  `sessionCapabilities.subagents` is added [S] (`src/acp/types.ts`, `cursor-acp-agent.ts`).
  `clientCapabilities._meta.parameterizedModelPicker: true` changes the model options (§6) [M].
  `clientInfo.name` and `version` go to Cursor's backend as `x-cursor-host-app-name` and
  `-version` headers [S] (`shared-services.ts`).
- Sign-in: `cursor_login` is the only method [M][D]. Without sign-in, `session/new` fails
  `-32000` "Authentication required" [M]. `authenticate` opens a browser login when there is no
  stored login [S]; hage must not call it (doctor checks sign-in with `cursor-agent status`).
- Config folders [S][M]: `CURSOR_CONFIG_DIR` (else `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`)
  holds `cli-config.json`, `acp-config.json`, `acp-sessions/` and `chats/`. `CURSOR_DATA_DIR`
  (else `~/.cursor`) holds `projects/<slug>/` (workspace trust, CLI transcripts, and the ACP
  project hooks file). `--trust acp` writes `projects/<slug>/.workspace-trusted` there, and
  the marker stays: a later `acp` with no trust flag in that folder passes `session/new` [M]; a
  later TUI shows no trust dialog (inferred, the same marker). `--force acp` writes no marker and
  trusts the folder for its process only: a later `acp` with no flag is refused [M]. A refused
  `session/new` writes no marker and no session [M] (2026.12.15-99da7c2, 2026-12-23, #1057). Sign-in survives a
  scratch `CURSOR_CONFIG_DIR` [M]. A scratch `HOME`
  loses it (`-32000` at `session/new`) [M]. For a test home (concerns 6 and 19): set both
  variables, never `HOME`.
- Timing [M]: `session/new` 4 to 6 s; `session/load` about 4 s; the first reply of a one-word
  turn about 2 s after the prompt.
- stdout carries JSON only [M]: 0 non-JSON lines in all 28 runs; stderr was empty except for argv
  errors ("error: unknown option ...", exit 1).
- Exit [M]: the server exits about 2 s after stdin closes when idle (rc 0). In 1 run of 28 it
  did not exit in 10 s and was killed. hage closes stdin, then kills after a short wait.
- The ACP process environment passes to the shell tool [M] (`HAGE_*` arrived). The shell tool
  also gets `CURSOR_CONVERSATION_ID` = the ACP session id and `CURSOR_AGENT=1` [M]. So the
  driven `session_env` is `CURSOR_CONVERSATION_ID`.

## 2. Sessions

### Create

`session/new {cwd, mcpServers}` [M] returns:

- `sessionId` (a UUID made by the CLI),
- `modes` (`currentModeId` `agent`; `agent`, `plan`, `ask`),
- `models` (`currentModelId`, `availableModels`: 49 entries here),
- `configOptions` (`mode`, `model`, and per-model options with the parameterized picker).

About 0.3 to 1 s after the reply, `available_commands_update` comes (§5). After the first
prompt, a `session_info_update` with an automatic `title` comes (1 to 2 s), also kept in
`meta.json` [M].

### On disk

| When | What (under the config folder) | Tag |
|---|---|---|
| `session/new` | `acp-sessions/<id>/meta.json`: `{"schemaVersion":1,"cwd":"<abs cwd>"}` | [M] |
| first prompt | `acp-sessions/<id>/store.db` (+ `-wal`, `-shm`): SQLite, tables `blobs`, `meta`; `meta.json` gets `title` | [M] |
| any time | no `agent-transcripts/*.jsonl` under `<data>/projects/` for an ACP session (the CLI writes one) | [M] |
| model change | `cli-config.json` (global model), `acp-config.json` (`selectedModelVariantId`) | [M] |

### Load (resume)

- `session/load {sessionId, cwd, mcpServers}` [M]. The replay comes **before** the reply:
  `user_message_chunk`, `agent_message_chunk`, `agent_thought_chunk` and completed tool calls
  with ids `replay-<turn>-<step>` [M][S] (`agent-session.ts`, `replayConversationHistory`). The
  reply has `modes`, `models`, `configOptions`, no `sessionId`.
- After the reply and before any prompt: only `available_commands_update` came (8 s watched)
  [M]. So "agent stream after a resume, before any prompt" is none; every frame before the
  reply is replay (hage's `AcpClient.replaying` covers it).
- Load with another cwd works; `meta.json` keeps the first cwd [M].
- Load in a new process right after a `SIGKILL` of the old one works [M]. Resume linger 2.5 s (#1048).
- Unknown id, an id with no `store.db`, or a CLI chat id: `-32602` with
  `data.message` `Session "<id>" not found` [M].
- `session/list {cwd?}` returns `{sessionId, cwd, title, updatedAt}` for every ACP session with
  a `store.db` on disk, and the open ones [M][S] (`session-list.ts`). No pagination (a `cursor`
  fails `-32602`).

### Fork

None [M]: `session/fork` gives `-32601`. A fork by copying the session folder under a new id is
not measured.

## 3. Turns

- `session/prompt {sessionId, prompt: [ContentBlock]}`: text, images, `resource_link` and
  `resource` blocks [S]. The reply is `{stopReason}`: `end_turn` or `cancelled` [M]. No
  `usage` and no `usage_update` [S] (no code sends one).
- A prompt that starts with `/` is matched to a command or skill (§5); `/copy-request-id` is
  answered locally [S].
- A failed backend call is sent as an `agent_message_chunk` "Error: ..." and the turn still
  ends `end_turn` [S] (`agent-session.ts`). Not measured.

### Prompt during a turn

`handlePrompt` cancels the running prompt first [S]. Measured [M]: a second prompt 3 s into a
`sleep 20` turn made the first reply `cancelled` at once (5 ms), and the second ran to
`end_turn`. Same as omp: hage keeps its own queue, or accepts the cancel.

### Cancel

`session/cancel` (a notification) [M]:

- the prompt replies `{stopReason: "cancelled"}` within 3 ms;
- the running shell command (`sleep 25; echo done > marker`) and its shell process are gone at
  once, and the marker file never came;
- the cancelled tool call gets no final `tool_call_update`; hage closes open tool calls at a
  cancelled turn end;
- running subagents of the turn are aborted, with a 10 s wait for them [S].

Cancel while idle does nothing [S] (`pendingPromptCancel` is null).

### Live tool-call status

[M] A tool call comes as `tool_call` `pending` and, about 2 ms later, `tool_call_update`
`in_progress`, at the tool's start. So a silent command shows `in_progress` while it runs
(better than omp). At the end: `completed` [M]. Shapes [M]:

- shell: `kind: execute`, `title` the command in backticks, `rawInput.command`; at the end
  `rawOutput: {exitCode, stdout, stderr}`;
- edit: `pending` with an empty `rawInput`, then an update with `title`, `rawInput.path` and
  `locations`, then `completed` with a `diff` content block;
- read: `kind: read`, `rawOutput: {content}`;
- plan: `kind: other`, `rawInput._toolName: "createPlan"`, then a `plan` session update.

`failed` was not seen. A rejected call ends `completed` with no `rawOutput` (§4).

## 4. The gate (approvals)

### Modes and flags

| hage need | Cursor over ACP | Tag |
|---|---|---|
| no asks (`bypassPermissions`) | `cursor-agent --force acp` (or `--yolo`): every call runs, no `request_permission`; a team admin can turn Run Everything off, then the allowlist rules apply | [M][S] |
| ask (`default`) | `cursor-agent acp`: asks for what is not allowlisted | [M] |
| auto-review | none: `--auto-review` before `acp` is ignored (`touch` still asked "Not in allowlist") | [M] |
| sandbox | `--sandbox=enabled` before `acp`: no change seen (`touch` in the cwd still asked) | [M] |
| plan / read-only | `session/set_mode {modeId: "plan"}` or `"ask"`, or `set_config_option {configId: "mode"}`; `--mode=plan` before `acp` is ignored | [M] |

`set_mode` replies `{}` and sends `current_mode_update` [M]. `agent`/`code`, `plan`/`architect`
and `ask`/`chat` are accepted [S]. In `plan` and `ask` the model refused to run `touch` and no
ask came [M]. The mode is kept in the session store [S].

### What asks

With an empty allowlist (a fresh scratch config) in `agent` mode [M]:

| Call | Ask? |
|---|---|
| shell command not in the allowlist | yes; content text "Not in allowlist: `<cmd>`" |
| file write in the cwd | no |
| file write outside the cwd | yes; `kind: edit`, a `diff` content block |
| file read outside the cwd | no |

From source [S] (`session-resources.ts`, `agent-session.ts`): web fetch (unless the domain is
allowlisted), web search (unless `autoAcceptWebSearch`), MCP calls and deletes also ask. A
subagent's web ask comes with the subagent's session id. With the live config, the user's own
allowlist in `~/.cursor/cli-config.json` applies (not measured here).

### Requests and answers

- The request [M]:

  ```json
  {"sessionId": "<id>",
   "toolCall": {"toolCallId": "<id>", "title": "`touch perm-probe.txt`", "kind": "execute",
                "status": "pending",
                "content": [{"type": "content", "content": {"type": "text",
                             "text": "Not in allowlist: touch"}}]},
   "options": [{"optionId": "allow-once", "name": "Allow once", "kind": "allow_once"},
               {"optionId": "allow-always", "name": "Allow always", "kind": "allow_always"},
               {"optionId": "reject-once", "name": "Reject", "kind": "reject_once"}]}
  ```

  A web-fetch ask labels `allow-always` "Always allow `<domain>`" [S].
- The `tool_call` is already `in_progress` when the ask comes (0.7 s before it) [M], as omp.
  hage's `omp.ToolStatus` approach (show `pending` while the ask is open) applies.
- `allow-once`: the call runs, `completed` with `rawOutput` [M].
- `reject-once`: the call ends `completed` with no `rawOutput`; the model reads it as a user
  rejection and goes on with the turn, which ends `end_turn` [M].
- `{"outcome": "cancelled"}` or an error reply: the call is not approved [S].
- `allow-always`: as allow, and adds an allowlist entry to `cli-config.json` (`Shell(<cmd>)`,
  `Write(<path>)`, `Read(<path>)`, `Mcp(<server>:<tool>)`) [S].
- No answer: Cursor waits. A held ask was still open after 60 s, with no event [M]; source has
  no timeout [S]. [D]: "If your client does not answer permission requests, tool execution can
  block."
- `session/cancel` under an open ask: the prompt replies `cancelled` at once; Cursor sends no
  `$/cancel_request` for the ask [M]. An `allow-once` sent 5 s later is ignored and the command
  does not run [M].
- "Question ended": for a turn end or process exit, as omp (`nobody`, `not-run`). For an
  answered ask, `rawOutput` on the final frame tells `ran` from `not-run` [M].

### Questions and plan approval (concern 20)

- Cursor's AskQuestion tool was **not** offered to the model in an ACP session, in `agent` or
  `plan` mode [M] (asked to use it, the model said it has no such tool, and listed its tools:
  Shell, Glob, Grep, Read, Write, StrReplace, Delete, EditNotebook, TodoWrite, WebSearch,
  WebFetch, GenerateImage, CreatePlan, Task, SwitchMode, CreateGoal, UpdateGoal, AwaitShell,
  ListMcpResources, FetchMcpResource, SendToCall, in `plan` mode).
- The code for it is there [S] (`ask-question-handler.ts`): a blocking request
  `cursor/ask_question {toolCallId, title, questions[{id, prompt, options[{id, label}],
  allowMultiple}]}`, answer `{outcome: {outcome: "answered", answers[{questionId,
  selectedOptionIds}]}}`, `skipped` or `cancelled`. If the client replies `-32601`, each
  single-choice question goes out as a `session/request_permission` with one `allow_once`
  option per choice and a "Skip" (`__ask_question_skip__`, `reject_once`). In a subagent,
  questions are refused ("not supported in ACP subagent mode").
- `CreatePlan` in `plan` mode [M]: a `tool_call` (`Create Plan`), a `plan` session update with
  the todos, then a blocking request `cursor/create_plan {toolCallId, name, overview, plan
  (markdown), todos[{id, content, status}], isProject, phases}`. The answer is
  `{outcome: {outcome: "accepted", planUri?}}`, `rejected` (with `reason`) or `cancelled`; a
  rejection reaches the model as "Error: `<reason>`" [M]. If the client replies `-32601`, Cursor
  writes a plan file and takes it as accepted [S]. So plan approval is a Question ask for hage,
  as omp's plan approval; a client that does not know the method gets an auto-accept.
- Other Cursor notifications [S][D]: `cursor/update_todos`, `cursor/task`,
  `cursor/generate_image`. hage can ignore them. Measured 2026-12-22 (#1022): `cursor/task` came
  as a request with an id. The subagent ran on with a `-32601` reply and with an empty result
  (hage's `ext_method` answers `{}`).

## 5. Standing text, commands, skills

- **Standing text**: `session/new` and `session/load` read only `cwd` and `mcpServers` (and
  `sessionId`) [S]. There is no system prompt or `_meta` field. Routes:
  - an `AGENTS.md` in the session cwd: measured, the model followed its rule [M];
  - the first prompt (the omp precedent "first prompt");
  - a `sessionStart` hook does **not** fire under ACP [M].
- **Slash commands** [M]: `available_commands_update` after `session/new` and after
  `session/load`. Here, 107 entries: `copy-request-id`, then every skill and command, each
  description ending in `(global)`, `(user skill)` or `(builtin skill)`; no `input` hints. The
  names match the skill folders `~/.claude/skills`, `~/.agents/skills` and
  `~/.cursor/skills-cursor` (built-in) (concern 26). A `/name args` prompt selects that
  command [S].
- **Subagents** [S] (`session-resources.ts`): with the `subagents` client capability, Cursor
  sends the non-standard updates `subagent_spawned {subagentSessionId, name, task}` and
  `subagent_state_update {subagentSessionId, state}` (`completed`, `failed`, `cancelled`,
  `disconnected`), with `_meta.cursor {toolCallId, agentId, model}`, and streams each
  subagent's own updates under its own session id. Measured 2026-12-22 (cursor-agent
  2026.12.15-99da7c2, #1022): with the `subagents` client capability, a background subagent sent
  no `subagent_spawned` update. It came as a `task` tool call (`rawOutput.isBackground: true`)
  and a `cursor/task` request. The turn ended while the subagent ran.
- **Background shells** [S] (`background-completion-drain.ts`): after a turn, the prompt stays
  open while a "watched" shell runs, with a `Watching: <reason>` tool card; a completion runs a
  follow-up inside the same `session/prompt`. So a background job does not start a turn that
  ACP does not show. Measured 2026-12-22 (cursor-agent 2026.12.15-99da7c2, #1022): a watched job
  kept the open `session/prompt` until it ended, with no `Watching` card and no update in
  between, and the follow-up came in that prompt. An unwatched job did not keep the prompt open,
  and no update came when it ended.

## 6. Models

- **Catalog** [M]: `session/new` and `session/load` reply `models.availableModels` (49 here). The
  ids are variant strings, for example `gpt-5.5[context=272k,reasoning=medium,fast=false]`;
  `auto-smart[optimize_for=balanced]` is the default "Auto". The ext method
  `cursor/list_available_models {}` returns, per model, `value`, `name` and its own
  `configOptions` [M].
- **Effort** [M]: a model parameter with `category: "thought_level"`. Its id differs by model:
  `reasoning`, `reasoning_effort`, `effort` (and `thinking` by source [S]). Values are model
  specific (for example `low`, `medium`, `high`, `xhigh`). Other parameters have
  `category: "model_config"` (`context`, `fast`, `optimize_for`).
- **Picker shapes** [M]:
  - default ("variants"): one `model` option whose values are the variant strings; effort can
    only change by picking another listed variant (one per model);
  - with `clientCapabilities._meta.parameterizedModelPicker: true`: `model` values are bare
    names (`gpt-5.6-sol`), and each parameter of the current model is its own option.
    hage needs this mode to set effort.
- **Change** [M]: `session/set_config_option {sessionId, configId, value}` replies with the
  new `configOptions`. A model change replaces the parameter options with the new model's.
  `session/set_model {modelId}` does the same for `model`. An unknown value: `-32602` "Invalid
  model value". No `config_option_update` comes; hage reads the reply.
- **Scope** [M][S]: the change is global (see Summary 1). Measured with a scratch config: after
  `model → gpt-5.6-sol`, `context → 1m`, a new process's `session/new` started on
  `gpt-5.6-sol` with `context 1m`, and the hooks of a later turn reported that model. Setting
  `context` to `1m` also set `maxMode: true` in `cli-config.json`.
- **Reported model**: the `configOptions` of each reply, and the `model` field of each hook
  payload [M].

## 7. Hooks in an ACP session

Measured with a hooks file that logs each event [M]:

| Event | `cursor-agent -p` | `cursor-agent acp` |
|---|---|---|
| `sessionStart`, `sessionEnd` | fired | not fired |
| `preToolUse`, `beforeShellExecution`, `afterShellExecution`, `postToolUse` | fired | fired |
| `beforeSubmitPrompt`, `stop`, `afterAgentResponse` | not fired | not fired |

- Under ACP the payload has `conversation_id` = `session_id` = the ACP session id, `model`, and
  `transcript_path: null` [M]. The hook runs with `--force` too [M].
- File locations [S] (`hooks-exec`, `paths`): enterprise
  `/Library/Application Support/Cursor/hooks.json` (macOS), user `$HOME/.cursor/hooks.json`
  (by the home folder, not `CURSOR_CONFIG_DIR`), project `<dir>/.cursor/hooks.json`, and the
  Claude files `~/.claude/settings.json`, `<dir>/.claude/settings.json`,
  `<dir>/.claude/settings.local.json`. Under ACP `<dir>` is `<data>/projects/<slug>` (the CLI's
  project folder for the cwd), not the cwd [S], and measured [M]: a hooks file in
  `<cwd>/.cursor/` did not fire under ACP and fired under `-p`; the same file in
  `<data>/projects/<slug>/.cursor/` fired under ACP.
- So hage's own Cursor hook (`hage hook install --agent cursor`, user level) will also see the
  tool calls of a session that hage drives over ACP. As for codex, the daemon must step aside on
  a hook ask for a session that has an ACP gate (`gated_over_acp`).

## 8. The Control rows of Part 2

| Row | cursor over ACP |
|---|---|
| Control surface | `cursor-agent acp`, one process per session (one process can hold many [S]) |
| Create, prompt, cancel, resume | yes: `session/new`, `session/prompt`, `session/cancel`, `session/load` (replay before the reply). No `session/resume` [M] |
| Prompt during a turn | cancels the running turn; no queue, no steer [M] |
| Modes | `--force` before `acp` = no asks; default = asks; `plan`/`ask` by `session/set_mode`. `--auto-review`, `--sandbox`, `--mode` have no effect [M] |
| Resume linger | 2.5 s (#1048): load in a new process right after a `SIGKILL` works [M] |
| `has_conversation` | first prompt (`store.db`); load before it fails "not found" [M] |
| Fork | none (`-32601`) [M] |
| Slash commands | `available_commands_update` after new and load: skills and commands, no input hints [M] |
| Agent-started turns | none outside a prompt: background completions run inside the open prompt [S] |
| Agent stream after a resume | replay before the load reply; after it only `available_commands_update` [M] |
| Live tool-call status | `pending` then `in_progress` at tool start; `completed` at end; none after a cancel [M] |
| Output held back on stdout | none: JSON only on stdout [M] |
| Extra context at start | none over ACP; `AGENTS.md` in cwd works; first prompt [M][S] |
| `session_env` | `CURSOR_CONVERSATION_ID` = the ACP session id; the process env passes through [M] |
| Standing text | no field; `sessionStart` hook does not fire under ACP [M] |
| Model catalog | `session/new` reply or `cursor/list_available_models`; effort = the `thought_level` option [M] |
| Model change | `set_config_option`, global and written to `cli-config.json` [M] |
| Question tool | none offered; `cursor/create_plan` is a blocking plan approval [M] |
| Hooks in ACP | tool hooks only; project file under `<data>/projects/<slug>/.cursor/` [M] |

## Decisions for Max

1. **Model and effort on a driven Cursor session.** A change over ACP changes the user's global
   Cursor model (`cli-config.json`) and every open session in that process. Options:
   - (a) hage runs `cursor-agent acp` with its own `CURSOR_CONFIG_DIR` (for example under
     `~/.hage/`). Model changes, `allow-always` entries and ACP sessions stay in hage's folder;
     sign-in still works. Cost: the user's Cursor settings and allowlist in
     `~/.cursor/cli-config.json` do not apply unless hage copies them.
   - (b) the live config folder, and hage accepts that a model change in hage is the user's new
     default. One process per session keeps sessions apart only while they run.
   - (c) the live config folder, and no model or effort change on Cursor sessions.
2. **`allow-always`.** Leave it out of hage's options (hage's own standing grant covers it), or
   pass it through and let Cursor write the user's allowlist.

## For #781 / #783

For the column (#781):

- ACP sessions: `<config>/acp-sessions/<id>/meta.json` (`schemaVersion`, `cwd`, `title`) and
  `store.db` (SQLite, tables `blobs` and `meta`, the same layout as a CLI chat's `store.db`).
  No `agent-transcripts/*.jsonl` is written for an ACP session [M].
- CLI chats: `<config>/chats/<md5(abs cwd)>/<id>/store.db` and `meta.json`; transcript
  `<data>/projects/<slug>/agent-transcripts/<id>/<id>.jsonl` [M].
- `cursor-agent --resume <id>` with an id it does not know starts a new chat with that id, with
  no error [M].
- Folder overrides: `CURSOR_CONFIG_DIR`, `XDG_CONFIG_HOME/cursor`, `CURSOR_DATA_DIR`. Sign-in is
  tied to `HOME`, not to these [M].
- The global model lives in `cli-config.json` (`selectedModel {modelId, parameters}`, `model`,
  `modelParameters`); each store keeps `lastUsedModel` [S].
- The shell tool has `CURSOR_CONVERSATION_ID` and `CURSOR_AGENT=1` [M].

For the hooks (#783):

- Under ACP only the four tool hooks fire; under `-p` `sessionStart` and `sessionEnd` fire too.
  `beforeSubmitPrompt`, `stop` and `afterAgentResponse` fired in neither (this one-turn test) [M].
- Under ACP the "project" hooks file is `<data>/projects/<slug>/.cursor/hooks.json` [M][S].
- The user hooks file is `$HOME/.cursor/hooks.json`, independent of `CURSOR_CONFIG_DIR` [S].
  Cursor also loads hooks from the Claude settings files [S].
- Hook payload keys under ACP for `beforeShellExecution`: `command`, `conversation_id`,
  `cursor_version`, `cwd`, `generation_id`, `hook_event_name`, `model`, `sandbox`,
  `session_id`, `tool_use_id`, `transcript_path` (null), `user_email`, `workspace_roots` [M].
  The hook process env has `CURSOR_PROJECT_DIR`, `CURSOR_VERSION`, `CURSOR_USER_EMAIL` and no
  session id variable [M].

## Not measured

- Foreground subagent frames (`subagent_spawned`, `subagent_state_update`).
- A fork made by copying `acp-sessions/<id>/` under a new id.
- Many sessions in one process; a model change seen by a second open session.
- Web fetch, web search, MCP and delete asks (source only).
- `--force` when a team admin turns Run Everything off.
- The user's live allowlist under ACP.
- Linux (concern 10): paths come from the same code, `XDG_CONFIG_HOME` is read.

## Probes

The script is `acp.py` in the scratch folder `~/Data/hage-notes/cursor-support/scratch/acp/`
(not in the repo). It starts `cursor-agent [flags] acp` with `CURSOR_CONFIG_DIR` and
`CURSOR_DATA_DIR` set to scratch folders, speaks JSON-RPC over stdio, answers agent requests
by a per-probe policy, and logs every frame with a time. Each run was under `timeout`.

| Probe | What |
|---|---|
| `init` | `initialize`, `session/new`, `session/list`, `session/resume`, `session/fork`, `set_model`, `cursor/list_available_models` |
| `turn`, `load` | one turn; load in a new process (also: no-turn id, CLI chat id, other cwd) |
| `cancel`, `during` | cancel during `sleep 25`; a second prompt during a turn |
| `perm allow`, `perm reject`, `perm hold60 cancel` | the ask, its answers, a held ask, cancel, a late answer |
| `ask_scope` | write and read outside the cwd |
| `mode <flags>`, `setmode plan\|ask` | root flags; `session/set_mode` |
| `question`, `plan` | AskQuestion in `agent` and `plan` mode; `CreatePlan` |
| `model`, `model param` | model and effort change, both picker shapes; config diff |
| `hooks` | a hooks file that logs each event; cwd and data-folder locations |
| `rules`, `env`, `eof` | `AGENTS.md`; shell env; exit on stdin EOF |

## 9. Measured for the build (#808)

Measured 2026-11-30 on `cursor-agent 2026.11.22-e9042b2`, scratch config folders, small turns.

- **`--list-models`** [M]: a heading, then `<id> - <label>` lines (274 here; `auto - Auto (default)`
  is the default). Efforts are not in it. Flat ids (`gpt-5.6-sol-high`) are accepted at `--model`.
- **A refused `--model`** [M]: `gpt-5.6-sol-high[reasoning=high]` (a base id in the list, a
  parameter cursor refuses) was answered to `initialize` in 0.34 s; `session/new` then failed
  "Connection closed", and stderr said `Cannot use this model: <id>. Available models: ...`, exit 1.
  So the earlier note "never answers JSON-RPC" holds for some ids only. hage checks the base id
  against the list before the spawn, and reports stderr from a refused `initialize` or session.
- **Plan approval** [M]: in plan mode, `cursor/create_plan` reached hage's wire (below the SDK's
  routing). `accepted` ended the turn `end_turn`; `rejected` reached the model, which said the plan
  was not approved and asked what to change.
- **Standing text** [M]: the text prepended to the first prompt reached the model (it followed the
  instruction in the reply).
- **Live model change** [M]: `set_config_option` with `model` `auto` was refused "Invalid params";
  the value must be one the session's own picker offers (its `session/new` reply), not a flat list id. The user's `~/.cursor/cli-config.json` kept its mtime through these runs.

## 10. A turn at the team usage limit (#1049)

Measured 2026-12-23 03:51-03:53 UTC on `cursor-agent 2026.12.15-99da7c2`, scratch `HOME`, prompt
`Reply OK.`, while the team account was at its usage limit (the TUI said "Your team has reached
its usage limit ... return on 1/1/2027 when your usage resets", `spendLimitHit: true`).

- **No `--model`** [M]: `session/new` reported `currentModelId`
  `auto-smart[optimize_for=balanced]` ("Auto Balance"). The turn sent these frames, then nothing:

  ```json
  {"sessionUpdate": "session_info_update", "title": "Simple Chat Acknowledgment"}
  {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "\n\nUpgrade your plan to continue"}}
  {"jsonrpc": "2.0", "id": 3, "result": {"stopReason": "end_turn"}}
  ```

  So over ACP the team usage limit has the plan-refusal form. No frame and no stderr line has the
  usage-limit text or `spendLimitHit`. hage's `PLAN_REFUSAL` match fails the prompt with
  `Upgrade your plan to continue` (the real-agent test
  `test_a_driven_cursor_chat_with_no_model_shows_a_plan_refusal_as_an_error` passed on this
  account, same date).
- **`--model composer-2.5`** [M]: not limited; the turn answered `OK.` with `end_turn`.
- The `USAGE_LIMIT_REPLY` match stays: it is the print-mode text, and no ACP turn has sent it yet.

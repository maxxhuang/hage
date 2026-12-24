# `opencode acp` as a session control path

> Research for ticket [#992](https://github.com/maxxhuang/hage/issues/992), part of map
> [#990](https://github.com/maxxhuang/hage/issues/990). Measured on macOS 27.2.1 (Darwin arm64) on
> 2026-12-21 (Asia/Taipei) against `opencode v2.6.6` (`~/.opencode/bin/opencode`, the official
> installer). It fills the Control and Approval rows of the opencode column of Part 2 in
> `docs/agents/adding-a-coding-agent.md`. The ACP code was read in the v2.6.6 source tree
> (tag `v2.6.6`, commit `bd15a6c`).

Each fact has a tag:

- **[M]** measured here on 2026-12-21, `opencode v2.6.6`, with real small turns. The probe
  scripts are described in "Probes" at the end.
- **[S]** read from the v2.6.6 source: `packages/cli/src/acp/*.ts` (named below by file),
  `packages/cli/src/commands/handlers/acp.ts`, `packages/cli/src/services/standalone.ts` and
  `packages/core/src/`. The ACP SDK is `@agentclientprotocol/sdk`.
- **[M, observed, not logged]** seen here on 2026-12-21 (in `ps` output or in a probe's printed
  output), but no saved log in the evidence folder holds it.
- **[M, config not logged]** measured here, but the `OPENCODE_CONFIG_CONTENT` value (`CFG`) of the
  run was set on the command line and not saved. The probe frames are in the logs; the scratch
  user and project config files are in the evidence folder (`homes/r3/config/opencode/opencode.json`,
  `projects/q5/opencode.json`).
- No fact here comes from OpenCode's docs alone.

Every probe ran with `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME` set
to scratch folders, in scratch project folders. No probe connected to the user's shared OpenCode
service. `HOME` was the real home (see "Side effects").

## Summary

**Verdict: yes. `opencode acp` is good enough as the control path for sessions hage creates,
with the omp and Cursor precedent, and it does more than both** (resume, fork, close, delete,
steer, a withdrawn ask, form questions). It is a standard ACP agent (protocol 1, SDK
`@agentclientprotocol/sdk`) on stdio, newline-delimited JSON-RPC 2.0. Each `opencode acp` runs
its own private server and writes the **same store** the TUI and the desktop app read. Four
facts need a decision or a guard before the build.

Facts that change or sharpen the plan:

1. **OpenCode's default is "no asks"** [M]. The `build` agent's rules are `* * allow` (only `.env`
   reads ask). A read, shell, write, edit, writes and reads outside the cwd, and `webfetch` all
   ran with no `session/request_permission`. hage's gated mode must force asks; nothing in the
   ACP handshake or flags does it.
2. **Only a config policy forces asks reliably** [M, config not logged]. `OPENCODE_CONFIG_CONTENT` loads above user
   and project config, but its top-level `permissions` land **before** a user's agent-level rule
   (a user `agents.build` `shell allow` still pre-allowed `shell`). Its `agents.<id>.permissions`
   land last, but a **saved "Always allow" row** in the store still settles the ask silently.
   The content policy `{"policies": [{"action": "experimental.tool.auto", "resource": "*",
   "effect": "deny"}]}` made every tool ask over all of these, and removed `always` from the
   options. It is `experimental.`.
3. **"Always allow" writes the user's store** [M]: a `permission` row per project (`shell`,
   `touch *`). Under the live data folder it pre-allows that project for every later session of
   the TUI, the desktop app and hage. hage leaves `always` out, or keeps its own grant.
4. **A crash mid-turn leaves the session for the user's service to resume** [M]. stdin EOF or
   `SIGKILL` during a turn kills every process within 3 s [M, observed, not logged], but leaves the store row busy
   (`time_busy`, `time_suspended`). A `serve --service` boot on that store took both such
   sessions within 5 s, added "The server restarted while you were working. Continue…", and ran
   model turns and a tool with no client attached. On the live store, that service is the desktop
   app's. A clean stop (`session/cancel` or `session/close`, then wait) avoids it, and so does a
   `session/load` plus a prompt right after a crash (it clears the mark).
5. **A second prompt during a turn is refused** [M] ("Session already has an active ACP prompt"),
   not a cancel as in omp and Cursor. `_session/steering` injects text into the running turn
   (`injected`), and answers `promptRequired` when idle. hage queues or steers.
6. **A model change writes no config file, but moves the user's default** [M][S]. The change is
   per session (`session_v2.model`, a `model-switched` message). With no configured `model`, a
   new session's default is the model of the most recently updated top-level session in the store,
   across all projects, the TUI's and desktop's included [S] (`core/src/model.ts:362-380`). One
   measured case does not fit this rule (§7), and the cause is not known.
7. **`reject` ends the turn** [M]: the tool fails ("The user declined this tool call") and the
   prompt replies `cancelled`. A `decline` of a question does the same.
8. **`session/cancel` withdraws an open ask** with `$/cancel_request` [M] (Cursor does not), and
   the cancelled tool call gets a final `failed` update.
9. **The ACP session is in the shared store at once, both ways** [M]. `opencode session list`
   shows it during its first turn; ACP loads a session the CLI made, and `opencode run -s` goes on
   with a session ACP made. But a TUI on its own server does not follow another server's writes:
   it showed "Running command…" about 5 s after the ACP turn ended.
10. **Questions are form elicitation** [M]: `elicitation/create {mode: "form", toolCallId,
    requestedSchema}` with one `oneOf` property per question and a `<key>_custom` free-text
    property. A client without `elicitation.form` gets the tool failed with a message, and the
    turn goes on.
11. **Standing text has an invisible route** [M]: an `instructions` file in
    `OPENCODE_CONFIG_CONTENT` reached the model and is not stored in the transcript. An
    `AGENTS.md` in the cwd and a `resource` content block also work; the block is stored inside
    the user message text.
12. **The `claude-agent` provider has side effects on Claude Code** [M]: it runs `claude` as a
    grandchild of the server, writes Claude Code transcripts under `~/.claude/projects/<cwd
    slug>/`, and its model said "denied" after tools that ran. The free `opencode/*` models hit
    "Free usage limit reached" (429).

| Need | `opencode acp` | Tag |
|---|---|---|
| Create, prompt, cancel | `session/new`, `session/prompt`, `session/cancel` | [M] |
| Resume | `session/load` (replay before the reply) or `session/resume` (no replay) | [M] |
| Fork | `session/fork`, a new id, `fork_session_id` set | [M] |
| Close, delete | `session/close` (detaches; cancels a running turn), `session/delete` | [M] |
| Prompt during a turn | refused; `_session/steering` injects | [M] |
| Gate | `session/request_permission` (`once`, `always`, `reject`), only when config forces asks | [M] |
| Questions | `elicitation/create`, form mode | [M] |
| Model, effort, mode | `set_config_option` (`model`, `effort`), `set_mode`; per session, no config write | [M] |
| Standing text | content-config `instructions`, `AGENTS.md`, a `resource` block | [M] |
| Store | the same `opencode.db` the TUI and desktop read | [M] |

## 1. Process and handshake

- Start: `opencode acp` [M]. The command takes one flag, `--login` (run `auth login` instead)
  [M] (`opencode acp --help`). The root flag `--auto` (`--yolo`,
  `--dangerously-skip-permissions`) is read only by the TUI and `run` [S]
  (`commands/handlers/default.ts`, `run.ts`); `acp` has no approval flag.
- **A private server per ACP process** [M][S]. `opencode acp` sets `OPENCODE_CLIENT=acp` and spawns
  `opencode serve --stdio --port 0` as its child, with a random password in `OPENCODE_PASSWORD`
  (`services/standalone.ts`, `commands/handlers/acp.ts`). Process tree [M, observed, not
  logged]:

  ```
  <pid>  opencode acp
  <pid>    opencode serve --stdio --port 0
  <pid>      claude --output-format stream-json --verbose --input-format stream-json
             --thinking=adaptive --thinking-display=summarized --model=haiku
             --allowedTools=mcp__opencode__* --tools= --setting-sources=
             --strict-mcp-config --permission-mode=dontAsk --include-partial-messages
             --session-id=<uuid> …
  ```

  The probe cut each `ps` line at 200 characters. The rest of the argv is from the column research
  (#991), which logged it in full. `--permission-mode=dontAsk` explains the "denied" text of the
  model (§4). The `claude` grandchild is the `claude-agent` model provider (below). It is not a Claude Code
  session for hage (concern 18). It starts about 8 s after the first `session/new` (a catalog
  probe), and again for a turn.
- It never joins the user's shared service [M]: no `service.json` was written in the scratch
  home, and the live service kept its PID through every run.
- `initialize` replies in 0.2 to 0.7 s [M]:

  ```json
  {"protocolVersion": 1,
   "agentCapabilities": {"loadSession": true, "mcpCapabilities": {"http": true, "sse": false},
     "promptCapabilities": {"embeddedContext": true, "image": true},
     "sessionCapabilities": {"additionalDirectories": {}, "close": {}, "delete": {}, "fork": {},
                             "list": {}, "resume": {}},
     "_meta": {"opencode/child-session-updates": true}},
   "authMethods": [{"description": "Run `opencode auth login` in the terminal",
                    "name": "Login with opencode", "id": "opencode-login"}],
   "_meta": {"steering": {"supported": true}},
   "agentInfo": {"name": "OpenCode", "version": "2.6.6"}}
  ```

  `agentInfo.version` gives the version for `tested.json` and the doctor (concern 9).
  `authenticate` with `opencode-login` only replies `{}` [S] (`service.ts`); it signs nothing in.
- **Sign-in in a scratch home** [M]:
  - The free `opencode/*` models (Big Pickle and nine "Free" models) are offered with no
    sign-in. A turn on `opencode/big-pickle` failed at once: JSON-RPC error `-32603`
    "Free usage limit reached. Connect a provider or subscribe to OpenCode Go to keep going, or
    switch models." with `data: {errorName: "provider.free-limit", status: 429,
    retryAfterMs: 4171000}`. This is a quota error (reported to Max). The session store then has
    an `idle` message with `outcome: failed`.
  - The `claude-agent` provider works in a scratch home with no copied secret:
    `opencode auth login claude-agent --method claude-login --standalone` prints "Connected to
    Claude Agent". The method is of type `external` [S]
    (`plugin/provider/claude-agent/integration.ts`): OpenCode stores a connection and runs the
    local `claude` binary, which uses Claude Code's own sign-in under the real `HOME`. The
    integration id `opencode.provider.claude-agent` is refused ("Integration not found").
  - After the connection, the `claude-agent/*` models (13: `haiku`, `sonnet`, `opus`, `fable` and
    dated ids) come **about 8 s after `session/new`** as a `config_option_update`, not in the
    `session/new` reply of a cold process. The catalog is then saved, and the next process lists
    them in its `session/new` reply. The same update also changed the current model from
    `opencode/big-pickle` to `opencode/deepseek-v4.1-flash-free`. So hage sets the model
    explicitly after `session/new`, and keeps reading `config_option_update`.
- Timing [M]: `session/new` 0.4 to 1.3 s; `set_config_option` 0.01 to 0.02 s; a one-word turn on
  `claude-agent/haiku`: first `agent_message_chunk` 2.5 s, reply 6.9 s.
- Exit on stdin EOF when idle [M]: the ACP process exits rc 0 within 10 ms (33 of 33 runs). The
  private server and the `claude` child are gone 1 s later [M, observed, not logged]. stdout carried JSON only (0 other
  lines) and stderr was empty in all 33 runs.

## 2. Sessions

### Create

`session/new {cwd, mcpServers, additionalDirectories?}` [M] returns `sessionId`
(`ses_<hex><base62>`) and `configOptions`: `model` (select; 23 values here), `effort` (only when
the model has variants) and `mode` (`build`, `plan`). No `modes` or `models` field. About 20 ms
later an `available_commands_update` comes (§6). `mcpServers` takes stdio and HTTP servers; SSE
is refused [S] (`service.ts`).

The session row is in the store at once [M], before any prompt: `session_v2` with the cwd as
`directory`, and a `project` row per folder. `session/load` of a session that was never prompted
works (empty replay) [M]. So `has_conversation` is "at `session/new`", with one caveat:
`session/close` of a session that has no message removes it [M][S] (a model switch counts as a
message: a closed session with a `model-switched` message stayed).

### Load, resume

- `session/load {sessionId, cwd, mcpServers}` [M]: the replay comes **before** the reply
  (`user_message_chunk`, `agent_message_chunk`, and the tool calls, also an unfinished one: a
  `tool_call` and a `tool_call_update`), 0.3 to 0.5 s. The reply has `configOptions` only. After
  it, only `available_commands_update` came (5 s watched). The model remembered the earlier turn.
- `session/resume {sessionId, cwd, mcpServers}` [M]: no replay, 0.3 s; only
  `available_commands_update`; the model remembered.
- Errors [M]: an unknown id `-32602` "Invalid params: session not found: `<id>`"; a malformed id
  `-32602` "Invalid session ID"; a session of another folder `-32602` "session `<id>` does not
  belong to cwd: `<cwd>`" with `data.directory`. A worktree of the same project passes [S]
  (`getSession` in `service.ts`).
- **Resume linger: 0 s** [M]. A load in a new process 0.28 s after a `SIGKILL` of the old one
  worked, replayed the cut-off tool call, and the next prompt ran and cleared the busy mark.
- After `session/close`, a prompt fails `-32602` "session not found" until a new load or resume
  [M].
- `session/list {cwd?, cursor?}` [M]: `{sessionId, cwd, title, updatedAt}`, newest first, 100 a
  page with `nextCursor`. An untitled session gets "New session - `<ISO time>`". It lists every
  session of the store, those of the CLI and the TUI too; a subagent child carries
  `_meta` with its `parentID` [S].

### Sessions made elsewhere

The store is one file for every client, so:

- `opencode session list --standalone` listed the ACP session during its first turn [M,
  observed, not logged];
- ACP `session/load` of a session that `opencode run --standalone` made worked, and the model
  answered from it [M] (`logs2/run-cli.jsonl` made the session, `logs2/cross-003358.jsonl` loaded
  it);
- `opencode run --standalone -s <acp id>` went on with a session ACP made, and the model
  answered from it [M, observed, not logged];
- a TUI (`opencode --standalone -s <id>`, its own server) opened an ACP session during a turn and
  showed the prompt and "Running command…", but it did not follow: about 5 s after the ACP turn
  ended it still showed "Running command…" and no reply [M] (`logs2/tui-after.txt`). Each server sends events only for its own
  writes. The desktop app's service will not show a hage-driven turn live either (not measured
  on the live service).

### Fork

`session/fork {sessionId, cwd, mcpServers}` [M]: 0.04 s, a new `sessionId`, then
`session_info_update` and `available_commands_update`. The store row has
`fork_session_id = <source>` and `fork_boundary {"type": "through", "messageID": "<id>"}`;
`parent_id` stays empty (that column is for subagents). The fork answered from the parent's
history. The same folder check applies.

### Close, delete

- `session/close` replies `{}` [M]. During a turn it cancels it (the prompt replies `cancelled`,
  the command ends, `idle` `interrupted`). An idle close also interrupts server work that
  outlives a turn [S] (`turn.close`).
- `session/delete` replies `{}` and removes the row [M]; an unknown id also replies `{}`.

## 3. Turns

- `session/prompt {sessionId, prompt: [ContentBlock]}`. The reply is `{stopReason, usage}`:
  `end_turn` or `cancelled` [M], with `usage: {inputTokens, outputTokens, totalTokens,
  thoughtTokens, cachedReadTokens, cachedWriteTokens}` [M]. A `usage_update {used, size, cost}`
  comes just before the reply [M]. After the first prompt, a `session_info_update` brings the
  automatic `title` (1 to 3 s) [M].
- A failed provider call is a JSON-RPC error on the prompt, not a turn end:
  `-32603` with `data.errorName` (`provider.free-limit`, `status: 429`) [M]. hage maps it to a
  plan or usage-limit reply (concern 1).
- The store has the turn at once [M]: `session_v2.time_busy` is set when the prompt starts,
  `time_idle` and `idle_outcome` (`succeeded`, `failed`, `interrupted`) when it ends. Messages:
  `user`, `assistant`, then `idle {outcome}`; a model change before the prompt adds a
  `model-switched` message.

### Prompt during a turn

- A second `session/prompt` while one runs is **refused at once**: `-32603` "Session already has
  an active ACP prompt: `<id>`" [M][S] (`acp/turn.ts`). The running turn goes on. (Cursor and omp
  cancel the running turn.) So hage queues, or steers.
- **Steer**: `_session/steering {sessionId, prompt: [ContentBlock]}` [M][S]. During a turn it
  replies `{"outcome": "injected"}` in 6 ms; the text is stored as a `user` message after the
  current step, and the model answered it in the same `session/prompt` (its reply had the
  steered word). No `user_message_chunk` echo came. While idle it replies
  `{"outcome": "promptRequired", "reason": "noRunningTurn"}` and starts no turn [M].
  `initialize` advertises it as `_meta.steering.supported` [M].

### Cancel

`session/cancel` during `sleep 25; echo done > marker` [M]:

- the prompt replies `{stopReason: "cancelled"}` in 13 to 26 ms;
- the shell (`/bin/zsh +o nomatch -c ...` under `opencode-pty daemon`) and `sleep` are gone
  within 1 s, and the marker never came [M, observed, not logged];
- the tool call gets a final `tool_call_update` `failed` (Cursor sends none);
- the store: `idle` with `outcome: interrupted`.

Background shells and subagents outlive a cancelled turn, and their asks still reach the
client [S] (`handoff` in `acp/turn.ts`). Not measured.

### Live tool-call status

[M] `tool_call` `pending` (empty `rawInput`), then `tool_call_update` `in_progress` with
`title`, `rawInput` and `locations` in the same ms, at tool start; then `completed` with
`content` and `rawOutput.metadata` (shell: `exit`, `status`; edit: `files` with a patch and a
`diff` content block). `failed` after a reject or a cancel. Kinds: `read`, `execute`, `edit`,
`fetch`. Tool call ids are the provider's (`toolu_<id>` for `claude-agent`).

## 4. The gate (approvals)

### Defaults: no gate

With no OpenCode config, the `build` agent's rules are `* * allow`, then `read *.env` ask,
`read *.env.*` ask, `read *.env.example` allow, `question * allow`, `browser * deny`,
`skill browser deny` [M] (`opencode debug agents --standalone`). Measured in a turn [M]: a read in
the cwd, a shell `touch`, a write, an edit, a write and a read **outside** the cwd, and a
`webfetch` all ran with **no** `session/request_permission`. So OpenCode's default is hage's
"no asks" mode, and hage must force asks for a gated mode.

### How to force "ask"

Config layers, measured with `opencode debug agents --standalone` [M, config not logged: the
`debug agents` output was not saved either] and read in
`core/src/config.ts` [S]: `OPENCODE_CONFIG_CONTENT` loads **above** the user and project config
(only managed settings load later). Rules are last-match-wins
(`permission/policy.ts`, `matchLast`) [S]. But each agent's list is built in this order [M,
config not logged]:

1. the agent's built-in rules;
2. top-level `permissions` of every layer (user, project, content);
3. `agents.<id>.permissions` of every layer (user, project, content);
4. plugin rules (`browser`, `skill browser` deny).

So:

| Content config | User config `agents.build.permissions: shell allow` | Result for `shell` |
|---|---|---|
| `{"permissions": [{"action":"*","resource":"*","effect":"ask"}]}` | yes | **allow** (the user's agent rule comes later) |
| `{"agents": {"build": {"permissions": [{"action":"*","resource":"*","effect":"ask"}]}}}` | yes | ask (also over a project `opencode.json` agent rule) |

A per-agent content rule covers only the agents it names: `build`, `plan` and the subagents
`general` and `explore` each need it [M, config not logged].

**A saved "always" settles an ask silently** [M, config not logged][S]. `Always allow` writes a row to the store's
`permission` table, keyed by project: `project_id, action "shell", resource "touch *"` for
`touch g-always.txt` [M]. Saved rows are a fallback layer that settles any "ask" (`fallback` in
`permission/policy.ts`) [S]. Measured: with the agent-level content rule `* ask`, a later
`touch g-saved.txt` in the same project ran with **no** ask [M]. In the user's live store, every
"Always allow" the user gave in the TUI or the desktop app for that project would pre-allow
hage's gated session.

**Policies beat both** [M, config not logged][S] (`core/src/managed-policy.ts`). A `policies` statement in any config
layer, the content layer included, is read:

| Content config | Effect, measured |
|---|---|
| `{"policies": [{"action": "experimental.permission.save", "resource": "*", "effect": "deny"}]}` with the agent rule `* ask` | saved rows are not used (the `touch *` row did not settle the ask); the options lose `always` (`once`, `reject`) |
| `{"policies": [{"action": "experimental.tool.auto", "resource": "*", "effect": "deny"}]}` alone | every tool asks, over the default `* allow`, the user's rules and the saved rows; options `once`, `reject` |

The policy resource is `<action>:<resource>` (for example `shell:*`), so a narrower pattern can
gate only some tools [S]. The `experimental.` prefix says it can change in a later release.

### What asks, under `experimental.tool.auto` deny or the agent rule `* ask`

Measured [M, config not logged]: shell (`kind: execute`) and write (`kind: edit`, title the
absolute path). From
source [S] (`permission.ts`, `tool/plugin/*`): a tool asks under its action name (`read`, `edit`,
`write`, `patch`, `shell`, `webfetch`, `websearch`, `grep`, `glob`, `external_directory`,
`subagent`). Under the policy, `question` asks too; the agent rule `* ask` puts it behind an ask
as well, because it comes after the agents' `question * allow`. Not measured for `question`.

### Requests and answers

- The request [M]:

  ```json
  {"sessionId": "<id>",
   "toolCall": {"toolCallId": "toolu_<id>", "name": "shell", "title": "touch g-once.txt",
                "kind": "execute", "status": "pending",
                "locations": [{"path": "<cwd>"}],
                "rawInput": {"command": "touch g-once.txt", "cwd": "<cwd>"}},
   "options": [{"optionId": "once", "kind": "allow_once", "name": "Allow once"},
               {"optionId": "always", "kind": "allow_always", "name": "Always allow"},
               {"optionId": "reject", "kind": "reject_once", "name": "Reject"}]}
  ```

  `always` is left out when the request has nothing to save [S] (`acp/permission.ts`), and under
  the two policies above [M]. An edit ask carries `diff` content blocks [S]. A subagent's ask has
  the child session in `_meta` and a prefixed title [S] (`acp/child.ts`).
- The `tool_call` is `pending` and then `in_progress` before the ask comes (the same ms) [M], as
  omp and Cursor: hage shows `pending` while an ask is open.
- `once`: the call runs, `completed` with `rawOutput.metadata.exit` [M].
- `reject`: the call ends `failed`, content "The user declined this tool call", and **the whole
  turn ends**: the prompt replies `stopReason: "cancelled"` with no model text after it [M]. (Cursor
  goes on with the turn.)
- `{"outcome": "cancelled"}`, an unknown option id or an error reply: taken as `reject` [S]
  (`acp/permission.ts`).
- `always`: the call runs and the `permission` row is written (above) [M].
- No answer: OpenCode waits. An ask held 60 s stayed open with no event, and the session stayed
  busy in the store (`time_busy` set, `time_idle` empty) [M]. No timeout in source [S].
- `session/cancel` under an open ask [M]: the prompt replies `cancelled` in 12 to 23 ms, and
  OpenCode **withdraws the ask** with `$/cancel_request` (Cursor sends none); the tool call ends
  `failed` "The user declined this tool call". A `once` sent 2 s later is ignored; the command did
  not run.
- Asks are answered one at a time, in order (`queueAsk` in `acp/turn.ts`) [S].
- "Question ended": `$/cancel_request` names the withdrawn ask; a turn end or process exit ends
  the rest (omp precedent).

### A provider artifact: `claude-agent` says "denied"

With the `claude-agent` provider, the model said after **every** tool call that the call was
"denied because the session is in 'don't ask' permission mode", while OpenCode ran the call and
sent `completed` with its output (the files were on disk) [M], with and without an ask. The
provider runs `claude` with `--tools=`, OpenCode's tools as `mcp__opencode__*` and
`--permission-mode=dontAsk` (§1). That mode makes Claude Code report each `mcp__opencode__*` call
as denied, while OpenCode runs it. So for a
`claude-agent` session, the model's words about a tool are not evidence of what ran; the tool
call frames are. Other providers were not measured (the free tier was over its limit).
## 5. What is left running (concern 43)

The process tree of a driven session: `opencode acp` → `opencode serve --stdio --port 0` →
the provider's `claude` process and an `opencode-pty daemon` (the shell tool's PTY host, in
`$XDG_CACHE_HOME/opencode/bin/opencode-pty/`) → `zsh -c <command>` → the command [M, observed,
not logged].

| Event | Processes | Store row |
|---|---|---|
| `session/cancel` | the command ends within 1 s; the rest stays for the next prompt | `idle`, `interrupted` |
| `session/close` during a turn | replies `{}`; the prompt replies `cancelled`; the command ends | `idle`, `interrupted` |
| stdin EOF, idle | all gone 1 s after the ACP process exits (rc 0) | unchanged |
| stdin EOF during a turn | all gone within 2 s; the command never finishes | **left busy**: `time_busy` and `time_suspended` set, no `time_idle` |
| `SIGKILL` of `opencode acp` during a turn | the server, `claude` and the command gone within 3 s (the server's stdin is its lease) | **left busy**, as above |

All measured. The replies, exit codes and store rows are [M]; the process times ("within 1 s",
"1 s after", "within 2 s", "within 3 s") are [M, observed, not logged]. The server treats EOF on its stdin pipe as the end of its lease, so it dies
with the ACP process even on `SIGKILL` [S] (`services/standalone.ts`).

**A shared service resumes what a driven session left busy** [M]. After the EOF and the `SIGKILL`
runs above, `opencode serve --service --port 0` was started on the same (scratch) store. Within
5 s it took both busy sessions: it added a `synthetic` message "The server restarted while you were
working. Continue from where you left off without repeating completed work." (`notice: restart`)
and ran new model turns with **no client attached**; one of them ran a `glob` tool. Both ended
`succeeded`. In the user's real store, that service is the desktop app's. So a hage-driven session
that dies mid-turn (daemon crash, kill, power loss) can go on later in the user's service, unseen
and under the default allow-all rules. hage should end a turn (`session/cancel` or `session/close`
and wait for the prompt reply) before it closes stdin or kills.

## 6. Standing text, commands, skills

- **Standing text** [M], each checked with a code word the model could only learn from it:

  | Route | Reached the model | In the transcript |
  |---|---|---|
  | `OPENCODE_CONFIG_CONTENT={"instructions": ["<abs path of a .md>"]}` | yes | no |
  | `AGENTS.md` in the session cwd | yes | no |
  | a `resource` block before the text in `session/prompt` | yes | yes, inside the user message: `[/hage/standing.md]\n<text>\n<prompt>` |

  `session/new` and `session/load` read no system-prompt or `_meta` field [S] (`service.ts`).
  The content config is per process, so the `instructions` route covers create and resume alike
  (each turn builds the system prompt). The service also reads `~/.claude/CLAUDE.md` [S]
  (knowledge page; not measured here).
- **Slash commands** [M]: `available_commands_update` after `session/new`, `load`, `resume` and
  `fork`. Here 91 entries: the built-ins `init`, `review`, `goal`, `automation`, `compact`, then
  OpenCode's own skills (`opencode`, `report`, `browser`), then the skills in `~/.claude/skills`
  and `~/.agents/skills` (by the real `HOME`, not the XDG folders). No `input` hints. A prompt that
  starts with `/name` runs that command [S] (`acp/prompt.ts`, `turn.ts`).
- **Goal**: a session's goal changes come as `session_info_update` with `_meta["opencode/goal"]`
  [S]. Not measured.
- **Subagents** [S] (`acp/child.ts`): with `_meta["opencode/child-session-updates"]` in the
  client capabilities, child-session updates come as an ext notification, and a child's asks carry
  the child in `_meta`. Not measured.

## 7. Models and modes

- **Catalog** [M]: the `model` config option. Values are `provider/model`
  (`claude-agent/haiku`, `opencode/big-pickle`); names are `<Provider> / <Model>`. The catalog
  can grow after `session/new` (a `config_option_update`, §1).
- **Effort** [M]: the `effort` option (`category: "thought_level"`), per model:
  `claude-agent/haiku` `low`, `high`, `max`, `default`; `claude-agent/sonnet` `low`, `medium`,
  `high`, `xhigh`, `max`, `default`. A model value can carry the variant: `claude-agent/haiku/low`
  set model and effort at once [M].
- **Change** [M]: `session/set_config_option {sessionId, configId, value}` replies with the new
  `configOptions` in 10 to 20 ms; `session/set_mode {sessionId, modeId}` replies `{}`. A
  `config_option_update` follows. No `current_mode_update`. Errors: `-32602` "model not found",
  "mode not found".
- **Scope** [M][S]: per session. Each change is a `model-switched` or `agent-switched` message in
  the session and `session_v2.model` / `agent` (`{"id": "haiku", "providerID": "claude-agent",
  "variant": "low"}`). No file changed in the config or state folders, nor in `~/.config/opencode`
  or `~/.opencode` (mtimes before and after). But the default model of a **new** session, with no
  `model` in config, is the model of the most recently updated top-level session in the store
  (`Model.default` in `core/src/model.ts:362-380`) [S]; measured, the default of a new session
  moved from `opencode/big-pickle` to `opencode/deepseek-v4.1-flash-free`, `claude-agent/haiku`
  and `claude-agent/sonnet` across runs. One measured case does not fit the source rule: in
  `logs2/modes-003424.jsonl` (t=7.767) a new session got `claude-agent/sonnet`, while the most
  recently updated session held `claude-agent/haiku` (it had just ended a turn on it). The cause
  is not known. So hage pins the model of each driven session, and its
  changes reach the user's next default through the shared store (no config write, unlike Cursor
  #785).
- **Modes** [M]: `build` (default) and `plan`. In `plan` the agent may edit only
  `~/.opencode/plan/*` (by the real `HOME`); a write asked for in the cwd went to
  `~/.opencode/plan/plan-probe.txt` with no ask. Subagents `general` and `explore` are not modes.
- **Reported model**: `configOptions.model` of each reply and update, and `assistant.model` in
  the store [M].

## 8. The Control rows of Part 2

| Row | opencode over ACP |
|---|---|
| Control surface | `opencode acp` (stdio JSON-RPC, protocol 1), one process per session; it spawns a private `opencode serve --stdio --port 0` and never joins the shared service [M] |
| Create, prompt, cancel, resume | yes: `session/new`, `session/prompt`, `session/cancel`; resume by `session/load` (replay first) or `session/resume` (no replay) [M] |
| Prompt during a turn | refused (`-32603` "already has an active ACP prompt"); `_session/steering` injects into the running turn [M] |
| Modes | no gate by default; gated = content-config policy `experimental.tool.auto` deny (or per-agent `* ask` plus `experimental.permission.save` deny); `plan` by `set_mode`; no root flag reaches `acp` [M] |
| Resume linger | 0 s: load right after a `SIGKILL` works, and a prompt clears the busy mark [M] |
| `has_conversation` | at `session/new` (the row is in the store; load works); an unprompted `session/close` deletes it [M] |
| Fork | `session/fork`, new id, `fork_session_id` [M] |
| Slash commands | `available_commands_update` after new, load, resume, fork: built-ins and skills, no input hints [M] |
| Agent-started turns | none in a live process outside a prompt measured; background shells and subagents that outlive a cancelled turn still send updates and asks [S]. A `serve --service` boot resumes a session left busy (§5) [M] |
| Agent stream after a resume | replay before the load reply; after it only `available_commands_update` [M] |
| Live tool call status | `pending` then `in_progress` at tool start, `completed` or `failed` at the end, `failed` after a cancel [M] |
| Output held back on stdout | none: JSON only (33 runs) [M] |
| Extra context at start | content-config `instructions`, `AGENTS.md` in cwd, a `resource` block [M] |
| `session_env` | not measured |
| Standing text | content-config `instructions` (invisible), or a `resource` block (stored in the user message) [M] |
| Plan or usage-limit reply | a JSON-RPC error on the prompt: `-32603`, `data.errorName` `provider.free-limit`, `status` 429, `retryAfterMs` [M] |
| Model catalog | the `model` config option; it can grow by `config_option_update` after `session/new`; effort = the `effort` option [M] |
| Model change | `set_config_option`, per session, no config file; it moves the store's default for new sessions [M][S] |
| Reported model, driven | `configOptions` `model` and `effort` [M] |
| Processes a driven session starts | the server, the provider's `claude`, `opencode-pty daemon`, the shell; all end with the ACP process [M] |

## 9. The Approval rows of Part 2

| Row | opencode over ACP |
|---|---|
| Surfaces | ACP gate on app-created, once config forces asks [M] |
| What hage asks about | every tool under `experimental.tool.auto` deny (`<action>:<resource>` patterns can narrow it) [M] |
| Fail rule | no answer waits with no limit (60 s measured); a cancel withdraws it [M] |
| Answer options | `once` (`allow_once`), `always` (`allow_always`, writes a `permission` row; absent under the policies), `reject` (`reject_once`, ends the turn) [M] |
| Gate coverage | default config: none; with the policy: all tools [M] |
| Which subagent asked | the child in the ask's `_meta`, title prefixed [S] |
| "Question ended" signal | `$/cancel_request` for a withdrawn ask; turn end or exit for the rest [M] |
| Question tool | `question` → `elicitation/create` form mode; accept → answers; decline or cancel → the turn ends `cancelled` [M] |
| Turn end with no wait | the prompt reply [M] |

## Decisions for Max

1. **Which data folder hage's `opencode acp` uses.**
   - (a) the user's live folder: sessions show in the TUI and desktop, and `opencode -s <id>`
     can take them over. Costs: "Always allow" rows apply both ways; a crash mid-turn lets the
     desktop app's service resume the turn unattended; hage's model changes move the user's next
     default model.
   - (b) a hage-owned `XDG_DATA_HOME` (for example under `~/.hage/`): none of the costs, but the
     sessions are not in the user's store, the read path must read a second store, and the
     user's TUI cannot see or continue them. Sign-in (`claude-agent` is a connection row) would
     need its own connect in that folder.
2. **How hage forces asks in its gated mode.** The `experimental.tool.auto` deny policy (one line,
   beats user rules and saved rows, but `experimental.`), or per-agent `* ask` rules for every
   agent plus `experimental.permission.save` deny, or a v2 plugin `permission.evaluate` hook
   (ticket #993).
3. **`always`.** Leave it out of hage's options (the policies do this), or pass it through and
   let OpenCode write the user's project rule.

## For #991 (column) and #993 (plugins)

- An ACP session is a normal row in `opencode.db` with no mark of its client (no `ACP` field)
  [M]; `session_message` types seen: `user`, `assistant`, `synthetic` (`ACP embedded context`,
  `restart`), `idle`, `model-switched`, `agent-switched`.
- A session the shared service resumed after a crash gets a `synthetic` message with
  `metadata.notice: "restart"` and `description: "Continuing after restart"` [M].
- Busy mark: during a turn `time_busy` and `time_suspended` are set and equal; a clean end sets
  `time_idle`, `idle_outcome` and clears `time_suspended` [M].
- The `claude-agent` provider keeps a map from each OpenCode session to its Claude Code session
  in the `kv` table (`plugin:<hex of the plugin id>:sessions/<ses id>` → `claudeSessionID`) [M],
  and Claude Code writes that session's transcript under `~/.claude/projects/<cwd slug>/` [M].
  hage's claude reader will see these; the `kv` map can tell them apart.
- `serve --service` in a scratch home had `service.json` in `$XDG_STATE_HOME/opencode/` while it
  ran, and it was gone after a SIGTERM exit [M]. A second file named `service.json` appeared in
  `$XDG_CONFIG_HOME/opencode/` at the service start and stayed (not read: it may hold the
  password) [M].

## Not measured

- The live shared service, the live store and the desktop app (out of bounds for this research).
  The TUI and desktop "at once" behaviour was measured with a `--standalone` TUI only.
- An ACP load of a session that the TUI made: it was measured with a session that `opencode run`
  made, not the TUI.
- `session_env`: whether the shell tool sees a variable with the session id.
- Subagent asks and child-session ext notifications; background shells after a cancelled turn;
  the goal `_meta`.
- Edit asks with `diff` blocks; asks for `webfetch`, `websearch`, `external_directory`,
  `question` under the policy (shell and write were measured).
- A plugin `permission.evaluate` hook (ticket #993).
- Forcing `allow` for hage's auto mode against a user `ask` or `deny` rule.
- Other providers than `claude-agent`: the free `opencode/*` tier was over its limit (429).
- MCP servers passed in `session/new`.
- Many concurrent turns in one ACP process. Two and three sessions in one process, one turn at a
  time, were measured (`modes-003424`, `sessions-resume-003322`).
- Linux (concern 10).

## Side effects of this research

- Two `opencode` calls (`--version`, `acp --help`) ran once without the scratch folders and added
  two "cli starting" lines to the live log `~/.local/share/opencode/log/opencode.log`. Nothing
  else touched the live OpenCode folders.
- The `claude-agent` provider ran the local `claude` with the real `HOME`: it used Claude Code's
  sign-in and quota (small turns on `haiku` and one `sonnet` switch), and wrote Claude Code
  transcripts under `~/.claude/projects/` for the four scratch project folders (17 `.jsonl`
  files). A `claude` under the scratch service also ran `git` fetches of Claude Code plugin
  repositories.
- Plan mode wrote `~/.opencode/plan/plan-probe.txt`; the probe created that folder. The file was
  copied to the scratch root and both were removed.
- A probe started `opencode serve --service --port 0` in a scratch home of the first run and
  crashed; that service was ended by its exact PID (SIGTERM, gone in 1 s). A second one, in this
  run's scratch home, ended by SIGTERM in the script.
- A `--standalone` TUI ran in a tmux server of this run's own (`-L ocacp`), ended with
  `kill-server`; its PIDs were checked gone.
- Every `opencode acp` process and its children ended; no process of this research is left.

## Probes

The scripts are in the scratch folder of this research (not in the repo): `acp_probe.py` (a raw
JSON-RPC client that starts `opencode acp` with the four XDG folders set to a scratch home, logs
every frame with a time, and answers agent requests by a per-probe policy) and `p_run.py` (runs
one scenario `s_<name>.py`; `MODEL` pins the model after `session/new`, `CFG` sets
`OPENCODE_CONFIG_CONTENT`, `NOELICIT` drops the form capability). Each run was under `timeout`,
with `claude-agent/haiku`.

| Probe | What |
|---|---|
| `p_init` | `initialize`, `session/new`, `session/list`, the process tree |
| `turn`, `catalog` | one turn, the store during and after, `opencode session list`; the catalog update |
| `asks` | read, shell, write, edit, outside write and read, webfetch, with no config |
| `gate <once\|reject\|always\|cancelled\|hold\|late>` | the ask, its answers, a 60 s hold, cancel, a late answer, saved rows, the policies |
| `debug agents` | rule order with user, project and content config |
| `cancel`, `during`, `eofmid <eof\|close>`, `kill`, `linger` | cancel, a second prompt and a steer, EOF and close mid-turn, `SIGKILL`, load after a kill |
| `p_service_resume` | a `serve --service` boot on a store with busy sessions |
| `sessions`, `cross` | load, resume, fork, close, delete, list, errors; CLI and ACP sessions both ways |
| `modes` | `set_mode`, model, effort, errors, file mtimes, a `plan` turn |
| `question <accept\|decline>` | the question tool, with and without the form capability |
| `standing <agents\|resource\|config>` | the three standing-text routes |
| `tui` | a `--standalone` TUI on a session during an ACP turn |

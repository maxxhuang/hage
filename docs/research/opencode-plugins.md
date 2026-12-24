# OpenCode plugins, hooks and skills, measured

> Research for ticket [#993](https://github.com/maxxhuang/hage/issues/993), part of map
> [#990](https://github.com/maxxhuang/hage/issues/990). Date: 2026-12-21 (Asia/Taipei). OS: macOS
> 27.2.1, arm64. Version: `opencode v2.6.6` (`~/.opencode/bin/opencode`, the official installer).
> Part 2 rows of `docs/agents/adding-a-coding-agent.md` that this feeds: Surfaces, What hage asks
> about, Fail rule, Answer options, Gate coverage, "Question ended" signal, Turn end with no wait,
> Other agent that reads this agent's hook file, Dialog after a hook with no decision, Standing text in
> sessions hage did not start, The hage skill, Skill compatibility.

Each fact has a tag:

- **[M]** measured on 2026-12-21 with `opencode v2.6.6` (the probe is named; see "Method").
- **[S]** read in the v2.6.6 source tree (tag v2.6.6, commit `bd15a6c`), paths under `packages/`.
- **[D]** read in the opencode.ai docs or the plugin package README (`packages/plugin/src/README.md`).
- **[M, observed, not logged]** seen here on 2026-12-21 in a terminal, but no saved log in the
  evidence folder holds it.
- **[I]** inferred from [M] and [S].

## Facts that change the plan

1. **An OpenCode plugin can approve, deny or ask, before any dialog** (P2, P3, P5, A2) [M], and it can
   **hold the call**: held at least 299 s (P6) [M]; no timeout in the source [S]. Unlike Cursor's hook, it is a full approval
   surface for sessions hage did not start.
2. **A plugin can also answer OpenCode's own open ask** with `ctx.permission.reply`, and OpenCode then
   withdraws the dialog (ACP `$/cancel_request`, A4) [M]. hage can race the dialog as it does for
   claude, with OpenCode's dialog as the fallback.
3. **The last plugin's value wins, not the strictest** (P10) [M]. A configured `deny` is final and
   never reaches the hook (P4) [M]. A plugin error fails the call closed (P7, P9) [M].
4. **hage's plugin must step aside in hage's own `acp`**: a deciding plugin pre-empts the ACP gate
   (A2) [M]. `HAGE_STARTED=1` in the `acp` env reaches the plugin (A3) [M].
5. **A `plugins` entry must name a folder, not a file** (L1/L3) [M][S]. The plain place is
   `$XDG_CONFIG_HOME/opencode/plugins/<name>.ts`, which needs no config edit and reloads on change [M].
6. **OpenCode runs no Claude hook and no Claude plugin** for its own tools (X2) [M]. For the
   `claude-agent` model provider's `claude` child, this doc has only the source [S]. The column
   research measured the user's Claude Code hooks running in that child (`opencode-column.md` §13).
   So the #792-style risk is open for that provider: hage's claude hook can fire there.
7. **OpenCode reads `.claude` and `.agents` skills and `CLAUDE.md`** [M], and its folder walk goes up
   to `/`, not to `HOME` [M][S]. A test home must keep its projects outside the real home folder, or
   set `OPENCODE_DISABLE_CLAUDE_CODE=1`, else the owner's real skills (and a real
   `~/.opencode/plugins`) leak into the test.
8. **One server, many plugin instances, one event bus** (R2) [M]: in the shared service a plugin is
   set up once per project folder and sees every project's events.
9. **Quota**: the free OpenCode models hit `provider.free-limit` (HTTP 429, retry after about 61 to 66 min)
   at the first turn, and `claude-agent` is not signed in under a scratch `HOME` [M]. Real-agent
   tests need a provider that signs in inside a test home, or a scripted model as used here.

## Summary

| Question (ticket) | Answer |
|---|---|
| Where a user-level plugin lives; what loads it | `$XDG_CONFIG_HOME/opencode/plugin(s)/*.ts`, `<proj>/.opencode/plugin(s)/`, any ancestor `.opencode/plugin(s)/`, a `plugins` folder entry [M]. `run --standalone`, `acp` and `serve --port 0` all loaded them [M]; the shared service: same server code [I] |
| Reload on change | yes, promptly, for edit, add and delete, with no restart [M] |
| `permission.evaluate`: allow, deny, ask before OpenCode's dialog | yes, all three [M] |
| Hold while a human answers elsewhere; how long | yes; held at least 299 s [M]; no timeout in the source [S] |
| Error or hang in the plugin | throw: the call fails closed [M]; hang: the turn waits; stopping the client ends the server [M] |
| Combined with the user's rules | configured deny first, never reaches the hook [M]; otherwise the hook gets OpenCode's verdict (`ask` / `allow`, saved "always" rules included) and the last plugin's value wins [M] |
| `tool.execute.before` / `after`, events: enough for a foreign session | yes: tool calls and ends, `permission.asked` / `replied`, `form.created` / `cancelled`, turn ends [M] |
| Standing text | `session.context` reaches the model, per `sessionID`, at every step [M] |
| Step-aside in a process hage started | yes, by env (`HAGE_STARTED=1`) in a private server [M]; not possible per session in the shared service [I] |
| Claude Code hooks or plugins in OpenCode | no, for OpenCode's own tools [M]; the `claude-agent` provider's `claude` child: [S] here, and the column research measured the user's hooks running there |
| Skill and instruction folders read | `~/.claude/skills`, `~/.agents/skills`, project `.claude/skills`, `.agents/skills`, `.opencode/skill(s)`, the config `skills/`; `~/.claude/CLAUDE.md` when there is no global `AGENTS.md`; `<proj>/CLAUDE.md` when there is no `AGENTS.md` beside it [M] |
| Does hage's claude hook fire in OpenCode sessions today | no for OpenCode's own tools [M]; with the `claude-agent` provider it can, in the `claude` child (`opencode-column.md` §13) |

## Method

- Every run was isolated: `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` and
  `XDG_CACHE_HOME` pointed into a scratch root, `HOME` was a scratch folder (`<fakehome>`), and each
  turn ran as `opencode run --standalone --format json` in a scratch git project. `--standalone`
  starts a private `opencode serve --stdio --port 0` child [M]; no run joined the shared service.
- **The model.** The free OpenCode models answered `provider.free-limit` (HTTP 429, "Free usage
  limit reached", `retryAfterMs` 3639000 to 3968000, about 61 to 66 min) at the first run of this session, for two different free
  models [M]. The `claude-agent` provider connected in the scratch store (`opencode auth login
  claude-agent --method claude-login` printed "Connected to Claude Agent", and `opencode models`
  listed `claude-agent/{fable,haiku,opus,sonnet}`), but its first turn failed with "Claude Code is
  not logged in. Run `claude auth login` in a terminal." [M]: Claude Code does not find its sign-in
  under a scratch `HOME`. So most probes ran against a **scripted model**: a local
  OpenAI-compatible server (`bin/fakemodel.py`, 127.0.0.1 only) configured as a custom provider
  (`provider.hvfake`, `@ai-sdk/openai-compatible`) in the scratch `opencode.json`. OpenCode itself
  is real: its tools, permission rules, plugins and prompts run as in any turn. The scripted model
  calls one tool when the prompt says `RUN:<command>` or `TOOL:<name>:<json>`, and answers `REPORT`
  with the `HV..-NNNN` tokens and `hv-*` names it finds in the system prompt and messages. The server
  logs every request, so "reaches the model" means "is in the request OpenCode sent".
- **The probe plugin** (`fixtures/hvprobe2.ts`, one copy per location with its own label) logs
  `setup` (argv, cwd, `HAGE*`/`HV_*`/`OPENCODE*` env names, the `ctx` shape), every
  `permission.evaluate`, `tool.execute.before` / `after`, `session.context`, `session.prompt`,
  `session.experimental.idle`, every event from `ctx.event.subscribe()`, and its cleanup. A switch
  file sets what `evaluate` does per label and command (allow, deny, ask, a message, wait for a file,
  throw, hang).

## 1. Loading

Probe L1/L3: a probe with its own label in each candidate place, one `opencode run --standalone`
turn in a scratch git project `<proj>` (not under the scratch `HOME`).

| Place | Loaded |
|---|---|
| `$XDG_CONFIG_HOME/opencode/plugins/<name>.ts` (user level) | yes [M] |
| `$XDG_CONFIG_HOME/opencode/plugin/<name>.ts` (singular) | yes [M] |
| `<proj>/.opencode/plugins/<name>.ts` | yes [M] |
| `plugins` entry in `opencode.json` that names a folder (its `index.ts`, or `server.ts`, or the `exports` of its `package.json`) | yes [M][S] |
| `plugins` entry that names a `.ts` file | **no** [M]: no setup ran. The source drops it with the warning "configured plugin path must be a directory" (`core/src/config/plugin/source.ts`) [S] |
| `<proj>/.claude/plugins/<name>.ts` | no [M] |
| `~/.claude/plugins/<name>.ts`, `~/.agents/plugins/<name>.ts`, `~/.opencode/plugins/<name>.ts` (project outside `HOME`) | no [M] |

- Plugin folders are `plugin/` and `plugins/` under each config root (`PluginSourceDirectory.names`);
  a file must end in `.ts` or `.js`, and a subfolder is loaded as a package folder
  (`core/src/plugin/source-directory.ts`) [S]. A `plugins` entry that starts with `-` removes a plugin
  by id, built-in ones included (`"-opencode.config.compatibility"` turns off the `.claude` /
  `.agents` skill loader) [S].
- **The plugin runs inside the server process** [M]: `process.argv` was
  `bun /$bunfs/root/opencode serve --stdio --port 0`, the private server that `run --standalone`
  starts as its child, with the run's cwd. `setup` ran once per server start, about 0.4 to 1.6 s
  after the run started and before the session existed; the cleanup function ran when the server
  stopped (`location.shutdown` event, then cleanup) [M].
- **In a long-running server** (R1: `opencode serve --port 0 --hostname 127.0.0.1` in the scratch
  home): no plugin was set up at server start; the plugins set up **per location**, at the first
  request for that directory (`GET /api/location` with `location[directory]=<proj>`, 40.7 s after
  start) [M]. So in the shared service a plugin starts once for each project folder that a client
  opens [I].
- **Reload on change** (R1) [M]: editing a user `plugins/` file reloaded that plugin and every plugin
  after it in the load order (cleanup, then setup), not the one before it; adding a file set it up,
  and deleting it ran its cleanup and reloaded the later ones, each promptly, with no restart and
  no client action. The source watches the `plugin(s)/` folders through the config change
  feed and a `plugins` entry outside them directly (`core/src/config/plugin/source.ts`) [S].
- **One plugin instance per location, one event bus per server** (R2: one `serve`, two project
  folders opened): each folder got its own set of plugin instances (four in `<proj>`, three in `X`,
  which has no `.opencode/plugins`), and a `session.created` for one session reached all seven [M].
  So in the shared service a plugin sees the events of every project's sessions, and it is set up
  once per project folder: hage's plugin must expect several instances in one process [I].
- Order [M]: setup and every hook ran in the same order in each turn: user `plugin/`, user
  `plugins/`, project `.opencode/plugins/`, then the config entry. Hooks of one event run one after
  the other, and each sees the previous plugin's changes (`core/src/plugin/hooks.ts` `trigger`) [S][M].
- `ctx` has these domains [M] (keys logged at setup): `app`, `location`, `options`, `agent`,
  `aisdk`, `command`, `credential`, `event` (`subscribe`), `experimental`, `generate`, `model`,
  `provider`, `integration`, `mcp`, `permission` (`hook`, `list`, `get`, `reply`, `assert`),
  `plugin`, `reference`, `rpc`, `skill`, `storage`, `tool` (`hook`, ...), `vcs`, `websearch`,
  `worktree`, `session` (`hook`, `list`, `create`, `get`, `remove`, `switchAgent`, `switchModel`,
  `prompt`, `generate`, `command`, `compact`, `synthetic`, `interrupt`, `update`, `move`, `wait`,
  `context`, `form`, `instructions`), `shell` (`hook`).

## 2. `permission.evaluate`

Probes P1 to P10, one `run --standalone` turn each; the scripted model calls `shell` once. The
scratch `opencode.json` has two rules: `shell` `echo hvask*` → `ask`, `shell` `echo hvdeny*` →
`deny`; anything else is allowed by OpenCode's defaults. `run` cannot ask: it auto-rejects an ask
and prints `! permission requested: shell (<command>); auto-rejecting` [M], so a call that runs
proves that no ask was made.

| Probe | Config rule | Plugin sets | Result |
|---|---|---|---|
| P1 | ask | nothing | hook gets `effect: "ask"`; ask, auto-rejected; `permission.asked` and `permission.replied` (`reject`) events [M] |
| P2 | ask | `allow` | **the call runs; no ask, no `permission.asked` event** [M] |
| P3 | none (allow) | `deny` + `message` | the call fails with the plugin's message as the tool error (`permission.rejected`, "hage says no (P3)"), and the model reads it [M] |
| P4 | deny | `allow` | the call is denied ("Permission denied: shell"); **the hook is not called** [M] |
| P5 | none (allow) | `ask` | an ask, auto-rejected: a plugin can force OpenCode's dialog [M] |
| P7 | none | throws | the call fails with the thrown message (`"type":"unknown"`); later plugins' `evaluate` is not called; no `execute.after`; the turn goes on [M] |
| P6 | none (allow) | waits for a file, then `allow` | **the hook held the call for 299.1 s**, then the call ran and the turn ended normally [M]; no timeout fired, and the source has none [S] |
| P10 | none (allow) | first plugin `deny`, second `allow` | **the call runs**: the last plugin's value wins; the second plugin saw `effectIn: "deny"` [M] |

**Under `opencode acp`** (probes A1 to A4, a small ACP client `bin/acp2.py`: `initialize`,
`session/new`, `set_config_option` model, `session/prompt`):

| Probe | Setup | Result |
|---|---|---|
| A1 | config ask, plugin silent | `session/request_permission` (options `once`, `always`, `reject`); the client's `once` ran the call; the plugin saw `permission.asked` and `permission.replied` (`once`) [M] |
| A2 | config ask, plugin `allow` | **no `session/request_permission`**: the plugin decided before the ACP gate, and the call ran [M] |
| A3 | config ask, plugin installed, `HAGE_STARTED=1` in the `acp` process env | every probe saw `HAGE_STARTED=1` at setup and stepped aside; the ACP client got the ask as in A1 [M] |
| A4 | config ask, the client never answers; the plugin calls `ctx.permission.reply({sessionID, requestID, decision: "once"})` 3 s after `permission.asked` | **the reply was accepted, the call ran, and OpenCode sent the ACP client `$/cancel_request` for its open `session/request_permission`** (3.68 s); the turn ended `end_turn` [M] |

- A5 (one ACP session, three prompts): the client answered `always` to `echo hvask15`; the next call
  `echo hvask16` reached the hook with `effect: "allow"` (the saved `echo *` rule) and asked nothing;
  for `echo hvask17` the plugin set `ask` over that saved allow and the ACP client got
  `session/request_permission` again [M]. A saved "always" rule feeds the hook's input; it does not
  bind the plugin.
- The saved rule outlives the session: a later `run` session in the same project (SA2) had
  `echo hvask18` reach the hook as `allow` with no ask [M]. "Always" writes a project-wide rule.
- **A subagent's call** (SA2: the parent calls `subagent` with agent `general`; the child calls
  `shell`): the parent's `subagent` call reached `evaluate` as `action: "subagent"`,
  `resources: ["general"]`; the child's `shell` call reached it with the **child's `sessionID`** and
  `agent: "general"` [M]. The event `session.created` for the child carries `parentID`, `agent` and
  `title` [M], so the plugin can name which subagent asked.
- P8: the plugin hung in `evaluate` (a promise that never resolves). When `timeout` sent SIGTERM to
  `opencode run` at 25 s, the private server ran every plugin's cleanup at 25.05 s [M] and exited;
  its pid was gone [M, observed, not logged]. A held call does not keep a private server alive.
- So a plugin has **two ways to answer**: decide in `evaluate` before any dialog (A2, P2), or let
  OpenCode open its own ask and answer it later through `ctx.permission.reply`, which withdraws the
  open dialog (A4). The second is the claude "race the dialog" shape [I]. Only the ACP client was
  measured; the TUI and the desktop app get the same `permission.replied` event [I].
- The `acp` server runs `serve --stdio --port 0` as a child of `opencode acp` with the acp process's
  env plus `OPENCODE_CLIENT=acp` [M].

- The hook gets `sessionID`, `agent` (`build`), `action` (`shell`), `resources` (the command line),
  `source` (`{type: "tool", messageID, id}`, the tool call id) and `effect` (the value OpenCode's own
  rules gave: `ask` or `allow`) [M]. It runs **after** `tool.execute.before` for the same call [M].
- Order of decision (`core/src/permission.ts` `evaluateInput`) [S]: a configured `deny` returns before
  the hook (P4 [M]); a managed-policy (MDM) `deny` too; then the hook; a managed-policy `ask` overrides a
  hook `allow`; in unattended work (a schedule's check) a hook `ask` becomes a deny unless the
  unattended rules allow it.
- The hook has no failure channel: `permission` is in `NoFailures` (`core/src/plugin/hooks.ts`) [S];
  a throw becomes a failed call, not an ask (P7 [M]). So an error in hage's plugin **fails closed**.

## 3. Tool hooks and events

- **`tool.execute.before`** gets `tool`, `info`, `codemode`, `sessionID`, `agent`, `messageID`, `id`
  (the tool call id) and `input` (`{command}` for `shell`) [M]. It runs before `permission.evaluate`
  [M]. A throw fails the call with the thrown message: OpenCode skips the later plugins' `before`, the
  permission check and every `after`, and sends `session.tool.failed` (P9) [M]. It is the only hook
  with a failure channel (`core/src/plugin/hooks.ts`) [S].
- **`tool.execute.after`** gets the same keys plus `status` and `result` (`completed`) or `error`
  (`error`) [M]. It fires for a call that ran (P2) and for a call that the permission step rejected
  (P1, P3, P5: `status: "error"` with the rejection text) [M], but not after a throw in `before` or
  `evaluate` (P7, P9) [M].
- **Events** (`ctx.event.subscribe()`): the plugin got the server's whole bus [M]. Types seen in
  these turns:
  - turn: `session.inbox.enqueued` (the prompt text and `delivery`), `session.inbox.delivered`,
    `session.execution.started`, `session.step.started` (`agent`, `model`), `session.step.ended`
    (`finish`, tokens), `session.execution.succeeded` / `session.execution.failed` (with the
    error, for example `provider.free-limit`), `session.usage.updated`, `session.renamed` (title);
  - text: `session.text.started`, `session.text.delta`, `session.text.ended` (full text),
    `session.step.first-token`, `session.step.streamed`;
  - tools: `session.tool.input.started` (`id`, `name`), `session.tool.input.ended`,
    `session.tool.called` (`input`), `session.tool.progress`, `session.tool.success` (`content`,
    `metadata.exit`), `session.tool.failed` (`error.type`, `error.message`), `shell.created`,
    `shell.exited`, `experimental.job.updated` (`kind: "shell"`);
  - asks: **`permission.asked`** (`id` `per_...`, `sessionID`, `action`, `resources`, `save`
    (the "always" pattern, for example `["echo *"]`), `source` with the tool call id) and
    **`permission.replied`** (`requestID`, `reply`: `reject` here) [M];
  - config: `plugin.updated`, `skill.updated`, `agent.updated`, `command.updated`,
    `provider.updated`, `model.updated`, `vcs.branch.updated`, `location.shutdown`.
- **The question tool** (Q1, `question` with one question and two options): `tool.execute.before`,
  then `permission.evaluate` with `action: "question"`, `resources: ["*"]`, then the event
  **`form.created`** with `form.id` (`frm_...`), `sessionID`, `title: "Questions"`,
  `metadata: {kind: "question", tool: {messageID, id}}` (the tool call id) and `fields` (`key`
  `q0`, `title` = the header, `description` = the question, `options` with `value`, `label`,
  `description`, `custom: true`) [M]. `run` cancels it at once: `form.cancelled`, then
  `session.tool.failed` ("This non-interactive run cannot ask the user questions") [M]. A plugin
  can answer a form through `ctx.session.form` (`session.form.reply` in the API) [S]; not measured.
- **Turn end**: the `session.experimental.idle` hook ran at the end of each turn with
  `background: []`, just before `session.execution.succeeded` [M]. The README says it does not run
  after an interrupt or a failure [D]; `session.execution.failed` covers those (seen with the
  free-limit error) [M].
- `session.prompt` (hook) gets `sessionID`, `messageID`, `prompt` (`{text, files}`), `metadata` and
  `delivery` (`steer`) for each prompt [M].

## 4. Standing text

- **`session.context` reaches the model** [M] (S1): each probe pushed one system part ("hage standing
  text: the standing token is HVST-5501.") and the request OpenCode sent held it four times (four
  probes), at the end of its single system message; the scripted model's `REPORT` named `HVST-5501`.
- The hook runs **before every model step**, not once per session: twice in a turn with one tool
  call (P2) [M]. It gets `sessionID`, `agent`, `model`, `system` (four parts here: OpenCode's prompt,
  the model card, Code Mode, then skills, instructions and environment), `messages`, `options` and
  `tools` [M]. So the plugin can give each session its own text by `sessionID`, and it must add the
  text again at each step (an edit is not stored) [I][S] (`plugin/src/effect/session.ts`).
- A throw in `session.context` fails the turn (S2): `run` printed
  `{"type":"error", "error": {"type":"unknown", "message": "hvprobe context failure"}}` and the
  model got no request [M]; `run` exited 1 [M, observed, not logged]. The README says the same for every session hook [D]. hage's standing
  code must never throw.
- Other routes, not measured: `ctx.session.synthetic` (adds a message), `session.experimental.step`
  (`messages` added before a step, hidden from transcripts unless they have a `description`), and
  `ctx.session.instructions` [S].

## 5. Step-aside in a session hage started

- A plugin runs in the server process and sees that process's environment [M]. In a private server
  (`run --standalone`, `acp`) that is the environment of the process that started it: `HAGE_STARTED=1`
  set on `opencode acp` reached every probe's `setup`, and they returned before registering a hook
  (A3) [M]. `opencode acp` also sets `OPENCODE_CLIENT=acp` for its server [M].
- **Needed, not optional** [M][I]: without the step-aside, an installed plugin that decides in
  `evaluate` answers before hage's own ACP gate (A2: no `session/request_permission`).
- The shared service (`serve --service`) was not started here. Its environment is the one it was
  started with, not the client's, so a per-session env var cannot reach a plugin there; for sessions
  in the shared service the plugin is always active [I]. hage's own sessions run in their own `acp`,
  so this is enough.

## 6. Other agents' folders (the #792 lesson)

Fixtures in the scratch `HOME` (`<fakehome>`): `~/.claude/settings.json` with Claude hooks
(`SessionStart`, `UserPromptSubmit`, `PreToolUse` with `"matcher": "*"`, `PermissionRequest`,
`PostToolUse`, `Stop`) that append to a file, an enabled Claude plugin `hvplug@hvmarket` with a
`Stop` and `PreToolUse` hook and a skill, `~/.claude/CLAUDE.md`, `~/.claude/commands`,
`~/.claude/agents`, and probe skills in `~/.claude/skills`, `~/.agents/skills` and the OpenCode config
`skills/`; a project `X` with the same hooks in `.claude/settings.json`, a `CLAUDE.md` and skills in
`.claude/skills`, `.agents/skills`, `.opencode/skills` and `.opencode/skill`; a project `Y` with both
`AGENTS.md` and `CLAUDE.md`. Probes X1, X2, D1, Y1, N1, W1.

| What | Read by OpenCode |
|---|---|
| Claude hooks in `~/.claude/settings.json` or `<proj>/.claude/settings.json` | **no**: no hook fired in a turn with a `shell` call (X2) [M]. Config reads `.claude` only for skills (`cli/src/server-process.ts` comment) [S] |
| An enabled Claude plugin (its hooks and its skills) | **no** [M]: no hook fired, `hv-plugin-skill` was not in the request |
| `~/.claude/commands`, `~/.claude/agents` | no [M]: neither name was in the request |
| `.claude/plugins/*.ts`, `.agents/plugins/*.ts` | no (section 1) [M] |
| `~/.claude/skills`, `~/.agents/skills`, `<proj>/.claude/skills`, `<proj>/.agents/skills` | **yes** [M], in the model's `<available_skills>` list and as ACP commands (`available_commands_update`) |
| OpenCode's own `skills/` in the config dir, `<proj>/.opencode/skills`, `<proj>/.opencode/skill` | yes [M] |
| `~/.claude/CLAUDE.md` | yes, as "Instructions from: <path>", **only when `$XDG_CONFIG_HOME/opencode/AGENTS.md` is missing** (X1 yes, Y1 no) [M][S] |
| `<proj>/CLAUDE.md` | yes, **only when the same folder has no `AGENTS.md`** (X1 yes, Y1: `AGENTS.md` only) [M][S] |

- **One skill name in several roots is listed once** [M]: the OpenCode config `skills/` copy won over
  `~/.claude` and `~/.agents` (X1); without it, the `~/.agents/skills` copy won over `~/.claude/skills`
  (D1). The compatibility loader reads `.claude` roots, then `.agents` roots, and the last one wins
  (`core/src/config/plugin/skill.ts`) [S].
- **The folder walk goes up to `/`, not to `HOME`** [M][S]: `ConfigDiscovery.discover` uses
  `fs.up(... start: location.directory)` and takes every ancestor's `.claude`, `.agents` and
  `.opencode`. With a scratch `HOME` and a project under the real home folder, OpenCode listed the
  owner's real skills from the real `~/.claude/skills` and `~/.agents/skills` (64 to 68 skills,
  `hage` among them) [M], and `opencode debug config` named the real `~/.opencode` as a config
  directory [M]. A real `~/.opencode/plugins/` would load the same way for any project under the
  home folder (`<fakehome>/.opencode/plugins` loaded for a project under `<fakehome>`, W1) [M].
  **A test home must put its projects outside the real home folder** (as pytest's temp folders are),
  or set `OPENCODE_DISABLE_CLAUDE_CODE=1`.
- `OPENCODE_DISABLE_CLAUDE_CODE=1` drops both `CLAUDE.md` files and the `.claude` skills, and keeps
  `.agents/skills` (N1) [M]. `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS` and
  `OPENCODE_DISABLE_CLAUDE_CODE_PROMPT` split the two [S].
- **hage's claude hook does not fire for OpenCode's own tools** [M]: OpenCode's tool pipeline
  never runs Claude hook files. The `claude-agent` model provider runs Claude Code through the
  Agent SDK with `settingSources: []`, `skills: []` and `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`
  (`core/src/plugin/provider/claude-agent/claude/query-options.ts`) [S]. This research did not
  measure that child, because Claude Code had no sign-in under the scratch `HOME`. The column
  research measured it with the real `HOME`: the user's Claude Code hooks ran as children of the
  `claude` process, although its argv has `disableAllHooks` (`opencode-column.md` §13). So the
  #792-style risk is open for the `claude-agent` provider.
- **hage's skill**: `~/.claude/skills/hage/SKILL.md` and `~/.agents/skills/hage/SKILL.md` already
  reach OpenCode sessions today [M] (the owner's real `hage` skill was listed). With both present, the
  `~/.agents` copy is the one used [I, from D1].

## 7. What hage can build

- **An approval surface for sessions hage did not start** [I]: a user-level plugin
  (`$XDG_CONFIG_HOME/opencode/plugins/hage.ts`, written by an opt-in `hage hook install --agent
  opencode`) can do either of two things:
  1. *Decide first* (as agy): in `permission.evaluate`, when the input `effect` is `ask`, hold the call
     (held at least 299 s in P6, no timeout in the source) while hage asks the human, then set `allow` or `deny` with a message. OpenCode
     shows no dialog of its own. Risk: a dead daemon or a hang holds the turn until the plugin gives up
     on its own, so the plugin needs its own deadline and a fallback (leave `ask`, which hands back to
     OpenCode's dialog).
  2. *Race the dialog* (as claude): leave the ask to OpenCode, watch `permission.asked`, show it in
     hage, and answer with `ctx.permission.reply` (`once`, `always`, `reject`); OpenCode withdraws its
     own open dialog (A4). The human can answer in either place; `permission.replied` says which
     answer won. This keeps OpenCode's dialog as the fallback with no deadline logic.
  - Either way, **the last plugin wins** (P10), a configured `deny` never reaches the hook (P4), and a
    plugin error fails the call closed (P7).
- **Observation**: `ctx.event.subscribe()` gives every signal hage needs for a foreign session:
  prompt (`session.inbox.enqueued`), tool calls and ends (`session.tool.called` / `success` /
  `failed`), asks (`permission.asked` / `replied`), questions (`form.created` / `cancelled`), and turn
  ends (`session.execution.succeeded` / `failed`) [M]. The plugin must carry them to the daemon (a
  socket, as the omp/pi extension does).
- **Standing text** in foreign sessions: `session.context`, per `sessionID`, at every step [M].
- **Step-aside**: `HAGE_STARTED=1` in the env of hage's own `opencode acp` turns the plugin off there
  (A3) [M]; this is required, because a deciding plugin pre-empts hage's ACP gate (A2).
- **The hage skill**: OpenCode already reads `~/.claude/skills/hage` and `~/.agents/skills/hage`
  [M]; an OpenCode-only copy in `$XDG_CONFIG_HOME/opencode/skills/hage` would win over both (X1) [M].
- **Cross-agent step-aside** for hage's claude hook: not needed for OpenCode's own tools, which run
  no Claude hook [M]. It can be needed for the `claude-agent` provider, whose `claude` child runs
  the user's Claude Code hooks (`opencode-column.md` §13).

## Not measured

- **A real model.** All turns except the first (which hit the free limit) used the scripted model.
  OpenCode's own side (tools, rules, plugins, the request it builds) is real; what a real model does
  with the standing text or the skill list was not observed in this run. The first run (unverified,
  `logs/i1.jsonl`) had a free model repeat `HVCG-4417` (`~/.claude/CLAUDE.md`) and `HVPC-1101`
  (project `CLAUDE.md`).
- **The shared service** (`serve --service`): not started, by the safety rules. Facts about it are
  [I] from `serve --port 0` (same server code) and [S].
- The TUI and the desktop app: not run. Whether their dialog closes when a plugin replies (A4 showed
  it for ACP) is [I].
- The `claude-agent` provider: connected but not signed in under a scratch `HOME`, so its `claude`
  child and the `settingSources: []` claim were not measured here. The column research measured
  that child with the real `HOME` (`opencode-column.md` §13).
- Answering a question form from a plugin (`ctx.session.form`), `ctx.session.synthetic`,
  `session.experimental.step` and `ctx.session.instructions`: [S] only.
- Linux: not measured.

## Side effects of this research

- Processes started and ended by exact PID: two scratch servers, `opencode serve --port 0 --hostname
  127.0.0.1` (pids 48894 and 57690, each under a `timeout` wrapper, 48884 and 57685), stopped with
  SIGTERM and verified gone. Every `opencode run --standalone` and `opencode acp` exited on its own or
  at its `timeout` (P8). The scripted model server (`python3 bin/fakemodel.py 47811`, bound to 127.0.0.1)
  ran twice: pid 5012 (stopped by pid to fix a rule) and pid 61435 (stopped by pid at the end); their
  `timeout` wrappers (5008, 61433) ended with them.
- No process was started on the default port 49374; the owner's desktop service and every other
  `opencode` process were not touched. Two `opencode serve --service` processes of other research
  agents were seen and left alone.
- `opencode models` ran only as `opencode models --standalone` (two times, in the scratch home's
  CLI log), and no scratch service registration (`$XDG_STATE_HOME/opencode/service.json`) was
  left in either scratch home. A bare `opencode models` starts a detached service
  (`opencode-column.md`, fact 8).
- Files written: under the scratch root (`<evidence root>/opencode-research/plugins/`), this
  doc, and the owner's knowledge page on OpenCode (a new "Plugins, hooks and skills" section, its
  index row and a log line). OpenCode's own temp folder is `/private/tmp/opencode` (`opencode debug
  paths`); the runs may have written there. The scratch servers printed their own random password to their stdout log; both logs were
  deleted. The scratch store holds a `claude-agent` connection row (type "external", no secret).
- Read-only: OpenCode read the owner's real `~/.claude/skills`, `~/.agents/skills` and `~/.opencode`
  as ancestor folders of the scratch projects (section 6). Nothing was written there. The real
  `~/.config/opencode`, `~/.local/share/opencode` and `~/.claude/settings.json` were not read or
  written by this research.

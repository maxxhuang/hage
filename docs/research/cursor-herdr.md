# cursor-agent in a Herdr pane: join, pane start and resume

> Research for ticket [#815](https://github.com/maxxhuang/hage/issues/815), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Measured on this machine (macOS, arm64) on
> 2026-12-01 with `herdr 0.9.3` and `cursor-agent`. It fills the cursor cells of the "Herdr join",
> "Start in a Herdr pane", "Model and effort in a pane" and "Hand over" rows of Part 2 of
> [`adding-a-coding-agent.md`](../agents/adding-a-coding-agent.md). Background:
> [cursor-column](cursor-column.md) §7, §11, §12; [cursor-hooks](cursor-hooks.md);
> [cursor-acp](cursor-acp.md); [herdr-pane-spawn](herdr-pane-spawn.md).

Tags:

- **[M]** measured for this ticket. Each measured fact names its `cursor-agent` version: Cursor
  updated itself during the research, from `2026.11.22-e9042b2` to `2026.11.30-6facbbb`
  (`~/.local/bin/cursor-agent` now links to the new version). Only run c0 (below) used
  `2026.11.22`. All other runs used `2026.11.30`.
- **[S]** read from a file that a tool writes, or from `--help` (named at the fact).
- **[D]** read from docs. No [D] fact is used here.

## Method

- **Isolated Herdr.** All the Herdr steps ran in a named session `h815`, which is a headless server
  (`herdr --session h815 server`, socket `~/.config/herdr/sessions/h815/herdr.sock`). The server
  started with `HAGE_STARTED=1`. This makes the hage cursor entries in the live
  `~/.cursor/hooks.json` say nothing (`--unless-env HAGE_STARTED`). At the end the server was
  stopped (`herdr --session h815 server stop`) and the session was deleted. The live Herdr was
  not used.
- **Cursor config.** Run c0 used the live `~/.cursor` (real `HOME`). All later runs set
  `CURSOR_CONFIG_DIR` and `CURSOR_DATA_DIR` to a test folder `<scratch>/home/.cursor` with
  `workspace create --env`. `HOME` stayed real, because a scratch `HOME` loses the Cursor
  sign-in (`.agents/skills/verify/features/cursor.md`).
- **Herdr's integration.** `HOME=<scratch>/home herdr integration install cursor` installed the
  integration into the test home. The hook entry was then put by hand into the project hooks file
  `<folder>/.cursor/hooks.json` of each scratch folder, through a wrapper that logs the payload
  and then runs Herdr's script (the reason is in Q1, "Which hooks file").
- **hage's hook.** In folder p2 the project hooks file also had hage's five cursor entries (in the
  form that `hage hook install --agent cursor` writes). They used a copy of `~/.hage/cursor-hook.py`
  and pointed at a stand-in socket that logs each call and returns a probe standing text.
- **Real turns.** Small prompts only ("Reply with the single word kiwi"), in
  `~/Data/hage-notes/cursor-support/scratch/herdr815/p0` to `p3`, on `composer-2.5` and
  `gpt-5.3-codex`. Cursor reported no quota or plan-limit error.
- **Driving.** `herdr agent start <name> --kind cursor --pane <id> -- <args>`,
  `herdr agent prompt --wait`, `herdr pane send-keys` / `send-text`, `herdr pane read`,
  `herdr agent get`. For SIGTERM, a Python loop sent the signal to an exact TUI pid and polled it
  every 5 ms. Each pid was first checked to be a child of the `h815` server.

Runs:

| Run | Folder | Version | argv after `cursor-agent` | Hooks |
|---|---|---|---|---|
| c0 | p0 (new) | 2026.11.22 | (none) | none of Herdr's |
| c1 | p1 (new) | 2026.11.30 | `--trust --model composer-2.5` | Herdr (project) |
| c2 | p1 | 2026.11.30 | `--resume=<c1 id> --model gpt-5.3-codex-low --force` | Herdr (project) |
| c3 | p3 (new) | 2026.11.30 | (none) | Herdr (project) |
| c4 | p3 | 2026.11.30 | `--resume=<create-chat id> --plan --model '<variant>'` | Herdr (project) |
| c5 | p2 (new) | 2026.11.30 | `--trust --force` | Herdr and hage (project) |
| c6 | p0 | 2026.11.30 | `--trust` | none of Herdr's |
| c7 | p1 | 2026.11.30 | `--resume=<c1 id>` | Herdr (project) |

## Answer

1. **Herdr join: `agentSessionId`, but only for a chat that starts in the pane.** With Herdr's
   integration, the pane reports `{agent: "cursor", kind: "id", source: "herdr:cursor", value:
   <chat-id>}`. The value is the chat folder name `chats/<md5(cwd)>/<chat-id>/`. Cursor sends it at
   start, before the first prompt. It does not send it on `--resume` or after `/clear`. With no
   integration, Herdr finds the agent (`agent: "cursor"`), but its `agent_session` is `null`.
2. **Pane start.** The argv by mode is: no flag (default gate), `--plan`, or `--force` (auto and
   bypass). A model is set with `--model <listed id>`. Cursor makes the chat id at start, and the
   hook reports it at start. The trust dialog shows in every new folder, and `--trust` skips it.
   Herdr calls the agent ready while the dialog is open. **`--model` writes the config folder's
   `cli-config.json`**, so a pane start with a model changes the user's default Cursor model.
3. **Resume in a pane works.** `cursor-agent --resume=<id> [--model …] [--force]` continues a chat
   that another TUI wrote. The `--model` flag beats the saved model. Herdr's integration reports
   nothing, so hage must find that pane itself. A TUI ends on SIGTERM in about 0.34 s (one sample
   took 1.03 s).
4. **Coexistence: both run, and neither breaks the other.** In one hooks file, Herdr's
   `sessionStart` entry and hage's entries both ran. Herdr bound the pane. hage's standing text
   reached the model, and hage's tool events came with `herdrPane`. Herdr's script prints nothing,
   so it adds nothing to the merged reply.

## Q1. Herdr join

### What the integration installs [S][M]

- `herdr integration install cursor` stops with "cursor config directory not found at
  `$HOME/.cursor`" if that folder is missing [M]. With the folder present, it writes
  `$HOME/.cursor/herdr-agent-state.sh` (`HERDR_INTEGRATION_VERSION=1`) and adds one entry to
  `$HOME/.cursor/hooks.json` [M]:

  ```json
  {"hooks": {"sessionStart": [{"command": "bash '<HOME>/.cursor/herdr-agent-state.sh' session"}]}, "version": 1}
  ```

  The entry has no `timeout`, so Cursor's 60 s default applies ([cursor-hooks](cursor-hooks.md)).
- The script [S] (the file above) exits 0 unless `HERDR_ENV=1`, `HERDR_SOCKET_PATH` and
  `HERDR_PANE_ID` are set and `python3` exists. It accepts only `hook_event_name` `sessionStart`
  (or none). It takes the first of `session_id`, `sessionId`, `conversation_id` and
  `conversationId`, then sends `pane.report_agent_session {pane_id, source: "herdr:cursor", agent:
  "cursor", seq: time_ns, agent_session_id}` with a 0.5 s socket timeout. It **prints nothing** on
  stdout.
- The installer **keeps other entries** [M]. A re-install with two hage-style entries already in
  the file kept both. `herdr integration uninstall cursor` removed only Herdr's entry and its
  script.
- `HOME=<test home> herdr integration install|status|uninstall cursor` works on the test home
  [M]. This is the way to install it in a hage test home.

### Which hooks file [M]

- With `CURSOR_CONFIG_DIR` set, a `sessionStart` entry in `$CURSOR_CONFIG_DIR/hooks.json` **did
  not run** (c1, a probe that writes a log line: no line). Cursor reads the user hooks file from
  `$HOME/.cursor/hooks.json` only (this agrees with [cursor-hooks](cursor-hooks.md), "Files" [S]).
  The project file `<folder>/.cursor/hooks.json` ran (c1 to c5). So Herdr's entry and hage's
  entries both live in `$HOME/.cursor/hooks.json`. A test can isolate them only with a project
  file, or with a scratch `HOME`, which loses the sign-in.

### What the pane reports [M]

- **With the integration (2026.11.30).** The hook payload (c1):
  `{"conversation_id": "<id>", "generation_id": "<id>", "session_id": "<id>", "model":
  "composer-2.5", "is_background_agent": false, "hook_event_name": "sessionStart",
  "cursor_version": "2026.11.30-6facbbb", "workspace_roots": ["<cwd>"], "user_email": "…",
  "transcript_path": null}`. `herdr agent get` then shows `agent_session: {agent: "cursor", kind:
  "id", source: "herdr:cursor", value: "5edcd74a-…"}`. That value is the chat folder
  `chats/9e3462d5…/5edcd74a-…/`, and `9e3462d5…` is `md5("<scratch>/p1")`. So the value is the id
  that hage keys a Cursor session on (`agentSessionId`).
- **When.** `sessionStart` fires once, at TUI start, before the first prompt:
  - In c1 (a new folder with `--trust`, and the first start on a fresh config folder), the report
    came 10.4 s after `agent start`.
  - In c3 (a new folder, no `--trust`), nothing came while the trust dialog was open. The report
    came 2.3 s after the `a` key.
  - In c5 (a trusted folder), the `agent start` reply already had `agent_session`.
  - A prompt does not fire it again (c1: one line after a turn). The id stayed the same after the
    first prompt (unlike agy).
- **Not on resume.** `--resume=<id>` fired no `sessionStart` (c2, c4, c7): no line in the probe
  log, `agent_session: null`, also after a turn in the resumed chat (c2).
- **Not after `/clear`.** In c4, `/new` (the menu runs `/clear`, "Start a new chat session") made a
  new chat folder `22a695a2-…` with no `sessionStart`. A pane that Herdr had named keeps the old id.
  `/fork` was not measured. It is the same process in a new chat ([cursor-column](cursor-column.md)
  §7), so it is likely the same.
- **No integration** (c0 on 2026.11.22, c6 on 2026.11.30): `agent: "cursor"`, `agent_status`
  `idle`, `agent_session: null`, also after a prompt (c0). Herdr's claude integration (v9, live
  `~/.claude/hooks/herdr-agent-state.sh`) skips a Cursor payload (`"CURSOR_VERSION" in os.environ
  or "cursor_version" in hook_input`) [S]. So the Claude bridge does not name a Cursor pane.

### A report that hage could send itself [M]

`herdr pane report-agent-session --source herdr:cursor --agent cursor --seq <time_ns>
--agent-session-id <id> <pane>` bound a resumed pane (c7). Herdr ignored the same call with
`--source hage`, and with `herdr:cursor` but no `--seq`. The command also takes `-- <resume argv>`
"after a Herdr restart" [S] (`--help`). This uses Herdr's own source name, so it is a workaround,
not a contract.

## Q2. Pane start

### Start and readiness [M]

- `herdr agent start <name> --kind cursor --pane <id> -- <args>` runs `cursor-agent <args>` and
  returns `agent_status: "idle"`, `interactive_ready: true` in about 4 s.
- **Herdr says ready while the trust dialog is open** (c0, c3). This is not the same as claude and
  agy, which gave `agent_not_ready` ([herdr-pane-spawn](herdr-pane-spawn.md) item 4). So hage
  cannot see the dialog from the `agent start` result.
- **First start on a fresh config folder.** On this network, the first start blocked the chat for
  241 s (c0, after `a`). Cursor's plugin load ran `git fetch … cursor/plugins.git` over
  `ssh git@github.com`, which hung here (`CursorPluginsAgentSkillsService load completed
  durationMs 241016` in `/tmp/cursor-agent-logs-<uid>/session-…-<pid>-1.log`). Later starts took
  2 to 10 s. This is an effect of this machine's network, not of Herdr.

### Trust [M]

The "⚠ Workspace Trust Required" dialog shows in every new folder: `▶ [a] Trust this workspace`
(selected first) and `[q] Quit`. `a` (or Enter) accepts. The chat (`meta.json`) and the
`sessionStart` report come after the answer. `--trust` skips the dialog (c1, c5, c6).

### Mode [M]

| hage mode | argv | What the TUI shows |
|---|---|---|
| `default` | no flag | A shell call that is not in the allowlist opens "Run this command?" (Run once (y), add to allowlist (tab), Run Everything (shift+tab), Skip (esc or n)). Herdr shows `agent_status: "blocked"` while it is open (c3). |
| `plan` | `--plan` (also `--mode plan`, `--help` [S]) | Footer "Plan (shift+tab to cycle)" (c4). `/clear` drops back to agent mode (c4). |
| `auto`, `bypassPermissions` | `--force` (`-f`, `--yolo`) | Footer "Run Everything" (c2, c5). The shell call ran with no dialog (c5). |

`--force` and `--plan` also work with `--resume` (c2, c4).

### Added folders: `--add-dir` [M]

Measured 2026-12-01 on cursor-agent 2026.12.01-2cce722, in a scratch HOME with a Keychain link and
a scratch `CURSOR_CONFIG_DIR` (no write to the live `~/.cursor`). The flag is in `--help`. A read of
a file outside the folder worked with no flag, under the default gate. A write into an added folder
with the default gate was blocked, as the write without the flag was. With `--force`, a write
outside the folder worked with and without the flag. So `--add-dir` changed no outcome, and hage does
not pass it (#816).

### Model and effort [M]

- `--model <listed id>` is accepted (c1 `composer-2.5`, c2 `gpt-5.3-codex-low`).
- A **partial** bracket form exits at once: `--model 'gpt-5.3-codex[reasoning=medium]'` printed
  "Cannot use this model: gpt-5.3-codex[reasoning=medium]. Available models: …", and Herdr's
  `agent start` ended in `timeout`.
- A **full** variant string is accepted: `'gpt-5.3-codex[reasoning=medium,fast=false]'` showed
  "Codex 5.3 Medium". So in a pane, effort is set only by a listed flat id (`gpt-5.3-codex-high`)
  or by a full variant string with every parameter of the model. The effort parameter id differs
  by model (`reasoning`, `reasoning_effort`, `effort`: [cursor-acp](cursor-acp.md) §6).
- **`--model` is global and persistent in a TUI too.** After c2 the config folder's
  `cli-config.json` had `model`, `selectedModel` `{modelId: "gpt-5.3-codex", parameters:
  [{reasoning: low}, {fast: false}]}`, `modelSelectionHistory` and `hasChangedDefaultModel: true`.
  The next TUI, started with no `--model` (c3), started on "Codex 5.3 Low". After c4 the file
  said `reasoning: medium`. A pane runs on the user's `~/.cursor`, so a pane start with a model
  changes the model that the user's own `cursor-agent` uses next. The ACP path has the same
  effect, but hage avoids it there with its own config folder (#785, [cursor-acp](cursor-acp.md)
  Summary 1). A pane cannot do that, because its chat must be in the user's `~/.cursor`.
- Also, c0 (live config, no `--model`) rewrote the live `~/.cursor/cli-config.json` at start
  (its mtime is the start time). The content was not compared.

### When the chat id is known [M]

- **New chat**: Cursor makes the id at start, after the trust answer (`meta.json`, the log line
  `conversationClassification.init {"conversationId": …}`). `sessionStart` reports it at that time.
  So hage learns it from Herdr at start. The sweep learns it only at the first prompt, when the
  TUI holds `store.db` ([cursor-column](cursor-column.md) §4).
- **Id chosen first**: `cursor-agent create-chat` prints a uuid and writes no files. Then
  `--resume=<that id>` in a pane started that chat, and its turn went into that folder (c4). But
  this is a resume, so Herdr never names the pane.
- **First prompt on argv**: `cursor-agent [options] [prompt...]`, "Initial prompt for the agent"
  [S] (`--help`). Not measured in a pane. The runs here sent prompts with `herdr agent prompt`.

## Q3. Resume in a pane, and SIGTERM

- **[M] Continue**: c1 (a TUI) wrote a chat with the answer "kiwi" and was ended by SIGTERM. c2 ran
  `--resume=<c1 id> --model gpt-5.3-codex-low --force` in the same folder. The pane showed the
  earlier turn. "Which single word did you reply last time?" was answered "kiwi". The footer
  showed "Codex 5.3 Low" (the flag beats the chat's `composer-2.5`) and "Run Everything". The
  turn went into the same chat folder. The folder was trusted, so there was no dialog.
- **[M] No Herdr report on resume** (above). The pane stays `agent_session: null`.
- **[M] SIGTERM** (2026.11.30): the TUI exited in 0.336, 0.349, 0.354, 0.339 and 0.340 s (fresh,
  after a turn, and resumed TUIs). One resumed TUI, after a turn with `--force`, took 1.032 s.
  On 2026.11.30 the pane showed no "To resume this session" line, which 2026.11.22 printed
  ([cursor-column](cursor-column.md) §7). The `worker-server` stays alive after the TUI.
- An ACP session cannot open in a terminal by id (#782), so all of this is for terminal chats only.

## Q4. Herdr's entry and hage's entries together [M]

The p2 project hooks file had Herdr's `sessionStart` entry and hage's `sessionStart --standing`,
`preToolUse`, `postToolUse`, `postToolUseFailure` and `stop` entries. In c5 (`--trust --force`):

- Herdr bound the pane (`agent_session.value` = the chat id), and the `agent start` reply already
  had it.
- hage's stand-in got `hook.standing` (`sessionStart`, the chat id). The probe standing text
  reached the model: asked for "the codeword from your instructions", it replied
  `PINEAPPLE815`.
- hage's stand-in got `hook.permission` for `preToolUse`, `postToolUse` and `stop`, each with
  `herdrPane: "w4:p1"` and the chat id. The shell call ran.
- Neither hook broke the other. Cursor runs all hooks of an event in parallel and merges the
  replies ([cursor-hooks](cursor-hooks.md)). Herdr's script prints nothing, and hage's
  `additional_context` was delivered.
- [S] hage's shim sends `herdrPane` only on `hook.permission`, not on `hook.standing`
  (`~/.hage/cursor-hook.py`). So hage's own hook can bind a waiting pane row
  (`daemon._session_for_hook`) at the first tool event, not at start.
- This was measured in a project hooks file. The user file `$HOME/.cursor/hooks.json` takes part
  in the same parallel run ([cursor-hooks](cursor-hooks.md), "Order of the list" [S]). Both
  installers keep the other's entries (Herdr: measured above; hage: #788).

## For the build

- **`herdr_join_field = "agentSessionId"`**, as claude, agy and codex. It names a pane only when
  Herdr's optional cursor integration is installed and the chat started in that pane. A resumed
  chat, or one after `/clear`, gets no name.
- **`pane_start`** (`agent_session_id=None` for a new chat; hage learns it from Herdr at start,
  or from the sweep or hage's hook at the first prompt or tool call):
  - `default`: `cursor-agent [--model <m>] [prompt]`
  - `plan`: `cursor-agent --plan [--model <m>] [prompt]`
  - `auto`, `bypassPermissions`: `cursor-agent --force [--model <m>] [prompt]`
  - resume (a moved chat): `cursor-agent --resume=<id> <mode flags> [--model <m>]`,
    `agent_session_id=<id>`
  - Trust: as the claude and agy precedent, hage does not pass `--trust`. The user answers the
    dialog in the pane. Herdr shows the pane as ready even while the dialog is open, so hage
    cannot wait for the dialog through `agent start`. The id comes when the dialog is answered.
- **Model and effort in a pane**: `--model <m>` with a listed id. Effort only as a listed flat id
  or a full variant string. A partial `[effort=…]` makes Cursor exit. **Decision for Max**:
  `--model` in a pane writes the user's `~/.cursor/cli-config.json` default model. The #785
  precedent is that hage never changes the user's global Cursor model. The proposal is that
  `pane_start` and `resume_argv` refuse a model or effort config for cursor, and say why. The
  alternative is to accept the change of the user's default.
- **`resume_argv`**: keep `["cursor-agent", f"--resume={id}"]` (CLI chats only; `None` for an ACP
  session). If the model decision allows it, add `--model` from the row's config. A `-p` or
  `--force` that the old argv had goes through `terminal_mode`.
- **`terminal_mode`**: `--force`, `-f` or `--yolo` gives `auto`; `--plan`, `--mode plan` or
  `--mode=plan` gives `plan`; otherwise `None` (the gate also depends on `approvalMode` in
  `cli-config.json`, so no flag does not prove `default`).
- **Hand over**:
  - **Take over: no.** hage drives Cursor only over ACP, and ACP cannot load a CLI chat (#782,
    separate stores).
  - **Move to Herdr: yes.** SIGTERM (about 0.34 s), then `cursor-agent --resume=<id>` in a pane.
    Herdr does not name that pane. hage keeps it by its own pane id (`spawned` in
    `web/terminal.py`). Optionally hage can name it with `herdr pane report-agent-session --source
    herdr:cursor --seq <ns> --agent-session-id <id>`, which borrows Herdr's source name (a
    decision).
  - **Fork into hage: no.** The CLI forks only with `/fork` in the TUI, and ACP has no
    `session/fork` (`-32601`).
- **Cannot be built**:
  - A Herdr join for a resumed chat, or after `/clear`, through Herdr's integration: Cursor fires
    no `sessionStart` there.
  - An id chosen before start that Herdr also names: `create-chat` plus `--resume` works, but
    fires no `sessionStart`.
  - A partial bracket effort.
  - Take over and Fork into hage (above).
- **Others**:
  - `hage doctor` may show Herdr's cursor integration state (`herdr integration status`, the
    `cursor:` line) as a hint, because the Herdr join needs it.
  - Concern 9: Cursor updated itself to `2026.11.30-6facbbb` during this research. Record it and
    re-check the column facts that depend on the version (the resume line on exit changed).

## Side effects of this research

- c0 ran with the live `~/.cursor`. It made the chat
  `~/.cursor/chats/ef32711e…/2c01ec8d-…`, the trust file of folder p0 under `~/.cursor/projects/`,
  and it rewrote `~/.cursor/cli-config.json` at start (Cursor did this; the file was not edited by
  hand). Cursor updated itself to `2026.11.30-6facbbb` during or after c0. The live
  `~/.cursor/hooks.json` and `~/.claude/settings.json` were only read. Their user-level entries
  (Superset, Orca, task hooks) ran in every run. The hage entries in them stepped aside
  (`HAGE_STARTED=1`, `--skip-if-key cursor_version`).
- All other chats, the test `cli-config.json`, and Herdr's integration files are under
  `~/Data/hage-notes/cursor-support/scratch/herdr815/`.
- The `h815` Herdr server was stopped and deleted. The stand-in socket and the TUIs were stopped
  by exact pid. No Cursor process was left. The live Herdr session and the live `~/.hage` daemon
  were not used.

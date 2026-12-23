# opencode in a Herdr pane: join, pane start, resume and the shared service

> Research for ticket [#994](https://github.com/maxxhuang/hage/issues/994), part of map
> [#990](https://github.com/maxxhuang/hage/issues/990). Measured on this machine (macOS, arm64) on
> 2026-12-21 with `herdr 0.9.3` and `opencode v2.6.6` (`~/.opencode/bin/opencode`, the official
> installer). It fills the opencode cells of the "Start in a Herdr pane", "Model and effort in a
> pane", "Hand over" and "Herdr join" rows of Part 2 of
> [`adding-a-coding-agent.md`](../agents/adding-a-coding-agent.md). Background:
> [opencode-column](opencode-column.md), [opencode-acp](opencode-acp.md),
> [opencode-plugins](opencode-plugins.md), [cursor-herdr](cursor-herdr.md),
> [herdr-pane-spawn](herdr-pane-spawn.md).

Tags:

- **[M]** measured for this ticket, with `opencode v2.6.6` and `herdr 0.9.3`, and the command named.
- **[S]** read from a file that a tool writes, from `--help`, or from the v2.6.6 source (tag v2.6.6,
  path named at the fact).
- **[D]** read from docs. No [D] fact is used here.
- **[I]** inferred from [M] and [S] facts; not measured.

## Method

- **Isolated Herdr.** All Herdr steps ran in a named session `h994`, a headless server (`herdr
  --session h994 server`, socket `~/.config/herdr/sessions/h994/herdr.sock`), in one workspace
  `RESEARCH-994-opencode` made for this research. At the end the workspace was closed, the server
  stopped and the session deleted. The user's Herdr session (not running) and its workspaces were
  not used.
- **Scratch OpenCode home.** Every pane had `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`
  and `XDG_CACHE_HOME` under `<scratch>/home/`, set with `herdr workspace create --env` or `herdr
  pane split --env`, plus `OPENCODE_DISABLE_AUTOUPDATE=1` and `HAGE_STARTED=1`. `HOME` stayed
  real. The scratch service port was set first (`opencode service set port 49994`), so a
  default-mode TUI could not reach the default port 49374 or the user's service.
- **A scripted model.** OpenCode, its TUI, server, service, tools, permission rules and plugins ran
  for real. The model was a scripted OpenAI-compatible server on `127.0.0.1:47994` (the one from
  [opencode-plugins](opencode-plugins.md), with a `WAIT<n>` rule that delays the reply by n
  seconds), as the provider `hvfake` (models `scripted`, `scripted2`) in the scratch
  `opencode.json`. Reasons: the free models hit their quota ([opencode-acp](opencode-acp.md)), and
  the `claude-agent` provider runs a `claude` child that may run the user's Claude Code hooks,
  which talk to the live hage daemon ([opencode-column](opencode-column.md)). No Anthropic,
  OpenCode or Google model was called.
- **Herdr's integration.** `HOME=<scratch>/fakehome herdr integration install opencode` wrote the
  integration into a scratch HOME (§5), and its files were copied into the scratch
  `$XDG_CONFIG_HOME/opencode/`. Runs a1 to a7 had no integration; runs b1 to r3 had it.
- **Driving.** `herdr agent start <name> --kind opencode --pane <id> -- <args>`, `herdr agent
  prompt [--wait]`, `herdr pane send-keys` (`C-c`, `Escape`, arrows, `Enter`), `herdr pane read`,
  `herdr pane get`, and a 0.2 s poll of `herdr pane get` that logs each change of `agent_status`
  and `agent_session`. SIGTERM went to an exact TUI pid after a check that its parent was the
  pane's shell, with a 5 ms poll for the exit. The store was read with `sqlite3 -readonly`.
- **[M, not logged]** marks a number or a process fact that was read from the terminal during the
  run and has no saved output in the evidence: the SIGTERM exit times, the `agent start` return
  times, the process groups and `herdr pane process-info`.

Runs:

| Run | Folder | Mode | argv after `opencode` | Integration |
|---|---|---|---|---|
| a1 | p1 (new) | standalone | `--standalone` | no |
| a2 | p1 | standalone | `--standalone -s <a1 id>` | no |
| a3 | p2 (new) | standalone | `--standalone -s ses_hage994chosen0001` | no |
| a4, a4b | p2, p5 (new) | standalone | `--standalone -p "<text>"` | no |
| a5, a6 | p3 (new) | standalone | `--standalone`; then `--standalone --auto -s <a5 id>` | no |
| a7 | p6 (new) | standalone | `--standalone`, with `OPENCODE_CONFIG_CONTENT` | no |
| b1, b2, b3 | p7, p7, p7 | standalone | `--standalone`; `--standalone -s <b1 id>`; `--standalone -s ses_hage994chosen0002` | yes |
| c1, c2 | p9, p10 (new) | default (service) | none | yes |
| c3, c4 | p9, p10 | default | `-s <c1 id>`, `--auto -s <c1 id>`, `-s <c2 id>` in two panes | yes |
| c5 | p11 (new) | default | none, with `OPENCODE_CONFIG_CONTENT` | yes |
| r1 | p10 | standalone, then default | `--standalone -s ses_hage994term0001`; then `-s <same>` | yes |
| r3a, r3b | p13 (new) | default, then standalone | `-s ses_hage994homeb0001` with `XDG_DATA_HOME` = a second data home | yes |

## Facts that change the plan

1. **A default-mode pane is only a view.** In default mode the TUI joins (or starts) the shared
   service, and the service runs the turns. Ending the TUI mid-turn did not end the turn (§4). A
   second TUI can open the same session at any time and follows it live. So "Move to Herdr" for a
   service session needs no SIGTERM and no hand-over: `opencode -s <id>` in a pane opens a second
   view, and the user's own TUI may stay open. A pane TUI with the user's folders joins the desktop
   app's service [I] (§4).
2. **Herdr names the pane for a resumed session.** With Herdr's integration (a TUI plugin since
   integration version 13), `opencode -s <id>` is named at start, and a new session at its first
   prompt; the name follows `/new` (§5). This differs from Cursor, where a resumed chat stays
   unnamed. The integration works in standalone and default mode, because the plugin runs in the
   TUI process.
3. **No model or agent flag for the TUI, and the env path works only with `--standalone`.**
   `OPENCODE_CONFIG_CONTENT={"model": …, "default_agent": "plan"}` set the model and the plan agent
   in a `--standalone` pane and wrote no user file; in default mode the service ignored it (§2,
   §4). So a pane start with a model, an effort or `plan` must use `--standalone`.
4. **A first prompt on argv (`-p`) ran on the wrong model** (two of two, §2). A pane start must type
   the first prompt after the TUI is ready, not pass `-p`.
5. **`--auto` belongs to the TUI, not to the session.** An `--auto` TUI approved every ask of the
   session it showed, also asks that another TUI's prompt made and an ask that was already open
   (§4). So a pane started with `--auto` on a session that the user also has open approves the
   user's asks in that session.
6. **The service runs a session's tools with the environment of the TUI that uses it** (the whole
   environment except the server password), not the service's own (§4). `HERDR_PANE_ID`,
   `HAGE_STARTED` and any pane variable reach the session's tools. The service's own environment
   is the one of the TUI that started it, which can be a pane that no longer exists.
7. **The wrong data home makes a second session with the same id.** A default-mode TUI with a hage
   `XDG_DATA_HOME` but the user's `XDG_STATE_HOME` joined the user's service, did not find the id,
   and its first prompt made a new session with that id in the service's store (r3a). A session
   that hage made in its own data home opens in a pane only with `--standalone` and that
   `XDG_DATA_HOME` (r3b).
8. **No trust or first-run dialog**, so `agent start` is ready in about 3.5 s [M, not logged], with no
   `agent_not_ready` (§1).

## Summary

| Row | opencode v2.6.6 in a Herdr pane (herdr 0.9.3) |
|---|---|
| Herdr kind | `--kind opencode`; Herdr runs `opencode <args>` from the pane's shell; `agent: "opencode"` with no integration |
| Herdr join | `agentSessionId`: `{kind: "id", source: "herdr:opencode", value: "ses_…"}`, only with `herdr integration install opencode` (writes `$HOME/.config/opencode/`, not `$XDG_CONFIG_HOME`); new session: at the first prompt; `-s <id>`: at start; follows `/new` |
| Ready | `idle`, `interactive_ready` in 3.4 to 3.9 s [M, not logged]; no trust or first-run dialog |
| Mode | `default`: no flag; `auto` / `bypassPermissions`: `--auto` (TUI-wide for the shown session); `plan`: `OPENCODE_CONFIG_CONTENT={"default_agent":"plan"}` with `--standalone` only |
| Model | no flag; `OPENCODE_CONFIG_CONTENT={"model":"<provider>/<model>"}` with `--standalone` only; writes no user file; effort not measured |
| First prompt | type it after start (`herdr agent prompt`); `-p` ran on another model |
| Chosen id | `-s ses_<any>`: the row is made at the first prompt with that id |
| Resume | `opencode [--standalone] -s <id>`: history shown, turns go to the same row |
| Service | default mode joins the registered service or starts it (it outlives the TUI and the pane); another version replaces it [S] |
| Hand over | service session: open a second view (`opencode -s <id>`), no SIGTERM; standalone TUI: SIGTERM (0.07 to 0.17 s [M, not logged], its `serve --stdio` child exits too), then `opencode -s <id>` |
| SIGTERM mid-turn, standalone | the step is stored as aborted, but no `idle` message is written, so the row stays busy and suspended (`time_busy > time_idle`, `time_suspended` set); a later prompt from a default-mode pane cleared it |
| Exit text | Ctrl-C: `Session <title>` / `Continue  opencode -s <id>`; SIGTERM: none |

## 1. Pane start, readiness and first-run dialogs

- **[M] `herdr agent start <name> --kind opencode --pane <id> -- <args>`** runs `opencode <args>`
  through the pane's shell (the pane's `PATH` from the user's shell setup finds
  `~/.opencode/bin/opencode`; the agent's own shell had no `opencode` on `PATH`). It returned
  `agent_status: "idle"`, `interactive_ready: true` in 3.6 to 3.9 s [M, not logged], with `argv: ["opencode",
  "--standalone"]` and `terminal_title: "OpenCode"`.
- **[M] No trust dialog and no first-run dialog**, in a new folder and on a fresh scratch home (run
  a1, folder p1, no store yet). The TUI shows its prompt bar (`Ask anything…`) and the footer
  `Build · <model> <provider>` at once.
- **[M] Herdr knows the agent with no integration**: `agent: "opencode"`, and its screen detection
  went `working` and back to `idle` for an 8 s turn. `agent_session` stayed `null` (no
  integration, §5). The terminal title became `OC | <session title>` after the first turn.
- **[M] A very short turn is not seen.** A 38 ms turn ended before Herdr saw `working`, and
  `herdr agent prompt --wait` returned `agent_prompt_stalled` ("no observed working or blocked state
  within 5000 ms"), though the turn ran. This was the scripted model (Method); a real model turn is
  longer.
- **[M, not logged] Process tree with `--standalone`**: the pane's foreground process is `opencode
  --standalone` (its own process group); its one child `opencode serve --stdio --port 0` is in
  another process group, so `herdr pane process-info` lists only the TUI.
- **[M] The private server has the pane's environment.** A shell tool call in a standalone pane
  printed `pane=w1:p1 herdrenv=1 hs=1` for `echo pane=$HERDR_PANE_ID herdrenv=$HERDR_ENV
  hs=$HAGE_STARTED`.

## 2. Mode, model and agent in a pane

The TUI flags are only `--standalone`, `--server <url>`, `--auto`, `-c`, `-s <id>` and `-p <prompt>`
[S] (`opencode --help`). There is no `--model` and no `--agent` flag for the TUI (`run` has
`-m` and `--agent`).

| hage mode | argv | What the TUI showed [M] |
|---|---|---|
| `default` | no flag | With a config rule `{"action": "shell", "resource": "echo hvask*", "effect": "ask"}`, the call `echo hvask1` opened `△ Permission required` / `$ echo hvask1` / `Allow once  Always allow  Reject` in the pane. Herdr's screen detection showed `agent_status: "blocked"` (no integration). Reject ended the turn `interrupted`. With no ask rule, the default `build` agent asks nothing ([opencode-acp](opencode-acp.md)). |
| `auto`, `bypassPermissions` | `--auto` | Footer `Build auto`. The same `echo hvask2` ran with no dialog (run a6, with `-s <id>`). `--help`: "Auto-approve permissions that are not explicitly denied" [S]. |
| `plan` | no flag; the content config `{"default_agent": "plan"}` in `OPENCODE_CONFIG_CONTENT` | Footer `Plan · …`; the session row has `agent = plan` (run a7, `--standalone`). |

- **[M] Model in a pane by the content config.** `OPENCODE_CONFIG_CONTENT={"default_agent":"plan",
  "model":"hvfake/scripted2"}` in the pane's environment, with `--standalone`: footer `Plan · Scripted
  Two`, and the session row has `model = {"id": "scripted2", "providerID": "hvfake"}`, `agent =
  plan`. In the scratch config and state folders the run wrote only `prompt-history.jsonl` (no
  `model.json`, no `cli.json`, no `opencode.json` change). So, unlike Cursor's `--model`, this does
  not change the user's default model. Effort was not measured (the scripted model has no variants;
  `run` takes `-m provider/model#variant` [S]).
- **[M] A first prompt on argv (`-p`) ran on another model.** In folder p2 (a4) and a new folder p5 (a4b), `opencode
  --standalone -p "<text>"` sent the prompt at start, but the session was made with
  `google-vertex/muse-ember-1.1`, not the configured `model` (`hvfake/scripted`), two times out of
  two (runs a4, a4b). The turn failed at once ("Session failed … Google Application Default
  Credentials … does not exist"; no network call was made), and the next prompt in that TUI stayed on
  that model. Without `-p`, a new TUI in a new folder used the configured model (run a5). The Google
  provider is offered because the pane's shell setup exports Google variables [I]. So a hage pane
  start must not pass the first prompt with `-p`; it can type it with `herdr agent prompt` once
  the pane is ready.
- **[M] Prompt history.** Each prompt typed into a TUI (also through `herdr agent prompt`) goes into
  `$XDG_STATE_HOME/opencode/prompt-history.jsonl`, the user's TUI prompt history.

## 3. Resume in a pane, chosen ids and exit

- **[M] Resume**: `opencode --standalone -s <id>` in a pane (run a2) showed the earlier turns of
  the session, and a new prompt went into the same `session_v2` row (13 messages after, `seq` 44 to
  51 new).
- **[M] A chosen new id**: `opencode --standalone -s ses_hage994chosen0001` in a new folder (run a3)
  made no `session_v2` row at start (3 s later: none). The first prompt made the row with exactly
  that id. Source: "A missing --session ID becomes the ID of the session the first prompt creates"
  [S] `packages/cli/src/commands/handlers/default.ts`.
- **[M, not logged] SIGTERM** to the TUI pid (`opencode --standalone`): the TUI and its `serve --stdio` child
  both exited in 0.169 s (a1, idle, after three turns) and 0.073 s (a first a3 start, idle, no turn; see Side effects). The pane
  printed nothing after SIGTERM, and Herdr's agent list became empty.
- **[M] Ctrl-C** (`herdr pane send-keys <pane> C-c`, one press, idle TUI) exited at once and printed
  `Session <title>` and `Continue  opencode -s <id>`.
- **[M] SIGTERM mid-turn, standalone (r1).** SIGTERM 3 s into a 20 s turn: the TUI and its
  `serve --stdio` child exited in 0.101 s [M, not logged]. The row stayed busy and suspended (`time_busy` >
  `time_idle`, `time_suspended` = `time_busy`). Unlike `kill -9`, which leaves a `running` tool
  part ([opencode-column](opencode-column.md) §4), SIGTERM aborts the step: the private server wrote
  `finish: "error"`, `error: {type: "aborted", message: "Step interrupted"}` on the cut assistant
  message 3.2 s after the prompt. Only the `idle` message is missing, so the busy mark stays. A
  default-mode TUI then opened it with `-s <id>` (the running service did not continue it; only a
  service boot does, [opencode-column](opencode-column.md)) and showed the stored abort as
  `interrupted`. A
  new prompt from that pane ran, wrote `idle` `succeeded`, and cleared `time_suspended`.
- **[M] A session in another data home (r3).** A session made by `run --standalone` with a second
  `XDG_DATA_HOME` (B):
  - a default-mode TUI with `XDG_DATA_HOME=B` and the scratch `XDG_STATE_HOME` joined the running
    scratch service (no new server process), showed the home screen (no session), and its first
    prompt made a second session `ses_hage994homeb0001` in the service's store, while store B kept
    its own (r3a);
  - `opencode --standalone -s <id>` with `XDG_DATA_HOME=B` showed B's history and continued it in
    store B (r3b).

## 4. The shared service: join, replace, Move to Herdr and Take over

These runs used the TUI with no `--standalone` (default mode) in the scratch home, with the scratch
service port set (`opencode service set port 49994`, Method). The user's service was not touched.

### Join or start [M][S]

- **[M] The first default-mode TUI starts the service.** `herdr agent start … --kind opencode`
  with no args (run c1) ran `opencode`; it started `opencode serve --service` on the scratch port
  49994 as its own child (own process group), and the TUI had no other child. `agent start` returned
  in 3.4 s [M, not logged]. When the TUI ended, the service stayed, with parent pid 1.
- **[M] Later TUIs join it.** A second default-mode TUI in another pane (run c2) started no server:
  the process list had one `serve --service` and two bare `opencode` TUIs.
- **[S] A TUI of another version replaces the service.** The TUI resolves the server with
  `mismatch: "replace"` and prints "Restarting background server (version mismatch)..."
  (`packages/cli/src/commands/handlers/default.ts`, `services/server-connection.ts`). `--standalone`,
  `--server <url>`, or the service setting `disabled: true` start a private server instead (same
  files). Not measured: only one OpenCode version is on this machine.
- **[M, metadata only] The desktop app's service is the one a TUI joins.** The user's
  `~/.local/state/opencode/service.json` (the registration that a default-mode TUI reads, [S]
  above) has the mtime of the desktop service's start (2026-12-20 20:18, the start time of PID
  22514, `…/rune-opencode.stable/cli/2.6.6-…/opencode-cli serve --service`). Its content was not
  read. So a default-mode `opencode` in a pane, with the user's folders, joins the desktop app's
  service [I], and a TUI of another version would restart it [I from S].

### The client's environment goes to the session [M][S]

- **[M]** A shell call in a session that a default-mode TUI made (run c2, pane `w1:p5`) printed
  that pane's `HERDR_PANE_ID`, not the one of the pane that started the service (`w1:p1`). A pane
  with an extra variable `HV_MARK=c5mark` (run c5) printed it too. So the service runs a session's
  tools with the environment of the TUI that uses it.
- **[S]** The TUI sends its whole environment, except `OPENCODE_PASSWORD` and
  `OPENCODE_SERVER_PASSWORD`, as the session environment (`Env.session()` in
  `packages/cli/src/env.ts`, sent by `session.environment` in `packages/cli/src/session-target.ts`;
  `environment: requestedServer === undefined ? Env.session() : undefined` in `default.ts`). The
  service keeps it in memory per session (`packages/core/src/session/environment.ts`).
- **[M] But the server-side config does not come from the pane.** The same pane with
  `OPENCODE_CONFIG_CONTENT={"default_agent":"plan","model":"hvfake/scripted2"}` (run c5) showed
  `Build · Scripted` and made a session with `agent = build`, `model = scripted`. The content config
  is read by the server process, and in default mode that is the service. So in default mode a pane
  cannot set the model or agent by environment; with `--standalone` it can (§2).

### A TUI is only a view of a service session [M]

- **[M] Ending the TUI does not end the turn.** In run c3, pane A (default mode) started an
  `WAIT20` turn; 3 s later SIGTERM ended the TUI in 0.074 s. The service ran on (parent now pid 1)
  and wrote the turn's `idle` message with `outcome = succeeded` 20 s after the prompt.
- **[M] Another TUI can open the session during the turn.** Pane B ran `opencode -s <id>` (default
  mode) 2 s after A ended. B showed the running turn (`⬝⬝⬝⬝ esc interrupt`) and then its end (`ok`,
  `20.0s`), with no new prompt. Herdr named pane B at start (`agent_session.value = <id>`), but its
  status stayed `idle` during that turn; Herdr's plugin did not see a turn that started before
  the TUI opened.
- **[M] Two TUIs on one session.** With pane A reopened on the same id, a prompt typed in pane B
  showed in A as it ran, and Herdr showed A `working`, then `idle`.
- **[M] `--auto` is a property of the TUI, and it answers asks for every client of the session it
  shows.** With pane A at `--auto -s <id>` and pane B plain on the same id, an ask-rule call from B
  (`echo hvask3`) ran with no dialog. With A closed, the same call from B (`echo hvask4`) opened the
  dialog and Herdr showed B `blocked`; then a new `--auto -s <id>` TUI in A answered that open ask
  within 4 s, and B went `idle`. An `--auto` TUI on session S did not answer an ask of another
  session (`echo hvask5` in pane B on another id: dialog, `blocked`). [S] The TUI takes `auto` from
  `--auto`, `--yolo` or `--dangerously-skip-permissions` (`default.ts`).

## 5. Herdr join: Herdr's opencode integration

### What the integration installs [M][S]

- `herdr integration install opencode` writes into `$HOME/.config/opencode/` and **ignores
  `XDG_CONFIG_HOME`** [M, not logged]: `herdr integration status` with `XDG_CONFIG_HOME=<scratch>` still printed
  `~/.config/opencode/plugins/herdr-agent-state.js`; with `HOME=<scratch home>` it printed the scratch
  path. OpenCode reads `$XDG_CONFIG_HOME/opencode/` [M] (`opencode debug paths`). For a user with a
  custom `XDG_CONFIG_HOME`, Herdr installs where OpenCode does not look [I].
- It stops with "opencode config directory not found at `$HOME/.config/opencode`. install opencode
  first" when that folder is missing [M].
- With the folder present it writes four things (integration version 13) [M]:
  - `plugins/herdr-agent-state.js`: a server plugin (`id: "herdr.opencode"`).
  - `herdr-tui-session.js`: a TUI plugin (`id: "herdr.opencode.session-selection"`), with a V1 `tui`
    and a V2 `setup` entry.
  - `herdr-opencode/tui.js`, which re-exports it, and the entry `"plugins": ["./herdr-opencode"]` in
    `cli.json` (the V2 TUI config, [S] `packages/cli/src/config/config.ts`).
  - the entry `"plugin": ["./herdr-tui-session.js"]` in `tui.jsonc` (the V1 TUI config).
- **It keeps other entries** [M]: with a `cli.json` that had `"theme"` and `"plugins":
  ["./hv-mine"]`, and a `tui.jsonc` with a comment, a theme and another plugin, the install appended
  its entry and kept the rest, the comment included. `herdr integration uninstall opencode` removed
  only its own files and entries, and left another file in `plugins/`.
- **Which part reports for a TUI** [S] (the installed files): the server plugin reports only when
  its process is `opencode run` or a `--mini` client (`ownsLocalLifecycle`); in `serve` (the
  service, or a TUI's `serve --stdio` child) it does nothing: "Shared servers and the TUI worker
  cannot identify their attached panes; their lifecycle belongs to each TUI". The TUI plugin runs in
  the TUI process. It needs `HERDR_ENV=1`, `HERDR_SOCKET_PATH` and `HERDR_PANE_ID`, polls the TUI
  route every 100 ms, and sends `pane.report_agent_session {source: "herdr:opencode", agent:
  "opencode", agent_session_id: <root session of the route>}`, then `pane.report_agent` with
  `idle`, `working` or `blocked` from the session events (asks and questions give `blocked`). A
  subagent child session is reported as its root.

### What the pane reports [M]

All with `--standalone` and the integration in the scratch config (runs b1 to b3):

- **Kind**: `agent_session: {agent: "opencode", kind: "id", source: "herdr:opencode", value:
  "ses_…"}`. The value is the `session_v2.id`, the id hage keys an OpenCode session on.
- **New session (b1)**: nothing at start (`agent start` reply: `agent_session: null`), because a
  new TUI has no session until the first prompt. The report came with the first prompt, 0.2 s
  before `working`. With the integration, Herdr's `working` and `idle` come from the plugin.
- **`/new` (b1)**: the pane kept the old id until the next prompt made the new session; then the
  value changed to the new id. So, unlike Cursor, Herdr follows a new session in the same TUI.
- **Resume (b2)**: `opencode --standalone -s <existing id>`: the `agent start` reply already had
  `agent_session.value = <id>` (1.1 s after start). Unlike Cursor, a resumed session is named at
  start.
- **Chosen new id (b3)**: `-s ses_hage994chosen0002` in folder p7: nothing at start; the report
  came with the first prompt, with exactly the chosen id.

- **[M] The pane's name clears when the TUI ends**: after SIGTERM, `herdr pane get` showed
  `agent: null`, `agent_session: null` within 0.5 s (c3).
- **[M] No integration, no name**: runs a1 to a7 kept `agent_session: null`, also after turns.
- **[S] The `claude-agent` child does not get the pane's session environment**: it is spawned with
  the server's own `process.env` plus its connection variables, `settingSources: []` and
  `settings: {disableAllHooks: true}` (`packages/core/src/plugin/provider/claude-agent/claude/
  query-options.ts`). In a `--standalone` pane the server has the pane's `HERDR_PANE_ID`; in default
  mode the service has the one of the pane that started it. Whether Herdr's Claude hook in that
  child can name an opencode pane as `herdr:claude` was not measured. [opencode-column](opencode-column.md)
  measured the user's Claude hooks running in that child, which the source above does not explain.

## For the build

- **`herdr_join_field = "agentSessionId"`**, as claude, agy, codex and cursor. It names a pane only
  with Herdr's optional opencode integration. `hage doctor` may show `herdr integration status`'s
  `opencode:` line as a hint, and warn when `XDG_CONFIG_HOME` is set to a folder other than
  `~/.config`, because Herdr then installs where OpenCode does not look.
- **`pane_start`** (hage chooses the id, `agent_session_id = ses_<…>`, because `-s` makes the row
  with that id at the first prompt):
  - `default`: `opencode -s <id>`
  - `auto`, `bypassPermissions`: `opencode --auto -s <id>`
  - `plan`, or a stored model: not at a new pane start. Decided by Max (2026-12-21): a new pane
    start uses default mode with the user's folders, so the session joins the shared service and is
    live in the desktop app. The only measured way to set them is `--standalone` with
    `OPENCODE_CONFIG_CONTENT={"default_agent": "plan", "model": "<m>"}` (fact 3), which would take
    the session out of the service.
  - A session that hage made (hage-owned `XDG_DATA_HOME`, #992) opens in a pane only with
    `--standalone` and that data home (fact 7).
  - No `-p`: type the first prompt with `herdr agent prompt` when `agent start` returns.
  - No trust step is needed.
- **Hand over**:
  - **Move to Herdr, a service session** (the user's default-mode TUI or the desktop app): `opencode
    -s <id>` in a pane, with the user's folders, in default mode. Nothing is ended, and the
    concern-18 rule (hage never signals the service) holds. Do not add `--auto`: it would approve the
    user's asks in that session.
  - **Move to Herdr, a standalone TUI**: SIGTERM the exact TUI pid (≈0.1 s [M, not logged]), then `opencode -s
    <id>` in a pane. Mid-turn, the cut step is stored as aborted and the row stays suspended until
    the next prompt or service boot.
  - **Move to Herdr, a session hage made** (hage-owned `XDG_DATA_HOME`, #992): `opencode --standalone
    -s <id>` with hage's `XDG_DATA_HOME`; default mode would make a second session with the same id
    in the user's store (fact 7). The sign-in lives in the data home ([opencode-acp](opencode-acp.md)),
    so the pane uses hage's sign-in.
  - **Take over: none** for a service session, on the codex daemon precedent (#384): the service
    runs the turns, and hage drives only its own `opencode acp` in its own data home. Not measured:
    `opencode acp` with the user's data home on a session that the service holds (two writers).
- **`resume_argv`**: `["opencode", "-s", id]` (default mode, the user's folders) for a session of
  the user's store; `["opencode", "--standalone", "-s", id]` with hage's `XDG_DATA_HOME` for a
  session hage made.
- **`terminal_mode`**: `--auto`, `--yolo` or `--dangerously-skip-permissions` gives `auto`;
  otherwise `None` (`plan` comes from config, not argv).
- **Processes**: a pane's TUI is `opencode [flags]` (the foreground process); with `--standalone`
  its `serve --stdio --port 0` child is in another process group; in default mode the service has
  no tty and outlives the pane (closing the pane that started it left it running).

## Not measured

- A real model in a pane. The scripted model makes a turn in 20 ms to 20 s on demand; with it a
  38 ms turn gave `agent_prompt_stalled`, which a real turn would not.
- Effort in a pane (the scripted model has no variants), and whether a `model` value with a
  `#variant` is accepted in the content config.
- Version mismatch (`mismatch: "replace"`): only v2.6.6 is on this machine.
- A default-mode TUI with hage's own `XDG_STATE_HOME` as well as its `XDG_DATA_HOME`: it would find
  no registration and start a service on the default port, which the user's service holds
  ([opencode-column](opencode-column.md)) [I].
- The user's own service and desktop app: not joined, by rule. That a pane TUI joins it rests on
  the registration file's mtime and the source.
- The `claude-agent` provider in a pane (see §5, last item).
- Linux.
- Herdr's `report-agent-session` workaround: not needed, because the integration names a resumed
  session.

## Side effects of this research

- **One run used the user's OpenCode folders.** A pane made with `herdr pane split` without `--env`
  did not get the workspace's `--env` variables (a Herdr fact: `workspace create --env` applies to
  the panes it makes, not to a later split). In it, `opencode --standalone -s
  ses_hage994chosen0001` ran for about 20 s on the user's `~/.local/share`, `~/.local/state`,
  `~/.config` and `~/.cache` (TUI 54991, private server 54993), with no prompt, and was ended by
  SIGTERM (0.073 s). After it, read with `sqlite3 -readonly`: no `session_v2` row with that id or a scratch folder in the user's
  store; `~/.local/state/opencode/prompt-history.jsonl` and the folder `~/.local/state/opencode/locks`
  had new mtimes (content not read; the TUI rewrites the history file at start [I]); the user's
  `opencode.log` had a new mtime; `~/.config/opencode` and `~/.cache/opencode` had no new files. The
  user's service (PID 22514) was not contacted (`--standalone`). All later panes got the variables
  with `pane split --env`.
- Scratch files: everything else is under `<scratch>/opencode-research/herdr/` (homes, projects,
  logs, scripts).
- Processes, all started by this research and ended by exact pid or their own command: the `h994`
  Herdr server (42873, `herdr --session h994 server stop`, then `herdr session delete h994`); the
  scripted model (42855, then 45473, `kill`); the scratch service 70612 and its `opencode-pty`
  70812 (`opencode service stop` in the scratch home); every TUI (Ctrl-C or SIGTERM) and its
  `serve --stdio` child. No process of this research is left. The user's service PID 22514 and its
  `opencode-pty` child ran on.
- The user's Herdr session, the live `~/.hage` daemon and the user's `~/.config/opencode` were not
  used; Herdr's integration was installed only into scratch HOMEs.

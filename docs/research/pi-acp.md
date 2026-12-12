# pi over ACP: every route, and what a hage pi driver would need

Question (Max): "pi can support ACP by installing a plugin or extension. Do research on it."

Researched 2026-10-11. Builds on `docs/research/acp-foreign-sessions.md` (branch
`research/acp-foreign-sessions`), and two private notes
(agent control surfaces, session restore by id), not in the public tree.

Tags: **[O]** observed on this machine · **[R]** read in a primary source (path or URL) ·
**[I]** inferred.

Versions [O]: installed `pi` 0.80.3 (`/opt/homebrew/bin/pi` →
`@earendil-works/pi-coding-agent`), latest on npm 1.1.0 (2026-10-07). `@mariozechner/pi-coding-agent`
is deprecated at 0.73.1 (*"please use @earendil-works/pi-coding-agent instead"*) [O `npm view`].

---

## Answer

- **pi itself has no ACP**, in 0.80.3 or in 1.1.0. `pi --help` modes are `text | json | rpc`.
  No `acp` token in the shipped `dist/*.js`, `docs/`, `README.md` or `CHANGELOG.md` of either
  version [O grep]. The upstream maintainer refuses it: on issue #10389 (ACP for Pi Durable)
  `badlogic` wrote *"no, that is something you can build yourself on top of it."*
  [R https://github.com/earendil-works/pi/issues/10389]. #7320 and #10496 (other ACP asks) were
  closed not-planned [R].
- **A "pi extension" does not give ACP.** Every pi package found with `acp` in its keywords
  (`pi install npm:…`) is the *other* direction: pi as an ACP **client** that drives Gemini,
  Antigravity, Cursor, Devin (`pi-acp-agents`, `pi-acp-delegate`, `pi-gemini-acp`,
  `pi-cursor-acp-provider`, …) [O `npm search`]. Packages that do serve ACP (`@geohar/pi-acp`,
  `@ttiimmaahh/pi-xcode`) ship a **separate bin** next to their extension [O `npm view … bin pi`].
  So ACP for pi is always a separate adapter process. It never attaches to a live pi TUI.
- **The standard route is the third-party adapter `pi-acp`** (svkozak). It is the one entry
  for pi in the official ACP registry and agent list. It wraps `pi --mode rpc`. It writes
  sessions into pi's normal store, and `session/load` opens a session that plain `pi` created.
  **It does not run on the installed pi 0.80.3** (needs ≥ 0.81.0, measured failure below).
- In-process alternatives exist (`@openma/pi-acp`, `@automatalabs/pi-acp`). They have
  `session/resume` and `session/fork`, but they are weeks old, with 1 and 7 GitHub stars.

## Options

| # | Route | Maintainer | Version / maturity | How it works | ACP methods | Writes to pi's store? | Loads a TUI session? | Evidence |
|---|---|---|---|---|---|---|---|---|
| 0 | Native `pi --mode acp` | earendil-works (upstream) | **does not exist** (0.80.3, 1.1.0) | — | — | — | — | [O] help + grep; [R] issue #10389 |
| 1 | **`pi-acp`** (npm), github.com/svkozak/pi-acp | Sergii Kozak (one person) | 0.0.34 (2026-09-24), first 2025-12-20; 723 stars, 195 forks, 85 open issues. README: *"MVP-style adapter … Expect some minor breaking changes."* In the **ACP registry** (`id: pi-acp`, `npx pi-acp@0.0.34`) and the agent list ("Pi via pi-acp adapter") | spawns `pi --mode rpc --no-themes [--session <file>]` per session (`dist/index.js:131-132`); one live session per adapter process (`closeAllExcept`, :746, called in new/load) | `initialize`, `session/new`, `session/load` (with history replay), `session/list` (unstable cap), `session/delete` (unstable, deletes the file), `session/prompt`, `session/cancel`, `session/set_mode` (= thinking level), `session/set_config_option`, `unstable_setSessionModel`, `authenticate` (no-op). **No** `session/resume`, `session/fork`, `session/close` (all `-32601` [O]) | **Yes**: pi writes it; plus a side map `~/.pi/pi-acp/session-map.json` | **Yes** by id: map first, then a scan of `<agentDir>/sessions/**/*.jsonl` headers (`findStoredSession` :1916, `listPiSessions` :1633) [R+O] | [R] tarball, README; [O] measured; registry JSON https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json; https://agentclientprotocol.com/get-started/agents |
| 2 | `@openma/pi-acp` (bin `openma-pi-acp`), github.com/openma-ai/pi-acp | `cfenv` | 0.1.7 (2026-10-09), created 2026-09-18, 1 star | **in-process** on the pi 1.1.0 SDK (`createAgentSessionRuntime`); needs Node ≥ 22.19 | README + dist: `initialize`, `new`, `load` (full replay), `resume`, `unstable_forkSession` (whole or up to one message), `close`, `delete`, `list`, `prompt`, `cancel`, `set_config_option`, `authenticate`, steering ext. *"the adapter adds no tool approval modes"*; extension `confirm`/`select` → elicitation or `request_permission` | Yes (*"reuses … `~/.pi/agent` … sessions"*) | Yes (*"started in the editor can be `/resume`d in the terminal and vice versa"*) | [R] tarball README + `dist/*.js` method names; not run |
| 3 | `@automatalabs/pi-acp` (bin `pi-acp`), github.com/agentprism/agentprism-workflows | Automata Labs | 0.9.4 (2026-09-24), created 2026-07-16, 7 stars; Apache-2.0 | in-process, embeds pi SDK **0.87.1** | README: new, load, resume, fork, close, list (uses `SessionManager.open/forkFrom/list/listAll`); steering, `_session/loaded_turn`; one `request_permission` call site | Yes (pi's `getAgentDir()`) | Yes [I from `SessionManager.open`] | [R] tarball; not run |
| 4 | `pi-acp-rs`, github.com/AndPuQing/pi-acp | `puqingla` | 0.5.2 (2026-09-22), 1 star | Rust binary; starts `pi` per session (like #1) | not read | [I] yes | [I] | [R] npm readme |
| 5 | Forks of #1: `@josephjohncox/pi-acp` 0.20.0 (Zed write gating), `@touchtechclub/pi-acp` 0.2.0, `@hobby0524/pi-acp`, `@gugu-acp/pi-acp`, `@geohar/pi-acp`, `pi-acp-jetbrain` | various | days to weeks old, 0-1 stars | as #1 | as #1 plus patches | as #1 | as #1 | [O] `npm search`, `npm view` |

## What was measured (pi-acp 0.0.34)

All in the scratch dir. Nothing was installed globally. The real `~/.pi/agent/settings.json` and
`auth.json` md5 sums are the same before and after. No file was left in the real
`~/.pi/agent/sessions` and no `~/.pi/pi-acp` was made. Setup: `HOME=<scratch>/home` (so the
side map lands in scratch), `PI_CODING_AGENT_DIR=<scratch>/agent` (a settings file plus a symlink
to the real `auth.json`), `PI_ACP_PI_COMMAND=<wrapper>` that runs pi with `--no-extensions
--no-skills --no-context-files`. Driver: a small Python ndjson client.

1. **Fails on the installed pi 0.80.3.** `session/new` →
   `-32603 "pi get_available_thinking_levels failed: Unknown command: get_available_thinking_levels"`
   [O]. That RPC command came in pi 0.81.0 (`CHANGELOG.md`, pi 1.1.0, `## [0.81.0]`) [R]. README:
   *"`pi` v0.81.0+ installed"* [R]. All later steps used pi 1.1.0 installed in scratch.
2. **`initialize`** (0.1 s): `agentInfo {name: pi-acp, version: 0.0.34}`,
   `loadSession: true`, `sessionCapabilities {list, delete}`, `mcpCapabilities {http:false, sse:false}`,
   one auth method `pi_terminal_login` (type `terminal`) [O].
3. **`session/new`** (1.2-1.9 s, one `pi --mode rpc` spawn). **ACP `sessionId` = pi's own session
   id** (`get_state.sessionId`, :771), a UUIDv7 such as `01a12924-50b3-73d9-8c7d-1b3cbc664223`.
   File: `<agentDir>/sessions/--<cwd with / → ->--/<ISO-ts>_<id>.jsonl`, header
   `{"type":"session","version":3,"id":…,"cwd":…}`. That is the layout that hage's pi reader
   (`SESSIONS_ROOT = "~/.pi/agent/sessions"`, `omp_identity`) already reads [O].
4. **`session/prompt`**: no turn finished with a model reply. Every credential on this machine
   failed at the provider: `openai-codex` gave *"usage limit has been reached"*, `gpt-5.4`
   and `gpt-5.4-mini` are *"not supported when using Codex with a ChatGPT account"*, and the
   `openai` key has *"no credits remaining"* [O]. pi still wrote the user entry and an
   assistant entry with `stopReason:"error"`. **pi-acp answered `stopReason: "end_turn"` and sent
   no error text to the client** (:1008 and :2498 map `"error"` to `end_turn`) [O+R]. A client
   cannot tell a failed turn from an empty answer.
5. **`session/list`**: returned the session with its cwd and the first prompt as title [O].
6. **`session/load` of a pi-acp session, in a new adapter process**: replayed the old user turn as
   `user_message_chunk`, returned in 0.2 s, and the next prompt was appended **to the same
   file**, `parentId` chained to the last entry. The file went from 6 to 8 lines. No new file [O].
7. **`session/load` of a session that plain pi created** (`pi -p` 0.80.3, so not in the side
   map): found by the store scan, history replayed, next turn appended to the same file [O].
8. **Wrong cwd is accepted.** `session/load` of that session with another project's cwd
   succeeded. The turn was appended to the original file (header cwd unchanged). The side map
   now records the wrong cwd [O]. pi's tools would run in the wrong directory [I].
9. **The other way round**: pi 0.80.3 `--session <id>` appended to a file that pi-acp/pi 1.1.0
   had written (8 → 10 lines) [O]. So the TUI can reopen ACP-made sessions.
10. `session/resume`, `session/fork`, `session/close` → `-32601 Method not found` [O].

Not measured (no working model): tool calls, a permission request, cancel during a turn.

## Permissions

- **pi-acp has no tool permission gate.** `requestPermission` is called only for pi extension
  UI requests (`extension_ui_request` with `method: "confirm"` or `"select"`, :1295-1395).
  `confirm` maps to options `yes` (`allow_once`) and `no` (`reject_once`) (:640). `input` and
  `editor` are cancelled with a chat note [R].
- pi itself has no gate either (hage: `pi.py` *"pi has no gate"*). pi's docs show the way to
  make one: an extension `tool_call` handler that calls `ctx.ui.confirm(...)` and returns
  `{ block: true }` (pi 1.1.0 `docs/extensions.md:169-176`). A handler failure blocks the tool
  (:260) [R]. Over pi-acp, that `confirm` becomes `session/request_permission` [R+I].
  **So a hage gate for pi = a pi extension (hage could ship it next to `hage_extension.ts`) +
  pi-acp.** Not measured.

## Side effects a hage user would see

- **pi's defaults do not change** (corrected by #552). pi-acp's `set_mode` and
  `set_config_option` call pi RPC `set_thinking_level` / `set_model` (:224, :240, :2708, :2726).
  pi writes a `thinking_level_change` / `model_change` entry into the session file only; it
  calls `setDefaultModelAndProvider` / `setDefaultThinkingLevel` only under `{persist: true}`,
  which only the TUI's `Ctrl+S` passes. The settings file md5 was the same before and after
  [O, #552]. An earlier reading of this note said the opposite; it was wrong.
- **The user's pi extensions load** in the adapter's pi child: pi-acp passes no
  `--no-extensions` (:131) [R]. That includes hage's own pi extension, so the hage daemon would
  get a `session_start` from the ACP child [I]. That gives liveness for free, but hage must not
  treat that row as foreign.
- **A network call per new session**: the startup notice runs `pi --version` and
  `npm view @earendil-works/pi-coding-agent version` (:2890-2896). It checks the `pi` on PATH,
  not `PI_ACP_PI_COMMAND` (it said "installed v0.80.3" while it drove 1.1.0) [O+R].
- **No live check / lock.** `loadSession` closes the id only inside its own process (:2527).
  If the pi TUI still has the session open, both append to one file [R+I], the same two-writer
  risk as `acp-foreign-sessions.md` §3.

## What a hage pi-over-ACP adapter would need (vs `adapters/omp.py`)

omp.py drives `omp acp` with the shared `AcpClient` (`acp_client.py`), `new_session`,
`load_session`, then `resume_session`, a gate set on argv, and `set_config_option`. A `PiAcpAdapter`
can reuse most of that. The differences:

1. **Command and prerequisite.** Spawn `pi-acp` (pinned: `npx -y pi-acp@0.0.34`, or a local
   install). It needs **pi ≥ 0.81.0** on PATH (or `PI_ACP_PI_COMMAND`). `preflight` must check
   `pi --version` and refuse below 0.81. The installed pi is 0.80.3 today.
2. **Capabilities.** `create=True, load=True, resume=False, fork=False, set_config=True`.
   `resume_session` goes only through `session/load` (it replays history; hage must drop the
   replayed chunks). Fork stays hage-side (`pi --fork <id>`, see `pi-fork-compaction.md`).
3. **One session per process.** pi-acp closes all other sessions on every new/load. hage must
   spawn one adapter process per session (omp.py already does: one `_connect` per session).
4. **Gate.** Nothing on argv. Either declare `Gate(coverage="none")` honestly, or ship a hage
   pi extension with a `tool_call` → `ctx.ui.confirm` handler and map
   `session/request_permission` (`toolCallId: "pi-ui-<id>"`, `kind: "other"`,
   `rawInput.method: "confirm"`) to hage's ask surface. The ask would carry the extension's
   title/message, not the tool's structured input.
5. **Errors.** Read the turn's real outcome from the transcript (assistant `stopReason: "error"`,
   `errorMessage`), because pi-acp reports `end_turn`.
6. **cwd.** Pass the session header's own cwd on load. pi-acp does not check it.
7. **Settings.** `set_config_option` (`model`, `thought_level`) changes the session only, so
   hage states its config with it after `session/new` and `session/load` (#592).
8. **Session identity.** ACP id = pi id = the file-name suffix and header `id`, so the existing
   pi reader joins the rows with no mapping. The side map `~/.pi/pi-acp/session-map.json` can be
   ignored (it is a cache; the store scan is the fallback).
9. **Liveness.** Before `session/load` of a foreign id, use the held hage-extension socket to
   check the TUI is gone (same rule as omp).

## Risks

- **Third party, one maintainer**, 0.0.x, "MVP", "expect breaking changes" [R README]. Upstream
  pi refuses to own ACP [R #10389], so it will stay third party.
- **Version coupling.** pi-acp calls pi RPC commands that change across pi versions (it broke on
  0.80.3 [O]). The in-process adapters pin a pi SDK (`@automatalabs` 0.87.1, `@openma` ^1.1.0), so
  they run a *different pi* from the user's TUI against the same store [R].
- **Supply chain.** `npx -y pi-acp` without a pin runs whatever is latest. Pin the version.
- **No permission gate** without extra work (above). With pi-acp alone, every tool runs.
- **Silent failures** (`end_turn` on error) [O].

## Decisions for the user

1. **Driver or no driver.** Build a pi driver over pi-acp (create + load only), or keep pi
   read-only as now.
2. **Upgrade pi.** pi-acp needs pi ≥ 0.81.0. The installed one is 0.80.3. Upgrade to 1.1.0
   (session format is still v3 [R `docs/session-format.md`], so hage's reader should keep
   working), or pick an in-process adapter that brings its own pi.
3. **Which adapter.** pi-acp (registry entry, most used, wraps your own `pi`, no resume/fork) vs
   `@openma/pi-acp` (fuller ACP: resume, fork, close; brand new; bundles pi 1.1.0 SDK).
4. **Gate.** Accept "pi gates nothing" in hage, or ship a hage pi extension that asks through
   `ctx.ui.confirm` so pi-acp turns it into `session/request_permission`.
5. **Retest with a working model.** Tool calls, the permission path and cancel were not measured
   because no credential worked today (Codex usage limit; OpenAI key without credits).

## Measured for the driver (#155, 2026-10-12)

pi 1.1.0 (upgraded globally), pi-acp 0.0.34 (`npm i -g pi-acp@0.0.34`), model `openai-codex`
`gpt-5.5`. Driver: a Python ACP client, then hage's own tests (`tests/test_pi_driver.py`,
`test_real_agents.py -k pi`, `test_ask_lifecycle.py -k A-pi`).

1. **Tool calls** stream as `tool_call` (`pending`, with `rawInput`; bash with a `terminal`
   content) → `tool_call_update` `in_progress` → `completed` / `failed`. Call ids look like
   `call_<x>|fc_<y>`. Two `read` calls in one batch run in parallel [O].
2. **A gate from an extension works.** An `-e` extension's `tool_call` handler that awaits
   `ctx.ui.confirm(title, message)` makes pi-acp send `session/request_permission` with
   `toolCallId: "pi-ui-<uuid>"`, `kind: "other"`, `rawInput {method: "confirm", title, message}`,
   options `yes` (`allow_once`) and `no` (`reject_once`). The real call's `tool_call` frame comes
   **before** the ask. `no` → the handler returns `{block: true, reason}`, and the call ends
   `failed` with the reason as its text; the model goes on [O]. In `--mode rpc`, `ctx.hasUI` is
   `true` and `ctx.mode` is `"rpc"` [O].
3. **Built-in tools carry no annotations** (`read`, `bash`, `powershell`, `edit`, `write`, `grep`,
   `find`, `ls` all `annotations: undefined`), so a gate must name the read-only ones [O].
4. **Cancel during a tool**: `session/cancel` aborts the running bash (`"Command aborted"`, call
   `failed`), and the prompt returns `stopReason: "cancelled"` at once [O].
5. **Prompt during a turn: queued** as the next turn. pi-acp writes `Queued message (position 1).`
   at once and `Starting queued message. (0 remaining)` when the first turn ends, both as
   `agent_message_chunk`; each prompt returns its own `end_turn` [O]. pi RPC has a `steer`
   command, which pi-acp does not use [R pi `docs/rpc.md`].
6. **`session/load` in a new process** replays every turn (user text, tool calls with their
   results, agent text), then the next prompt appends to the same file [O]. Startup took about
   6 s (pi start plus the update notice's `npm view`).
7. **Startup notes** (`buildStartupInfo`, the update notice) come as an `agent_message_chunk`
   after `session/new` returns, outside any turn; the same text is in the response's
   `_meta.piAcp.startupInfo` [R `dist/index.js` 2060-2095].
8. The user's global pi extensions and context files load in the adapter's pi (the model read
   `KNOWLEDGE.md` because of the user's `AGENTS.md`) [O].

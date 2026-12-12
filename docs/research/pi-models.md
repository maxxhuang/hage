# pi: model and effort inventory, spawn flags, live change and observation

> Research for ticket [#552](https://github.com/maxxhuang/hage/issues/552), part of map
> [#204](https://github.com/maxxhuang/hage/issues/204). Measured on this machine on
> 2026-11-14 against pi 1.1.0 (`/opt/homebrew/bin/pi`, `@earendil-works/pi-coding-agent`) and
> pi-acp 0.0.34 (`/opt/homebrew/lib/node_modules/pi-acp/dist/index.js`, 3102 lines). Builds on
> `docs/research/pi-acp.md` (#155) and the adapter docstring in
> `app/src/hage/extensions/pi/adapter.py`.

Each fact has a tag:

- **[M]** measured here on 2026-11-14. The probes (`p1` … `p4`) are in "Probes" at the end.
- **[S]** read from source. `pi/` = `/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent/`
  (1.1.0), `acp/` = `/opt/homebrew/lib/node_modules/pi-acp/dist/index.js` (0.0.34),
  `hage/` = `app/src/hage/extensions/pi/`.
- **[D]** read from pi's shipped docs, `pi/docs/*.md` (1.1.0), or pi-acp's `README.md`.
- **[U]** read upstream: the pi CHANGELOG on GitHub
  (`raw.githubusercontent.com/earendil-works/pi/refs/heads/main/packages/coding-agent/CHANGELOG.md`).

Versions: installed pi 1.1.0; npm latest 1.5.2 (2026-11-10) [U]. Installed pi-acp 0.0.34; npm
latest 0.0.34 (2026-09-24) [M `npm view`]. Nothing in the real `~/.pi/agent` was changed: every
probe ran with `--no-session` in a scratch `PI_CODING_AGENT_DIR` (settings copied, `auth.json`
linked), and the md5 of both settings files is the same before and after.

## Summary

**The premise of #155 does not hold on pi 1.1.0.** pi RPC `set_model` and `set_thinking_level`,
which pi-acp's `set_config_option` and `set_mode` call, change the session only. They write a
`model_change` or `thinking_level_change` entry into the session file and do **not** touch
`~/.pi/agent/settings.json` [M p3][S]. pi persists a default only when the caller passes
`{persist: true}`, and the only such callers are the TUI's `Ctrl+S` paths. The note in
`pi-acp.md` ("pi then calls `settingsManager.setDefaultModelAndProvider`") read the lines inside
the `if (options.persist)` guard. The CHANGELOG dates the session-scoped behaviour to 0.84.3
(#5263) [S `pi/CHANGELOG.md:633,669`], before the version hage pins.

So hage has two clean per-session paths, both measured, neither touching pi's defaults:

1. **At spawn, argv**: `--model <provider>/<id> --thinking <level>` appended in the
   `PI_ACP_PI_COMMAND` script that hage already writes per spawn. pi-acp passes the child
   `process.env` and only `--mode rpc --no-themes [--session <path>]`, so the script is the one
   place for extra argv [S `acp/:131-138`]. Measured: `pi --mode rpc --model openai-codex/gpt-6-sol
   --thinking low` starts on that model and level [M p2]. On a `session/load` the flags win over
   the model and level recorded in the session [S `pi/dist/core/sdk.js:87-123`].
2. **Live, ACP**: `session/set_config_option {configId: "model" | "thought_level", value}` or
   `session/set_mode {modeId: <level>}` → pi RPC `set_model` / `set_thinking_level` → session
   entry only [S `acp/:2703-2733`, `pi/dist/modes/rpc/rpc-mode.js:365-390`].

| Question | Answer |
|---|---|
| Inventory, no session | `pi --list-models [search]`: a text table (provider, model, context, max-out, thinking yes/no, images), models whose provider has credentials; no JSON flag [M p1][S `pi/dist/cli/list-models.js`] |
| Inventory, live | pi RPC `get_available_models` (all models with credentials) and `get_available_thinking_levels` (levels of the **current** model); pi-acp returns both as `configOptions` and `modes` in the `session/new` and `session/load` replies [S][M p2] |
| Effort depends on model | yes: `getSupportedThinkingLevels(model)`; `["off"]` without reasoning; `max` only on some models; a request above the model's top is clamped [S `pi/dist/core/agent-session.js:2053,2090`][M p3] |
| Values | model `provider/id` (53 here, two providers); efforts `off, minimal, low, medium, high, xhigh, max` [D `cli.md:70`] |
| Default | settings `defaultProvider`/`defaultModel`/`defaultThinkingLevel` (`medium` when unset); here `openai-codex/gpt-6-luna`, `high` [M][D `settings.md:11-13`] |
| Spawn, hage-driven today | nothing: `config` is accepted and dropped; `set_mode`/`set_config_option` are stubs behind undeclared capabilities [S `hage/adapter.py:266-270, 299, 513-545`] |
| Spawn, pane | new: `pi --model <provider>/<id>[:<level>] [--thinking <level>]`; resume: `pi --session <id>` with the same flags; without flags a resume restores the recorded model and level [D `cli.md:65-70`, `models.md:35`][S `sdk.js`] |
| Live change | ACP as above; TUI `/model`, `/thinking` (session-scoped; `Ctrl+S` persists), `Ctrl+P` cycles [D `models.md:29-33`]; pi-acp maps `/thinking` to the mode selector and has no `/model` [D pi-acp README:162-163] |
| Mid-turn | the RPC handlers have no streaming guard; the next request uses the new model [S `rpc-mode.js:365-390`]; not measured over ACP mid-turn |
| Observe | session entries `model_change {provider, modelId}`, `thinking_level_change {thinkingLevel}`, and every assistant `message` with `provider`, `model`, `api`, `thinkingLevel`; pi takes the last on the active branch [D `session-format.md:91-110`][S `session-manager.js:146-160`][M p4] |

## 1. Inventory

**Without a session: `pi --list-models [search]`** [M p1]. It prints a table with the columns
`provider model context max-out thinking images`, sorted by provider then id, and exits
(`pi/dist/cli/list-models.js:23-60`). The rows come from `modelRuntime.getAvailable()`, so only
models whose provider has usable credentials appear (`auth.json`, an API-key variable, or
`models.json`) [S][D `models.md:27`]. Here that is 53 rows: 44 `openai` and 9 `openai-codex`. The
`thinking` column is `model.reasoning`. `main.js:720` runs it with a 15 s abort signal for the
catalog refresh; `PI_OFFLINE=1` skips the network and uses the cached catalog [D
`environment-variables.md`, `models.md:15`]. There is no JSON output; a program parses the table or
uses the RPC path. An optional fuzzy search argument filters on `provider id`.

**Live: pi RPC** (`pi --mode rpc`, also with `--no-session`) [M p2]:

- `get_available_models` → `{models: [Model...]}` from `modelRuntime.getAvailableSnapshot()`
  (`rpc-mode.js:382-384`). Model keys measured: `api, baseUrl, compat, contextWindow, cost, id,
  input, maxTokens, name, provider, reasoning, type`; the current model also carries
  `inputLimits` and `thinkingLevelMap`.
- `get_available_thinking_levels` → `{levels: [...]}` for the **current** model
  (`agent-session.js:2090-2094`: `getSupportedThinkingLevels(this.model)`; all seven when no model
  is set; `["off"]` for a model without reasoning [D `rpc-commands.md:309-325`]). There is no
  RPC that gives the levels of a model that is not current: a program calls `set_model` first
  (session-scoped, see §5) and then asks.
- `get_state` → `model` (full object or absent) and `thinkingLevel` [D `rpc-commands.md:155-185`].

**Live: pi-acp.** The `session/new` and `session/load` replies carry `configOptions`, `models` and
`modes` (`acp/:2072-2085, 2546, 2641`). `getSessionConfiguration` (`:2749-2758`) builds them from
the three RPC calls above:

- `configOptions[0]` (`unshift`ed when any model exists): `{type: "select", id: "model",
  category: "model", currentValue: "<provider>/<id>", options: [{value: "<provider>/<id>",
  name: "<provider>/<name>"}...]}` (`:2777-2790`, `MODEL_CONFIG_ID = "model"` at `:1837`).
- `configOptions[1]`: `{id: "thought_level", category: "thought_level", name: "Thinking",
  currentValue: <level>, options: [{value: <level>, name: "Thinking: <level>"}...]}`
  (`:2761-2776`, `THOUGHT_LEVEL_CONFIG_ID = "thought_level"` at `:1838`).
- `modes`: the same levels as ACP modes, `{currentModeId, availableModes: [{id, name:
  "Thinking: <id>"}]}` (`:2742-2748`).

This needs a live ACP session (one `pi --mode rpc` spawn, 1.2-1.9 s in `pi-acp.md`). The
`thought_level` options are those of the session's current model, so after a model change
pi-acp re-sends them (`config_option_update`, §5).

**Config.** `~/.pi/agent/settings.json` holds the defaults, not the inventory: `defaultProvider`,
`defaultModel`, `defaultThinkingLevel`, `modelThinkingLevels` (per `provider/modelId`),
`enabledModels` (patterns, same format as `--models`) [D `settings.md:11-16`]. Here the keys
present are `defaultModel`, `defaultProvider`, `defaultThinkingLevel` plus unrelated ones [M].
`.pi/settings.json` in the project overrides it after project trust [D `configuration.md:3,30`].
`models.json` adds custom endpoints [D `models.md:47`]. The catalog itself is bundled and
overlaid from pi.dev (`pi update --models`) [D `models.md:15`].

**Hard-coded.** The effort vocabulary is a constant,
`["off", "minimal", "low", "medium", "high", "xhigh", "max"]` (`pi/dist/core/virtual-models.js:6`,
`provider-composer.js:47`) [S].

## 2. Values

- **Model id.** pi RPC takes `{provider, modelId}`; pi-acp and the CLI take `provider/id`
  (pi-acp also accepts a bare id and looks the provider up, `acp/:2850-2870`; `--model` also takes
  a fuzzy pattern and a `:<thinking>` suffix [D `cli.md:65-66`]). The 53 ids here are in the
  `pi --list-models` output of p1; for example `openai-codex/gpt-6-luna`, `openai-codex/gpt-6.1-sol`,
  `openai-codex/gpt-5.3-codex-spark`, `openai/gpt-4o` (no reasoning).
- **Efforts.** `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` [D `cli.md:70`,
  `settings.md:13`]. `xhigh` and `max` are exposed only when the selected model supports them
  [D `rpc-commands.md:283`]. Measured: `openai-codex/gpt-6-luna` → all seven;
  `openai-codex/gpt-5.3-codex-spark` → six (no `max`); `set_thinking_level max` on it was clamped to
  `xhigh` (`agent-session.js:2053-2055`) [M p3].
- **Default.** Thinking: `defaultThinkingLevel`, `"medium"` when unset [D `settings.md:13`].
  Model, for a new session (`model-resolver.js:473-536`, `findInitialModel`): (1) `--model`,
  (2) the first scoped model (`--models` or `enabledModels`; skipped on a resume), (3) the settings
  default if its provider has credentials, (4) the first available model with credentials [S].
  Here: `openai-codex/gpt-6-luna`, `high` [M settings.json, `get_state` in p2].
- **On a model switch** the level becomes: an explicit level > `modelThinkingLevels[provider/id]`
  > the global default, then clamped (`agent-session.js:2096-2110`). Measured: after
  `set_model` back to `gpt-6-luna` the level went from `xhigh` to `high` [M p3].

## 3. Spawn, hage-driven

**Today's path is incomplete.** `create_session(..., config=...)` and `resume_session(...,
config=...)` take `config` and never read it (`hage/adapter.py:513-545, 547-590`).
`static_capabilities` declares `create, prompt, cancel, load, resume` and no `set_config` or
`set_mode` (`:299`); `set_mode` and `set_config_option` are stubs that `require` those undeclared
capabilities (`:266-270`). `_connect` spawns `pi-acp` with `PI_ACP_PI_COMMAND=<script>`, and the
script is `exec <pi> -e <gate> "$@"` (`:505-511, 609`). The adapter docstring (`:14-15`) states the
#155 premise.

**pi-acp offers no model parameter.** The child argv is `--mode rpc --no-themes [--session
<path>]` (`acp/:131-132`); the only documented variable is `PI_ACP_ENABLE_EMBEDDED_CONTEXT`
[D README:116-118]; `getPiCommand(process.env.PI_ACP_PI_COMMAND)` is the one hook (`:3042`). The
child inherits `process.env` (`:134-138`).

**Per-session paths that leave pi's defaults alone, measured:**

- **(a) argv in the `PI_ACP_PI_COMMAND` script.** `pi --mode rpc --no-session --model
  openai-codex/gpt-6-sol --thinking low` → `get_state` reported `gpt-6-sol`, `low`; the scratch
  settings file was unchanged [M p2]. `--model` becomes `options.model` (`main.js:366-378`) and
  `createAgentSession` takes it before the session's recorded model and before the settings
  default (`sdk.js:87-99`); `--thinking` is taken before the recorded level (`sdk.js:118-123`) and
  re-applied after creation (`main.js:687-690`). Neither writes settings:
  `setDefaultModelAndProvider` and `setDefaultThinkingLevel` run only under `if (options.persist)`
  (`agent-session.js:1951-1956, 2057-2061`), and the `persist: true` callers are in
  `interactive-mode.js` only (`:4286, 4446, 5078`) [S]. hage already writes one script per gate
  state; the model and level go into it (one script per gate, model, level), or the script reads
  variables hage puts in the spawn env. This works for `session/new` and `session/load` alike;
  on a load it overrides what the session recorded, so hage should add the flags only when the
  user chose a model for that session.
- **(b) ACP after `session/new`.** `session/set_config_option {configId: "model", value:
  "<provider>/<id>"}` and `{configId: "thought_level", value: <level>}` → pi RPC `set_model` /
  `set_thinking_level` → `session.setModel(model)` with no `persist`, which appends a
  `model_change` entry and applies the level rule of §2 (`rpc-mode.js:365-372, 389`;
  `agent-session.js:1944-1960`). Measured over RPC: two `set_model` and one
  `set_thinking_level`, settings md5 unchanged [M p3]. Over ACP the same calls were not run in
  a live session; the mapping is read in `acp/:2712-2733`.
- **(c) Resume.** `session/load` → `pi --session <path>` restores the session's own
  `model_change` / assistant entries (`sdk.js:84-99`; "Resuming the session restores them
  without changing defaults for new sessions" [D `models.md:35`]).

Two more paths exist and are worse: a per-session `PI_CODING_AGENT_DIR` (its own
`settings.json`, but also its own `auth.json`, extensions and sessions store), and a project
`.pi/settings.json` with `defaultModel` (per cwd, needs project trust) [D `configuration.md`].

## 4. Spawn, pane

- **New**: `pi --model <provider>/<id>` (or a pattern, or `--provider <name> --model <id>`), with
  `:<level>` on the model or `--thinking <level>`; `--thinking` wins over the suffix and is clamped
  [D `cli.md:60-70`]. `--models <patterns>` scopes `Ctrl+P` cycling [D `cli.md:71-72`].
- **Resume**: `pi --session <id|path>` (also `--session-id <id>`, which creates the id if absent,
  `-c`, `-r`) plus the same flags. With no flags the recorded model and level come back; with
  flags the flags win (`sdk.js:87-123`) [S][D `cli.md:84-96`].
- Neither flag writes settings (§3). hage's pane resume argv is `["pi", "--session", <id>]`
  (`hage/adapter.py:320-325`); `pane_start` returns `None` ("hage starts no pi session in a pane",
  #186, `:349-355`).

## 5. Live change

- **ACP (pi-acp)**: `session/set_config_option` (`acp/:2712-2733`): `model` → `setSessionModel`
  (`provider/id` or bare id, `:2850-2870`) → RPC `set_model`; `thought_level` → RPC
  `set_thinking_level`; any other id → `invalidParams`. `session/set_mode {modeId}` is the
  thinking level (`:2703-2711`); `unstable_setSessionModel {modelId}` is the model (`:2696-2700`).
  Each then sends `current_mode_update {currentModeId}` and `config_option_update
  {configOptions}` with the fresh levels of the new model, and `set_config_option` returns
  `{configOptions}` (`:2835-2848`). A model change also re-sends `usage_update`
  (`publishContextUsage`) [D README:29].
- **What pi does**: `set_model` looks the model up in the available snapshot (`Model not found`
  otherwise), checks credentials (`No API key for <provider>/<id>`), sets `agent.state.model`,
  appends `model_change`, sets the level by the §2 rule; `set_thinking_level` clamps and appends
  `thinking_level_change` only when the level changes (`agent-session.js:1944-1960, 2048-2068`).
  No default is written [M p3]. The `/model` and `/thinking` TUI commands do the same, and
  `Ctrl+S` in their pickers is the only persist [D `models.md:29-31`, `slash-commands.md:12-13`;
  S `interactive-mode.js:4286, 4446, 5078`]. pi-acp: `/model` is "not implemented (use the model
  selector UI in Zed)", `/thinking` "maps to 'mode' selector" [D README:162-163].
- **Mid-turn**: the RPC handlers carry no `isStreaming` check (`rpc-mode.js:365-390`); the change
  takes effect on the next provider request. Upstream 1.3.0 and 1.5.0 add cache-keeping
  mid-conversation level changes for GPT-6 models and fixes for Claude mid-conversation changes
  [U]. A mid-turn change over a live ACP session was not run here.
- **Shell tools** of the session see `PI_PROVIDER`, `PI_MODEL`, `PI_REASONING_LEVEL`, resolved per
  command [D `environment-variables.md:23-31`].

## 6. Observe

- **Session file** (`~/.pi/agent/sessions/--<cwd>--/<ts>_<id>.jsonl`, `hage/adapter.py`
  `SESSIONS_ROOT`): the header `{type: "session", version, id, cwd, timestamp}` has no model [M
  p4]. The model lives in `model_change {provider, modelId}` and `thinking_level_change
  {thinkingLevel}` entries, and in each assistant `message` as `message.provider`,
  `message.model`, `message.api`, `message.thinkingLevel` [D `session-format.md:91-110`]. pi's
  own rule (`session-manager.js:146-160`, `getSessionContextSettings`): walk the active branch
  from the root; the last `model_change` or assistant message sets the model, the last
  `thinking_level_change` the level. A virtual model is only in `model_change`; assistant
  messages name the physical model that answered (`sdk.js:84-86`) [S][D `session-format.md:99`].
  The sample file [M p4] has `model_change openai-codex/gpt-6-luna` at line 2,
  `thinking_level_change high` at line 3, and assistant entries with `provider openai-codex,
  model gpt-6-luna, api openai-codex-responses, thinkingLevel high`. A session started with
  `--model` on an existing file gets a `model_change` when the branch implies another model
  (`agent-session.js:288-300`, `_recordSelection`).
- **Before the first reply** there is no file (pi writes it at the first reply,
  `hage/adapter.py` `has_conversation`), so the only source is the `configOptions`
  `currentValue` in the `session/new` reply, or RPC `get_state`.
- **hage today** reads no model field from pi files: `app/src/hage/adapters/pi_family.py` has no
  `model_change`, `thinkingLevel` or `message.model` reader [M grep].

## Upstream since 1.1.0 [U]

1.5.2 is current. Relevant entries: 1.5.0 "GPT-6.1 Terra ... mid-conversation thinking-level
changes, and thinking `off`", "Changed the default OpenAI model from `gpt-5.5` to `gpt-6.1-sol`",
"Fixed `--model <provider>/<id>` failing for provider IDs containing slashes"; 1.5.1 "The default
model for the `anthropic` provider is now Claude Opus 5.5", "resuming a session restoring an old
thinking level after `/tree` navigated to before a `/thinking` change"; 1.4.0 and 1.3.0 add
`xhigh`/`max` to more models and per-model level fixes. Nothing changes the paths above. pi-acp
has had no release since 0.0.34.

## Probes

All with `PI_OFFLINE=1`, `--no-session --no-extensions --no-skills --no-context-files
--no-themes`, cwd a scratch folder, `PI_CODING_AGENT_DIR` a scratch copy of the agent dir
(`settings.json` copied, `auth.json` symlinked, `models-store.json` copied). The settings md5
was taken before and after each probe.

- **p1** `pi --list-models` → 54 lines (header + 53 models).
- **p2** `pi --mode rpc ...` then `get_state`, `get_available_thinking_levels`,
  `get_available_models`; once more with `--model openai-codex/gpt-6-sol --thinking low`.
- **p3** `pi --mode rpc ...` then, one at a time: `get_state`; `set_model openai-codex
  gpt-5.3-codex-spark`; `get_available_thinking_levels`; `set_thinking_level max`; `get_state`;
  `set_model openai-codex gpt-6-luna`; `get_available_thinking_levels`; `get_state`. The RPC
  replies to `set_model` are asynchronous: a `get_state` sent at once can answer before the
  switch, so a driver must wait for each reply.
- **p4** one hage test session file under `~/.pi/agent/sessions/--private-tmp-hage-ra-...--/`,
  read for entry types and model fields only.

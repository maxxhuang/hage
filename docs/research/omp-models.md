# omp: where its models and efforts come from, and how a choice is applied

> Research for ticket [#551](https://github.com/maxxhuang/hage/issues/551), part of map
> [#204](https://github.com/maxxhuang/hage/issues/204). Measured on this machine on
> 2026-11-14 against `omp 18.20.0` (`~/.bun/bin/omp`, a bun-compiled Mach-O binary; model
> role `default` = `openai-codex/gpt-6.1-terra`, `defaultThinkingLevel: auto` in
> `~/.omp/agent/config.yml`). Source read in `@oh-my-pi/pi-coding-agent` 17.4.0
> (`~/.bun/install/global/node_modules/@oh-my-pi/`, the newest unpacked source on this
> machine), and cross-checked against tag `v18.20.0` of `can1357/oh-my-pi` on GitHub
> (`packages/coding-agent/src/modes/acp/acp-agent.ts`, read by line through the contents API).
> No live ACP session was started; every ACP claim is read from source and from the strings
> of the 18.20.0 binary.

Each fact has a tag:

- **[M]** measured here on 2026-11-14, omp 18.20.0: a CLI run, a config read, one session file.
- **[S]** read from source. `A/` = `pi-coding-agent/src/modes/acp/acp-agent.ts` (17.4.0 line,
  then the `v18.20.0` line in brackets where it differs); other paths are under
  `pi-coding-agent/src/` unless a package is named.
- **[D]** read from the ACP spec, https://agentclientprotocol.com/protocol/session-config-options.
- **[H]** read from hage's own code in this worktree.

## Summary

1. **Inventory.** Over ACP the reply to `session/new`, `session/load`, `session/resume` and
   `unstable_session/fork` carries `configOptions` with three `select` options: `mode`,
   `model` (one entry per model that has a credential, value `provider/id`) and `thinking`
   (`off`, `auto`, then the **current model's** supported efforts) [S]. The same list comes as a
   `config_option_update` notification after any change [S][D]. Without a session,
   `omp models --json` lists the same models with each one's `thinking` list, from a 24-hour
   catalog cache, no network unless `omp models refresh` [M][S]. Efforts depend on the model.
2. **Values.** Models: `provider/id`, exact. Efforts: `minimal, low, medium, high, xhigh, max`,
   each model declaring the subset it takes; plus the sentinels `off` and `auto` [S][M]. The
   default model is the `modelRoles.default` setting, else the first model with a credential;
   the default effort is the `defaultThinkingLevel` setting (schema default `high`; `auto` on
   this machine), after the session's own records and the model's own default [S][M].
3. **Spawn, hage-driven.** hage sends `session/set_config_option` for each `config` key after
   `session/new` or `session/resume` (`OmpSession.set_config_option` from
   `_state_the_settings`) [H]. So `hage new --agent omp --model openai-codex/gpt-6.1-sol --set
   thinking=high` is complete in mechanism; but the model must be the exact `provider/id`
   (no fuzzy match over ACP), and the effort key is **`thinking`**, not `effort`: omp refuses
   `effort` with `Unknown ACP config option` [S]. hage keeps nothing of the `configOptions`
   reply and treats `config_option_update` as a quiet kind [H].
4. **Spawn, pane.** `omp --model <pattern> --thinking <level>` for a new session, and the same
   two flags with `--resume <id>`; `--model` is fuzzy (`opus`, `gpt-5.2`, exact with
   `provider/id`), `--thinking` takes `off|minimal|low|medium|high|xhigh|max|auto` [M][S]. On a
   resume an explicit `--model` replaces the session's saved model; with no flag the session's
   last `model_change` is restored [S].
5. **Live change.** `session/set_config_option {configId: "model" | "thinking", value}` [S][D];
   in the TUI `/model <provider/id>` and the thinking-level cycle key. No idle check: the ACP
   handler and `ModelControls.setModel` / `setThinkingLevel` have no `isStreaming` guard, and
   the spec says an option "can be changed at any point ... idle or generating". The new model
   applies at the next provider call of the running turn [S][D]. Not measured live.
6. **Observe.** In the session file: `model_change {model: "provider/id", role?,
   resolvedModelIsFallback}` and `thinking_level_change {thinkingLevel, configured}` records
   (the last on the branch is current), and `message.model` + `message.provider` on every
   assistant record [M][S]. hage's pi-family reader does not read either yet [H].

## 1. Inventory

### Over ACP: `configOptions` in the session-start reply

`newSession`, `loadSession`, `resumeSession` and `unstable_forkSession` each return
`configOptions: this.#buildConfigOptions(record.session)` beside `modes` (`A/552-612`
[v18.20.0: 1114-1166]) [S]. `#buildConfigOptions` (`A/1544-1591` [2452-2492]) builds three
`select` options, in this order:

| `id` | `category` | `currentValue` | `options[].value` |
|---|---|---|---|
| `mode` | `mode` | the ACP mode (`default`, `plan`) | the modes |
| `model` | `model` | `provider/id` of `session.model`, else of the first model | one per `session.getAvailableModels()`, `name` = the model's display name, `description` = `provider/id` |
| `thinking` | `thought_level` | the configured level, or `off` when the model has no reasoning or the level is `inherit` | `off`, `auto` ("Auto-detect per prompt"), then `session.getAvailableThinkingLevels()` |

The `model` option is omitted when no model has a credential (`if (models.length > 0)`) [S].
The ids are the constants `MODE_CONFIG_ID = "mode"`, `MODEL_CONFIG_ID = "model"`,
`THINKING_CONFIG_ID = "thinking"`, `THINKING_OFF = "off"` (`A/97-100` [126-129]); `auto` is
`AUTO_THINKING` from `thinking.ts:138` [S].

- `getAvailableModels()` is `modelRegistry.getAvailable()` ("all available models with valid
  API keys"), filtered by the `enabledModels` setting when set
  (`session/model-controls.ts:469-478`) [S]. So the list needs a credential per provider, not a
  network call.
- `getAvailableThinkingLevels()` is `getSupportedEfforts(this.#model)`: empty for a model
  with `reasoning: false`, else `model.thinking.efforts` (`model-controls.ts:753-756`,
  `pi-catalog/src/model-thinking.ts:762-767`) [S]. **The effort list depends on the current
  model**, so a model change pushes a new `config_option_update` with a new thinking list.
- The spec names these categories (`mode`, `model`, `model_config`, `thought_level`) and says
  the agent "MAY return a list of configuration options" at session setup; the
  `session/set_config_option` reply and the `config_option_update` notification carry the full
  list again [D].

The 18.20.0 binary has the same handlers: its strings hold `configOptions` (10),
`session/set_config_option` (3), `config_option_update` (4), `thought_level`,
`Auto-detect per prompt`, `Unknown ACP model`, `Unknown ACP thinking level` and
`Unknown ACP config option` [M].

### Without a session: `omp models`

`omp models` (alias action `ls`) prints one table per provider with `model`, `context`,
`max-out`, `thinking` and `images`; `omp models --json` returns `{"models": [...]}` with, per
model, `provider`, `kind`, `id`, `selector` (`provider/id`), `name`, `contextWindow`,
`maxTokens`, `reasoning`, `thinking` (a list, or `null`), `input`, `cost`, `pricingStatus`
[M]. It lists `modelRegistry.getAvailable()` (`cli/models-cli.ts:175`), the same
credential-filtered set as ACP, from the catalog cache in `~/.omp/agent/models.db` (table
`model_cache`, one row per provider); `ls` and `find` refresh only when the 24-hour cache is
stale (`online-if-uncached`), `omp models refresh` forces the network (`models-cli.ts:7-12,
336, 368`) [M][S]. The run took under 90 s here with a warm cache [M].

Other sources, for completeness: `omp config list --json` shows `modelRoles.default`,
`defaultThinkingLevel` and `enabledModels` with their schema types [M]; the TUI `--models`
flag and `enabledModels` setting narrow the list [M][S].

## 2. Values

**Model ids.** `provider/id`, as `#toModelId` builds them (`A/1631-1633` [2533]) and as
`omp models --json` gives in `selector` [S][M]. On this machine today [M]:

| provider | ids | thinking |
|---|---|---|
| `apple` | `on-device` | none (`reasoning: false`) |
| `openai-codex` | `gpt-5.6-luna`, `gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-6-astra`, `gpt-6-luna`, `gpt-6-sol`, `gpt-6.1-sol`, `gpt-6.1-terra` | `low, medium, high, xhigh, max` |

Over ACP `#setModelById` matches the id exactly against `getAvailableModels()`; anything else
is `Unknown ACP model: <id>` (`A/1615-1621` [2517-2523]) [S]. Only the CLI flag is fuzzy
(section 4).

**Efforts.** The `Effort` enum is `minimal, low, medium, high, xhigh, max`, in that order
(`pi-catalog/src/effort.ts:1-18`); each model declares its subset in `thinking.efforts`, and a
requested level outside it is clamped to the nearest supported one
(`model-thinking.ts:775-790`) [S]. Over ACP the value goes through
`parseConfiguredThinkingLevel`, which takes `auto` plus every `parseThinkingLevel` value
(`off`, `inherit`, the six efforts); an unknown value is `Unknown ACP thinking level`
(`A/1623-1629` [2525-2531], `thinking.ts:204-207`) [S]. `auto` is a session-only sentinel: the
session resolves it to a concrete effort each turn, never below `low`, and never above
`providers.autoThinkingMaxEffort` (`xhigh` by default) (`thinking.ts:131-138, 373`;
`omp config list`) [S][M].

**Defaults.**

- Model: `modelRoles.default` from settings (`openai-codex/gpt-6.1-terra` here), else "first
  available" with a credential (`sdk.ts:372, 1471-1479, 2411`); on a resume the session's own
  `model_change` records come first (section 4) [S][M].
- Effort: `pickInitialThinkingLevel` (`sdk.ts:1490-1512`), in order: the explicit option
  (`--thinking`) → the session's last `thinking_level_change` (`configured`, then
  `thinkingLevel`) → the `:level` suffix of the restored model selector → the default role's
  explicit level → the model's `thinking.defaultLevel` → the `defaultThinkingLevel` setting.
  The schema default of that setting is `high` (`config/settings-schema.ts:1186-1189`); this
  machine sets `auto` [S][M].

## 3. Spawn, hage-driven

`hage new --agent omp --model <m> --set KEY=VALUE` puts `{"model": m, KEY: VALUE}` into
`config` (`cli.py:_config_from`), the daemon hands it to the adapter, and
`OmpAdapter._state_the_settings` calls `session.set_config_option(key, value)` for each pair
after `set_mode`, on create, resume and fork; the store keeps `config` so a resume re-states
it (`extensions/omp/adapter.py`, `daemon.py:_rpc_session_setConfig`) [H].
`OmpSession.set_config_option` is the Python client's
`conn.set_config_option(config_id=key, session_id=..., value=value)` →
`session/set_config_option` (`acp/client/connection.py:227`) [H].

What that means today:

- The path is complete for the two omp option ids: `--model openai-codex/gpt-6.1-sol` sets
  `model`, `--set thinking=high` sets `thinking`. The reply (`{configOptions: [...]}`) is
  discarded, and a refusal becomes `OperationUnavailable("agent refused config ...")` [H].
- The README's generic example `--set effort=high` would be refused by omp
  (`Unknown ACP config option: effort`), and `--model opus` by `Unknown ACP model: opus`: the
  key and the id are omp's, exact [S][H].
- hage reads no inventory: the `configOptions` of the `session/new` reply are not kept
  (`adapters/acp_client.py` has no reader; the only `configOptions` in hage is the mode list
  hage's own ACP proxy builds, `acp_proxy.py:360`), and `config_option_update` is in
  `QUIET_KINDS` of `hage watch` (`cli.py:135-143`) [H].
- `hage.session.create` (an extension's call) passes only `{"model": model}` (`daemon.py:2880`)
  [H].

So a model-choice feature for omp needs: keep the three options from the reply (or ask with
`omp models --json` before the spawn), send `thinking` as the effort key, and read the reply
to show the effort list of the chosen model.

## 4. Spawn, pane

`omp --help` (18.20.0) [M]:

- `--model=<value>`: "Model to use (fuzzy match: `opus`, `gpt-5.2`; exact with a provider:
  `openai/gpt-5.2`)". A `provider/id:level` selector also carries an effort
  (`parseModelString`, `sdk.ts:1446-1451`) [S].
- `--thinking=<value>`: "off, minimal, low, medium, high, xhigh, max, auto"
  (`CLI_THINKING_LEVELS` in `cli/thinking-levels.ts`; `inherit` is refused on the command
  line, `thinking.ts:214-222`) [M][S].
- `--resume=<value>` / `-r`: by id prefix, path, or a picker; `--continue`, `--restore`.
- Also `--smol`, `--slow`, `--plan` for the other model roles, and `--models` for the Ctrl+P
  cycle list.

New session: `omp --model openai-codex/gpt-6.1-sol --thinking high "<prompt>"`. Resume:
`omp --resume <id> --model ... --thinking ...`. `main.ts:961-1000` resolves `--model` through
`resolveCliModel` against `getAvailable()` and sets `options.model` (and the `default` role
override for the run); a pattern no built-in provider matches is deferred for extensions
(`options.modelPattern`), else the run exits 1 with the error [S]. With an explicit model
(`hasExplicitModel`) the session's saved models are **not** restored; with none, the session's
`model_change` records are tried in fallback order and the first one with a credential wins
(`sdk.ts:1416-1467`) [S]. The thinking level follows the precedence in section 2.

hage's pane path today sends neither flag: `pane_start` builds
`omp --approval-mode <mode> [--resume <id>] [prompt]` (`extensions/omp/adapter.py`) [H].

## 5. Live change

**ACP.** `setSessionConfigOption` (`A/636-680` [1194-1231]) switches on `configId`: `mode`
→ `#applyModeChange`, `model` → `#setModelById`, `thinking` → `#setThinkingLevelById`; any
other id or a boolean value throws. Its reply is the full `configOptions`; a
`config_option_update` is pushed too, once the session's lifetime subscription is installed
(a `model_changed` / `thinking_level_changed` event turns into that push, `A/666-679`) [S].
The spec: "can be changed at any point during a session, whether the Agent is idle or
generating a response" [D].

**Mid-turn.** No guard: `isStreaming` is checked in `prompt` (a second prompt cancels the
running turn, `A/685` [1246]) and in the extension bridge's `isIdle`, not in the config
handler [S]. `ModelControls.setModel` (`model-controls.ts:205-245`) checks the credential,
refreshes the model's metadata, calls `setModelWithProviderSessionReset` (closes the
provider sessions of the old model, `agent.setModel(model)`, `agent-session.ts:7331-7340`),
appends `model_change` to the session file, re-applies the thinking level for the new model
(`#reapplyThinkingLevel`: keeps `auto`, else the model's `defaultLevel`, else the current
level) [S]. `setThinkingLevel` (`model-controls.ts:495-547`) clamps to the model, appends
`thinking_level_change` and emits the event [S]. `pi-agent-core` `Agent.setModel` only sets
state (`agent.ts:925-932`), so a running turn uses the new model from its next provider call
[S]. Not measured live here; a probe needs a live `omp acp` session (a long `bash` turn, then
`session/set_config_option`, then the `message.model` of the next assistant record).

**TUI.** `/model <id or provider/id>` sets the model for the session ("Switch model for this
session", exact match, `slash-commands/builtin-modes.ts:338-372`); with no argument it prints
the current model. Over ACP the same command only shows the selection (`acpDescription`) [S].
The thinking level cycles with the editor's cycle key (`off → auto → minimal..max → off`,
`model-controls.ts:560`, `input-controller.ts:449`); there is no `/thinking` slash command
[S]. The extension API gives `setModel`, `getThinkingLevel`, `setThinkingLevel`
(`A/2365-2374`) [S], so hage's omp extension could change both too.

**Persistence.** An ACP change is session-only: `setModel(model)` with no `persist` and
`setThinkingLevel(level)` with `persist = false` write the session file, not the settings
(`model-controls.ts:224-234, 495`) [S]. (pi-acp, by contrast, rewrote pi's global defaults;
`docs/research/pi-acp.md`.)

## 6. Observe

One session file read, `~/.omp/agent/sessions/<cwd-slug>/<timestamp>_<id>.jsonl`
(2026-10-29, 627 records; record types counted, no content quoted) [M]:

- Line 2 (after `title` and the `session` header): `{"type": "model_change", "id", "parentId":
  null, "timestamp", "model": "openai-codex/gpt-5.6-sol", "resolvedModelIsFallback": false}`.
  A later `model_change` carries `"role": "default"` too.
- `thinking_level_change`: `{"thinkingLevel": "low", "configured": null}` in another file;
  `configured` is `"auto"` when auto is on (`setThinkingLevel`, `model-controls.ts:516,
  539`) [M][S].
- Every assistant `message` has `message.model` (`gpt-5.6-sol`, the bare id) and
  `message.provider` (`openai-codex`) [M].
- `mode_change` records exist as well (`"type":"mode_change"` 542 times across the folder;
  `model_change` 422, `thinking_level_change` 95) [M].

The current model of a session is the last `model_change` on its branch, which is what a
resume restores (`getRestorableSessionModels(existingSession.models, ...)`, `sdk.ts:1435`)
[S]; the current effort is the last `thinking_level_change` (`hasThinkingEntry`,
`sdk.ts:1408`) [S]. The bare `message.model` with `message.provider` gives the same per
reply, which is the fallback for a session with no `model_change` record.

hage today: `pi_family_records` / `omp_updates` have no case for `model_change` or
`thinking_level_change` (no match in `app/src/hage`), so hage shows no model for an omp
session [H].

## Facts that change or sharpen the plan

1. **omp's effort key is `thinking`, not `effort`** [S]. A generic hage `effort` setting must
   map per agent.
2. **The effort list is per model and comes back in every `configOptions`** [S]. A chooser
   should re-read the list after a model change (the `config_option_update` hage now drops).
3. **ACP model ids are exact `provider/id`; only the CLI flag is fuzzy** [S][M].
4. **`omp models --json` is the inventory with no session**, credential-filtered, from a
   24-hour cache [M][S].
5. **A live change is session-only and allowed mid-turn by source and spec**, not yet
   measured [S][D].
6. **The session file names the model on the first line after the header and on every
   reply** [M], so an observer needs no process.

## Not measured

- A live `session/set_config_option` during a running turn, and whether the turn's next
  provider call uses the new model (needs a live `omp acp` session).
- Whether `--thinking` on `--resume` wins over the session's `thinking_level_change`
  (source says the explicit option is first; not run).
- The `configOptions` reply from a real 18.20.0 `omp acp` (read from source and strings only).

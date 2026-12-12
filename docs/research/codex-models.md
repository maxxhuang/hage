# codex: models and efforts (inventory, spawn, live change, observe)

> Research for ticket [#550](https://github.com/maxxhuang/hage/issues/550), part of map
> [#204](https://github.com/maxxhuang/hage/issues/204). Measured on this machine on
> 2026-11-14 against `codex-cli 0.169.0` (`/opt/homebrew/bin/codex`, a Homebrew cask;
> `~/.codex/config.toml` has `model = "gpt-6.1-sol"`, `model_reasoning_effort = "medium"`,
> ChatGPT account). hage read at `bdbdae5f`. Builds on
> [codex-app-server](codex-app-server.md) (#376, codex 0.164.0).

Each fact has a tag:

- **[M]** measured here on 2026-11-14, codex 0.169.0. The probe is in "Probes" at the end.
- **[S]** read in the codex source at tag `rust-v0.169.0` (github.com/openai/codex), paths
  relative to `codex-rs/`.
- **[Sch]** read from the schema the binary writes: `codex app-server generate-json-schema
  --experimental --out <dir>` (0.169.0), files under `v2/`.
- **[C]** read from the installed binary: `codex --help`, `codex resume --help`, `codex fork
  --help`, `codex exec --help`, `codex app-server --help`.
- **[D]** read from `~/.codex` on this machine: `models_cache.json`, `state_5.sqlite`,
  `session_index.jsonl`, and one rollout under `sessions/2026/11/13/` (a hage-driven thread;
  only record types and model fields were read).
- **[H]** read in hage: `app/src/hage/extensions/codex/adapter.py`, `session.py`, `hook.py`,
  `app/src/hage/cli.py`, `app/src/hage/adapters/base.py`.

No turn ran. No live app-server thread was started. The `model/list` probes ran a
`codex app-server --stdio` child in a scratch `CODEX_HOME` with no login, no thread.

## Summary

1. **Inventory is `model/list`** on the app-server (any client, no thread needed, no login
   needed for a list) [M][S]. It returns the catalog that codex itself shows in its picker:
   each model with its own `supportedReasoningEfforts` and `defaultReasoningEffort`, so
   **efforts depend on the model** [M][Sch]. Without a login the list is the one bundled in
   the binary; with a ChatGPT login codex fetches the remote catalog and caches it in
   `~/.codex/models_cache.json` (TTL 300 s) [M][S][D]. No CLI command lists models [C].
2. **Values today** (live cache, 2026-11-14): the picker lists `gpt-6.1-sol` (the catalog
   default), `gpt-6-astra`, `gpt-6.1-terra`, `gpt-6-sol`, `gpt-6-luna`, `gpt-5.6-sol`,
   `gpt-5.6-terra`, `gpt-5.6-luna`; hidden: `gpt-reserve`, `codex-auto-review` [D]. Efforts
   per model are a subset of `low`, `medium`, `high`, `xhigh`, `max`, `ultra` [D][M]; the
   enum also knows `none`, `minimal`, `persistent` and any custom string [S]. The default
   model is `config.toml` `model`, else the catalog's `isDefault` one; the default effort is
   `model_reasoning_effort`, else the model's own default (`low` for `gpt-6.1-sol`) [S][D].
3. **hage-driven spawn is complete for `model` and `effort`** [H]: `hage new --model X --set
   effort=Y` → the adapter puts `model` on `thread/start`, `thread/resume` and `thread/fork`
   and `effort` on every `turn/start`. What is missing: no check against `model/list`, the
   reply's `model` and `reasoningEffort` are not read back, and the pane path (fact 4) gets
   nothing.
4. **Pane**: `codex -m <model> -c model_reasoning_effort=<effort>`; the same flags on `codex
   resume <id>`, `codex fork <id>` and `codex exec`. There is no `--effort` flag [C][S].
   hage's `pane_start` has no `config` parameter, so it passes neither [H].
5. **Live change**: `thread/settings/update {threadId, model?, effort?, summary?}`
   (experimental) changes "subsequent turns" and is accepted mid-turn; `turn/settings/update
   {threadId, turnId, model?, effort?}` (experimental) changes one running turn; `turn/start
   {model, effort}` (stable) changes "this turn and subsequent turns" [Sch][S]. The TUI's
   `/model` is `thread/settings/update` ("for this session only"); its picker's "default"
   choice also writes `model` and `model_reasoning_effort` to `config.toml` through
   `config/batchWrite` [S]. Not measured here.
6. **Observe**: the rollout's `turn_context` record, one per user turn, holds `model`,
   `effort` and `summary`; `session_meta` has no model. The newest `turn_context` is the
   model the session runs [D][S]. codex's `state_5.sqlite` `threads` table also has `model`
   and `reasoning_effort` columns (null on rows older than the migration) [D].
   `session_index.jsonl` has no model [D].

## 1. Inventory

- **[M]** `model/list` on a fresh `codex app-server --stdio` (`initialize`, `initialized`,
  then `model/list {}`), scratch `CODEX_HOME`, no `auth.json`, no `config.toml`, no thread:
  reply in 0.10 s with 9 models, `nextCursor: null`. The home got no `models_cache.json`,
  so this is the list bundled in the binary. `model/list {includeHidden: true}`: 12 models
  (adds `gpt-daybreak-blue-latest`, `gpt-daybreak-red-latest`, `codex-auto-review`, all
  `hidden: true`).
- **[Sch]** `ModelListParams`: `cursor`, `limit`, `includeHidden` ("include models that are
  hidden from the default picker list"), `modelProvider` ("list models for this configured
  provider instead of the app-server default"). `ModelListResponse`: `data: Model[]`,
  `nextCursor`. `Model` (required): `id`, `model`, `displayName`, `description`, `hidden`,
  `isDefault`, `supportedReasoningEfforts: [{reasoningEffort, description}]`,
  `defaultReasoningEffort`; optional: `upgrade`, `upgradeInfo`, `availabilityNux`,
  `serviceTiers: [{id, name, description}]`, `defaultServiceTier`, `inputModalities`,
  `modelSpecialty`, `multiAgentVersion`, `availableAccessPrograms`. `ReasoningEffort` is
  "a non-empty reasoning effort value advertised by the model": a string, not an enum.
- **[S]** Handler: `app-server/src/request_processors/catalog_processor.rs`
  `CatalogRequestProcessor::model_list` → the app-server's `ModelCatalog` snapshot
  (`RefreshStrategy::OnlineIfUncached`) → `models_manager.build_available_models`. No
  thread is needed. A login is checked only for a provider with a gateway. `hidden` =
  `!preset.show_in_picker`, and `show_in_picker` = catalog `visibility == "list"`
  (`app-server/src/models.rs` `supported_models`). `isDefault`: "the first picker-visible
  model wins" (`ModelPreset::mark_default_by_picker_visibility`,
  `protocol/src/openai_models.rs`) after a sort by `priority` and a filter by auth (a
  non-ChatGPT login keeps only `supported_in_api`).
- **[M]** `isDefault` is the catalog's, not the user's: with a scratch `config.toml` of
  `model = "gpt-6-luna"`, `model/list` still marked `gpt-6.1-sol` as `isDefault: true`. A
  client that wants the effective default must read `config.toml` `model` (or
  `config/read`) first, then fall back to `isDefault`.
- **[S]** Where the catalog comes from (`models-manager/src/manager.rs`, `cache.rs`): a
  remote fetch when the auth is codex-backend (ChatGPT), a command auth, a gateway catalog
  or API-key discovery (`should_refresh_models`); else the bundled list
  (`bundled_models_response()`). The cache file is `codex_home.join("models_cache.json")`,
  `DEFAULT_MODEL_CACHE_TTL = 300 s`; an entry is a miss when `client_version` differs or
  the `identity` ("opaque provider and auth identity") differs; a matching ETag renews
  `fetched_at`. "Hardcoded model presets were removed; model listings are now derived from
  the active catalog" (`model_presets.rs`).
- **[D]** `~/.codex/models_cache.json` (465 KB, `fetched_at` 2026-11-14T03:58Z,
  `client_version` 0.169.0, `etag`, `identity`): `models[]` with `slug`, `display_name`,
  `description`, `default_reasoning_level`, `supported_reasoning_levels: [{effort,
  description}]`, `visibility` (`list` | `hide`), `supported_in_api`, `priority`,
  `supports_reasoning_effort_updates`, `upgrade`, `context_window`, `service_tiers`, and
  the model's prompt texts (`model_messages`, large). A program can read this file for the
  last fetched catalog with no process, but it is per identity and version, and stale after
  a login change; `model/list` is the owner.
- **[C]** No `codex models` or `codex model list` subcommand exists. `codex app-server
  --print-startup-config` prints `{appServerVersion, configRequirements}` only.
- **[S]** Related calls: `modelProvider/list`, `modelProvider/capabilities/read`,
  `modelProvider/config/write`; `config/read {cwd?, includeLayers?}` gives the effective
  config (the `model` and `model_reasoning_effort` keys) [Sch].

## 2. Values

Live catalog on this machine [D], in catalog `priority` order; the bundled list differs
where marked [M]:

| id | picker | default effort | efforts | note |
|---|---|---|---|---|
| `gpt-6.1-sol` | list, `isDefault` | `low` | low medium high xhigh max ultra | context 500k |
| `gpt-6-astra` | list | `low` | low medium high xhigh max ultra | |
| `gpt-6.1-terra` | list | `low` | low medium high xhigh max ultra | context 500k |
| `gpt-6-sol` | list | `medium` | low medium high xhigh max ultra | |
| `gpt-reserve` | hide | `medium` | low medium high xhigh max | not in the bundled list |
| `gpt-6-luna` | list | `medium` | low medium high xhigh max | |
| `gpt-5.6-sol` | list | `low` | low medium high xhigh max ultra | upgrade → `gpt-6-sol` |
| `gpt-5.6-terra` | list | `medium` | low medium high xhigh max ultra | upgrade → `gpt-6-sol` |
| `gpt-5.6-luna` | list | `medium` | low medium high xhigh max | upgrade → `gpt-6-luna` |
| `codex-auto-review` | hide | `medium` | low medium high xhigh max | the reviewer's model |

The bundled list (no login) has `gpt-5.5` (efforts low medium high xhigh, upgrade →
`gpt-6-sol`) and the hidden `gpt-daybreak-blue-latest`, `gpt-daybreak-red-latest`, and
lacks `gpt-reserve` [M]. So the inventory is a function of the login: hage must ask the
app-server, not hard-code.

- **[S]** `ReasoningEffort` (`protocol/src/openai_models.rs`): `None`, `Minimal`, `Low`,
  `Medium` (Rust default), `High`, `XHigh`, `Max`, `Ultra`, `Persistent`, `Custom(String)`;
  wire strings `none minimal low medium high xhigh max ultra persistent`; an unknown
  string parses as `Custom`, an empty string is an error. The schema types it as a string
  for this reason [Sch]. `turn/start` says `multiAgentMode` is deprecated: "Use `effort:
  "ultra"` for proactive multi-agent behavior" [Sch].
- **[S]** Default model: `get_default_model` returns the config `model` when set, else the
  catalog model with `is_default`, else the first one (`models-manager`); `Config` takes
  `model` from a `-c`/`-m` override, then `config.toml` (`core/src/config/mod.rs`). There
  is no default-model constant in the source. Today that is `gpt-6.1-sol` [M].
- **[S]** Default effort: `config.toml` `model_reasoning_effort` when set, else the model's
  `default_reasoning_level` (`ModelPreset.default_reasoning_effort`). Also
  `plan_mode_reasoning_effort` and `model_reasoning_summary` (`auto`, `concise`,
  `detailed`, `none`).
- **[M, #376]** The `thread/start` reply states the effective `model` and
  `reasoningEffort` (codex-app-server.md §2); `ThreadStartResponse` has both [Sch].
- **[D]** On this machine codex's `threads` table shows the pairs that ran: `gpt-6.1-sol`
  with `medium` and `high`, `gpt-6.1-terra` with `high`, `gpt-5.6-sol` with `medium`,
  `gpt-5.5` with `high` and `medium`; `codex-auto-review` with `low` for the reviewer
  subagent (source `{"subagent": {"other": "guardian"}}`).

## 3. Spawn, hage-driven

- **[H]** `hage new --model X --set effort=Y` → `_config_from` (`cli.py:57`) → `config
  {"model": X, "effort": Y}` on `session.new`. The codex adapter accepts exactly
  `CONFIG_KEYS = ("model", "effort")` (`adapter.py:150`); any other key is refused with
  "codex takes no config …".
- **[H]** `_thread` (`adapter.py:325`) puts `model` in the params of `thread/start`,
  `thread/resume` and `thread/fork`. `CodexSession._start` (`session.py:331`) puts
  `effort` on every `turn/start`. The comment at `adapter.py:149`: "`model` is stated on
  the thread, `effort` on each turn".
- **[Sch]** This matches the protocol: `ThreadStartParams.model` (no `effort` field; an
  effort at thread start could only go through `config: {model_reasoning_effort}`),
  `ThreadResumeParams.model` and `ThreadForkParams.model` ("Configuration overrides for the
  resumed/forked thread"), `TurnStartParams.model` and `.effort` ("Override … for this turn
  and subsequent turns"). `ThreadStartParams.allowProviderModelFallback`: a provider with a
  static catalog may replace an unavailable model with its default.
- **Gaps** [H]: (a) no validation: an unknown `model` reaches codex and fails at the first
  turn, not at `hage new`; `model/list` would allow a check (fact 1). (b) The reply's
  `model` and `reasoningEffort` (the effective pair when the user stated none) are not read
  back into the row; `CodexSession.config` holds only what was stated. (c) The hage
  `--model` help says "re-stated on every resume", which the resume and fork paths do.
  (d) A model in a `-p` profile or `config.toml` is codex's default and needs no hage
  action.

## 4. Spawn, pane

- **[C]** New session: `codex [-m <model>] [-c model_reasoning_effort=<effort>] [PROMPT]`.
  `-m, --model <MODEL>`: "Model the agent should use". `-c, --config <key=value>` takes a
  dotted key and a TOML value (`-c model="o3"` is the help's own example); a value that is
  not TOML is a literal string, so `-c model_reasoning_effort=high` works without quotes.
  `-p, --profile <name>` layers `$CODEX_HOME/<name>.config.toml` on the user config.
- **[C]** Resume: `codex resume [-m <model>] [-c model_reasoning_effort=<effort>]
  <SESSION_ID>`; fork: `codex fork` with the same options; `codex exec` and `codex exec
  resume` too.
- **[S]** There is no `--effort` or `--reasoning-effort` flag in any CLI
  (`utils/cli/src/shared_options.rs`, `tui/src/cli.rs`, `exec/src/cli.rs`); the effort
  goes only through `-c` (`utils/cli/src/config_override.rs`) or a profile.
- **[H]** `pane_start` (`adapter.py:540`) builds `codex [resume] --no-daemon -c
  check_for_update_on_startup=false -a … -s … -c approvals_reviewer=… [<id>] [PROMPT]`.
  Its signature (`base.py:452`) has `mode`, `prompt`, `resume`, `read_dirs` and no
  `config`, so a pane gets codex's own default model and effort. `RESUME_VALUE_FLAGS`
  (`adapter.py:98`) already knows `-m`/`--model` and `-c`/`--config` as value flags, so a
  pane argv with them is parsed right. `terminal_mode` (`adapter.py:560`) reads the mode
  back from the argv; a model read-back would look for `-m X` or `-c model=…` the same way.

## 5. Live change

- **[Sch]** `thread/settings/update {threadId, model?, effort?, summary?, approvalPolicy?,
  approvalsReviewer?, sandboxPolicy?, serviceTier?, …}` (experimental): "Override the model
  for subsequent turns", "Override the reasoning effort for subsequent turns". The reply is
  an empty object; the server then sends `thread/settings/updated {threadId,
  threadSettings}` (a `ThreadSettingsSnapshot` with `model`, `reasoningEffort`, …).
- **[S]** It maps to `Op::ThreadSettings` ("Apply thread-settings overrides without starting
  a turn"), handled in `core/src/session/thread_settings.rs::update`: **accepted while a
  turn runs**, with no rejection; it writes a `thread_settings_applied` event to the rollout
  (`checkpoint_thread_settings`), **not** a `turn_context`. `Op::OverrideTurnContext` of
  older versions is gone at this tag.
- **[Sch]** `turn/settings/update {threadId, turnId, model?, effort?, summary?,
  serviceTier?, approvalsReviewer?, environments?}` (experimental): "settings changes for
  one running turn, not future turns. Unsupported fields are rejected rather than silently
  ignored". Reply `status: "applied"` ("published for subsequent captures … a later
  inference is not guaranteed") or `"targetUnavailable"` (no live task). Maps to
  `Op::TurnSettings` [S].
- **[Sch]** `turn/start {model, effort}` (stable): "for this turn and subsequent turns". So
  a hage prompt that states a new effort changes the thread's effort from then on, which
  is what `CodexSession._start` does on every turn with the stated `effort` [H]. During a
  turn, `turn/start` steers the running turn (codex-app-server.md fact 1) [M, #376];
  whether its `model`/`effort` then apply to the running turn or the next is not measured.
- **[Sch]** `config/batchWrite {edits: [{keyPath, value, mergeStrategy}], reloadUserConfig}`
  and `config/value/write` write `config.toml`; `reloadUserConfig`: "Session-static model,
  reasoning-effort, Plan-mode reasoning-effort, and service-tier defaults are not
  reloaded". So a config write changes future threads, never a loaded one.
- **[S]** The TUI's `/model [model] --reasoning=<level>` sends `thread/settings/update`
  ("for this session only", `tui/src/chatwidget/model_command.rs`,
  `tui/src/app/thread_settings.rs`); the picker's "default" choice also persists `model`
  and `model_reasoning_effort` through `config/batchWrite {reloadUserConfig: true}`
  (`tui/src/config_update.rs`). The TUI has no mid-turn block; its only guards are "Session
  is still starting" and "Model selection is disabled until startup completes".
- **[D]** The catalog has `supports_reasoning_effort_updates` (`true` for the `gpt-6*`
  models, `false` for `gpt-5.6*`, `gpt-reserve`, `codex-auto-review`). The schema names a
  `features.reasoning_effort_override` flag (`ThreadForkParams.experimentalPredictionMode`)
  [Sch]. That the flag and the catalog field gate a mid-turn effort change is inferred,
  not read; what `turn/settings/update {effort}` does on a `false` model is not measured.
- **[H]** hage's `CodexSession` has no `set_config`; the capabilities say so
  (`adding-a-coding-agent.md`, codex row). A live change needs a new call on the session
  (`thread/settings/update`, experimental, so the `initialize` must opt in to
  experimental methods as the `collaborationMode/list` probe did in #376) or the stable
  per-turn `turn/start {model, effort}`.

## 6. Observe

- **[D]** One hage-driven rollout (0.169.0, `originator: "hage"`, `source: "vscode"`,
  1086 lines): `session_meta` keys are `id`, `session_id`, `timestamp`, `cwd`,
  `originator`, `cli_version`, `source`, `model_provider` (`openai`), `base_instructions`,
  `context_window`, `history_mode`, `git`, … — **no model, no effort**. Three
  `turn_context` records (lines 10, 178, 1044: one per user turn, written at the turn's
  start) each with `model: "gpt-6.1-sol"`, `effort: "medium"`, `summary: "none"`, plus
  `turn_id`, `cwd`, `approval_policy`, `approvals_reviewer`, `sandbox_policy`,
  `collaboration_mode`, `comp_hash`, `multi_agent_version`, `permission_profile`.
- **[S]** `TurnContextItem` (`protocol/src/protocol.rs`): `model: String`, `effort:
  Option<ReasoningEffortConfig>`, `summary` ("legacy placeholder written as `None` for
  older readers"); "Persist once per real user turn after computing that turn's
  model-visible context updates, and again after mid-turn compaction". `SessionMeta` has
  `model_provider` only.
- **Reader** [H]: hage already reads a turn's `turn_context` backwards from the file's end
  (`hook.py` `_turn_reviewer`, `_lines_backwards`). The same walk, stopped at the first
  `turn_context`, gives the model and effort the session last ran; a session that never
  prompted has none (as `has_conversation` notes, the rollout exists only from the first
  prompt). A `thread/settings/update` between turns leaves a `thread_settings_applied`
  event and the next `turn_context` shows the new pair [S]; not measured.
- **[D]** `~/.codex/state_5.sqlite` table `threads` has columns `model TEXT` and
  `reasoning_effort TEXT` (added by a migration: 68 rows are null, the recent ones are
  set), next to `model_provider`, `source`, `cli_version`, `rollout_path`. It is codex's
  own index (`codex resume` picker), written by the daemon; a reader must open it
  read-only and tolerate nulls. `~/.codex/session_index.jsonl` has only `id`,
  `thread_name`, `updated_at` [D].
- **[M, #376]** For a session hage drives, the `thread/start` or `thread/resume` reply has
  `model` and `reasoningEffort` at once, with no file read.

## Not measured

- A live `thread/settings/update` or `turn/settings/update` on a running thread (needs a
  thread and a turn; costs a model call).
- What `turn/start {model}` does when it steers a running turn (fact 1 of #376).
- An effort outside the model's `supportedReasoningEfforts` (does codex refuse, or pass it
  to the API?).
- The bundled list after a `codex update`; it is per binary version.

## Probes

All in `/tmp` (outside the repo): `/tmp/codex-550-probe/model_list.py` starts `codex
app-server --stdio -c check_for_update_on_startup=false` with `CODEX_HOME` set to an
empty directory (`/tmp/codex-550-home`, `-h` for `includeHidden`, `-c` for a
`config.toml` with `model = "gpt-6-luna"`), sends `initialize`, `initialized`,
`model/list`, prints the reply and closes stdin (exit 0 each time). The schema bundle is
`/tmp/codex-schema-550`. The rollout reader `/tmp/codex-550-rollout-head.py` prints record
types and model fields only. `~/.codex` was read, never written; the live daemon was not
touched.

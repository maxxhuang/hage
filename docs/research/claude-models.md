# claude: model and effort inventory, and how a choice is applied

> Research for ticket [#549](https://github.com/maxxhuang/hage/issues/549), part of map
> [#204](https://github.com/maxxhuang/hage/issues/204). Read on this machine on 2026-11-14
> against `claude` 2.1.311 (`claude --version`), `claude-agent-acp` 0.89.1
> (`/opt/homebrew/lib/node_modules/@agentclientprotocol/claude-agent-acp`, unminified `dist/`)
> and its bundled `@anthropic-ai/claude-agent-sdk` 0.3.293. No live ACP session was started.

Each fact has a tag:

- **[A]** read from claude-agent-acp 0.89.1 source. Paths: `D/` = `dist/` of the package above.
- **[K]** read from the bundled SDK's `sdk.d.ts` (0.3.293).
- **[C]** the `claude --help` text of 2.1.311.
- **[W]** Claude Code's official docs, read on 2026-11-14: `model-config`, `cli-reference`,
  `settings`, `commands`, `interactive-mode` under `https://code.claude.com/docs/en/`.
- **[T]** one local transcript under `~/.claude/projects/<cwd>/<id>.jsonl` (a Fable 5.1 session
  with 358 records). Field names only; no content quoted.
- **[H]** hage's own code on this branch: `app/src/hage/extensions/claude/adapter.py`,
  `app/src/hage/cli.py`, `app/src/hage/daemon.py`, `app/src/hage/acp_proxy.py`.
- **[N]** not measured: a fact that needs a live ACP session, a login or a network call.

## Summary

1. **Inventory**: no CLI command, file or offline API lists the models. The list is the CLI's
   reply to the SDK's control `initialize` request (`SDKControlInitializeResponse.models`, a
   `ModelInfo[]` with `value`, `displayName`, `resolvedModel`, `supportsEffort`,
   `supportedEffortLevels`) [K]. claude-agent-acp turns it into the ACP `configOptions` of the
   `session/new`, `session/load` and `session/resume` replies: `mode`, `model`, `effort` (only
   when the current model supports effort), `fast` (only when the model supports it) and
   `agent` (only with custom agents) [A]. Efforts depend on the model: `supportedEffortLevels`
   is per `ModelInfo`, and the `effort` option is rebuilt at each model switch [A]. So the
   inventory needs a live ACP session (a running, logged-in `claude`) [N]; the docs list no
   `claude models` command [W].
2. **Values**: model aliases `default`, `best`, `fable`, `opus`, `sonnet`, `haiku`,
   `sonnet[1m]`, `opus[1m]`, `opusplan`, or a full id such as `claude-fable-5-1`,
   `claude-opus-5-5` [W]. Efforts `low`, `medium`, `high`, `xhigh`, `max` [C][K][W]; the ACP
   option adds a `default` row that un-pins [A]. Default model: `default` → Opus 5.5 on
   Pro/Max/Team/Enterprise/API, Sonnet 4.5 on Foundry; no Fable is a default [W]. Default effort:
   `medium` for Fable 5.2, Opus 5.5, Sonnet 5.5, Haiku 5.5; `xhigh` for Opus 4.7; `high` for the
   others (Fable 5.1 included) [W].
3. **Spawn, hage-driven**: `hage new --model <m> --set effort=<e>` → `config` → after
   `session/new`, one `session/set_config_option` per key (`_state_the_settings`), re-stated at
   every resume and fork [H]. Complete for `model`, `effort` and `fast`; the adapter never reads
   the reply's `configOptions`, so hage has no inventory and no "current model" of a session it
   did not configure [H].
4. **Spawn, pane**: `claude --model <alias|id> --effort <level>` for a new session and with
   `--resume <id>`; a resume without `--model` keeps the transcript's model [C][W]. hage's
   `pane_start` and `resume_argv` pass only `--session-id`/`--resume`, `--permission-mode` and
   `--add-dir` today [H].
5. **Live change**: ACP `session/set_config_option {configId: "model"|"effort"|"fast", value}`;
   claude-agent-acp resolves an alias, calls the SDK's `setModel` or
   `applyFlagSettings({effortLevel})`, and rebuilds `configOptions` [A]. There is no turn check
   in that handler: a change mid-turn is accepted, and the SDK applies it "for subsequent
   responses" [A][K]; the docs say the same for `/model` and `/effort` in a terminal [W]. hage
   exposes this as the RPC `session.setConfig` (daemon) and through `hage acp-proxy`; no `hage`
   CLI command or web control calls it yet [H].
6. **Observe**: the transcript. The model is `message.model` of the last real `assistant`
   record (skip `parent_tool_use_id`, `parent_agent_id`, and the synthetic `<synthetic>`
   value); this is the field claude-agent-acp itself reads at resume (`D/resumed-session.js`)
   [A][T]. The effort is the top-level `effort` field of an `assistant` record (measured
   `"effort":"high"` on 58 of 78 assistant records) [T]. The mode is `permissionMode` on `user`
   records [T][A]. hage's claude transcript reader reads none of these today [H].

## 1. Inventory

**The source is the running CLI.** The SDK starts `claude` as a subprocess and sends a control
`initialize`; the reply type `SDKControlInitializeResponse` has `models: ModelInfo[]` [K]
(`sdk.d.ts` 4569-4575). `ModelInfo` [K] (`sdk.d.ts` 1390-1425):

```
value: string             // "Model identifier to use in API calls"
resolvedModel?: string    // "'sonnet' → 'claude-sonnet-5'"
displayName, description
supportsEffort?: boolean
supportedEffortLevels?: ('low' | 'medium' | 'high' | 'xhigh' | 'max')[]
supportsAdaptiveThinking?, supportsFastMode?
```

claude-agent-acp reads it in `createSession` [A] (`D/acp-agent.js` 7489, 7530-7540):
`initializationResult = await q.initializationResult()`; the list is filtered by the user's
`availableModels` allowlist, `modelOverrides` and managed `deniedModels`
(`applyAvailableModelsAllowlist`, `D/session-model.js`), then `getAvailableModels` picks the
current model by priority `ANTHROPIC_MODEL` > `settings.model` > the resumed transcript's model >
`models[0]` (`D/session-model.js`, comment "Model priority").

**The ACP surface.** `buildConfigOptions` [A] (`D/acp-agent.js` 8255-8290) returns, in order:

| id | category | options | present when |
|---|---|---|---|
| `mode` | `mode` | the permission modes | always |
| `model` | `model` | one row per `ModelInfo` (`value` = the id to send back) | always |
| `effort` | `thought_level` | `default` (un-pin) then each `supportedEffortLevels` of the **current** model | the current model has `supportsEffort` and a non-empty list |
| `fast` | boolean or `on`/`off` | | the current model supports fast mode |
| `agent` | select | `default` + custom agents | at least one custom agent |

The `effort` option is rebuilt after every model switch: the pinned effort is kept when the new
model supports it, else the option is dropped or re-seeded [A] (`D/acp-agent.js` 6805-6880).
The `model` option's `default` row carries the resolved default in its `description` [A]
(`buildModelConfigOption`).

**What needs what** [N]: the list exists only after `initialize`, which is a running `claude`
with a valid login (claude-agent-acp refuses a session with no billable account at that point,
`D/acp-agent.js` 7503-7530). The docs name no offline command: `claude --help` [C] and the
`cli-reference` command table [W] have no `claude models`; the documented views are the
`/model` picker and `/status` inside a session [W]. A gateway can fill the picker from its
`/v1/models` with `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1` [W].

## 2. Values

**Model ids** [W] (`model-config`, "Model aliases"): `default` ("clears any model override and
reverts to the runtime default for your account"), `best` (same as `opus`), `fable`, `sonnet`,
`opus`, `haiku`, `sonnet[1m]`, `opus[1m]`, `opusplan` (opus in plan mode, sonnet otherwise). On
the Anthropic API today: `opus` → Opus 5.5, `sonnet` → Sonnet 5.5, `haiku` → Haiku 5.5;
`fable` → Fable 5.2 from v2.1.321, Fable 5.1 from v2.1.257. This machine runs 2.1.311, so its
`fable` is Fable 5.1 [C][W]. Full ids the docs state: `claude-opus-5-5`, `claude-fable-5-2`,
`claude-fable-5-1`, `claude-fable-5`, `claude-haiku-5-5`, `claude-sonnet-5`, `claude-opus-5`,
`claude-haiku-4-5`, `claude-opus-4-6[1m]`, `claude-sonnet-4-6[1m]`,
`claude-sonnet-4-5-20250929`. The transcript on this machine records `claude-fable-5-1` [T].

The `--model` help text [C]: "Provide an alias for the latest model (e.g. 'fable', 'opus', or
'sonnet') or a model's full name." Over ACP any of these spellings is accepted:
`setSessionConfigOption` falls back to `resolveModelPreference` (exact value, `resolvedModel`,
substring, then token score; `opusplan` → `opus`, `best`/`default` → empty) and sends the
canonical option value to the SDK [A] (`D/acp-agent.js` 5870-5895; `D/session-model.js`).

**Efforts** [C][K][W]: `low`, `medium`, `high`, `xhigh`, `max`. `--effort` also takes
`ultracode` (= `xhigh` with ultracode on, v2.1.203+) [W]. Per model [W] ("Adjust effort level"):
Fable models and Opus 5.5 / Sonnet 5.5 / Haiku 5.5 / Opus 5 / Sonnet 5 / Opus 4.8 / Opus 4.7
take all five; Opus 4.6 and Sonnet 4.6 take `low`, `medium`, `high`, `max`; other models none.
An unsupported level falls back to the highest supported level at or below it [W]. Over ACP the
`effort` option also offers `default`, which clears the SDK flag layer (`toSdkEffortLevel` →
`null`) and hands effort back to the CLI's own resolution [A] (`D/session-effort.js`).

**Defaults** [W]: model `default` → Opus 5.5 (Pro, Max, Ultra, Team, Enterprise, API, AWS,
Bedrock, Agent Platform), Sonnet 4.5 (Foundry); an org default set by an admin wins; "Fable
models are not the account-type default on any plan or provider". Effort: `medium` for Fable
5.2, Opus 5.5, Sonnet 5.5, Haiku 5.5; `xhigh` for Opus 4.7; `high` for the rest of the table.
The CLI's effort resolution order [W]: `CLAUDE_CODE_EFFORT_LEVEL` env > a level picked in the
session (`/effort`, `/model`, `applyFlagSettings()`) > `--effort` > settings
(`modelSettings.<model>.effortLevel`, then `effortLevel`) > the model's default. The model
resolution order [W]: `/model` in session > `--model` > `ANTHROPIC_MODEL` > settings `model` >
`ANTHROPIC_DEFAULT_MODEL`.

## 3. Spawn, hage-driven

`hage new --model <m> --set effort=<e>` [H] (`cli.py` 277-279, `_config_from`): only what the
caller states goes into `config`; `--set KEY=VALUE` takes any key, so `effort` and `fast` ride on
it. The daemon stores `config` on the row and the adapter states it after `session/new`,
`session/resume`, `session/load` and `session/fork` [H] (`adapter.py` `_state_the_settings`):
`set_mode` first, then `set_config_option(key, value)` for each key, which is ACP
`session/set_config_option {configId: key, value}`. A refusal raises `OperationUnavailable`
("agent refused config …") and fails the create [H]. An extension that creates a session passes
`config: {model}` only [H] (`daemon.py` 2880). The real-agent test runs claude with
`{"model": "haiku"}` [H] (`tests/test_real_agents.py` 77).

What is missing [H]:

- The adapter ignores the `configOptions` in the `session/new` reply, so hage never learns the
  inventory or the current value of an option it did not state. `hage acp-proxy` offers an ACP
  client only the `mode` option (`acp_proxy.py` `_config_options`).
- Nothing in the `_meta` of `session/new` carries a model or effort. claude-agent-acp also takes
  `_meta.claudeCode.options.effort` as a pin at creation and spreads every key of
  `_meta.claudeCode.options` (so `model` too) into the SDK `query` options [A]
  (`D/acp-agent.js` 7220, 7322, 7621, 7673). That would set the model before `initialize`, in
  one call, instead of a `set_config_option` after it; hage uses the post-create call today [H].

## 4. Spawn, pane

New [C][W]: `claude --session-id <uuid> --model <alias|id> --effort <level> --permission-mode
<mode>`. `--model` "Overrides the `model` setting and `ANTHROPIC_MODEL`"; `--effort` "Set the
effort level for the current session … On the main conversation's model, overrides the
`modelSettings` and `effortLevel` settings for this session and doesn't persist" [W].
`--fallback-model <a,b>` sets a chain tried when the primary is overloaded; the switch lasts one
turn [C][W].

Resume [C][W]: `claude --resume <id|name> [--model …] [--effort …]`. "Resumed sessions …
keep the model they were using when the transcript was saved"; `--model` or `ANTHROPIC_MODEL`
on the new launch still wins [W]. `--fork-session` with `--resume` makes a new id [C].

hage today [H] (`adapter.py` `pane_start`, `resume_argv`): `claude --session-id <id>` or
`--resume <id>`, `--permission-mode <mode>`, `--add-dir …`, the prompt. No `--model`, no
`--effort`. agy's adapter has the pattern to copy (`CONFIG_FLAGS = {"model": "--model",
"effort": "--effort"}`, `extensions/agy/adapter.py` 80).

## 5. Live change

**ACP** [A] (`D/acp-agent.js` `setSessionConfigOption` 5819-5899, `applyConfigOptionValue`
6895-6925): `session/set_config_option {sessionId, configId, value}`.

- `model`: the value is validated against the option's rows, or resolved from an alias; the
  adapter calls `query.setModel(id)`, rebuilds the `effort` option for the new model, and
  refreshes the context window. The reply is the full new `configOptions`.
- `effort`: `query.applyFlagSettings({effortLevel})` (`null` for `default`); the value pins the
  session (`effortPinnedLevel`) until `default` un-pins it. Since CLI 2.1.284 an effort apply
  without `ultracode` turns ultracode off, so the adapter carries `settings.ultracode` along.
- `fast`: `query.applyFlagSettings({fastMode})`.
- Refusals: an unknown id or a value not in the list throws ("Invalid value for config option
  …"); a `PreModelSwitch` hook can veto a switch ("Model switch blocked by a PreModelSwitch
  hook"); a session whose SDK stream ended throws the session-ended error.

**Mid-turn**: the handler has no "turn is running" check; `setModel` is documented as "Change
the model used for subsequent responses. Only available in streaming input mode" [K]
(`sdk.d.ts` 2891-2897). The docs for the terminal agree: `/model` and `/effort` during a turn
take effect "from the next request it makes in that turn" (`/model`) or "the next message you
send" (`/effort`) [W] (`interactive-mode`, "Queue messages while Claude works"; `model-config`,
"When a new effort level starts"). Whether a mid-turn `set_config_option` lands on the running
turn's next API request or on the next turn was not measured [N].

**Terminal** [W]: `/model <alias|id>` (also saves the user default; `s` in the picker switches
this session only), `/effort <level|auto|status>` (`max` is session-only; a typed level is saved
per model under `modelSettings`). Both work in `-p` from v2.1.205.

**hage** [H]: the daemon RPC `session.setConfig {sessionId, key, value}` calls the live
adapter's `set_config_option` and stores the value on the row (`daemon.py` 3956-3964), so it is
re-stated at the next resume. `hage acp-proxy` maps an ACP `session/set_config_option` for any
key but `mode` onto it (`acp_proxy.py` 315-325). No `hage` CLI command and no web control sends
it yet; the one caller is the proxy. A session re-attached by hage "comes back in the host's
mode, model, effort and fast, whatever the previous process was set to" (`adapter.py` 841), so a
value hage did not state is lost at resume.

## 6. Observe

claude-agent-acp reads the resumed model from the transcript, not from the CLI [A]
(`D/resumed-session.js` `resumedModelFromTranscript`): scan backwards for the last record with
`type == "assistant"`, no `parent_tool_use_id`, no `parent_agent_id`, and a `message.model`
that is a non-empty string not of the form `<…>`; that value is the model. The CLI restores a
resumed query from the same field (comment in that file). The reader is skipped when
`ANTHROPIC_MODEL` or `settings.model` is set, and these win on resume [A] (`getAvailableModels`).

Measured on one local transcript [T] (JSON paths, counts over 358 records):

| path | value | notes |
|---|---|---|
| `assistant.message.model` | `claude-fable-5-1` (78), `<synthetic>` (1) | the model of each reply; `<synthetic>` is a CLI-made record, skipped above |
| `assistant.effort` | `high` (58) | top-level field of an assistant record; absent on the others |
| `user.permissionMode` | `auto` (6) | the mode at that prompt |
| `system.contextUsage.model` | `claude-fable-5-1` | a `/context`-style system record |
| `attachment.attachment.model` | `claude-fable-5-1` | on a `batching_reminder_sent` attachment |

So for a session hage did not configure: model = the last real assistant's `message.model`;
effort = the last assistant record that carries `effort` (a pane user can change both at any
prompt, so read the newest record, not the first). Before the first reply there is no record: a
pane session's model is then only on its argv (`--model`), or unknown.

hage's readers today [H]: `extensions/claude/transcripts.py` and `adapters/transcripts.py`
read no `model` and no `effort` field. The store's `config` column holds only what hage stated.

## Open points

- [N] Measure a `session/new` reply on this machine: the exact `model` rows (`value`, `name`,
  `description`) and the `effort` rows for `default` and for `claude-fable-5-1`, and whether
  `fast` is offered. Needs a live `claude-agent-acp` under the test home (the `verify` skill).
- [N] Measure a mid-turn `set_config_option("model")`: which request gets the new model.
- Decide the hage path for a pane spawn (`--model`, `--effort` on argv, as agy) and for the
  inventory (read `configOptions` from the `session/new` reply, or pass
  `_meta.claudeCode.options` at creation).

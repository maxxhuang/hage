# agy models and efforts: inventory, spawn, live change, observe

> Research for ticket [#553](https://github.com/maxxhuang/hage/issues/553), part of map
> [#204](https://github.com/maxxhuang/hage/issues/204). Measured on this machine on 2026-11-14
> against `agy 1.5.8` (`~/.local/bin/agy`), signed in with a Google account. Builds on
> `docs/research/agy-stream-json.md` (the `-p` stream-json driver) and
> `docs/research/agy-approvals.md` §3 (the hook payload).

**Status:** COMPLETE for the six facts of the ticket. Not measured: the ACP path (`agy acp`
refuses `session/new` without its own login), and the effect of `--model` on a resumed
conversation's next turn (needs a paid turn).

Each fact has a tag:

- **[M]** measured here (the probe is given in §8).
- **[S]** read from the binary: `agy --help`, `agy <sub> --help`, `agy changelog` (the changelog
  is embedded; a line is cited by its release), or `strings -n 8 ~/.local/bin/agy`.
- **[D]** read from the official docs at `antigravity.google/docs` (page named).
- **[I]** inferred from the above. Not measured.

hage code is cited at commit `bdbdae5f`.

## Summary

| Question | Answer |
|---|---|
| Inventory, models | `agy models`: one line per choosable model, `<id>\t<label>`, 20 on this account; needs the network (a dead proxy: `Error: timed out waiting for available models`); no cache file holds the list **[M]**. `--output-format json` on it is refused on 1.5.8 **[M]**, although the 1.1.12 changelog added it **[S]** |
| Inventory, current model | `agy -p /model --output-format stream-json`: one `command_result` `{id, label, effort, is_default}`; no conversation, no model turn; needs the network **[M]** |
| Inventory, efforts | `agy -p /effort --output-format stream-json`: `{adjustable, current, available: [...]}` for the current model only **[M]**. Efforts depend on the model: each id in `agy models` already carries its effort suffix, and an invalid pair is refused with the model's own list (`gemini-4-argon has no "xhigh" effort (available: low, medium, high)`) **[M]** |
| Values | The model id is `<base>-<effort>` (`gemini-4-argon-high`); `--model` also takes the base id (`gemini-4-argon`, the server's default effort then applies **[S]**) and the label (`Gemini 4 Argon (High)`) **[M]**. `--effort`: `low`, `medium`, `high`, `xhigh`, `max`; the set a model offers is a subset (here `low`, `medium`, `high` on every model but 3.1 Pro: `low`, `high`) **[M]**. Default: the `model` key of `~/.gemini/antigravity-cli/settings.json`, a label (`"Gemini 4 Argon (High)"` here); no effort key **[M]** |
| Spawn, hage-driven | `hage new --model <m> --set effort=<e>` → `config` → `AgyAdapter._argv` → `--model <m> --effort <e>` on every spawn and resume (`CONFIG_FLAGS`) **[M]**. Complete, with one value rule: a suffixed id and `--effort` must agree, or agy exits 1 (`--model gemini-4-argon-low conflicts with --effort=high`) **[M]** |
| Spawn, pane | Same two flags, new and `--conversation <id>` **[M]**. hage passes neither: `pane_start` builds no config flags, and the daemon refuses `config` for a pane **[M]** |
| Live change | TUI only: `/model [<name>]` (also saves the default), `/effort [<level>]`, `/model <model> <prompt>` for one prompt **[D]/[S]**. A change while a turn runs applies after that turn's steps **[D]**. No config file reread; a `-p` or stream-json process is fixed at spawn, and `/model`, `/effort` on its stdin exit 2 (`agy-slash-commands.md`) **[M]** |
| Observe | `init.model` in stream-json, only when `--model` was given, echoing the argv string unnormalized **[M]**. Hook stdin `modelName` on every event (a suffixed id) **[M, agy-approvals.md]**; hage drops it today. `conversations/<id>.db`, table `gen_metadata`, one row per model call, holds the base id as text (`gemini-4-argon`) with no effort text **[M]**. The transcript JSONL files hold no model **[M]**. A custom status line gets `model: {id, display_name, effort}` **[D]** |

## 1. Inventory

- **[M]** `agy models` prints `Fetching available models...` and then one line per model:
  `<id>\t<label>`. 20 lines here (§3). It took about 2 s. `agy help models` shows only `-h`.
- **[M]** `agy models` with `HTTPS_PROXY=http://127.0.0.1:9` ended after about 30 s with
  `Error: timed out waiting for available models`. So the list comes from the server, per
  account. No file under `~/.gemini/antigravity-cli/` or `~/.gemini/config/` holds a model id
  (`grep -rl gemini-4-argon` over `cache/`, `settings.json`, `config.json`, `state.json`,
  `jetski_state.pbtxt`: no match).
- **[M]** `agy models --output-format json` on 1.5.8: `Error: flags provided but not defined:
  -output-format`, exit 1. **[S]** The 1.1.12 changelog says this flag was added to `models`
  and `agents` "accepting `json` and `stream-json`". The flag is gone from the subcommand's
  parser. The text list is the only form.
- **[M]** `agy -p /model --output-format stream-json` (no `--model`), about 2 s, exit 0:

  ```json
  {"event":"command_result","command":{"name":"model","data":{"id":"gemini-4-argon-high","label":"Gemini 4 Argon (High)","effort":"high","is_default":false}}}
  ```

  then a `result` with `conversation_id: ""`, `num_turns: 0`, zero usage, and
  `response: "gemini-4-argon-high\tGemini 4 Argon (High)\n"`. No conversation is made. The
  same command with the dead proxy: `/model failed: no model configuration is available for
  this account`, exit 1. So it also needs the network.
- **[M]** `agy -p /effort --output-format stream-json`, the same shape:

  ```json
  {"event":"command_result","command":{"name":"effort","data":{"adjustable":true,"current":"high","available":["low","medium","high"]}}}
  ```

  It reports the current model's efforts only. The efforts of another model come from the
  suffixes in `agy models`, or from the refusal in §2.
- **[D]** `docs/cli/headless/`: "List the available model slugs, then pin one for the run";
  `--model` is "Model slug for this run (refer to `agy models`)". `docs/cli/commands/effort/`:
  `agy -p "/effort"` "shows the current setting read-only"; an argument there fails with
  "/effort takes no arguments".
- **[D]** `docs/models/`: "Run `agy models` to list every model identifier available to your
  account." The set depends on the plan; the docs name models this account does not list
  (Orchestrator, Hydrogen `xhigh`), and `--model gemini-4-hydrogen-xhigh` is refused here
  (§2) **[M]**.
- **[S]** The 1.5.8, 1.5.5, 1.4.3 and 1.3.6 changelogs tie the list to the sign-in path
  (`GEMINI_API_KEY`, `AGY_ADC_AUTH`, an enterprise model gateway, a Google Cloud project), and
  the 1.5.1 changelog says `agy acp` now "offer[s] every model available to your account to
  every ACP client". `settings.json` can also name custom models (the refusal text says
  "known model or custom model in settings"; the 1.2.8 changelog: "custom models configured
  in `settings.json`").
- **[M]** The ACP path was not reachable: `agy acp` answered `initialize` (version 1.5.8,
  `authMethods` oauth-personal, oauth-business, gemini-api-key, agent-platform) and then
  `session/new` with `-32000 Authentication required`. The binary carries
  `json:"configOptions"` on the ACP types **[S]**; its content is not measured.

## 2. Values

- **[M]** `agy models` on this account (2026-11-14), in agy's order:

  | base | labels |
  |---|---|
  | `gemini-4-carbon` | Medium, High, Low |
  | `gemini-4-hydrogen` | High, Medium, Low |
  | `gemini-4-argon` | Medium, High, Low |
  | `gemini-3.8-flash`, `gemini-3.7-flash`, `gemini-3.6-flash` | Medium, High, Low |
  | `gemini-3.1-pro` | Low, High |

  The id is `<base>-<effort>` in lower case; the label is `<Name> (<Effort>)`.
- **[M]** `--effort` takes `low`, `medium`, `high`, `xhigh`, `max`: `--effort nonsense` →
  `invalid --effort "nonsense" (valid: low, medium, high, xhigh, max)`, exit 1. `agy --help`
  prints the same five **[S]**.
- **[M]** Efforts depend on the model: `--model gemini-4-argon --effort xhigh` →
  `gemini-4-argon has no "xhigh" effort (available: low, medium, high)`, exit 1.
- **[M]** `--model` takes three forms, and `init.model` echoes the one given (§6): the id
  (`gemini-4-argon-high`), the base (`gemini-4-argon`), the label (`Gemini 4 Argon (High)`).
  A base with `--effort` is the normal pair. A suffixed id with a different `--effort`:
  `--model gemini-4-argon-low conflicts with --effort=high`, exit 1.
- **[S]** 1.3.4 changelog: `--model` with a base name "picks the model's default thinking
  level (the server's default for that model, otherwise medium, otherwise the lowest
  available)". **[D]** `docs/models/`: "Gemini 4 Hydrogen defaults to `High`"; Orchestrator
  has a fixed configuration, so `--effort` and `/effort` do not apply to it.
- **[M]** An unknown model: `model nonsense is not recognized as a known model or custom model
  in settings`, then `Available models:` and the 20 labels, exit 1. The same for
  `gemini-4-hydrogen-xhigh`. **[D]** `docs/cli/headless/`: headless mode "doesn't silently
  fall back when `--model` names an unknown model".
- **[M]** The default with no flag: `~/.gemini/antigravity-cli/settings.json` has
  `"model": "Gemini 4 Argon (High)"`, a label, and no effort key (keys: `agentMode`,
  `allowNonWorkspaceAccess`, `colorScheme`, `gcp`, `model`, `permissions`, `toolPermission`,
  `trustedWorkspaces`). `agy -p /model` reported that model with `is_default: false`; what
  `is_default` means was not measured. **[S]** 1.1.22 changelog: `/model <name>` "saves it as
  your default". **[D]** `docs/cli/using/`: settings live in that file.
- **[M]** A `-p` run that fails on the model makes no conversation (`conversation_id: ""`,
  `num_turns: 0`, no `init`). So a wrong value costs nothing.

## 3. Spawn, hage-driven

- **[M]** `hage new --model <m> --set effort=<e>` (`cli.py:277-284`, "re-stated on every
  resume") reaches the daemon as `config` (`daemon.py:2938`), is stored
  (`store.set_config`, `daemon.py:3015-3017`) and goes to `create_session` and
  `resume_session` (`daemon.py:3886`). An extension's `hage.session.create` passes
  `config: {"model": ...}` only (`daemon.py:2880`).
- **[M]** `AgyAdapter._argv` (`extensions/agy/adapter.py:457-479`) refuses a key outside
  `CONFIG_FLAGS = {"model": "--model", "effort": "--effort"}` and appends the pair of flags
  after `--mode`. The comment says "Fixed when the process spawns, so stated again at every
  spawn", and `resume_session` runs `_argv` again, so a resume restates both.
- **[M]** The path is complete in mechanism. The value contract is agy's (§2): pass a base id
  with an effort, or a suffixed id alone; a suffixed id with a different effort exits 1 at
  spawn and `AgySession.start` then fails with agy's `result` error. hage does not check the
  pair itself.
- **[M]** `--settings '{"model":"Gemini 3.8 Flash (Low)"}'` (the per-session settings flag)
  spawned with no error and no `init.model` key; whether it set the model was not measured
  (it needs a turn). It is not a path hage uses.
- **[M]** `AgySession._read` reads `init.conversation_id` only (`session.py:282-284`); it
  ignores `init.model`.

## 4. Spawn, pane

- **[S]** `agy --help`: `--model` "Model for the current CLI session", `--effort` "Reasoning
  effort for the current CLI session (low|medium|high|xhigh|max)". Both are top-level flags,
  so they sit beside `--conversation <id>`, `-c`, `-i <prompt>` and `--mode`.
- **[M]** `agy --conversation 95638d6c-… --model gemini-3.8-flash-low` (stream-json, EOF
  stdin) on a conversation made with `gemini-4-argon-high`: `init.model:
  "gemini-3.8-flash-low"`, exit 0. The flag is accepted on a resume. Whether the next turn
  runs on it was not measured (needs a turn). **[D]** `docs/cli/using/`: "the current session
  enforces the command-line override until restarted".
- **[M]** hage's pane argv has neither flag: `pane_start` (`adapter.py:237-268`) builds
  `agy --mode <mode> [-i <prompt>]` or `agy --conversation <id> --mode <mode> [-i <prompt>]`,
  and the daemon refuses a config for a pane: "a session in a Herdr pane takes no config"
  (`daemon.py:3090-3091`).
- **[S]** Side finding: `--mode` now takes `auto` as well (`accept-edits, auto, plan`);
  `MODES` in the adapter has two.

## 5. Live change

- **[D]** `docs/cli/reference/`: `/model` "Choose your preferred reasoning model (persists
  across sessions)"; "To run a single prompt on another model without changing your default,
  use `/model <model> <prompt>`"; `/effort` "Set or inspect the active model's reasoning effort
  level (low through max, depending on the model)". `docs/cli/commands/effort/`: the picker's
  Enter saves the level "as your default"; a direct `/effort low` etc. "switches to that model
  variant for the current session"; `--effort` "applies only to a single run and doesn't
  change the saved default".
- **[S]** 1.1.22 changelog: `/model <name>` "switches to a model by name, slug or label and
  saves it as your default in one step". 1.2.11: effort "selectable with `--effort` or from
  the effort gauge in `/effort` and `/model`". 1.5.8: a fix for "switching a conversation
  from a Gemini model to a custom or admin-managed non-Gemini model, such as Claude", so a
  switch inside one conversation is intended.
- **[D]** Mid-turn, `docs/models/`: "If you change the reasoning model while the agent is
  running, it continues to use the previously selected reasoning model until it completes
  its steps for that turn". So a change is allowed during a turn and applies to the next.
- **[M]** No live change on hage's driven path: `/model` and `/effort` are agy CLI commands
  that a stream-json stdin refuses with exit 2 (`docs/research/agy-slash-commands.md`,
  `CLI_COMMANDS` in the adapter). A change means a restart with new flags, which the adapter
  does at every spawn (§3). No config file reread is documented or seen.
- **[S]** ACP: the 1.5.0 changelog says each ACP session keeps "its own model and thinking
  level", and 1.5.8 sends context-window usage "after a model or thinking level change"; the
  binary has `configOptions` on its ACP types. hage does not use agy's ACP
  (`docs/research/agy-stream-json.md`), and the option names are not measured.

## 6. Observe

Where the model of a conversation can be read, for a session hage did not configure:

- **[M]** stream-json `init`: `"init":{"model":"<argv value>","cwd":…,"tools":[…]}`. The key is
  present only when `--model` was given, and it echoes the flag unnormalized: the id, the base
  or the label, as typed. With no `--model`, with `--effort low` alone, and with `--settings
  {"model":…}`, `init` has no `model` key. **[D]** `docs/cli/headless/`: "`model` and `agent`
  appear only when set with `--model` or `--agent`". No `effort` field. So `init` tells hage
  only what hage itself passed.
- **[M, `agy-approvals.md` §3, agy 1.2.17]** Every hook payload (`PreToolUse`, `PostToolUse`,
  `PreInvocation`, `PostInvocation`, `Stop`, and `SessionStart` per
  `docs/agents/adding-a-coding-agent.md`) has `modelName`, a suffixed id such as
  `gemini-3.7-flash-high`. **[S]** 1.5.3 changelog: hooks "now get the name of the model
  actually in use" also for a custom model. **[M]** hage's hook reader keeps the whole payload
  on `HookCall.payload` (`extensions/agy/hook.py:174-180`) but nothing in `app/src/hage`
  reads `modelName` (`grep -rln modelName app/src/hage`: no file). This is the live path: it
  fires at every tool call of a foreign session with the hook installed, and follows a
  `/model` switch **[I]**.
- **[M]** `~/.gemini/antigravity-cli/conversations/<id>.db` (SQLite; copy it before you open
  it: `sqlite3 -readonly` on the live file gave `unable to open database file (14)`). Tables:
  `trajectory_meta`, `steps`, `gen_metadata`, `executor_metadata`, `parent_references`,
  `trajectory_metadata_blob`, `battle_mode_infos`. The model is in `gen_metadata.data`, a
  protobuf blob, one row per model call: on one 58-row conversation, 54 rows carry
  `gemini-4-argon` (the base id, with `model_enum: MODEL_PLACEHOLDER_M417` beside it), one
  `gemini-4-argon-high`, and one each `gemini-3.5-flash-lite`, `gemini-3.1-pro-low`,
  `gemini-3.8-flash-medium` (side calls: a title, a subagent, a review **[I]**). No effort
  text sits by the base id; the binary has a `thinking_level` enum (`LOW`, `MINIMAL`, …)
  **[S]**, so the effort is a number in the blob **[I]**. The `steps` blobs hold no model id.
- **[M]** `brain/<id>/.system_generated/logs/transcript.jsonl` and `transcript_full.jsonl` hold
  no key with `model` in its name (case-insensitive, one 200 KB / 420 KB conversation).
  `conversation_summaries.db` has no model column (schema read). `jetski_state.pbtxt`,
  `cache/*.json` and `history.jsonl` hold none.
- **[D]** `docs/cli/statusline/`: a custom status line script gets `model: {id, display_name,
  effort}` (`null` until a model is selected); `effort` only for models with several levels.
  **[S]** 1.5.3 changelog: a `model` field on each `subagents` entry of that JSON. TUI only
  (the 1.4.7 changelog: `-p` runs "no longer start your custom status line").
- **[M]** `settings.json`'s `model` is the account's default, not a session's choice.

So for a foreign session: the hook's `modelName` (live, suffixed id) or `gen_metadata` (on
disk, base id, the last row is the current model). For a hage-driven session: what hage
passed, or the same two.

## 7. What this means for hage

1. Inventory: `agy models` (text, network) for the list; `agy -p /model` and `agy -p /effort`
   (stream-json, network, no conversation) for the default and its efforts. Parse the id
   suffix for the per-model efforts; no call returns the full matrix.
2. hage-driven spawn is done; a form should offer base id plus effort (from the suffixes), or
   a suffixed id alone, to avoid the conflict exit.
3. Pane spawn needs the same two flags on `PaneStart.argv` and the daemon's pane refusal of
   `config` lifted for agy.
4. Live change exists only in agy's TUI; on hage's path it is a restart with new flags.
5. Observe: keep `modelName` from the hook payload; or read the last `gen_metadata` row.

## 8. Probes

All in `/tmp/agy-models-probe`, each under `timeout`, stdin `/dev/null` unless stated. The
stream-json runs emit `init` and make a conversation, with no model turn and no quota
(`agy-stream-json.md` `p7`).

| Probe | Command | Result |
|---|---|---|
| list | `agy models` | 20 lines, exit 0 |
| list offline | `HTTPS_PROXY=http://127.0.0.1:9 agy models` | timed out, error |
| list json | `agy models --output-format json` | flag not defined, exit 1 |
| current | `agy -p /model --output-format stream-json` | `command_result` `{id,label,effort,is_default}` |
| current offline | same, dead proxy | `no model configuration is available`, exit 1 |
| efforts | `agy -p /effort --output-format stream-json` | `{adjustable,current,available}` |
| bad model | `agy --input-format stream-json --output-format stream-json --mode accept-edits --model nonsense` | refused, lists labels, exit 1 |
| id | `… --model gemini-4-argon-high` | `init.model` echoes it |
| label | `… --model "Gemini 4 Argon (High)"` | `init.model` echoes it |
| base | `… --model gemini-4-argon` | `init.model` echoes it |
| bad pair | `… --model gemini-4-argon --effort xhigh` | `has no "xhigh" effort`, exit 1 |
| conflict | `… --model gemini-4-argon-low --effort high` | `conflicts with --effort=high`, exit 1 |
| bad effort | `… --effort nonsense` | `valid: low, medium, high, xhigh, max`, exit 1 |
| default | `…` (no model flag) | no `init.model` |
| effort only | `… --effort low` | no `init.model` |
| settings | `… --settings '{"model":"Gemini 3.8 Flash (Low)"}'` | no `init.model` |
| not on account | `… --model gemini-4-hydrogen-xhigh` | refused, exit 1 |
| resume | `… --conversation 95638d6c-… --model gemini-3.8-flash-low` | `init.model` echoes it |
| acp | `agy acp` with `initialize`, `session/new` | `Authentication required` |
| db | copy of `conversations/c76050d9-….db`, Python `re` over the blobs | §6 |

Residue: six conversations in `~/.gemini/antigravity-cli/` (`conversations/<id>.db` and
`brain/<id>`): `95638d6c-260c-4666-9b26-25a0f704c37c`, `963f98be-4fe7-4bd9-aac9-b5e6038c54b4`,
`edf97c8b-f617-45b3-98b9-edc9c0bf3166`, `ecec2f05-00d4-4c09-81aa-5293a7bafdef`,
`8a7e0f39-8013-4233-ba30-9eb93aff8947`, `e35dc445-8286-462a-acc9-7f30efa148a8`, all with cwd
`/tmp/agy-models-probe` and no turn.

## 9. Open questions

- Does `--model` on `--conversation <id>` change the next turn, or does the conversation keep
  its model? Needs one paid turn and a read of `gen_metadata`.
- The ACP `configOptions` for model and effort (needs `agy acp --login`).
- What `is_default: false` means in `agy -p /model` when `settings.json` names that model.
- The number that encodes the effort in `gen_metadata.data`.

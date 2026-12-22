# cursor-agent: skill compatibility

> Research for ticket [#874](https://github.com/maxxhuang/hage/issues/874), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Measured on this machine (macOS, arm64)
> on 2026-12-05 and 2026-12-06 with `cursor-agent 2026.12.04-3564be9`, and finished by
> ticket [#876](https://github.com/maxxhuang/hage/issues/876) on 2026-12-22 with
> `cursor-agent 2026.12.15-99da7c2` (the 2026-12-06 run stopped early: the Cursor team reached its
> usage limit). All runs used a scratch `HOME` with synthetic skills (a Keychains link for the
> sign-in and a copy of the CLI state, as the `cursor_home` test fixture does). The real
> `~/.cursor`, `~/.claude` and `~/.agents` were not written. No usage-limit reply came in the
> 2026-12-22 runs.

Each fact has a tag:

- **[M]** measured here with `cursor-agent 2026.12.04-3564be9` (2026-12-05 and 2026-12-06).
- **[M2]** measured here with `cursor-agent 2026.12.15-99da7c2` (2026-12-22), model `composer-2.5`.
- **[S]** read from the installed bundle
  `~/.local/share/cursor-agent/versions/2026.12.04-3564be9/index.js` (minified JavaScript).
- **[S2]** read from the installed bundle of 2026.12.15-99da7c2 (2026-12-22).
- **[C]** read from hage's code on main `046539d` (2026-12-22).
- **[D]** read from the Cursor skills page on 2026-12-06. `https://cursor.com/docs/context/skills`
  now redirects (308) to `https://docs.grok.com/build/agents-window/skills`.

## Fixtures

The builder is `_cursor_skill_fixtures` in `app/tests/test_real_agents.py`. Each probe skill
returns a token, so a reply proves which file the model used.

| Fixture | Where |
|---|---|
| 1. linked | one folder `~/shared-skills/hv-linked/` (with `reference.txt`), linked as `~/.cursor/skills/hv-linked` and `~/.claude/skills/hv-linked` |
| 2. plugin | a Claude Code plugin `hvplug@hvmarket` in `~/.claude/plugins/cache/hvmarket/hvplug/1.0.0/`, named in `~/.claude/plugins/installed_plugins.json` and enabled in `~/.claude/settings.json`. Skills: `hv-plugin-ok`, `hv-plugin-bad` (invalid YAML), `hv-dup` |
| 3. invalid YAML | `~/.cursor/skills/hv-bad` and `~/.claude/skills/hv-bad-claude`: `description: Standalone probe: this unquoted colon breaks YAML` |
| 4. duplicate names | `hv-dup` in `~/.cursor/skills`, `~/.claude/skills`, the project `.cursor/skills` and `.agents/skills`, and the plugin; each with its own description |
| 5. script | `~/.cursor/skills/hv-script`: `SKILL.md` says to run `python3 scripts/token.py`; the script reads `service/answer.json` (the stand-in for a service) and prints the token. `hv-script-dep`: the script imports a module that is not installed |
| 6. Claude-only tool | `~/.cursor/skills/hv-claude-tool`: `allowed-tools: Monitor`; the body says to call the `Monitor` tool |
| restart | `~/.cursor/skills/hv-late`, made after the chat started |

## Session types

- **Driven (ACP)**: `cursor-agent acp`, as hage starts it. Measured with a small ACP client
  (`initialize`, `session/new` or `session/load`, `session/prompt`) and with a `vh` instance
  (`hage new --agent cursor`, the session journal). The model was `composer-2.5`: with no model,
  ACP starts on `auto-smart`, and each turn's only reply was `Upgrade your plan to continue`
  with stop reason `end_turn` [M].
- **Foreign (print)**: `cursor-agent -p --trust --force --model auto` [M]; with `--model
  composer-2.5` on 2026.12.15 [M2].
- **TUI**: `cursor-agent --trust --force --model composer-2.5` in a private tmux socket [M2]. See
  "TUI".

## Results

The model's skill list is the `<agent_skills>` block in the chat's `store.db` (print:
`$CURSOR_CONFIG_DIR/chats/…`; ACP: `$CURSOR_CONFIG_DIR/acp-sessions/<id>/store.db`). The command
list is the ACP `available_commands_update`.

| Fixture | Stage | Driven (ACP) | Foreign (print) |
|---|---|---|---|
| 1. linked | discovery | one model entry, at the `~/.cursor/skills/hv-linked` link path; one command `hv-linked` [M] | one model entry, at the `~/.cursor` link path [M] |
| 1. linked | parsing | ok [M] | ok [M] |
| 1. linked | invocation | `/hv-linked`: Cursor puts the skill in the turn; the model does not `Read` the `SKILL.md` [M] | `/hv-linked`: the same, no `Read` of `SKILL.md`; reply `HV-LINKED-<token>` [M2]. By model use ("What is the hv linked answer?"): `Read` of `SKILL.md` at the `~/.cursor` link path, then `reference.txt` [M2] |
| 1. linked | resource path | the model read `reference.txt` at the link path and replied with its token [M] | the same: the `reference.txt` read is at the `~/.cursor/skills/hv-linked` link path, and the reply has the token [M2] |
| 2. plugin | discovery | **not listed**: no model entry and no command, also after a 40 s wait before the first prompt [M] | `hv-plugin-ok` listed, at its plugin cache path [M] (two runs); listed again on 2026.12.15 [M2] |
| 2. plugin | parsing | `hv-plugin-bad` not listed [M] | `hv-plugin-bad` **left out with no entry**; no text in the store, stderr or `worker.log` [M] |
| 2. plugin | invocation | `/hv-plugin-ok` is plain text. The model found the file only because the scratch folder held the home; it then followed the skill [M]. Treat as unsupported | `/hv-plugin-ok` works: reply `HV-PLUGIN-<token>` with no tool call (the skill is in the turn) [M2]. By model use: `Read` of the plugin-cache `SKILL.md`, and the reply has the token [M2] |
| 3. invalid YAML | discovery and parsing | a model entry with the path and **no description**; no command [M] | the same: `<agent_skill fullPath="…/hv-bad/SKILL.md" />` [M] |
| 3. invalid YAML | where reported | nowhere in the ACP frames, the store or stderr [M]. The bundle keeps a `parseError` field [S]. The docs name a warning for Cloud Agents only [D] | nowhere in the store, stderr or `worker.log` [M] |
| 4. duplicates | model list | `~/.cursor` and project `.cursor` copies (2 entries) [M] | `~/.cursor`, project `.cursor` and plugin copies (3 entries) [M]; the same on 2026.12.15 [M2] |
| 4. duplicates | commands | one `hv-dup`, with the **`~/.claude` copy's** description ("(user skill)"); no project skills in the commands at all [M] | none |
| 4. duplicates | which wins for `/hv-dup` | the `~/.claude` copy: reply `DUP-CLAUDE-USER`; it matches the command list's description, not the model's list, which has no `~/.claude` copy [M2] | the same: `DUP-CLAUDE-USER` [M2] |
| 5. script | invocation | model use: it read `SKILL.md` from its list [M]; the same on 2026.12.15 [M2] | model use ("What is the hv service token?"): `Read` of `SKILL.md` [M2] |
| 5. script | resource path | it ran `python3 <skill folder>/scripts/token.py` with the full path [M] | shell `python3 <home>/.cursor/skills/hv-script/scripts/token.py`, the full path [M2] |
| 5. script | execution | exit 0, the token came back and the reply has it [M]; the same on 2026.12.15 [M2] | the token came back; reply `HV-SCRIPT-<token>` [M2] |
| 5. missing module | execution | exit 1, `ModuleNotFoundError: No module named 'hv_absent_module_874'` in the shell result; the model reported it. No Cursor-level message [M] | the shell ran the script; the model replied with the exact traceback `ModuleNotFoundError: No module named 'hv_absent_module_874'`; no Cursor-level message [M2] |
| 6. Claude-only tool | invocation | `/hv-claude-tool`: the model ran `echo` in its shell tool in place of `Monitor`; no error, no warning [M] | the model searched for `Monitor` (`getMcpToolsToolCall`, no match) and called it once: Cursor's tool error `Built-in tool "Monitor" not found in namespace "cursor"`. It then ran `echo HV-TOOL-<token>` in the shell and said that `Monitor` is not available. No warning when the skill loads [M2] |
| restart | live chat | a skill made after the start: no new command list, not in the model's list (it said it had none), `/hv-late` not expanded [M] | not applicable: each `-p` call is a new process |
| restart | resumed chat (new process, `session/load`) | the command list has `hv-late` and `/hv-late` works; the model's own list stays the one of the chat's start [M] | a first chat "Reply DONE", then `hv-late` made, then `-p --resume <chat> /hv-late`: reply `HV-LATE-OK`. A resumed print chat runs a skill made after the chat started (each `-p` is a new process) [M2] |

Through hage (the `vh` walk, discovery only, 2026-12-06): `hage new --agent cursor --mode auto
--model composer-2.5` gave the journal one `available_commands_update` with 30 commands. The
`hv-` ones were `hv-dup` (the `~/.claude` description), `hv-claude-tool`, `hv-linked`,
`hv-script-dep` and `hv-script`; no plugin skill and no skill with invalid YAML [M]. hage starts
`cursor-agent acp` with its own `CURSOR_CONFIG_DIR`. With a separate config folder, the user
skills still come from `$HOME/.cursor/skills` [M], so hage's folder does not hide them.

Driven (ACP) on 2026.12.15 [M2]:

- `/hv-dup`: reply `DUP-CLAUDE-USER`, the `~/.claude` copy.
- The script skill: `Read` of `SKILL.md`, shell `python3 <full path>/token.py`, and the token
  comes back.
- The command list has 30 entries: `hv-dup`, `hv-claude-tool`, `hv-linked`, `hv-script-dep` and
  `hv-script`; no plugin skill and no skill with invalid YAML (unchanged from 2026.12.04).
- Timing: `session/new` answers at 6.1 s and `available_commands_update` comes at 7.0 s, after the
  answer. A client that reads the list right after `session/new` returns sees none. hage is not
  affected: its daemon keeps and journals the list whenever it comes. The driven real-agent test
  now waits up to 30 s for the first list (#876).

Through hage (the `vh` walk, 2026-12-22, 2026.12.15) [M2]: `hage new --agent cursor --mode auto
--model composer-2.5` gave the journal one `available_commands_update` with 29 entries: `hv-dup`
with the `~/.claude` copy's description, `hv-linked`, `hv-script-dep` and `hv-script`; no plugin
skill and no skill with invalid YAML. Prompts:

- "What is the hv service token? Reply with the token line only.": `end_turn`; the reply
  `HV-SCRIPT-<token>`. The journal has the tool call `python3 <home>/.cursor/skills/hv-script/scripts/token.py`.
  `hage read` shows only the tool titles (`⚙ Read`, `⚙ Shell`) and the reply, as it does for every
  agent.
- `/hv-linked`: `end_turn`; reply `HV-LINKED-<token>` after one `⚙ Read`.
- `/hv-dup`: `end_turn`; reply `DUP-CLAUDE-USER`.
- `hage activity`: each turn `completed`.

## TUI

Measured on 2026.12.15 [M2] with `cursor-agent --trust --force --model composer-2.5` in a private
tmux socket.

- The store's model list is the same as print mode: one `hv-linked`; `hv-plugin-ok` listed; no
  `hv-plugin-bad`; `hv-bad` and `hv-bad-claude` with no description; three `hv-dup` copies
  (`~/.cursor`, project `.cursor` and plugin).
- `/hv-dup`: the first Enter only picks the command in the menu; a second Enter sends it. The
  reply is `DUP-CLAUDE-USER`.
- The script skill: the screen shows `Used hv-script`, `$ python3 <full path>/token.py` and the
  token.

Other facts:

- The skill roots in the bundle: `.cursor/skills`, `.claude/skills`, `.codex/skills`,
  `.grok/skills`, `.agents/skills` and the built-in `.cursor/skills-cursor` [S]. The docs list
  the same project and user roots, and a nested `.cursor/skills` or `.agents/skills` folder in
  the repository [D]. The docs do not mention Claude Code plugins, duplicate names or symlinks [D].
- The Claude plugin loader reads `~/.claude/plugins/installed_plugins.json` and
  `enabledPlugins` in `~/.claude/settings.json` (a project `false` turns a plugin off) [S]. A
  plugin skill whose frontmatter fails is caught and dropped with a log call [S].
- Print mode on 2026.12.04 refuses `--model auto-smart` ("Cannot use this model") [M]. The real
  tests now use `composer-2.5` (`HAGE_CURSOR_TEST_MODEL`).

## Upstream defects (Cursor or a skill file)

- A Claude plugin skill with invalid YAML is dropped with no entry and no visible message, while
  the plugin's other skills load.
- A standalone skill with invalid YAML is listed to the model with no description, and the parse
  error shows nowhere in print or ACP mode. The command list leaves it out.
- `cursor-agent acp` does not load enabled Claude plugin skills; print mode and the TUI do (the
  same on 2026.12.15 [M2]).
- For one name in several roots, the ACP command list and the model's list choose different
  copies (`~/.claude` and `~/.cursor`). The command list has no project skills. `/name` runs the
  `~/.claude` copy in all three session types [M2], though the model's list does not have that
  copy.
- A skill that names a tool Cursor does not have: in print mode (2026.12.15) the model calls it
  once and gets Cursor's tool error `Built-in tool "Monitor" not found in namespace "cursor"`, then
  uses the shell. No warning shows when the skill loads [M2]. On 2026.12.04 the driven chat used
  the shell with no error [M].
- `cursor-agent acp` sends `available_commands_update` after it answers `session/new`: 0.9 s and
  0.8 s later in two runs (2026.12.15) [M2].
- `cursor-agent acp` defaults to `auto-smart`, which answered every turn with `Upgrade your plan
  to continue` and `end_turn` on this account; print mode refuses that id.
- The owner's skill library has files that fail a strict YAML parse (3 files on 2026-12-22). The
  paths are kept out of the repository.

## Owner comparison (2026-12-22, paths kept out of the repository)

- The #874 tool, run again: 19 skill roots, 261 unique `SKILL.md` files, 3 fail a strict YAML parse
  [M2] (2026-12-06: 20 roots, 540 files, 4 fail; the library changed). Two are standalone skills and one
  is in an enabled Claude plugin. A disabled plugin's file from the 2026-12-06 list is not loaded.
- A print chat in a scratch `HOME` that links the owner's three skill roots and copies the plugin
  list and `enabledPlugins` listed 221 skills [M2]. Each failing standalone skill is listed once
  with no description. The failing skill of the enabled plugin has no entry. This matches the
  synthetic fixtures. The run wrote nothing in the owner's roots (mtimes and checksums before and
  after).

## #899 clock check

In one ACP chat on 2026.12.15 [M2], each turn's store `USER_STARTED` stamp (field 25 of the user
message, epoch ms) minus the host time at which the client sent `session/prompt` was +0.718 s and
+0.747 s. The client was the probe's own ACP client, not hage. So in these two turns the stamp was
not earlier than the prompt time. The data does not tell a local clock from a server clock that is
in sync with the host. The `STAMP_SLACK` constant that the #899 comment names is not in the code [C].
The #899 build keys the awaited end by its request, not by a stamp window [C].

## hage defects and gaps

- No hage defect in discovery: the driven chat sees what `cursor-agent acp` lists.
- Fixed here: the real tests passed `--model auto-smart`, which 2026.12.04 refuses.
- A plan or usage message arrives as a plain reply with `end_turn`. hage ends such a turn as an
  error (#877).
- `/hv-dup` and the other `/` commands work in a hage-driven chat on 2026.12.15 [M2].
- After `hage stop`, `cursor-agent`'s `worker-server` and a language server it started stay alive
  with the instance's `HAGE_HOME`, so `vh down` stops and names them.

## Not measured

- Usage-limit ACP frames (#877): the account was not at a usage limit on 2026-12-22 (every turn
  answered), so the state could not be made. The text "reached its usage limit" is not in the
  2026.12.15 bundle [S2]. The server sends it, so the bundle does not show the ACP form. The
  match in `extensions/cursor/session.py` (`USAGE_LIMIT_REPLY`) stays as built.
- Out of the scope of #874 and #876: nested skills, `~/.agents/skills` and `~/.codex/skills` as
  user roots, project `.claude/skills` and `.codex/skills` duplicates,
  `disable-model-invocation`, Linux.

## Side effects of this research

- Scratch folders: `~/Data/hage-notes/780/874/scratch/` and one `vh` instance (removed). The real
  `~/.cursor/hooks.json`, `~/.cursor/cli-config.json` and `~/.claude/settings.json` had the same
  mtime and SHA-256 before and after.

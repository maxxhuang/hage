# cursor-agent: skill compatibility

> Research for ticket [#874](https://github.com/maxxhuang/hage/issues/874), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Measured on this machine (macOS, arm64)
> on 2026-12-05 and 2026-12-06 with `cursor-agent 2026.12.04-3564be9`. All runs used a scratch
> `HOME` with synthetic skills (a Keychains link for the sign-in and a copy of the CLI state, as
> the `cursor_home` test fixture does). The real `~/.cursor`, `~/.claude` and `~/.agents` were
> not written. The run stopped early: the Cursor team reached its usage limit (see Not measured).

Each fact has a tag:

- **[M]** measured here with `cursor-agent 2026.12.04-3564be9`.
- **[S]** read from the installed bundle
  `~/.local/share/cursor-agent/versions/2026.12.04-3564be9/index.js` (minified JavaScript).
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
- **Foreign (print)**: `cursor-agent -p --trust --force --model auto`.
- **TUI**: not measured.

## Results

The model's skill list is the `<agent_skills>` block in the chat's `store.db` (print:
`$CURSOR_CONFIG_DIR/chats/…`; ACP: `$CURSOR_CONFIG_DIR/acp-sessions/<id>/store.db`). The command
list is the ACP `available_commands_update`.

| Fixture | Stage | Driven (ACP) | Foreign (print) |
|---|---|---|---|
| 1. linked | discovery | one model entry, at the `~/.cursor/skills/hv-linked` link path; one command `hv-linked` [M] | one model entry, at the `~/.cursor` link path [M] |
| 1. linked | parsing | ok [M] | ok [M] |
| 1. linked | invocation | `/hv-linked`: Cursor puts the skill in the turn; the model does not `Read` the `SKILL.md` [M] | not measured |
| 1. linked | resource path | the model read `reference.txt` at the link path and replied with its token [M] | not measured |
| 2. plugin | discovery | **not listed**: no model entry and no command, also after a 40 s wait before the first prompt [M] | `hv-plugin-ok` listed, at its plugin cache path [M] (two runs) |
| 2. plugin | parsing | `hv-plugin-bad` not listed [M] | `hv-plugin-bad` **left out with no entry**; no text in the store, stderr or `worker.log` [M] |
| 2. plugin | invocation | `/hv-plugin-ok` is plain text. The model found the file only because the scratch folder held the home; it then followed the skill [M]. Treat as unsupported | not measured |
| 3. invalid YAML | discovery and parsing | a model entry with the path and **no description**; no command [M] | the same: `<agent_skill fullPath="…/hv-bad/SKILL.md" />` [M] |
| 3. invalid YAML | where reported | nowhere in the ACP frames, the store or stderr [M]. The bundle keeps a `parseError` field [S]. The docs name a warning for Cloud Agents only [D] | nowhere in the store, stderr or `worker.log` [M] |
| 4. duplicates | model list | `~/.cursor` and project `.cursor` copies (2 entries) [M] | `~/.cursor`, project `.cursor` and plugin copies (3 entries) [M] |
| 4. duplicates | commands | one `hv-dup`, with the **`~/.claude` copy's** description ("(user skill)"); no project skills in the commands at all [M] | none |
| 4. duplicates | which wins for `/hv-dup` | not measured | not measured |
| 5. script | invocation | model use: it read `SKILL.md` from its list [M] | not measured |
| 5. script | resource path | it ran `python3 <skill folder>/scripts/token.py` with the full path [M] | not measured |
| 5. script | execution | exit 0, the token came back and the reply has it [M] | not measured |
| 5. missing module | execution | exit 1, `ModuleNotFoundError: No module named 'hv_absent_module_874'` in the shell result; the model reported it. No Cursor-level message [M] | not measured |
| 6. Claude-only tool | invocation | `/hv-claude-tool`: the model ran `echo` in its shell tool in place of `Monitor`; no error, no warning [M] | not measured |
| restart | live chat | a skill made after the start: no new command list, not in the model's list (it said it had none), `/hv-late` not expanded [M] | not measured |
| restart | resumed chat (new process, `session/load`) | the command list has `hv-late` and `/hv-late` works; the model's own list stays the one of the chat's start [M] | not measured |

Through hage (the `vh` walk, discovery only, 2026-12-06): `hage new --agent cursor --mode auto
--model composer-2.5` gave the journal one `available_commands_update` with 30 commands. The
`hv-` ones were `hv-dup` (the `~/.claude` description), `hv-claude-tool`, `hv-linked`,
`hv-script-dep` and `hv-script`; no plugin skill and no skill with invalid YAML [M]. hage starts
`cursor-agent acp` with its own `CURSOR_CONFIG_DIR`. With a separate config folder, the user
skills still come from `$HOME/.cursor/skills` [M], so hage's folder does not hide them.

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
- `cursor-agent acp` does not load enabled Claude plugin skills; print mode does.
- For one name in several roots, the ACP command list and the model's list choose different
  copies (`~/.claude` and `~/.cursor`). The command list has no project skills.
- `cursor-agent acp` defaults to `auto-smart`, which answered every turn with `Upgrade your plan
  to continue` and `end_turn` on this account; print mode refuses that id.
- The owner's skill library has files that fail a strict YAML parse. The paths are kept out of
  the repository.

## hage defects and gaps

- No hage defect in discovery: the driven chat sees what `cursor-agent acp` lists.
- Fixed here: the real tests passed `--model auto-smart`, which 2026.12.04 refuses.
- A plan or usage message arrives as a plain reply with `end_turn`; hage shows it as a reply.
- After `hage stop`, `cursor-agent`'s `worker-server` and a language server it started stay alive
  with the instance's `HAGE_HOME`, so `vh down` stops and names them.

## Not measured

- The Cursor team usage limit ("Your team has reached its usage limit … return on 12/16/2026")
  stopped all real turns on 2026-12-06. Not measured because of it: every print-mode invocation
  and execution, the TUI, a prompt through a hage-driven session, `/hv-dup`, and the two new
  real-agent tests.
- Nested skills, `~/.agents/skills` and `~/.codex/skills` as user roots, project `.claude/skills`
  and `.codex/skills` duplicates, `disable-model-invocation`, Linux.

## Side effects of this research

- Scratch folders: `~/Data/hage-notes/780/874/scratch/` and one `vh` instance (removed). The real
  `~/.cursor/hooks.json`, `~/.cursor/cli-config.json` and `~/.claude/settings.json` had the same
  mtime and SHA-256 before and after.

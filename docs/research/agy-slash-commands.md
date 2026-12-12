# agy's slash commands in a view's `/` list

> Research for ticket [#227](https://github.com/maxxhuang/hage/issues/227), part of map
> [#127](https://github.com/maxxhuang/hage/issues/127). Measured on this machine on
> 2026-10-17 against `agy 1.4.0` (`agy --version`). hage code is cited at commit `4107989`.

Each fact has a tag:

- **[M]** measured here. The probe (`p1` … `p12`) is in "Probes" at the end.
- **[D]** read from agy's built-in docs, which agy installs as skills under
  `~/.gemini/antigravity-cli/builtin/skills/`. They say what the authors intend.
- **[C]** a line of `agy changelog` (1.4.0 prints the release notes of all versions).
- **[S]** a string from the binary (`strings -n 6 ~/.local/bin/agy`).

## Summary

**Verdict: build the list in the agy adapter from `agy -p /skills --output-format json`
(or `stream-json`), once per agy process. List skills only. Do not list agy's built-in CLI
commands: on hage's stream-json path each of them ends the agy process.**

| Question | Answer |
|---|---|
| What runs as `/name` on hage's path | skills only (project, user, plugin, built-in), by frontmatter `name` **[M]** |
| Legacy workflows (`.agents/workflows/*.md`) | not expanded; the prompt goes to the model as text **[M]**. Deprecated **[D]** |
| Built-in CLI commands (`/help`, `/skills`, `/model`, `/clear`, …) | refused on stream-json stdin: an error `result`, then **exit 2** **[M]** |
| Unknown `/name` | plain text to the model, no error **[M]** |
| `init` frame | `cwd`, `tools`, `permission_mode` only; no skills, no commands **[M]** |
| A machine-readable list | `agy -p /skills --output-format stream-json`: one `command_result` event with `data.skills[]` = `{name, description, path, builtin, model_invocable, plugin?}`; about 3 s, no model turn, no quota, no conversation **[M]** **[C]** |
| When the set changes | fixed at process start. A skill added while agy runs does not expand, also 40 s later; a new process expands it **[M]** |

## 1. Where agy keeps them

### Skills

A skill is `skills/<dir>/SKILL.md` with YAML frontmatter `name` and `description` **[D]**
(`agy-customizations/docs/skills.md`). The slash name is the frontmatter `name`, not the
directory name: `.agents/skills/dir-name/SKILL.md` with `name: front-name` is listed and runs as
`/front-name` (`p6`, `p8`) **[M]**.

Discovery roots, highest priority first **[D]** (`agy-customizations/SKILL.md`):

1. Workspace: `.agents/` (also `.agent/`, `_agents/`, `_agent/`), from the cwd up to the
   repository root.
2. Declared: `skills.json` / `plugins.json` in those `.agents/` dirs (`json_configs.md`).
3. Global: `~/.gemini/config/` (`skills/`, `plugins/<name>/skills/`, `skills.json`).
4. Built-in: shipped with the CLI, unpacked to `~/.gemini/antigravity-cli/builtin/skills/`.
5. Global declared configurations.

Measured on this machine (`p2`, cwd `/tmp/agy227/proj`): 114 skills **[M]**.

| Source | Count | Path |
|---|---|---|
| user | 57 | `~/.gemini/config/skills/` (a symlink to `~/.agents/skills`) |
| plugin | 50 | `~/.gemini/config/plugins/<plugin>/skills/`; `name` is `<plugin>:<skill>` |
| built-in | 5 | `~/.gemini/antigravity-cli/builtin/skills/` (9 dirs; agy lists only the 5 the agent enables **[C]**) |
| user (other) | 1 | `~/.gemini/skills/review-alerts-g` |
| project | 1 | `/tmp/agy227/proj/.agents/skills/hage-probe` |

- The walk-up to the repository root works in a real git tree: a skill in the worktree's
  `.agents/skills/` was listed from `app/src` (`p7`) **[M]**. An empty `.git` directory is not
  a root: from `proj/sub` the project skills were not listed (`p6`) **[M]**.
- `disable-slash-command: true` in the frontmatter hides a skill from the `/` menu and from
  `/name` **[C]**. Measured: it is not in `/skills`, and `/hidden-probe` was not expanded
  (`p6`, `p8`) **[M]**. The model can still find and use it.
- `model_invocable: false` (28 of 114 here) marks a skill only the user can start. It is
  still a slash command, so it belongs in the list.

### Workflows

`.agents/workflows/*.md` and `~/.gemini/config/{global_workflows,workflows}/*.md` are
deprecated; skills "provide all the capabilities of workflows, plus first-class slash command
support" **[D]** (`migrate-workflows/SKILL.md`). Measured: `/hage-wf` for
`.agents/workflows/hage-wf.md` was **not** expanded. The model got `/hage-wf` as text, then
looked for the file with `run_command` and `view_file` and found it (`p4`) **[M]**. `/skills`
does not list workflows **[M]**. This machine has no workflow files.

### Custom commands

agy has no separate custom-command format. Skills are its custom commands **[D]**.

### Built-in CLI commands

`agy -p /help --output-format stream-json` lists the commands that print mode answers itself
(`p1`) **[M]**: `agents`, `changelog`, `config` (`settings`), `credits`, `effort`, `help`,
`hooks`, `model`, `permissions`, `plugin`, `skills`, `usage` (`quota`). The TUI has more
(`/clear`, `/fork`, `/goal`, `/remote-control`, …); in print mode they are refused **[C]**.
`/plan` is a mode prefix: `--mode plan` puts `/plan ` before each prompt
([agy-stream-json §2](agy-stream-json.md)), and a skill still expands under it (`p11`) **[M]**.

### Does a frame list them?

No. The stream-json `init` event has `conversation_id` and `init: {cwd, tools,
permission_mode}` only (`p3`, `p4`) **[M]**. No other event lists skills or commands. The binary
has a `GetSlashCommands` RPC and `SLASH_COMMAND_TYPE_SKILL` **[S]**, but nothing on the `-p`
path exposes them.

## 2. Does `/name` on stream-json stdin run it?

Sent as `{"event":"user","message":{"content":"/name"}}` on one long-lived
`agy --input-format stream-json --output-format stream-json -p=` process:

| Sent | Result | Probe |
|---|---|---|
| `/hage-probe` (project skill) | expanded: the transcript `USER_INPUT` holds `/hage-probe is a [Slash Command]: <SKILL>…contents…</SKILL>`; reply `PINEAPPLE-SKILL`, no tools | `p4` **[M]** |
| `/front-name` (frontmatter name ≠ dir) | expanded | `p8` **[M]** |
| `/hage-probe` with `--mode plan` | expanded | `p11` **[M]** |
| `/hage-wf` (legacy workflow) | plain text; the model found the file with tools | `p4` **[M]** |
| `/hidden-probe` (`disable-slash-command`) | plain text; the model read the skill file | `p8` **[M]** |
| `/nosuch-thing reply with the word OK only` | plain text, no error; reply `OK` | `p8` **[M]** |
| `/help`, `/skills`, `/model` | `result` `ERROR` "`/help` is answered by the CLI itself and is unavailable with --input-format stream-json; run it as its own --print /help invocation"; **exit 2** | `p3`, `p5` **[M]** |
| `/clear` | `result` `ERROR` "`/clear` is not available in print mode … pass --disable-slash-commands to send /clear to the model as literal text"; **exit 2** | `p5` **[M]** |
| ` /help reply with …` (leading space) | agy trims it: `ERROR` "/help takes no arguments", **exit 2** | `p12` **[M]** |

- In `p3` the process exited 2 right after the `/help` error, although stdin was still open
  and the next prompt was already sent **[M]**. So a built-in command ends the session, not
  only that turn.
- Skill expansion in print mode is intended **[C]**: "Added slash-command and skill expansion to
  print mode, so a headless run such as `-p "/my-skill review this diff"` now resolves and
  applies the skill … with `--disable-slash-commands` to opt out." Text after the name goes
  with it as the request.
- `--disable-slash-commands` would stop the exit-2 refusals, but it also stops skill expansion
  **[C]** (`agy --help`).

What this means for hage today: a user who types `/help` (or `/model`, `/clear`, …) in an agy
view kills the agy process. `AgySession._read` gets the error `result`, then exit 2, and
`_die` sends `session_exit` `fatal` (`app/src/hage/adapters/agy_session.py`). The next prompt
resumes the conversation, so nothing is lost, but the view shows a crash.

## 3. When the list changes, and how hage can notice

- **Fixed per process.** A skill written while agy ran was not expanded when sent 1 s later
  (`p8`) or 40 s later (`p10`). A new process in the same cwd expanded it at once (`p9`)
  **[M]**. agy 1.x does this for speed: "Fixed unnecessary filesystem customization discovery
  walks running on every user message" **[C]**. The TUI has `/skills reload` **[C]**; print
  mode refuses it like the other CLI commands.
- **cwd.** The set depends on the cwd (project walk-up) **[D]** **[M]**. An agy session's cwd
  is fixed for the life of the process (`AgySession._cwd`).
- **Agent.** The built-in set depends on the agent (`--agent`) **[C]**. hage does not pass
  `--agent` today.

So the list that agy will really expand is the one on disk when the process started. hage
restarts the process on create, resume and every cancel (`AgySession._spawn`). Read the list
at each spawn. A file watch is not useful: a skill added later appears in the menu but does
not expand until the next restart, so the menu would be wrong.

## 4. Recommendation

Build the list in the agy adapter:

1. **Source.** At each `AgySession._spawn`, also run
   `agy -p /skills --output-format json` (one object; the list is `command.data.skills`,
   `p13`) in the session's cwd, with the same `--agent`/`--model` flags if hage ever passes
   them. It takes about 3 s, needs no model turn, uses no quota and makes no conversation
   (`result.conversation_id` is `""`) **[M]**. Run it beside the main process, not before it,
   so the session start does not wait. Do not parse `SKILL.md` files in hage: the discovery
   rules (roots, `skills.json` inherits and excludes, plugin prefixes, per-agent built-ins,
   `disable-slash-command`, name collisions) live in agy and change often **[C]**.
2. **Entries.** Every entry of `data.skills`. These are exactly the names agy expands. Leave
   out the `/help` commands (they end the process, §2) and legacy workflows (not expanded).
3. **Shape.** Send one `available_commands_update` through `on_update`, as claude-agent-acp
   does, so `LiveSession.commands` keeps it and `session.watch` replays it:
   `{name, description, input: {hint: …}}`. Put the scope after the description, like
   claude's "(user)": `builtin` → "(built-in)", `plugin` set → "(plugin <name>)", `path` under
   the session cwd's repository → "(project)", else "(user)". A skill takes free text after
   its name **[C]**, so give `input.hint` a generic value (agy `SKILL.md` has no argument-hint
   field **[D]**). On this machine the list has about 115 entries.
4. **Guard (same ticket or a follow-up).** Built-in names on stdin end the agy process. The
   adapter can refuse a prompt whose first word is one of the `/help` names (and their
   aliases), and say "run it in the agy TUI". The full set of refused TUI-only commands
   (`/clear`, …) is not listed by any command; if one gets through, the existing
   `session_exit` path and resume still recover.

If the 3 s side process is not wanted, "no list" is the fallback. The cost is that the user
must know skill names; typing `/name` still works (§2).

## Probes

All in a throwaway project `/tmp/agy227/proj` (with `.agents/skills/{hage-probe,dir-name,
hidden-probe,late-probe,late-two}` and `.agents/workflows/hage-wf.md`) unless named, driven by
a Python script that started agy and killed only its own child PID on a timeout. No user-level
agy file was changed. `p7` used a temporary untracked `.agents/skills/wt-probe` in the hage
worktree; it was removed after the probe. The probe conversations stay in
`~/.gemini/antigravity-cli/` like any other agy run.

| Probe | Argv / input | Result |
|---|---|---|
| `p1` | `agy -p /help --output-format stream-json` | `command_result` with 12 commands, then `result` `SUCCESS`, `conversation_id: ""`, exit 0, 5 s |
| `p2` | `agy -p /skills --output-format stream-json` | `command_result` `data.skills` 114 entries, exit 0, 3 s |
| `p3` | stream-json; `/help`, then `/hage-probe` | `init`; `/help` → `ERROR`, exit 2 before `/hage-probe` ran |
| `p4` | stream-json; `/hage-probe`, `/hage-wf` | skill expanded; workflow plain text, found by tools |
| `p5` | stream-json; `/skills`, `/clear`, `/model` (one process each) | each `ERROR`, exit 2 |
| `p6` | `-p /skills` from `proj`, `proj/sub`, `/tmp/agy227` | `front-name` listed; `hidden-probe` not; no project skills from `sub` (empty `.git` dir) |
| `p7` | `-p /skills` from `<worktree>/app/src` | `wt-probe` from `<worktree>/.agents/skills` listed |
| `p8` | stream-json; `/front-name`, `/hidden-probe`, add `late-probe`, `/late-probe`, `/nosuch-thing …` | expanded, plain, plain (new skill), plain; all `SUCCESS`, exit 0 |
| `p9` | new stream-json process; `/late-probe` | expanded |
| `p10` | stream-json; `/hage-probe`, add `late-two`, wait 40 s, `/late-two` | expanded; `late-two` plain |
| `p11` | stream-json with `--mode plan`; `/hage-probe` | expanded |
| `p12` | stream-json; ` /help reply with …` | `ERROR` "/help takes no arguments", exit 2 |
| `p13` | `agy -p /skills --output-format json` | one JSON object: the `result` fields plus `command: {name: "skills", data: {skills: [117]}}` (two more probe skills than `p2`), exit 0 |

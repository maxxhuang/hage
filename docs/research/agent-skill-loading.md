# How each coding agent loads skills and instruction files

> Research for ticket [#398](https://github.com/maxxhuang/hage/issues/398), part of map
> [#397](https://github.com/maxxhuang/hage/issues/397) (Sessions use hage). Measured on this
> machine on 2026-10-30 against claude 2.1.285, omp 17.4.0, pi 1.1.0, agy 1.4.11 and
> codex-cli 0.164.0. hage code is cited at commit `6f2924b`.

Each fact has a tag:

- **[M]** measured here (a file listing, or `agy -p /skills --output-format json`, which costs
  no model turn). No probe started a model turn. No user file was changed.
- **[D]** official docs (URL), or the agent's own bundled docs (path).
- **[S]** source code (path:line) or a string in the binary.
- **[I]** inference. Not measured, not stated in a doc.

## Summary

**Verdict: every agent has a route for a terminal-started session that needs no human change.**
For the depth layer, install one hage-owned skill directory per agent in that agent's
user-scope skill root. For the short standing layer (with the session's own id), use what each
agent runs at start in every session: hage's existing extension (omp, pi) and a
`SessionStart` hook (claude, agy, codex). Do not edit the human's `CLAUDE.md`/`AGENTS.md`.

| Agent | Skill root hage can own (user scope) | Picked up by a running session | Standing-text route for terminal sessions | Main limit |
|---|---|---|---|---|
| claude | `~/.claude/skills/hage/SKILL.md` | yes: file watcher [D] | `SessionStart` hook, `additionalContext` (hage already writes hooks to `~/.claude/settings.json`) | listing budget ~8,000 chars at 200K context; least-used descriptions dropped first [S][D] |
| omp | `~/.omp/agent/skills/hage/SKILL.md` (priority 100) | no: `/reload-plugins` or restart [S] | hage's `hage.ts` extension already loads in every omp session; today it returns early with no `HAGE_STANDING` [S] | none found (no name/desc cap) [S] |
| pi | `~/.pi/agent/skills/hage/`, or `resources_discover` in `hage.ts` [S] | no: `/reload` or restart [S] | same as omp: `hage.ts` loads in every pi session [S] | name ≤ 64, description ≤ 1,024 chars (warning only) [S] |
| agy | `~/.gemini/config/skills/hage/` or a plugin `~/.gemini/config/plugins/hage/` [D] | no: fixed at process start; TUI `/skills reload` [M][C] | `SessionStart` hook with `injectSteps` `systemMessage` [D]; stdin has `conversationId`. **Measured (#403, 1.4.11, 2026-10-30): works in `-p` and stream-json** [M] | rule file 24,000 bytes; always-on rules share 20,000 tokens [D] |
| codex | `~/.codex/skills/hage/` or `~/.agents/skills/hage/` [S] | yes: skills watcher, 10 s throttle [S][D] | `SessionStart` hook, `additionalContext`; **needs a trust hash** in `~/.codex/config.toml` [D][S] | skill catalog 8,000 chars default; description cut at 1,024 [S] |

## 1. claude (Claude Code 2.1.285)

Binary: `/opt/homebrew/bin/claude` → `@anthropic-ai/claude-code/bin/claude.exe`, native arm64
with bundled JS, read with `strings` [M].

### Where it looks

- Skills [D] (https://code.claude.com/docs/en/skills):
  - managed: `.claude/skills/` in the managed settings dir;
  - user: `~/.claude/skills/<n>/SKILL.md`;
  - project: `.claude/skills/` from cwd up to the repo root; nested `<sub>/.claude/skills`
    loads when Claude first reads or edits a file there; `--add-dir` dirs too;
  - plugin: `<plugin>/skills/<n>/SKILL.md`, named `plugin:skill`;
  - legacy `~/.claude/commands/x.md` and `.claude/commands/x.md` still give `/x`.
  - Name clash: managed > user > project. Symlinked skill dirs load [M] (most of
    `~/.claude/skills` here are symlinks into `~/.agents/skills`).
- Instruction files [D] (https://code.claude.com/docs/en/memory):
  - managed `/Library/Application Support/ClaudeCode/CLAUDE.md` (empty dir here [M]);
  - user `~/.claude/CLAUDE.md`, `~/.claude/rules/**/*.md`;
  - project `CLAUDE.md` or `.claude/CLAUDE.md` in cwd and each parent, `.claude/rules/**/*.md`,
    `CLAUDE.local.md`;
  - `@path` imports, 4 hops deep. A project import outside the cwd needs a one-time approval;
    user-scope files do not.
  - AGENTS.md is read natively from 2.1.277, but by default only if no `CLAUDE.md`,
    `.claude/CLAUDE.md` or `CLAUDE.local.md` is in the cwd or above (built-in plugin
    `cc-plugin-agents-md`, option `instructionFiles`, default `claude-md-or-agents-md`) [D][S].
    `.agents/` is never read. Claude does **not** read `~/.agents/skills` [D].
- Plugins need a marketplace, `claude plugin install`, and an `enabledPlugins` entry in
  `settings.json` [D]. Measured: `opentelemetry-traces@example-marketplace` is installed but not
  enabled, and does not load [M]. A plugin's `CLAUDE.md` is not loaded [D]
  (https://code.claude.com/docs/en/plugins-reference).

### When it is read, and the trigger

- At launch: `CLAUDE.md` files, unconditional rules, user and managed files. On demand: nested
  files and `paths:` rules. After `/compact`: the project-root `CLAUDE.md` again [D].
- Skills: only name and description go into the listing. The body loads when the model calls
  the Skill tool or the user types `/name` [D]. Frontmatter: `name`, `description`,
  `when_to_use`, `disable-model-invocation`, `user-invocable`, `allowed-tools`, `paths`,
  `context: fork` and more [D].
- `SessionStart` hook (matchers `startup`, `resume`, `clear`, `compact`, `fork`): plain stdout or
  `hookSpecificOutput.additionalContext` goes into context before the first prompt; the payload
  has `session_id` [D] (https://code.claude.com/docs/en/hooks). The human already has a
  `SessionStart` hook from herdr [M], and hage already merges its own hooks into
  `~/.claude/settings.json` (`app/src/hage/adapters/claude_hook.py`) [S].

### Limits

- One skill's `description` + `when_to_use` is cut at 1,536 chars (`skillListingMaxDescChars`;
  constant `1536` in the binary) [D][S].
- The whole listing gets 1% of the context in chars (4 chars/token): 8,000 chars at 200K, 40,000
  at 1M. Override: `SLASH_COMMAND_TOOL_CHAR_BUDGET`, `skillListingBudgetFraction` [S]. Over the
  budget, the descriptions of the least-invoked skills go first; names stay [D]. This machine
  has about 65 user skills plus plugin skills [M], so **a new hage skill can lose its
  description** until it is used.
- `SKILL.md`: keep under 500 lines [D]. `CLAUDE.md`: aim under 200 lines, files over 4 MiB are
  skipped [D]. Hook `additionalContext`: 10,000 chars, then a file path and a 2,000-char
  preview [D].

### New versions

- Skills hot-reload: a chokidar watcher on `~/.claude/skills/`, project `.claude/skills/` and
  `--add-dir` dirs; add, change and delete take effect in a running session [D][S]
  (`skill_directory_reload` in the binary).
- `CLAUDE.md` and rules: no watcher found [S]. A change reaches a running session after
  `/compact` (project root file), `/clear` or a restart [I].
- A body that the model already loaded stays as it was; the file is not read again [D].

## 2. omp (oh-my-pi 17.4.0)

Source: `~/.bun/install/global/node_modules/@oh-my-pi/pi-coding-agent/src` (below: `OMP/`).

### Where it looks

- Skills, by provider priority (higher wins a name clash) [S]:
  - 100: `.omp/skills` from cwd up, then `~/.omp/agent/skills` (`OMP/discovery/builtin.ts:282-307`);
  - 90: omp plugins `<root>/skills`; 80: `~/.claude/skills` and project `.claude/skills`
    (`claude.ts:167-190`); 75: agent plugins;
  - 70: `.agents/skills` up from cwd, `~/.agents/skills`, `~/.agent/skills`
    (`agents.ts:174-189`), `~/.codex/skills`, claude plugins.
  - Each source has a toggle, all on by default (`extensibility/skills.ts:133-193`). So omp
    already loads `~/.claude/skills` and `~/.agents/skills` here.
- Instruction files [S]: `~/.omp/agent/AGENTS.md` and `.omp/AGENTS.md` (`builtin.ts:905-930`);
  `AGENTS.md` walked up from cwd (`agents-md.ts:49-95`); `.agents/AGENTS.md`,
  `~/.agents/AGENTS.md`; `~/.claude/CLAUDE.md` and `<cwd>/.claude/CLAUDE.md` only
  (`claude.ts:131-160`), not a bare project `CLAUDE.md`; `~/.codex/AGENTS.md` (`codex.ts:58`);
  rules in `.omp/rules/`, `~/.omp/agent/rules/`, `RULES.md` (`builtin.ts:372-420`);
  `SYSTEM.md`, `APPEND_SYSTEM.md`.
- Extensions: files in `~/.omp/agent/extensions/` are modules only, not skill roots
  (`builtin.ts:461+`). `resources_discover` is declared but nothing calls it
  (`types.ts:676-683`) [S]. hage installs `~/.omp/agent/extensions/hage.ts`
  (`app/src/hage/adapters/omp_hook.py:17-19`) [S][M].

### Trigger, limits, new versions

- The prompt lists `- name: description` with "Matching skill → MUST read `skill://<name>`"
  (`prompts/system/system-prompt.md:26-34`); `/skill:<name>` runs one by hand [S].
  `hide`/`disable-model-invocation` removes it from the list [S].
- No name or description length cap; a description is required [S]. No `AGENTS.md` size cap [S].
- No file watcher. `/reload-plugins` re-discovers skills; context files are read again only
  when the base system prompt is rebuilt [S].

## 3. pi (1.1.0)

Source: `/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent` (below: `PI/`).

### Where it looks

- Skills [S] (`PI/dist/core/package-manager.js:291-305,2023-2064`): `~/.pi/agent/skills`;
  `~/.agents/skills`; `.pi/skills` and `.agents/skills` up to the git root (trusted projects
  only); `skills` paths in `settings.json`; `--skill`; package skills. Discovery is recursive
  (`core/skills.js:114-200`). pi does not read `~/.claude/skills` by default; here the human's
  `settings.json` adds it [M].
- Instruction files [S] (`dist/core/resource-loader.js:115-195`): in `~/.pi/agent` and in each
  dir from cwd up to `/`, the first of `AGENTS.override.md`, `AGENTS.md`, `CLAUDE.md`. Not
  `~/.claude/CLAUDE.md` [D] (`PI/docs/configuration.md:41-47`). No rules.
- Extensions: an extension can add skill paths in **any** session with a `resources_discover`
  handler that returns `{skillPaths}`. It runs at start and on `/reload`
  (`dist/core/extensions/types.d.ts:538-549`, `agent-session.js:2620-2626,2968`) [S]. hage
  installs `~/.pi/agent/extensions/hage.ts` (`app/src/hage/adapters/pi_hook.py:16-18`) [S].

### Trigger, limits, new versions

- `<available_skills>` block with name, description and file path; the model reads the file
  (`skills.js:278-300`). `/skill:name args` inlines the body (`agent-session.js:1665-1688`) [S].
- Name ≤ 64 chars `[a-z0-9-]`, description ≤ 1,024 chars; a break gives only a warning. No
  description, no load. First found wins a name clash (`skills.js:8-11,61-88,251-253,330-345`)
  [S]. No `AGENTS.md` size cap [S].
- No file watcher. `/reload` reloads context files, skills and extensions [S][D]
  (`PI/docs/skills.md:89`).

## 4. agy (Antigravity CLI 1.4.11)

Docs: agy's own skill `~/.gemini/antigravity-cli/builtin/skills/agy-customizations/`
(below: `AC/`). See also [agy-slash-commands](agy-slash-commands.md).

### Where it looks

- Skills, highest first [D] (`AC/SKILL.md`): workspace `.agents/`, `.agent/`, `_agents/`
  from cwd up to the git root; their `skills.json`/`plugins.json`; global `~/.gemini/config/`
  (`skills/`, `plugins/<p>/skills/`, `skills.json`); built-in.
  - Measured in a temp git repo [M]: `.agents/skills`, `.agent/skills`, `_agents/skills`,
    `sub/.agents/skills` and a `.agents/skills.json` entry were listed; `.claude/skills` and
    `.gemini/skills` were not. A workspace plugin `.agents/plugins/probeplug` gave
    `probeplug:probe-plugin-skill`.
  - User scope here [M]: `~/.gemini/config/skills` is a symlink to `~/.agents/skills` (made by
    hand on 2026-08-21), and `~/.gemini/skills/<d>` also lists. agy does **not** read
    `~/.agents/skills` or `~/.agents/skills.json` by itself [M][S].
- Rules [D] (`AC/docs/rules.md`) [C]: `GEMINI.md` and `AGENTS.md` from cwd up to the repo root,
  `.agents/rules/*.md`, `rules.json`; user `~/.gemini/GEMINI.md`, `~/.gemini/AGENTS.md`,
  `~/.gemini/config/{GEMINI.md,AGENTS.md,rules/,rules.json}`. `CLAUDE.md` is not read [S].
  Rule activation: `always_on`, `model_decision` (needs `description`), `glob` (needs `globs`)
  [S][C].
- Plugins [D] (`AC/docs/plugins.md`): `plugins/<name>/plugin.json` with `skills/`,
  `rules/AGENTS.md`, `hooks.json`, `mcp_config.json`; installed by `agy plugin install`,
  `agy plugin import`, or a directory in `~/.gemini/config/plugins/`.
- Hooks [D] (`AC/docs/hooks.md:71,254-280`): a `SessionStart` hook runs once when a new
  conversation starts. Its stdin has `conversationId`; its stdout `injectSteps` can add a
  `systemMessage` that persists in the conversation. `PreInvocation` can inject a
  `systemMessage`, `userMessage` or `ephemeralMessage` before each model call. hage already
  writes agy hooks (`app/src/hage/adapters/agy_hook.py`) into `~/.gemini/config/hooks.json` [M].
  **Measured** in `agy -p` and in `--input-format stream-json` (hage's drive mode), 1.4.11,
  2026-10-30 (#403) [M]: a workspace `.agents/hooks.json` `SessionStart`
  hook's `systemMessage` reached the model (it repeated a token that only the hook text held).
  The hook runs at the first prompt; stdin has `conversationId` (equal to the result's
  `conversation_id`), `workspacePaths`, `transcriptPath`, `artifactDirectoryPath`,
  `modelName`, `lastUserInput`. On `--conversation` resume it does not run again; the step
  stays in the transcript. In stream-json, stdout shows the hook text as a `system_message`
  step after the `user_input` step. The TUI is not measured. Details: `docs/agents/adding-a-coding-agent.md`.

### Trigger, limits, new versions

- Only name and description go into context; the body loads when the model picks the skill or
  the user types `/name` (frontmatter name) [D]. `model_invocable: false`: the user must start
  it; `disable-slash-command: true` hides it from `/` [C][M].
- A rule file is cut at 24,000 bytes after `@` includes. All always-on and global rules share
  a 20,000-token budget (`defaultRulesBudget`); over it, rules become path pointers [D][C].
  `SKILL.md` body 24 KB (`agy plugin validate` warns) [C]. No description cap found.
- Skills are fixed at process start; a skill added later does not expand, also after 40 s [M].
  The TUI has `/skills reload` [C]. Rule edits in a running session: not documented, not
  measured. A new plugin directory needs a restart [D].

## 5. codex (Codex CLI 0.164.0)

Source: github.com/openai/codex at tag `rust-v0.164.0` (commit `fe3b2945`), read with `gh api`.

### Where it looks

- Skills [S] (`ext/skills/src/host_roots.rs` `resolve_skill_roots`): project layer
  `<dir>/.codex/skills`; user layer `$CODEX_HOME/skills`, `~/.agents/skills`,
  `$CODEX_HOME/skills/.system` (bundled); `/etc/codex/skills`; plugin skill roots;
  `.agents/skills` from the project root (first `.git` up) down to cwd. The docs list
  `~/.agents/skills` but not `~/.codex/skills`; the source loads both [D][S]
  (https://developers.openai.com/codex/skills). Two skills with one name both show [D].
- Instruction files [S]: `$CODEX_HOME/AGENTS.override.md`, else `$CODEX_HOME/AGENTS.md`
  (`codex-home/src/instructions/mod.rs`); then in each dir from project root to cwd, one of
  `AGENTS.override.md`, `AGENTS.md`, `project_doc_fallback_filenames`
  (`core/src/agents_md.rs`). An untrusted project gets only the global file [S].
- Plugins need a `[plugins."x@market"]` entry in `config.toml` [M].
- `SessionStart` hook (`startup`, `resume`, `clear`, `compact`): plain stdout or
  `additionalContext` becomes developer context [S][D]
  (`hooks/src/events/session_start.rs`). A new or changed non-managed hook does not run until
  the user trusts it; trust is a `trusted_hash` per hook in `~/.codex/config.toml` [D][M]
  (https://developers.openai.com/codex/hooks). The trust key holds the group index, so a group
  inserted in the middle makes the human's other hooks need review again [I].

### Trigger, limits, new versions

- At start only name, description and path go into `<skills_instructions>`. The body loads when
  the model picks it or the user types `$name` or uses `/skills` [D][S]. `name` ≤ 64 chars,
  `description` required [S] (`skills/src/parser.rs`). Optional `agents/openai.yaml` has
  `policy.allow_implicit_invocation` [D].
- Catalog budget: `skills.max_context_tokens` (≤ 10,000), else 2% of the context window, else
  8,000 chars; one description cut at 1,024 chars; over budget, descriptions are shortened or
  removed (`ext/skills/src/render.rs`) [S].
- `project_doc_max_bytes` 32 KiB for all project files together; the global file is apart [S][I].
- Skills hot-reload: `app-server/src/skills_watcher.rs` watches the roots and sends
  `SkillsChanged`, 10 s throttle [S]; "Codex detects skill changes automatically" [D].
  `~/.codex/AGENTS.md` is read again at each request boundary; project files only when cwd or
  the environment changes (`core/src/agents_md_manager.rs`) [S]. The docs say "once per run"
  [D]; source and docs disagree, not measured.

## 6. Shared roots and cross-loading

| Root | Read by |
|---|---|
| `~/.claude/skills` | claude, omp (priority 80); pi here only by the human's `settings.json` [S][M] |
| `~/.agents/skills` | omp, pi, codex; agy here only through the human's symlink [S][M] |
| `~/.codex/skills` | codex, omp [S] |
| `~/.claude/CLAUDE.md` | claude, omp [S] |
| `~/.codex/AGENTS.md` | codex, omp [S] |

`~/.agents/skills` is managed by the `npx skills` CLI here (`~/.agents/.skill-lock.json`) [M].
omp would see a hage skill in several roots; the highest priority copy wins, so the content must
be the same in all of them.

## 7. Recommendation for hage (input to #401)

1. **Depth layer: one skill, many copies.** hage renders one `SKILL.md` (frontmatter `name:
   hage`, a short description, the allowed commands by tier) and writes it to a hage-owned
   directory in each agent's own user root: `~/.claude/skills/hage/`, `~/.omp/agent/skills/hage/`,
   `~/.pi/agent/skills/hage/` (or a `resources_discover` path from `hage.ts`),
   `~/.gemini/config/skills/hage/` (or an agy plugin), `~/.codex/skills/hage/`. Do not write
   into `~/.agents/skills`: another tool owns it, and on this machine it is also agy's user
   root by a symlink.
   - Write only on `hage install`/upgrade, and compare the content first, so that claude and
     codex (watchers) and the others (next start) get the new version.
   - Keep the description short and specific. On claude, the 8,000-char budget can drop it.
2. **Standing layer: what runs at start in every session.**
   - omp, pi: `hage.ts` already loads in terminal sessions. With no `HAGE_STANDING`, let it
     ask the daemon (or read a hage-written file) for the standing text, with its own id from
     `PI_SESSION_ID` (pi) or the caller walk (omp).
   - claude: add a `SessionStart` entry beside hage's existing claude hooks. The hook gets
     `session_id`, so the text can give the session's own id and name (this also answers
     `hage whoami` for discovered sessions).
   - agy: a `SessionStart` hook with `injectSteps` `systemMessage` is the **first
     standing-text route for agy**, also for sessions hage creates (measured in `agy -p` and stream-json,
     #403; the TUI not measured).
   - codex: a `SessionStart` hook works, but only after the human trusts it in `/hooks`, or if
     hage writes the trust hash into `~/.codex/config.toml`. Leave codex to
     [#374](https://github.com/maxxhuang/hage/issues/374).
3. **Do not edit** `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md` or project
   files. They are the human's, they reload worse than skills, and omp reads two of them too,
   so the text would show twice.
4. **`hage doctor`** rows: the skill file per agent (present, current), the claude listing
   budget (does `hage` keep its description), and the codex hook trust.

## Open questions (not measured: each needs a model turn)

- agy `SessionStart` `injectSteps`: answered by #403 (yes; the hook does not run again on
  `--conversation` resume, and the step persists). Still open: the TUI.
- codex: does a changed project `AGENTS.md` or a new skill reach a running TUI session?
- claude: does a `CLAUDE.md` edit reach a running session before `/compact`?

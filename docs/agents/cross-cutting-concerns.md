# Cross-cutting concerns

A cross-cutting concern is a contract or maintenance step that more than one part of hage relies on.
Each concern below has a trigger (when a change touches it) and an action (what that change must
do). Some concerns have their own checklist or map; the action then points to it.

## How to use this list

1. **Start** every code change, feature or bug fix here, including ticketless work. Run
   `just concerns` (against `main`, or `just concerns <base>`). It prints the concerns whose paths
   the change touches, with their trigger and action, the concerns to check by hand, and the docs
   to recheck ([doc map](doc-map.md)). Read the triggers of the concerns to check by hand, and
   identify the ones that match what you will change or verify. Note each matching concern and its
   action in the issue (a map's fog or child issue), or in your work notes if there is no issue.
2. **Implement and verify** the matching actions in the same change. Follow the links for the
   affected contracts and test paths. If an action does not apply or a check cannot run, record
   why and what remains; link a follow-up if it exists. A follow-up does not replace a check
   needed to establish that the change works.
3. **Recheck at handoff** with `just concerns` against the actual diff, and read the triggers of the
   concerns to check by hand. Every matching concern has its action and evidence, or an explicit
   reason or gap. Name these in the PR or handoff. If you found a missing concern, add its trigger,
   action and source of truth here in the same change. Correct or remove stale entries, and link any
   dedicated guide instead of copying it. No checklist edit is needed when it still describes the
   change's obligations correctly.

## The concerns

### 1. Coding agent support

- **Trigger**: the change adds a feature that each agent supports in its own way, or adds a
  per-agent place (adapter method, per-agent map or branch, measured on-disk fact, resume or fork
  flag).
- **Action**: follow [`adding-a-coding-agent.md`](adding-a-coding-agent.md). An agent is an
  adapter extension on `hage.agent_api` (`app/src/hage/extensions/<agent>/`); a per-agent fact is
  a member of `AgentAdapter` with a default, never a branch on an agent name in core. Add a row to
  its Part 2 matrix and fill every agent's cell, or add a step to its Part 1. Prefer a guard in
  `app/tests/test_agent_guards.py` to a manual step.
- **Enforced by**: `app/tests/test_agent_guards.py`; partly manual
- **Paths**: `app/src/hage/agent_api.py`, `app/src/hage/agents.py`, `app/src/hage/adapters/*.py`, `app/src/hage/extensions/*/adapter.py`

### 2. External dependencies (`hage doctor`)

- **Trigger**: the feature needs something outside hage: a binary, a version, a config file, a
  folder, an OS feature, a running server (Herdr, Toad, an agent binary, a hook).
- **Action**: declare a **check** for the outside thing (in `CHECKS` in
  `app/src/hage/preflight.py`, or with `hage.doctor.declare` in an adapter extension: the
  adapter's `checks()`, see `adding-a-coding-agent.md` step 2): its id, kind, the OS it runs on and the fix. Declare the **feature**
  that needs it (in `CORE` / `TOOLS`, or beside the agent's checks):
  its words, level (`required` or `optional`), group, what the user loses without it, and its
  requirements (a check, or one of several, with a lowest version if one is needed). Add
  `show_found=True` when a person needs to see what the check found while it is ok. Reuse a
  check that is already declared; never declare one twice. The feature asks the diagnosis; it
  does not find out at use. A switch the person sets (`HAGE_INFERENCE`) is the check's `off`:
  each feature that needs only switched-off checks shows `off`, and the check is not run. Until the map
  [hage doctor](https://github.com/maxxhuang/hage/issues/206) is built, also add the dependency to
  its inventory comment. A state that a person must act on after an update (a PARTIAL hook, an
  old process that loaded an older extension, an old Watch view) is a check whose fix names that
  act; `hage doctor --problems` shows it, since it prints only the failing and warning rows.
  A start that the state would break (`hage web`, `hage daemon`) calls `dependencies.start_refused`
  first: it prints one line with the fix and stops, with no traceback (#910). A fix hage can do itself has an `auto` (`AutoFix` in `autofix.py`, `outside=True` for a change outside hage's folders): `hage setup` runs it; an adapter's `presence` makes it "not installed" (#672).
- **Enforced by**: `app/tests/test_agent_guards.py`, `app/tests/test_doctor.py`, `app/tests/test_dependencies.py`, `app/tests/test_not_installed.py`, `app/tests/test_setup.py`; partly manual
- **Paths**: `app/src/hage/preflight.py`, `app/src/hage/extensions/*/adapter.py`, `app/src/hage/extensions/*/doctor.py`

### 3. Terminal hosts

- **Trigger**: the feature opens, focuses, spawns in, or reads from a terminal (see **Terminal host**
  and **Pane** in `GLOSSARY.md`).
- **Action**: say what it does in each host: Herdr, iTerm, Terminal.app, and no host. Herdr is one
  host, not a part of hage; a feature needs Herdr only if that is part of its contract. See
  [Terminal hosts: Herdr is one of many](https://github.com/maxxhuang/hage/issues/192), the map that owns this concern.
  The panel's Focus, Watch and Open in Herdr buttons are the built-in `terminal-actions`
  extension (`hage.core.call("terminal.*")`); the ask block's Focus in Herdr is core.
- **Enforced by**: `app/tests/test_concern_lint.py`, `scripts/concern_lint.py`; partly manual
- **Paths**: `app/src/hage/herdr.py`, `app/src/hage/web/terminal.py`, `app/src/hage/extensions/terminal-actions/**`
- **Not built yet**: a per-host matrix, as Part 2 of `adding-a-coding-agent.md` is per agent.

### 4. Who started the session

- **Trigger**: the feature acts on a session or shows one.
- **Action**: say what it does for each kind: a session hage drives, a session in a pane that hage
  started (`runIn: pane`), and a foreign session hage did not start (README, "Foreign sessions").
  If one kind is not supported, show why in the UI.
- **Enforced by**: `app/tests/test_adapter_seam.py`; partly manual
- **Paths**: `app/src/hage/discovery.py`

### 5. Daemon restart and durability

- **Trigger**: the feature keeps state, or holds a live process or connection.
- **Action**: say what is left after a daemon stop, a bridge restart and a page reload (README,
  "Durability" and "After a daemon stop"). A stored inference goes stale; keep its time and do not
  show it as a fact (**Cached derivation** in `GLOSSARY.md`).
- **Action** (a stream in hage web that a page holds open): read it with `next_or_stop` and end
  when `stopping` is set, so one Ctrl-C stops `hage web` without a cancel and a traceback.
- **Action** (work at daemon start or stop): do it only while the daemon holds the lock. A daemon
  that finds one already running must change nothing in the shared store (#689).
- **Enforced by**: `app/tests/test_daemon_lifetime.py`, `app/tests/test_store_safety.py`; partly manual
- **Paths**: `app/src/hage/daemon*.py`, `app/src/hage/launch_agent.py`, `scripts/restart-hage.sh`

#### Traps that already cost us

- A CLI call started a second daemon while the launchd job ran. launchd retried it every 10 s.
  (#690) Rule: when a launchd job owns the daemon, kick that job. Do not start another daemon.
- `scripts/restart-hage.sh` started `hage web` before the launchd daemon bound its socket. Web then
  started a detached daemon that held the lock. (#740) Rule: wait until the launchd daemon accepts
  connections before you start anything that connects to it.
- A daemon stop closed the feed before it stopped the agents. Turn ends then failed with
  tracebacks. (#691) Rule: stop the agents before the feed closes. A closed feed takes no work.
- Under launchd, stderr went to another file, so `daemon.log` stopped. Client disconnects logged
  tracebacks. (#548) Rule: the daemon writes its own rotated log. A client that leaves mid-RPC logs
  one INFO line.
- After a resume, claude's runs and replies showed only at the next prompt. The adapter read its
  stream from the first prompt. (#547) Rule: start the adapter's stream at a resume. Test a resumed
  session with no prompt sent.
- A daemon stop left open asks as `pending`. The next start made them `lost`, with no time. (#68)
  Rule: a stop and the next start end every open ask as `unreachable`, with a time.
- A system restart stops the daemon and its agents together. Agents that exited before the stop
  marked them were stored `exited-crashed`, not interrupted, and missed Resume all. Rule: a stop
  takes its marks before its first await, and an exit seen while it stops is the stop's. A
  `session.stop` that the server takes while the daemon stops clears the mark.
- The end of a schedule session lived only in memory. A daemon stop before the settle left the
  per-run session open. (#852) Rule: keep pending work that must survive a stop in the store.
  Finish it at the first start.

### 6. Test homes do not touch the live machine

- **Trigger**: the feature writes outside `HAGE_HOME`: an agent's own settings, hooks, extensions or
  session folders.
- **Action**: give the write a `HAGE_*` override for tests, and make a test home never replace the
  live one's files (as `hage-<hash>.ts` does). Add the variable to README "Configuration".
- **Action**: when hage runs an agent in folders under `HAGE_HOME` (opencode: the four XDG folders
  in `<hage home>/opencode/`), remove each inherited variable that points the agent at the user's
  store or config (every `OPENCODE_*`, `process_env`), and clear it in the test fixture too
  (`no_real_opencode_store`).
- **Enforced by**: `app/tests/conftest.py`, `app/tests/test_concern_lint.py`, `scripts/concern_lint.py`, `app/tests/test_opencode_session.py`; partly manual
- **Paths**: `app/src/hage/paths.py`, `app/src/hage/adapters/hook_files.py`, `app/src/hage/extensions/*/hook.py`, `app/src/hage/extensions/opencode/home.py`

### 7. Settings and configuration

- **Trigger**: the feature adds an option: an environment variable, a CLI flag, or a web setting
  (`OPTIONS` in `app/src/hage/web/settings.py`).
- **Action**: list it in README "Configuration" or in the web Settings. If the option needs an
  external dependency, Settings offers it only when the diagnosis allows it, and says why when not
  ([How Settings and the UI consult the diagnosis](https://github.com/maxxhuang/hage/issues/211)).
- **Enforced by**: `app/tests/test_web.py`; partly manual
- **Paths**: `app/src/hage/web/settings.py`, `app/src/hage/web/static/settings-groups.js`, `app/src/hage/paths.py`

### 8. CLI, web and views

- **Trigger**: the feature is visible to a person.
- **Action**: put the logic in the daemon, behind one method that the CLI and hage web both call.
  Give it a CLI command and a web control, or record in the change why only one. A command that
  waits on a long job answers inside the 30 s method limit: it waits for a part of it, then says
  where the result shows (25 s, then "`hage <verb> ls` shows the result"). If it changes what
  a driven session sends, say what the views see through `hage acp-proxy` (Toad, and other ACP
  clients). `hage daemon` and `hage web` start, stop, restart and status (and `install`,
  `uninstall`) are CLI verbs, not RPC methods: the daemon may be down, and a stop must not depend
  on it. Their caller checks are the methods `control.daemon`, `control.web` and `launchd.*`
  (concern 27). A refusal that needs no daemon starts none (#1274, #1281).
- **Enforced by**: `app/tests/test_web.py`, `app/tests/test_cli_refusals.py`; partly manual
- **Paths**: `app/src/hage/cli.py`, `app/src/hage/client.py`, `app/src/hage/web/**`, `app/src/hage/extensions/*/cli.py`, `app/src/hage/extensions/**/*.js`, `app/src/hage/extensions/**/*.css`

### 9. Agent versions and format changes

- **Trigger**: the feature reads an agent's on-disk format, hook payload or undocumented file.
- **Action**: write the agent version and the date of the measurement in the support matrix, and a
  synthetic fixture for the supported shape and the failure or fallback. Where hage can drive the
  agent, cover the behavior in the opt-in [real-agent suite](../../app/tests/REAL_AGENTS.md).
- **Enforced by**: `app/tests/test_agent_guards.py`; partly manual
- **Paths**: `app/src/hage/adapters/transcripts.py`, `app/src/hage/adapters/records.py`, `app/src/hage/extensions/*/transcripts.py`, `app/src/hage/extensions/*/hook.py`, `app/src/hage/extensions/*/session.py`
- **Decided** ([#154](https://github.com/maxxhuang/hage/issues/154)): each agent has a tested-with
  claim, the version on which the last real-agent run passed all its real-agent tests, with the date
  (`AgentAdapter.tested_with`, read from the `tested.json` in the adapter extension's folder). The
  claim is not a minimum: hard minimums and ranges stay only where a feature is known to break.
  `just test-real` writes it before each release ([releasing](releasing.md), step 1), with the
  "Tested with" table in `app/README.md` and the support matrix row; the guard in
  `app/tests/test_agent_guards.py` fails when a doc disagrees with `tested.json`; the hooks that
  feed it are tested end to end in `app/tests/test_tested_with.py`. On a newer
  version, or on a format change at run time, hage reads on and warns in `hage doctor`; it does
  not refuse ([#926](https://github.com/maxxhuang/hage/issues/926),
  [#927](https://github.com/maxxhuang/hage/issues/927)).

### 10. macOS and Linux

- **Trigger**: the feature uses an OS feature: a process table (`ps`, `lsof`, `/proc`), an exit
  watch (kqueue, pidfd), AppleScript, or a path that differs per OS.
- **Action**: say what it does on each OS, as README "Install" does for `ps` and `lsof`. If one OS
  is not supported, the `hage doctor` row says so (concern 2). The LaunchAgents of the daemon
  (`hage daemon install`) and of `hage web` (`hage web install`) are macOS only; on Linux the
  commands refuse. The doctor row of the daemon names a systemd user unit as its fix on Linux
  (README "Run the daemon under launchd"); the row of the web LaunchAgent is macOS only. Schedules fire only while the daemon runs (concern 33).
  A LaunchAgent label is one per machine, so it serves the default home only (`launch_agent.serves`):
  a command of another home neither acts on nor reports either job (#920, #672). Both installs run
  `launch_agent.install_refusal` before they clear the stop mark or start a daemon (#1271).
  A `ps` that prints a command line (`args=`, `command=`) passes `-ww`: Linux `ps` cuts the line
  at `$COLUMNS` even with no terminal.
  A full-table `ps` read (`-A`, `-ax`, `-e`) that exits non-zero can leave out live processes,
  even when it printed rows. A reader that acts on a process being absent (drops a record, finds
  a process unused) treats that read as failed (#1001, #1008): it returns None, and its caller
  skips the absence step. So do `discovery.table()` and `web/retention.py` `process_table`
  (#1018), `discovery.sweep()`, `processes()` and `parents()` (#1063), and
  `hage.agent_api.process_table()`. `_nearest_sessions` in `daemon.py` (a command's caller)
  returns None on a failed read, and `_resolve_caller` then refuses the command unless the
  agent's own session variable names the session: a failed read is never the human. Core
  reads the whole table through `discovery.table()` and an extension through
  `process_table()`; no other module starts a full-table `ps`.
  `ps -p <pid>` exits 1 when no listed pid runs, and
  `lsof` exits 1 when one `-c` command has no process; each is an answer, not a failure.
  For a job that is not loaded, `bootout` exits 113 or 3 (newer macOS), `kickstart -k` exited 1
  (one run); so `launch_agent.unload` (every unload), `update.restart_web` and the client's daemon
  start ask `launchctl print` (113 = not loaded) after a failed call (#696, #1296).
- **Enforced by**: `app/tests/test_doctor.py`, `app/tests/test_launch_agent.py`, `app/tests/test_web_launch_agent.py`, `app/tests/test_discovery.py`, `app/tests/test_other_daemon.py`, `app/tests/test_writer_guard.py`, `app/tests/test_codex.py`, `app/tests/test_conversation.py`, `app/tests/test_launch_agent_real.py`, `app/tests/test_launchd_autostart.py`, `app/tests/test_update.py`, `app/tests/test_process_reads.py`, `app/tests/test_own_session.py`; partly manual
- **Paths**: `app/src/hage/exitwatch.py`, `app/src/hage/launch_agent.py`, `app/src/hage/web_agent.py`

### 11. Subagents

- **Trigger**: the feature reads, shows or acts on what a session does: its calls, asks, turns,
  activity, liveness, history, a hand-off, or a view (Toad, the web).
- **Action**: say what it does with a subagent's work (in `GLOSSARY.md`, a subagent is part of its
  session, not a session of its own). Each agent records subagents in its own way, so check each
  one: claude streams subagent calls into the parent with `parentToolUseId` and keeps them in
  `subagents/`, and its parent transcript stops while a subagent works (claude, omp and codex: the
  session's last activity time also reads the subagents' files, `FileSource.companions`; opencode: the
  activity SQL reads the newest message of every descendant row, #1088, and the liveness SQL counts a busy descendant row, #1100); omp streams only the
  parent `task` call; agy runs a child conversation; codex writes a child rollout that names its parent, and its parent rollout stops while it waits (`wait_agent`); pi has none. Use `session.subagents` (#217)
  where it is enough, and fill the Subagents row of the support matrix. It gives the states
  of the glossary (`running`, `done`, `failed`, `stopped`, `ended`), a last step and times;
  `hage subagents` and the web Activity tab show it (#222; the built-in `subagents` extension), and the fleet tree and the Ledger (#225, `session.list {subagents: true}`); claude, omp and agy have a reader
  (#223), codex too (#394), opencode too (#1088: a child is a `session_v2` row with a `parent_id`, read
  with its `job` rows and result messages). Cursor reads the parent's `Task` calls and the child's own store;
  for Hage-driven Cursor sessions, the child stores are in `chats/` under the isolated Cursor
  config, beside `acp-sessions/`, not under the external chats root (concern 35).
  A subagent that has its own conversation (agy), rollout (codex) or store (Cursor) must not
  also become a session
  (#232, as #194 for omp; codex: `is_child`), by any path that finds one: the file sweep and the
  process scan (a codex writer holds its subagents' and auto-review's rollouts open). A subagent can start subagents: show them under their parent
  (`parentId`, `depth`, #253), and count only the session's own where a view counts. The list is
  [Subagents list in hage web](https://github.com/maxxhuang/hage/issues/218).
  A **background job** (`session.backgroundJobs`, #371) is not a subagent: a background
  subagent stays in `session.subagents`, and a reader of one must not list the other. A job
  that a subagent starts is the session's job, with `subagentId` (#410): the jobs reader reads
  each subagent's own file too. The running ones are the row field
  `ext.background-jobs.running` (#585), a signal apart from the turn; the node shows them as the
  job rail (apart from a background subagent's `bg` mark) and the Job glow (#586), which a
  running background subagent in the row's `subagents` also lights while no turn runs (#936;
  its end is a world value in `_world_of`, read while the last list saw it run); the
  Assistant's Running tier reads it through the page session form's `jobs` (#587): one job row
  per session while no real turn runs (as the Job glow), the newest job named, a job in a
  subagent too. A **skill use** (`session.skills`, #446) that a subagent makes is the session's,
  with `subagentId`: the skills reader reads each subagent's file too (a codex child's copied
  history is skipped). The built-in `skills` extension shows it on the node
  (#447): one mark per skill, an elbow mark when any use was inside a subagent, and the subagent's
  name in the card and the panel.
- **Enforced by**: `app/tests/test_agent_guards.py`; partly manual
- **Paths**: `app/src/hage/subagent_lists.py`, `app/src/hage/adapters/subagent_steps.py`, `app/src/hage/discovery.py`, `app/src/hage/extensions/*/subagents.py`, `app/src/hage/extensions/subagents/**`

### 12. hage extensions

- **Trigger**: the change adds or changes a feature (in the daemon, the CLI or hage web), a
  built-in extension, or an item of the `hage` object in either half.
- **Action**: build a new feature as a hage extension by
  [`adding-a-hage-extension.md`](adding-a-hage-extension.md), or record in the change why it is
  core. A move of a core feature follows
  [`extension-migration-checklist.md`](extension-migration-checklist.md) and ticks its row there; a
  new core feature adds a row. An extension uses only `hage.extension_api` (daemon) and its `hage`
  object (page), never core internals. A missing point is added to the host first (the guide,
  step 7).
- **Enforced by**: `app/tests/test_extension_load.py`, `app/tests/test_extension_page_convention.py`, `app/tests/js/ext-host.test.js`; partly manual
- **Paths**: `app/src/hage/extensions/**`, `app/src/hage/extension_api.py`, `app/src/hage/extension_host.py`, `app/src/hage/web/static/ext-host.js`
- **Page action**: do not wrap a core global (no new monkey-patch, decided in
  [How a page half loads beside the global scripts](https://github.com/maxxhuang/hage/issues/249)).
  Build the feature on the page API, or first add a mount point to the host: its call in
  `ext-host.js`, a test in `app/tests/js/ext-host.test.js`, and a row in README "The page half".
  A new or changed item of the `hage` object (either half) is an API-level change: an addition
  raises `API_LEVEL`, a break raises `OLDEST_API_LEVEL` (in `extension_api.py`, and `API_LEVEL`
  in `ext-host.js`). A renamed field is no break only when both seams still give the old shape
  to an extension of an older level (`session_form_for` in `extension_host.py`, `seenBy` in
  `ext-host.js`, with a test for the old shape). Exercise off, on and reload for changes to
  extension activation or lifetime; extension rows and UI must disappear and return without
  duplicates. A page half that a built-in ships must pass
  `test_extension_page_convention.py`. The session node is drawn by the built-in `session-node`
  (`app/src/hage/extensions/session-node/page.js`): what it shows comes from the session form
  (`extSessionForm` in `ext-host.js`) and the draw `ctx`, so a new fact on the node is a new form
  field or `ctx` item, not a read of a core global (verify the path in concern 35). Marks on the
  node's border are a `hage.session.edge`
  (the built-in `subagents` draws its Rail and Tab there; the host draws each edge outside the drawer),
  except a mark at a corner: that is `hage.session.corner` (level 143), data the host lays out
  (`session-node` gives the start mark and the clear bead, `scheduler` its clock, `skill-beads` the skill beads, `subagents` its beads; ADR 0016).
  An edge that needs room on the node's right (the built-in `skills`' Rail) takes `side: "right"`
  (level 31): the node's box widens and the face keeps its width. Core code that draws a line to
  a node, or lifts it, meets the face (`lift`/`shift` in `fleet.js`), never the box centre or its
  right side.
  Rows under a session in a list view are `hage.session.rows` (`subagents` fills the Ledger's).
- **Agent action**: an extension never keeps a per-agent table or branches on an agent's name.
  It reads the agent: `hage.agents.get(name)` (daemon) or `ctx.agent(name)`, the agent form
  (page). A fact core lacks becomes a member of `AgentAdapter` with a default, then a form field
  ([ADR 0004](../adr/0004-agent-adapters-are-extensions.md)). A change to an adapter extension
  takes effect at the next daemon start.
- **Feed action**: a feature that finds things in what sessions say reads the message feed
  (`hage.messages.extractor`), not its own transcript cursor. A change to the message shape is
  an API-level change; a new agent fills `effect`, `rawOutput` and `cwd` (concern 1).

### 13. Docs

- **Trigger**: every change gets a docs check; update the docs when a documented contract changes.
- **Action**: recheck each entry that `just concerns` lists under "Docs to recheck" (the
  [doc map](doc-map.md)); a new doc gets its entry there. Update `app/README.md` for user-facing
  changes (see `AGENTS.md`). When a headline fact changes (the pitch, the supported agents table,
  install, quick start, the `just` recipes, the license), also update the root `README.md`. A new
  or changed term goes in `GLOSSARY.md`; a decision that is hard to reverse goes in `docs/adr/`.
  Follow the [domain guide](domain.md) if the change conflicts with a decision already made.
- **Enforced by**: manual

### 14. Session data that leaves the machine

- **Trigger**: the feature sends session text or metadata (prompts, agent text, file names, tool
  calls, repository or branch names) outside the machine, for example to a model through
  `claude -p` or to another vendor
  (TypeSafe's Jev for the artifacts finder, #357, and the Assistant's loose-end gate, #495).
- **Action**: send only what the decision needs (a bounded window, not the transcript), and only
  when the person set it up (a key or a switch). Say in README what leaves and to whom. Without
  the key or switch, the feature still works in a reduced way, and the page says so (a header
  status, as the artifacts finder does) and `hage doctor` lists the key (concern 2). Tests never
  send: an autouse fixture in `tests/conftest.py` removes the key.
- **Action** (a file or URL that a human's press sends, #440): send only at the press or a
  person's command, never on a find or a timer. A CLI verb that sends refuses an agent session
  (`caller` is not None, #449).
  Say in README what leaves, to whom, and what the service does with it. Give the service's
  address an override (`HAGE_<SERVICE>_URL`); an autouse fixture in the tests sets it to an
  address that reaches nothing, and a fake service stands in where a test or a verify run
  presses (`vh up --env`).
- **Action** (an internal service of one company): the extension does not ship in hage. It is
  a local extension in its own repo, installed in `$HAGE_HOME/extensions/<id>/` (#461).
- **Enforced by**: `app/tests/conftest.py`; partly manual
- **Paths**: `app/src/hage/inference.py`, `app/src/hage/extensions/artifacts/**`, `app/src/hage/extensions/assistant/looseends.py`, `app/src/hage/extensions/assistant/detect.py`

### 15. Agent message senders

- **Trigger**: an extension sends agent messages or wakes sessions through `agent-messages`'
  public `send` (the Assistant, a trigger).
- **Action**: add its id to `SENDERS` in `app/src/hage/extensions/agent-messages/daemon.py`,
  with kind `assistant` or `trigger`, and a test that a send from it is accepted
  ([`adding-a-hage-extension.md`](adding-a-hage-extension.md), step 3). Never take the kind from
  the caller's params.
- **Enforced by**: `app/tests/test_agent_messages.py`; partly manual
- **Paths**: `app/src/hage/extensions/agent-messages/**`

### 16. Needs you

- **Trigger**: the feature wants a person to see something in hage web: a session that waits, a
  thing hage found wrong, or information that passes (**Needs you** in `GLOSSARY.md`).
- **Action**: add it to the one list, not a new line, chip or box on the page. Choose the kind:
  only core makes an **ask**; a **problem** gets a stable `key` and a `fingerprint` of only what
  makes it a new problem (core: `needs-you.js`; an extension: `hage.notice({kind: "problem"})`);
  a **notice** passes. Out of the list: the daemon-unreachable box and the inline answer to the
  person's own click (`ui.notice`). See [#359](https://github.com/maxxhuang/hage/issues/359).
- **Enforced by**: `app/tests/js/needs-you.test.js`; partly manual
- **Paths**: `app/src/hage/web/static/needs-you.js`

### 17. Session addresses

- **Trigger**: the feature takes a session that a person or an agent typed (a CLI argument, a
  method param, a message address), or shows a session by a short label.
- **Action**: resolve it with `Store.resolve` (core) or `hage.sessions.resolve` (an extension),
  never by its own match: the order is a full hage id, a full agent id, a session name (current or
  former), then a unique id prefix. An ambiguous match is refused. Show a session by its name when
  it has one, and by `line` (the description or an inferred title) only as a label, never as an
  address (**Session name** in `GLOSSARY.md`).
- **Enforced by**: `app/tests/test_store.py`, `app/tests/test_session_names.py`; partly manual

### 18. A process that writes many sessions

- **Trigger**: the feature ends, signals or focuses a session's process, or reads a session's
  terminal from its pid (Take over, Move to Herdr, Stop, Focus, the tty, an exit that ends asks).
- **Action**: check how the process writes the session (`Discovered.terminal`, #385). codex's
  shared daemon writes many threads with no terminal (`none`; the row's `sharedWriter` and
  `noTerminal`): never end or signal it for one session, and never take its tty as the
  session's. A terminal that only shows a session (`view`, the row's `terminalPid`) is its
  terminal, not its writer: its exit ends no ask and no liveness. Say what the feature does for
  a session **live with no known terminal** (`GLOSSARY.md`). A server that holds a store file
  writes every session in it whose own or any descendant row is busy (opencode's `serve`: a
  top-level session, #1100): match it only against the store it holds. When a held hook named another process as the writer of the session's turn, that claim
  yields to it, also after the hook's connection drops, until that turn's end or until the store
  shows a write made after the drop (`hook_writers` in `daemon.py`, #1073, #1095). A turn end acts
  only when no other connection holds the session, and a hold's drop yields only to a newer hold
  of the same pid: the next turn of one OpenCode server holds on a new connection (#1095). The
  drop first waits, at most `SETTLE_WAIT` (1 s, #1127), until no hook call of its agent is still
  unread and no hold of its session is still registering, so a next turn that is on its way
  counts as newer; a hold that names no pid clears the session's held pid (#1113). When that wait
  times out, the drop of a hold that names a pid keeps every ask of the session: the asking
  pid's exit or a later settled drop ends them, so a hold agent must send its pid with each ask
  (#1142). The drop or
  exit of a process ends only the asks of its pid and the asks whose pid is unknown
  (`process_gone`, the asking pid per ask in `asks.py`, #1113). The daemon also watches each
  asking pid, so its exit ends its open asks when no session names that pid (a standalone TUI's
  `serve --stdio` child); an ask's own end drops its pid, and any pid left goes at its exit
  (`asker_gone`, #1127). So a held process's exit ends its asks at the exit, settled or not,
  and an ask of a TUI's child ends at the child's exit, 0.07-0.17 s after the TUI's (OpenCode
  2.6.6, #1142). The `serve` of a driven `opencode acp` holds hage's store, not the user's, so it is no writer of a user's session; a created session is live while its own acp lives. The process of a
  held hook connection that writes many sessions (OpenCode's plugin, `held_process_writes_many`,
  #1014) is never ended or signalled, whatever its claim says.
- **Action** (a per-session value in a process's environment, such as `HAGE_SESSION_ID`,
  #583): never put it on a process that runs many sessions, or that starts a shared one (a
  codex TUI starts codex's daemon, which keeps that environment). Put `HAGE_HOME` beside it:
  an id without its daemon's home reaches another daemon. A child process inherits the value,
  so it only picks one session of the nearest agent process above the command; the parent
  walk decides (`_resolve_caller` in `daemon.py`). A lookup from a process to its session
  fails when the process runs more than one and nothing picks one: it never guesses.
- **Enforced by**: `app/tests/test_own_session.py`, `app/tests/test_opencode_adapter.py`, `app/tests/test_opencode_daemon.py`, `app/tests/test_opencode_liveness.py`; partly manual
- **Paths**: `app/src/hage/discovery.py`, `app/src/hage/exitwatch.py`

### 19. The verification map

- **Trigger**: the change adds, changes or removes something a user drives (a CLI command or
  flag, a hage web control, a method in `FORWARDED`), changes what those surfaces show, or
  changes how hage starts or what it reads from `HOME` (a daemon, an environment variable, a
  discovery root).
- **Action**: drive the affected user path with the isolated
  [`verify` skill](../../.agents/skills/verify/SKILL.md). Capture the action and resulting
  state, and give the evidence folder in the PR or handoff. Update or add a
  [feature recipe](../../.agents/skills/verify/features/README.md) if the path, expected result,
  or a precondition changed. When launch or isolation changes, update the skill's `scripts/vh`
  as needed and run `up`, `doctor` and `down`. Use synthetic inputs and fake agents by default;
  for agent-specific runtime claims use the opt-in suite or a real-agent walk in isolation.
  Report what the harness could not drive; an RPC reply alone is not proof of a page interaction.
- **Enforced by**: `app/tests/test_verify_map.py`; partly manual

### 20. Agents' question tools

- **Trigger**: the feature makes an agent ask the human something from inside its session (a
  question tool, an elicitation, a confirm), or sends an agent text that tells it to ask.
- **Action**: make it a **Question** ask through the Ask module (`asks.py`): an ACP form
  elicitation goes through `adapters/elicitation.py`, a hook event is an `ask` with
  `hook_only`, and hage's own tool (`hage.ts`) is registered only where the daemon sets
  `HAGE_QUESTION_TOOL`. Never a new ask kind, a prose question, or a per-agent form in the
  page. Fill the matrix row "Question tool" and `question_tool` (concern 1); send standing
  text that names a tool only where the session form's `questionTool` is set
  ([#425](https://github.com/maxxhuang/hage/issues/425), decided in
  [#263](https://github.com/maxxhuang/hage/issues/263)).
  A change to the Question shape (`questions`, `choices`, `multiSelect`) also changes the
  three places that draw it: `hage answer`, the page's form, and `hage acp-proxy`, which shows
  it as one permission dialog per question and takes an own answer from the next prompt
  ([#427](https://github.com/maxxhuang/hage/issues/427)).
- **Enforced by**: `app/tests/test_question_tool.py`, `app/tests/test_agent_guards.py`; partly manual
- **Paths**: `app/src/hage/asks.py`, `app/src/hage/adapters/elicitation.py`, `app/src/hage/adapters/hage_extension.ts`, `app/src/hage/hook_shim.py`

### 21. Private data in tracked files

- **Trigger**: the change adds or changes a tracked file: code, tests, fixtures, docs, research
  notes, skills, `verify` features, or a screenshot.
- **Action**: do not commit a home path, a user name, an email address, the employer name, a
  token, or a session id or transcript text from the live machine. Use placeholders (`~/`,
  `<user>`, `example.com`) and an isolated `verify` instance for screenshots. Keep local-only
  files in `.gitignore` (`knowledge/`, `KNOWLEDGE.md`, `.verify-evidence/`). Run `just scan`
  (also in `just check` and CI); put the owner terms in `scripts/private-terms.local` first. Do
  not add an entry to `scripts/private-paths-allow.txt`; remove the entry of a file you scrub.
  The scan fails on an entry that the base (`$HAGE_SCAN_BASE`, else `origin/main`) does not
  have. Only with the owner's consent, add the commit trailer `Allow-private-path: <path>`.
  Exception: the copyright holder's name in `LICENSE`, `app/pyproject.toml` `authors` and
  `docs/adr/0005-license-and-ownership.md`. The `authors` email is a personal address, not the
  work email.
  Do not commit work context: an internal service or host name, a work ticket key, a real
  session title, prompt or capture, or a work stream of the owner's job. The scan does not find
  these, so read the change by hand. Use synthetic data (`billing-api`, `BILL-1042`,
  `Fix the failing test`) in tests, fixtures and docs.
  Do not link from a public file into `.scratch/`, `app/prototypes/` or `teaching/`; these do
  not go public. Use a plain-text note.
  `scripts/public-snapshot.sh` builds the public tree without these folders and fails on a link
  into them. It drops allow-list lines for them and keeps the other lines.
  The repo goes public under the map [Go public](https://github.com/maxxhuang/hage/issues/451).
- **Enforced by**: `scripts/check-private-paths.sh`, `app/tests/test_check_private_paths.py`, `app/tests/test_public_snapshot.py`; partly manual

### 22. Dependency licenses

- **Trigger**: the change adds or changes a dependency in `app/pyproject.toml` (a runtime
  dependency or a dev group), or vendors code or an asset (a script, a font, an icon) into the
  tree.
- **Action**: make sure its license is compatible with MIT (hage's license, `LICENSE`,
  [ADR 0005](../adr/0005-license-and-ownership.md)): MIT, BSD, ISC, Apache-2.0, PSF or similar.
  Do not add a GPL, AGPL, or unlicensed package. Keep the license and copyright notice of
  vendored code beside it.
- **Enforced by**: manual
- **Paths**: `app/pyproject.toml`, `app/src/hage/toad_themes.json`, `app/src/hage/web/static/fonts/**`
- **Accepted**: `tqdm` (MPL-2.0 AND MIT, a dependency of model2vec) for the optional
  `hage[search]` extra, accepted by the owner. It is not vendored; MPL-2.0 covers its own files.

### 23. CI

- **Trigger**: the change adds a test that needs a tool, an OS feature or a timing, or changes a
  check command (a `just` recipe, the ruff config, the test runner).
- **Action**: the default suite must pass on the CI runner (`ubuntu-latest`, Linux, no agent
  binaries, no bun or toad). A test that needs a missing tool skips with a reason
  (`pytest.mark.skipif(shutil.which(...) is None, ...)`). A test of an async event waits for it
  with a timeout, not one loop turn (a Linux pidfd and a macOS kqueue fire on different turns):
  `waits.until`, not a fixed sleep (`fixed-sleeps.txt` counts may only go down).
  A test must not need an agent binary installed on the developer's machine. The runner has
  16 GiB: memory the suite keeps per test stops the runner ("received a shutdown signal") with no
  pytest summary.
  Keep the Python, shell and scan steps of [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)
  in step with `just check`: each command of a CI check job must run in a recipe that `check`
  runs. `just check` also runs the advisory `concern-lint`, which CI does not.
  The Node job and `just test-js-all` run the JS suite even where pytest would skip it; use
  `just test-js <name>` for one file. See [test rules](../../app/tests/AGENTS.md)
  for markers and daemon cleanup. Pin a new action by full commit SHA with a
  `# vX.Y.Z` comment, and run `actionlint` and `zizmor` on the workflow
  (the `workflows` CI job does both). Dependabot (`.github/dependabot.yml`) opens one grouped PR
  a month for `uv` in `/app` and for the actions; check each such PR against concern 22.
  [`release.yml`](../../.github/workflows/release.yml) runs `just check` on a `v*` tag, so a new
  check must also work there.
  The issue forms and `config.yml` in `.github/ISSUE_TEMPLATE/`, the pull request template, and
  the workflows `triage-label.yml` and `needs-info.yml` run the issue flow in
  [`CONTRIBUTING.md`](../../CONTRIBUTING.md). `triage-label.yml` skips an issue with a
  `wayfinder:*` or `effort:*` label through `scripts/skip-triage.sh`, which is the source of the
  rule. `needs-info.yml` keeps a copy of the `wayfinder:*` list in `exempt-issue-labels`, because
  `actions/stale` has no glob; a map issue never gets `needs-info`, so it needs no `effort:*`
  entry. Change both together.
- **Enforced by**: `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `app/tests/test_skip_triage.py`, `app/tests/test_fixed_sleeps.py`, `app/tests/test_ci_matches_check.py`; partly manual
- **Paths**: `.github/**`, `justfile`, `scripts/skip-triage.sh`

### 24. Acting as the human

- **Trigger**: code, not the human, answers an ask or sends a prompt that counts as the human's
  (the Assistant's acts, or any later power that acts for the human).
- **Action**: go only through the core paths that check `assistantActing` (`hage.asks.answer`
  for **Question** asks, `hage.sessions.prompt` with origin `acting rule`); never through an
  agent message or the human's own `ask.answer`. Never answer a permission ask or a plan
  approval. Record the act as from "the Assistant, for the human" with its rule, keep the hop
  count, and count it toward `assistantActingMaxInRow`
  ([ADR 0006](../adr/0006-the-assistant-may-answer-a-question-ask-under-an-acting-rule.md),
  decided in [#262](https://github.com/maxxhuang/hage/issues/262)).
- **Enforced by**: `app/tests/test_agent_approval_ban.py`, `app/tests/test_acting_rules.py`; partly manual
- **Paths**: `app/src/hage/extensions/assistant/acting.py`, `app/src/hage/extensions/assistant/acts.py`, `app/src/hage/extensions/assistant/rules.py`

### 25. Security surface

- **Trigger**: the change adds or alters a listener, auth or forwarding, a stored payload, an
  exec path, or how agent-controlled text, links or paths are rendered or acted on.
- **Action**: check who can reach the surface, what data they can read, what code runs with
  whose permissions, and where untrusted bytes are rendered or interpreted. Preserve the local
  web boundary and transport parity (concern 37), agent grants (27), and explicit egress (14).
  Cover refused access and data that must remain inert; update the threat model in
  [`SECURITY.md`](../../SECURITY.md) when the boundary, data or permissions change.
- **Enforced by**: `app/tests/test_web.py`, `app/tests/test_page_socket.py`; partly manual
- **Paths**: `app/src/hage/web/*.py`, `app/src/hage/acp_proxy.py`, `app/src/hage/jsonrpc.py`

### 26. Skills for every harness

- **Trigger**: the change adds, moves or removes a repo skill (a folder with `SKILL.md`),
  adds a coding agent, or changes skill discovery, installation or invocation.
- **Action**: keep the skill in `.agents/skills/<name>/`. `.claude/skills` is a symlink to
  `../.agents/skills`; do not add a skill under `.claude/skills` as a real folder. Add
  `agents/openai.yaml` beside `SKILL.md` with `interface.display_name` and
  `interface.short_description` for Codex. A skill the model may run needs no invocation flag.
  A skill only the human may run needs `disable-model-invocation: true` in `SKILL.md` and
  `policy.allow_implicit_invocation: false` in `agents/openai.yaml`, together.
- **Enforced by**: manual
- **Paths**: `.agents/skills/**`, `app/src/hage/agent_skill.py`
- **References**: prefer the agent's native imports or directory symlinks to one source. Keep
  scripts and reference files with the skill. Preserve plugin namespaces and update paths.
  Resolve different copies before replacing them with links. Keep generated skills under
  their installer contract. Do not copy a plugin cache into another agent's skill folder.
- **Compatibility**: check discovery, frontmatter parsing, invocation and execution separately
  for each affected agent and session type. A readable file or loaded plugin does not prove
  that its skills run. Exercise linked directories, nested skills, duplicate names, resource
  paths and required tools. Check the agent's command list and the model's own skill list
  apart: they can differ by session type and by which copy of a name they keep. Record the
  agent version, date and any restart requirement in the Part 2 row "Skill compatibility" of
  [the agent support checklist](adding-a-coding-agent.md) and the relevant
  [verification recipe](../../.agents/skills/verify/features/README.md). Use isolated homes and
  harmless fixtures or simulators. Record unsupported dependencies and untested workflows.
  The Cursor results (#874) are in
  [cursor-skills](../research/cursor-skills.md).

### 27. Agent access levels

- **Trigger**: the change adds or changes an operation that a coding-agent session can reach
  through `hage`: a core socket method, a CLI command or verb, an extension command verb, or an
  extension RPC method that a core CLI command calls.
- **Action**: give it exactly one access level (Read, Talk, Organise, Drive or Never): core in
  `hage.grants.CORE`, an extension in `access` in its `extension.json`
  ([`adding-a-hage-extension.md`](adding-a-hage-extension.md), step 2); a command verb with no
  entry takes its method's level, so declare the level once on the method. An operation with no
  level is refused for an agent caller. Only the calls by which an agent learns its own session
  (`whoami`, `session.caller`, `agent.sessionEnv`) have none: they are in `grants.ALWAYS`, and
  work whatever levels are on. The three `hage update` calls (`update.begin`, `update.status`,
  `update.end`) are in `grants.UNGATED`: an update from a driven session needs no level (#677,
  "No access-level gate"). A rule about the target (own session, own task) is a
  check in the command that raises `grants.NotGranted`. Update the level table in README
  "Agent access", the row text in Settings → Agent access (`ACCESS_ROWS` in `fleet.js`) and, for
  a main command, the standing text of its level (concern 28), and add a case to `app/tests/test_agent_access.py` (decided in
  [#463](https://github.com/maxxhuang/hage/issues/463)). An extension command's help (`help`, `-h`,
  `--help`) has no level and never reaches the daemon: give the command a `help` file (#1261).
- **Enforced by**: `app/tests/test_agent_access.py`, `app/tests/test_extension_help.py`; partly manual
- **Paths**: `app/src/hage/grants.py`, `app/src/hage/extensions/*/extension.json`

### 28. Standing text for agents

- **Trigger**: the change adds or changes a standing text (an extension's `standing` method or a
  session's own text), or changes a main command that the *hage for agents* text names, or the
  level of one (concern 27).
- **Action**: keep the lines of `app/src/hage/extensions/hage-for-agents/daemon.py` (one line for
  each access level, Talk in `agent-messages`) in step with the level table in README "Agent
  access", with real commands and arguments. Keep the core text at most 1,000 characters and
  each extension text at most 500 (`agent-messages` at most 250), with a test in that extension;
  the joiner drops whole extension texts above 4,096 characters in all, and `hage doctor` shows
  the drops (decided in [#400](https://github.com/maxxhuang/hage/issues/400)).
- **Enforced by**: `app/tests/test_hage_for_agents.py`, `app/tests/test_agent_messages.py`; partly manual
- **Paths**: `app/src/hage/extensions/hage-for-agents/**`, `app/src/hage/extensions/agent-messages/daemon.py`

### 29. Host state in tests

- **Trigger**: the change makes code read a host input that a test cannot set through its
  arguments: an environment variable, or an OS file such as `/proc/self/cgroup` or launchd or
  systemd state.
- **Action**: give the function a parameter for that input, with the host value as the default,
  so a test passes its own. If a test daemon or CLI in the pytest process reaches the code, add
  an autouse fixture in `app/tests/conftest.py` that removes or fakes the input (as
  `no_own_session` and `no_supervisor` do). The suite runs on a Mac and on the Linux CI runner
  (concern 23), and the runner is itself a systemd job: a host input that is empty on a Mac can
  be set on CI, so a pass on a Mac does not prove the test is free of the host.
- **Enforced by**: `app/tests/conftest.py`; partly manual
- **Paths**: `app/src/hage/launch_agent.py`, `app/src/hage/preflight.py`, `app/src/hage/extensions/scheduler/doctor.py`

### 30. Loop-side disk and process work

- **Trigger**: the change makes a daemon RPC, a sweep or another task on the loop stat, read or
  list files, read the install record, or run a process. Or the change adds a reader that runs
  in a thread and reads a file that grows without limit (an agent's transcript, a job's output
  file).
- **Action**: run it off the loop (`asyncio.to_thread`), or keep its result in memory and refresh
  it from a task off the loop, as `_refresh_notices_forever` does for the version and update
  notices. A stat walk on the loop made the daemon's replies wait up to 4 s during a cold view
  open (#730). A replay in a thread holds the GIL, and each syscall on the loop then waits for
  it. Thus work in a thread must also have a limited CPU cost for each read. Do not run a regex
  or a full read over a file that grows without limit: read its tail, or read it with `Folded`
  (`app/src/hage/adapters/subagent_steps.py`). One regex search over a running cursor job's
  112 KB terminal file held the GIL for 41 s (#1025). Add a test that the call never runs on the
  daemon loop's thread, as `test_the_version_check_never_runs_on_the_daemon_loop` does. hage
  web's loop, the Toad app and `hage acp-proxy` follow the same rule: the open trace (#742)
  writes from a thread (`test_hage_web_writes_the_trace_off_its_event_loop`). On the loop
  `Daemon._read_path` returns only a held path: a miss returns None and a look runs in a task
  off the loop (#1170). Call it through `asyncio.to_thread` where the answer must be definite.
- **Enforced by**: `app/tests/test_version_check.py`, `app/tests/test_session_changed_hints.py`, `app/tests/test_artifact_viewer.py`, `app/tests/test_cursor_adapter.py`, `app/tests/test_opencode_session.py`, `app/tests/test_opencode_daemon.py`, `app/tests/test_read_path_off_loop.py`, `app/tests/test_concern_lint.py`, `scripts/concern_lint.py`; partly manual
- **Paths**: `app/src/hage/daemon.py`, `app/src/hage/web/__init__.py`, `app/src/hage/extensions/*/daemon.py`, `app/src/hage/extensions/*/jobs.py`, `app/src/hage/version_check.py`, `app/src/hage/update_check.py`

### 31. Fleet row changes arrive by an event

- **Trigger**: the change adds a store write to a session row, or a `session.list` row field,
  or a row field whose value comes from outside the store (the process scan, the disk, PATH, a
  file the agent writes) or from the clock.
- **Action**: a store write tells a session event (`session.changed`, by `Store._changed`), or
  it goes on `store.NO_HINT` with its reason; `test_session_hint_contract.py` fails otherwise. A
  world value goes in the sweep's check (`_world_of` in `daemon.py`), which hints a drawable row
  whose value changed. A clock value is derived on the page at each draw, with a Python twin checked against
  a shared fixture (as `silent` and `tests/fixtures/silent.json`). A field that has no event and
  needs none goes on `UNHINTED` in `session-list.js`, with its reason. Otherwise the page's full
  read reports the field as a missed hint, and `hage doctor` shows it (`missed-hints`, #733).
- **Enforced by**: `app/tests/test_session_hint_contract.py`, `app/tests/test_hints_reach_the_page.py`, `app/tests/test_missed_hints.py`, `app/tests/js/session-list.test.js`; partly manual
- **Paths**: `app/src/hage/store.py`, `app/src/hage/web/static/session-list.js`
- **Verification**: compare the full row with the `ids` read used after a hint. Test a real change
  reaching the open page without a full refresh, including removal of a value. See
  [`test_hints_reach_the_page.py`](../../app/tests/test_hints_reach_the_page.py) and the
  [fleet verification recipe](../../.agents/skills/verify/features/fleet-page.md).

### 32. Owned Toad memory

- **Trigger**: the change starts, ends or keeps a Toad view or process that hage web owns (a
  spare view, a refilled view, a view started before a click, a recycle), or reads the memory
  limit of the kept views.
- **Action**: count the process in the owned memory (its server group, through `usage_of` and
  `app_usage_of` in `web/retention.py`), read the limit through `Conversations.memory_limit()`
  and never a fixed number, and give an end its reason in `REASONS` (`open_trace.py`). A started
  view never ends a view that a person used (ADR 0012). A view on show is never ended for memory.
- **Enforced by**: `app/tests/test_view_retention.py`, `app/tests/test_open_trace.py`; partly manual
- **Paths**: `app/src/hage/web/retention.py`, `app/src/hage/web/spare.py`, `app/src/hage/open_trace.py`

### 33. Unattended actions

- **Trigger**: code that acts with no human present: a clock, a timer, a later event trigger, or an
  agent or the Assistant that makes schedules ([#766](https://github.com/maxxhuang/hage/issues/766)).
- **Action**: follow [ADR 0010](../adr/0010-hage-may-act-on-a-clock-with-no-human-present.md). An
  ask stays the gate: an unattended act never answers one. Never write to a session that is live in
  a terminal or a pane, or to a foreign live session ([ADR 0002](../adr/0002-drive-any-session-one-writer-at-a-time.md)).
  Record the act as from its source (`schedule <name>`), never as the human (concern 24). Respect
  the caps (`maxRuns`, `maxSpawned`: the live schedule sessions) and the human-only switch
  (`hage schedule off`). A schedule session (ADR 0015) is started by its schedule: a per-run one is
  forgotten after a run that succeeds, a kept one is stopped and ends as its end says when its
  schedule is deleted or done. Record every outcome as a run, and surface each failure to the human
  ([#765](https://github.com/maxxhuang/hage/issues/765)). Give the doctor a check that the daemon is
  kept up (concern 2). Say what happens to missed, catch-up and interrupted runs (concern 5).
  Related: concerns 5, 10, 14, 16 and 24.
- **Enforced by**: `app/tests/test_scheduler_timer.py`, `app/tests/test_scheduler_verbs.py`, `app/tests/test_scheduler_doctor.py`; partly manual
- **Paths**: `app/src/hage/agent_schedules.py`, `app/src/hage/schedule_time.py`, `app/src/hage/extensions/scheduler/**`, `app/src/hage/extensions/*/schedules.py`

### 34. Read path vs transcript path

- **Trigger**: the change reads a session's conversation, or stores or counts a position in its
  file. A store-only chat (a Cursor chat hage created) has no transcript path, only a store.
- **Action**: a conversation is read through the read path (`Daemon._read_path`: the transcript,
  else the agent's store), never `row.transcript_path`. On the loop it returns only a held path
  (a miss returns None, and a look runs in a task off the loop); call it through
  `asyncio.to_thread` where the answer must be definite. An RPC read whose adapter raises
  `FileNotFoundError` for that path is refused as unavailable (`_transcript_must_exist`, #844);
  the adapter decides whether it needs the file. A position is bytes only where the adapter
  has no `journal_position`; check it before you count bytes, and a size that is no position is an
  older byte count (`journal_legacy`, #868). A store's cursor is a snapshot (`snapshot`), not an
  offset. Byte code (a channel record, a journal's size) keeps `row.transcript_path` on purpose.
  A store's position at a turn boundary is read by `Daemon._fresh_size` off the loop before the
  sync code that uses it (#869); a new boundary path awaits it first.
  An agent that keeps every session in one store file (opencode, #1010) names a session by a
  member path, `<store file>/<key>`. Core and extensions stat, size and key a read path through
  `hage.extension_api` (`store_file`, `stat_with_wal`, `change_key`), never `os.stat(path)`. A
  cache or an index that keys a session on a member path uses `change_key`: the store's inode
  and the session's own `lastActivityAt`, so a write to another session of the store changes no
  key. A key on the store's stat makes every session of the store stale at each write. The On
  disk "writer" check asks `hage.transcripts.written` (`Daemon._written_of`) for the session's
  own written time (`member_written_at` for a member path, else the file's and its WAL's mtime),
  and refuses a busy session (`member_busy`: an OpenCode turn that runs, a tool call of minutes
  moves no activity). A read's `activity_at` is the same value as the listing's activity, so
  `lastActivityAt` does not flip between reads and sweeps (#1067). A hook's stamp of a member
  (`_session_for_hook`: hold, ask, observe) is newer than the store until it writes, so a sweep
  keeps the newer of the two (`Daemon._adopt`). The check for a conversation written after a daemon
  stop (`Daemon._written_after_stop`) asks `AgentAdapter.member_written_at` for a member path, the
  session's own last write (#1013).
- **Enforced by**: `app/tests/test_cursor_adapter.py`, `app/tests/test_member_read_path.py`,
  `app/tests/test_opencode_adapter.py`, `app/tests/test_opencode_activity.py`,
  `app/tests/test_opencode_daemon.py`, `app/tests/test_search_resume_choice.py`; partly manual
- **Paths**: `app/src/hage/tail.py`, `app/src/hage/journal.py`, `app/src/hage/adapters/transcripts.py`, `app/src/hage/extensions/*/transcripts.py`
- **Verification**: test append/incremental reads and a rewrite, compaction or replacement where
  the adapter supports one. Check that the cursor resumes without skipping or duplicating content
  and that a replay can read older saved position formats. For user-facing facts, also do concern 35.

### 35. Adapter records to rendered views

- **Trigger**: a feature reads or displays facts from adapter records (subagents, skills,
  background jobs, plans, activity, model reports) or changes their projection or drawing.
- **Action**: cover each path below through the real adapter and its reader, to the visible
  result. The three coverage bullets name the checks.
- **Record coverage**: seed the real adapter with a **discovered transcript**, a **store-only
  session** (Cursor ACP, no `transcript_path`), and a **fallback/reduced-fidelity** read (such as
  an absent or unreadable Cursor store with a transcript). For the discovered path, include the
  full store where the adapter enriches its transcript from one. Also exercise no readable
  source where the store-only path can fail. Assert which facts survive each path, which are
  unavailable, and what the user sees. A valid empty result is not proof of an unavailable or
  lossy read. Cover each path the adapter supports, and record any genuinely unsupported path.
  Use the read path (34) and the adapter support matrix (1, 9).
- **Projection coverage**: start from those fixtures, run the real reader through an isolated
  daemon, and assert the user-facing RPC or CLI result. For a fleet feature, also assert the
  actual `session.list` row, including optional fields the page asks for or `ext.<id>` fields
  the extension pushes. If detail and row calls both exist, check both: a detail result does
  not prove the row or its change hint (31).
- **Rendering coverage**: trace the real row through the page's session form and draw context
  to the visible result. Walk each affected consumer (Constellation, Lanes, Ledger, panel or
  Assistant). Check variants that use different drawing paths or geometry: Plain and Full
  cards, Lanes Columns/Swimlanes/Matrix, or a narrow view or different panel placement, as
  applicable. Check presence, disappearance when data changes or is unavailable, no duplicate
  signals, fit and hit targets. Use the same representative row in the affected layouts;
  separate parser and hand-built DOM tests are useful but do not prove the wiring. Use a
  browser assertion or inspected capture on the isolated web build (19); record any branch
  that cannot be exercised. Start with the
  [fleet](../../.agents/skills/verify/features/fleet-page.md) and
  [Cursor](../../.agents/skills/verify/features/cursor.md) recipes.
- **Enforced by**: `app/tests/test_agent_guards.py`; partly manual
- **Paths**: `app/src/hage/adapters/records.py`, `app/src/hage/adapters/subagent_steps.py`, `app/src/hage/adapters/skill_uses.py`, `app/src/hage/adapters/plan_progress.py`, `app/src/hage/extensions/*/jobs.py`, `app/src/hage/extensions/*/plan.py`, `app/src/hage/extensions/*/skills.py`, `app/src/hage/extensions/*/subagents.py`, `app/src/hage/extensions/*/models.py`

### 36. One writer, prompt delivery and turn attribution

- **Trigger**: the change loads, resumes, forks or hands over a session, sends a prompt or
  message, or changes how a turn is started, queued, cancelled, replayed or ended.
- **Action**: enforce [ADR 0002](../adr/0002-drive-any-session-one-writer-at-a-time.md).
  `origin` is how a session was born; current writer and liveness determine what hage may do.
  Resume requires no other writer, including for a session hage created. An agent whose process
  cannot reach every session names the ones it cannot resume (`refuse_resume`): the daemon refuses
  their resume, prompt, settings and take-over before any process starts (opencode: the user's
  store, #1013). An answer to an ask is no write it refuses: the asks of hage's OpenCode plugin
  stay answerable for such a session (#1014). A handover waits for
  the old writer to exit; a fork is a new identity. A view attaches or replays; it does not
  resume a session just by opening. For live delivery use the adapter's measured channel
  contract (Claude: [ADR 0003](../adr/0003-claude-gets-agent-messages-only-through-its-own-queue.md)).
  Keep the human's draft and active turn safe; distinguish a refusal, a queued send and a
  turn that started. Test what a retry or disconnect does to a pending send.
- **Enforced by**: `app/tests/test_hand_over.py`, `app/tests/test_live_delivery.py`, `app/tests/test_opencode_daemon.py`; partly manual
- **Paths**: `app/src/hage/live_channel.py`, `app/src/hage/turns.py`, `app/src/hage/hops.py`, `app/src/hage/handoff.py`, `app/src/hage/extensions/*/channel.py`, `app/src/hage/extensions/*/fork.py`, `app/src/hage/extensions/agent-messages/**`, `app/src/hage/extensions/handoff/**`
- **Attribution**: stamp the real sender in the daemon (human, agent session, extension,
  schedule, or acting rule) and preserve it, the request/turn identity and the applicable
  hop limit through queued delivery, events, journal and replay. Verify one turn and one
  terminal outcome when the same delivery is observed twice, and no turn for a send that
  never started. See [`test_hand_over.py`](../../app/tests/test_hand_over.py),
  [`test_live_delivery.py`](../../app/tests/test_live_delivery.py) and concerns 18, 24, 27 and 33.

#### Traps that already cost us

- A multi-line first prompt went on argv. `herdr agent start` refused the spawn, the row vanished,
  and no log line said why. (#189) Rule: a prompt with a control character never goes on argv.
  Send it with `herdr agent prompt` after the start.
- A first prompt sent while a pane agent was busy at start was lost. Its start timed out. (#196)
  Rule: wait until the agent is idle or done. If the prompt is still not sent, say so on the row.
- Two sends to one session in the same tick swapped their turn ends. An `ifIdle` prompt also passed
  before the first one had a turn. (#855, #859) Rule: the busy check counts a prompt that is
  accepted but has no turn yet. A run binds only to the turn its own prompt started.
- A store scan that a turn's ACP end started closed the newer turn whose records it read, as
  the end of the older one. (#896) Rule: an end closes its turn before the first record of a
  newer turn, and never a turn that a newer turn's record started.
- A store that lagged its errored turn's end showed the turn as refused until the records came.
  (#897, #898) Rule: an errored turn is open while its store is awaited, up to its deadline, also
  when a newer turn starts.
- An errored turn whose records landed after a newer turn started stayed open, or ended as "not
  closed". (#899) Rule: its end applies to the records of its own turn, stamped from its prompt
  to its ACP end (or, with no stamp, before a newer turn's start), in any store scan while it is
  awaited, oldest awaited end first. A newer turn's records are never its own.
- An errored turn that wrote no record closed an older turn still open from before it, as an
  error. (#894) Rule: an ACP end closes only a turn that starts at or after its own
  turn's start.
- A Drive prompt from an agent recorded no sender and hop 0, so an A-B loop never reached the hop
  limit. (#757) Rule: record the calling session as sender, at its hop plus one.
- The hop limit did not apply to Drive prompts. Their turns also read as from an extension. (#806)
  Rule: refuse a prompt from an agent at `maxHops`. Read such a turn as from that session.
- claude-agent-acp held an idle session's prompt open for hours while a background subagent ran,
  so agent messages stayed held "in a turn". (#923) Rule: a prompt that got its run's end
  (`unprompted_turn_end`) with no new run since is idle for an `ifIdle` prompt that can steer.
  A subagent's output (`parentCall` in `_meta.hage`) is not a new run.
  The steer's sender and hop are the session's turn for the hop limit until the prompt ends.
- A background subagent's steps after its prompted turn ended opened an agent turn. The session
  read as in a turn, agent messages stayed held, and the turn's Result to review was replaced.
  (#936) Rule: an update with `parentCall` never opens an unprompted turn; only a main-stream
  update (the hand-back) does. Only the claude adapter sets `parentCall`.
- A seeded child's handoff was not journaled, so a replay lacked the first prompt. (#731) Rule:
  journal the text the agent got, seed included.
- A forked claude child rebuilt and ran the parent's `/loop` cron on resume. (#197, #200) Rule: a
  claude fork drops the parent's session-only cron before it starts. Check any fork for carried
  scheduled work.

### 37. Page RPC, streams and reconnect

- **Trigger**: the change adds or changes a browser RPC, an event subscription, a journal
  follow, or the lifetime of a page connection.
- **Action**: follow [ADR 0014](../adr/0014-the-page-talks-to-hage-web-on-one-websocket.md).
  Keep the page socket and HTTP fallback on one contract: same allow-list, parameter rewriting,
  results and errors; preserve the Host/Origin checks and token authentication where required.
  Reconnect fetches fresh snapshots and reestablishes follows; it does not silently replay a
  call whose outcome is unknown. Unsubscribe, socket close and web shutdown release calls and
  streams. Exercise both transports and loss/reconnect, with a mutation that must run at most
  once. See the [page-socket recipe](../../.agents/skills/verify/features/page-socket.md) and
  concerns 5, 25 and 31.
- **Enforced by**: `app/tests/test_web.py`, `app/tests/test_page_socket.py`; partly manual
- **Paths**: `app/src/hage/web/page_socket.py`, `app/src/hage/web/static/page-socket.js`

### 38. Stored data, retention and rebuild

- **Trigger**: the change alters a store schema or a persisted setting, event, cursor,
  extension-state key, index, cache or backup, or changes archive, forget, restore or adopt.
- **Action**: identify what is authoritative, what is derived and what survives restart. Add an
  ordered `Store.migrate` migration or an explicit compatibility/reset path appropriate to the
  data; check a fresh home and a populated older home. Preserve lock ownership, backup before
  migration, transactional failure and refusal of newer schemas (see
  [`test_store_safety.py`](../../app/tests/test_store_safety.py)). For an extension move, follow
  the [data and settings steps](extension-migration-checklist.md#4-move-its-data).
- **Enforced by**: `app/tests/test_store_safety.py`; partly manual
- **Paths**: `app/src/hage/store.py`, `app/src/hage/jsonfile.py`, `app/src/hage/journal.py`, `app/src/hage/extensions/search/disk.py`
- **Lifecycle**: verify what archive, forget, restore, adopt and deletion mean where relevant,
  including identity, tombstones, names, lineage, and the index/feed or extension state that
  observes them. A derived index should rebuild from authoritative data without reintroducing
  excluded sessions or leaving stale hits. Forget is not deletion of agent records; test and
  document any extra copies that remain readable (concerns 14 and 25).

### 39. Inferred labels, task status and human decisions

- **Trigger**: the change infers, stores or displays a session label, a Request, a Session ask,
  inferred Activity, a task goal or a task's status.
- **Action**: keep human-stated, observed and inferred fields distinct. Apply
  [ADR 0001](../adr/0001-inferred-prose-has-two-axes.md) for Subject versus Activity and
  [ADRs 0008](../adr/0008-the-session-ask-restates-the-human-and-infers-no-goal.md) and
  [0009](../adr/0009-the-subject-titles-the-session-node-and-the-session-ask-is-its-second-line.md)
  for what the Session ask restates and where it appears. Check missing, stale and disabled
  inference, including older sessions; never treat inferred prose as progress, an address or
  a goal. For Request/Session ask prompt changes, use the `just ask-accuracy` comparison described
  by ADR 0009. For task goals, status and completion follow
  [ADR 0013](../adr/0013-the-human-closes-a-task-and-a-stated-goal-is-the-humans-words.md):
  a Bot's ready claim is its own, task status for a Bot-owned task is derived, and only the
  human closes or drops the task. This decision does not imply the Bot is implemented.
- **Enforced by**: manual
- **Paths**: `app/src/hage/inference.py`, `app/src/hage/tasks.py`, `app/src/hage/extensions/inferred/**`, `app/src/hage/extensions/prose/**`

### 40. Model catalogs and session configuration

- **Trigger**: the change reads an agent's model or effort choices or sets, reports or shows
  model/effort at spawn, on a live session or at resume.
- **Action**: use the agent's own catalog, never a hage-maintained list
  ([ADR 0007](../adr/0007-a-model-catalog-comes-only-from-the-agents-own-report.md)).
  Keep stated, agent-reported and pending values distinct, and exercise an empty/stale catalog,
  a typed model, acceptance and refusal, and the saved value at the next resume. The normal
  path sends the typed value to the agent; Cursor has a measured adapter-side preflight for
  spawn when `--list-models` is readable, an exception to ADR 0007's typed-id rule. Keep it
  localized and flag any change to that policy against the ADR. See the
  [model-choice recipe](../../.agents/skills/verify/features/model-choice.md) and concern 1.
- **Enforced by**: `app/tests/test_model_catalog.py`; partly manual
- **Paths**: `app/src/hage/models.py`, `app/src/hage/shown_model.py`, `app/src/hage/adapters/models.py`, `app/src/hage/extensions/*/models.py`, `app/src/hage/web/static/model-pick.js`, `app/src/hage/web/static/catalogs.js`, `app/src/hage/web/static/shown-model.js`

### 41. Packaging, install channels and upgrades

- **Trigger**: the change touches packaging, release metadata or workflows, the installer or
  supervisor, companion pins, or update, rollback or uninstall.
- **Action**: follow the [release guide](releasing.md) and
  [ADR 0011](../adr/0011-a-pushed-release-tag-never-moves-and-only-the-owner-pushes-one.md).
  Check the affected install channels (release, source, unmanaged), macOS/Linux behavior,
  version and doctor output, and packaged files. Verify failure and retry paths for changes
  to lifecycle operations: update during a turn, held prompts and restart, failed start with
  rollback, or which files an uninstall keeps. Use the matching recipes in the
  [verification map](../../.agents/skills/verify/features/README.md); a dry-run or isolated
  test is not a publish. Only the owner pushes release tags, and pushed tags are immutable.
- **Enforced by**: `app/tests/test_release.py`, `app/tests/test_install_sh.py`, `app/tests/test_uninstall.py`, `app/tests/test_setup.py`; partly manual
- **Paths**: `install.sh`, `app/pyproject.toml`, `app/src/hage/install.py`, `app/src/hage/update.py`, `app/src/hage/upgrade.py`, `app/src/hage/uninstall.py`, `scripts/release.py`, `scripts/bump-uv.py`, `.github/workflows/release*.yml`

### 42. Permission asks and gate lifecycle

- **Trigger**: the change touches a tool permission, plan approval, hook or ACP gate, or the
  lifetime, presentation or answer of an ask.
- **Action**: use the core Ask module and the declared adapter/surface capability. Verify the
  affected driven, pane and foreign surfaces for allow, deny and unavailable/timeout or
  disconnect; check the agent's actual side effect as well as removal of the ask in the CLI
  and page. A late or duplicate answer must not act on a different ask. Keep Questions and
  Acting rules on their narrower paths (20, 24), and keep asks above notices (16). Follow the
  [ask lifecycle scenarios](../testing/ask-lifecycle-scenarios.md) and
  [real-agent test guide](../../app/tests/REAL_AGENTS.md) when agent behavior is at issue.
  Check that a driven agent's control channel carries the asks of turns that hage did not prompt.
  `opencode acp` carries none for an automation fire, so hage's plugin in the driven server sends
  them (`HookCall.driven`), and the daemon takes one only while `live.turns` is empty (#1183). A cancel of such an ask must
  still answer the agent: the plugin rejects it, or the fire waits forever (#1189).
- **Enforced by**: `app/tests/test_agent_approval_ban.py`, `app/tests/test_asks.py`, `app/tests/test_opencode_daemon.py`; partly manual
- **Paths**: `app/src/hage/asks.py`, `app/src/hage/adapters/elicitation.py`, `app/src/hage/hook_shim.py`, `app/src/hage/extensions/*/hook.py`, `app/src/hage/extensions/*/policy.py`, `app/src/hage/extensions/*/dialog.py`, `app/src/hage/web/static/ask-steps.js`

### 43. Descendant processes an agent starts

- **Trigger**: the change ends, signals or records a process under a session's process: a child,
  a worker or a language server. Concern 18 covers the session's own process only.
- **Action**: identify each process by its PID and start time, read with `LC_ALL=C`; a PID alone is
  not identity. Take the targets from the agent's process tree or from hage's own record, never by
  command name, and never signal a process group: an agent can share the daemon's group. Before
  each signal, check that the PID, start time and command still match the record and that no
  other live client uses the process.
- **Action**: keep a persisted record while the owner lives, and drop an entry when its process
  ends. A sweep and a later daemon start end the recorded targets whose owner died. Log each end,
  sweeps included, with its PID, command and reason. Describe the signal path in
  [`SECURITY.md`](../../SECURITY.md) (concern 25). Import only `hage.agent_api` (concern 12).
- **Action**: build on the process helpers that `hage.agent_api` exports from
  `adapters/processes.py` (`ProcessKey`, `Proc`, `process_table`, `descendants_of`,
  `end_processes`, `still_running`, `read_process_record`, `write_process_record`), never on a
  `ps` reader of the extension's own. cursor keeps its worker rules on them; opencode records the
  whole tree of each `opencode acp` (`extensions/opencode/tree.py`).
- **Action**: a failed `ps` read (concern 10) ends nothing and drops no record: an entry leaves
  the record only when a good read shows that its process ended or is no longer the process
  recorded.
- **Enforced by**: `app/tests/test_cursor_processes.py`, `app/tests/test_opencode_processes.py`; partly manual
- **Paths**: `app/src/hage/adapters/processes.py`, `app/src/hage/extensions/cursor/processes.py`, `app/src/hage/extensions/opencode/tree.py`, `app/tests/test_cursor_processes.py`, `app/tests/test_opencode_processes.py`

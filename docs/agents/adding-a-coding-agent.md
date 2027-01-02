# Adding a coding agent

How hage starts to support a new coding agent (for example Antigravity, `agy`), and what each
supported agent can do. Each agent is an **adapter extension**: a hage extension in its own folder
that registers the agent through `hage.agent_api`
([ADR 0004](../adr/0004-agent-adapters-are-extensions.md)). You add an agent with no change to
hage's core: the adapter, its agent form, its records reader, its doctor checks, its Settings tab
and its official icon are all in that folder. The doc has three parts:

- **The adapter extension**: the folder, the files and the contract that the steps fill.
- **Part 1, the procedure**: the steps to add an agent, in the order you do them.
- **Part 2, the support matrix**: one row per feature, one column per agent. Each cell says
  yes, no or how, and gives its source and the date of the measurement.

**Keep it current** (see `AGENTS.md`). A change that adds a feature which needs per-agent support
adds a row to Part 2. A change that adds an agent fills a column and follows Part 1. A change that
finds a new per-agent place adds a step to Part 1. Do this in the same change.

**Back-fill.** The change that adds a Part 2 row fills the cell of every built-in agent, not only
the agent it is for. A cell that it cannot fill reads `not measured`, with the reason and a
follow-up issue (its number is in the cell). The guards that read this doc and `app/README.md`
are in `app/tests/test_agent_guards.py`; each failure names the step or the row to follow.

This doc is concern 1 of [`cross-cutting-concerns.md`](cross-cutting-concerns.md). A new agent
also touches others there, for example its `hage doctor` checks and features (concern 2).

Sources must be tracked files: code, tests, or `docs/research/`. Do not link `knowledge/`; it is
not in git.

## The adapter extension

The built-in agents are the worked examples, all in `app/src/hage/extensions/`:

| Folder | Read it for |
|---|---|
| `pi/` | The small example: ACP through a third-party adapter (`pi-acp`), the omp/pi agent extension as its hook. |
| `omp/` | ACP of its own, an observe-only hook, its own turns, subagents and background-jobs readers. |
| `agy/` | No ACP: its own driver session, a hook that decides first, an Interrupt title in its agent form. |
| `codex/` | No ACP: one process holds many sessions (`recognize_processes`); its own queue takes a prompt (`queue_prompt`, `queue_only_channel`). |
| `cursor/` | ACP of its own (`cursor-agent acp`, a `CursorSession`); the full chat is a SQLite store (`store.py`) beside a lossy JSONL transcript; a hook; Herdr names its session only for a chat that starts in the pane (`pane_prompt_waits_for_session`). |
| `opencode/` | One SQLite store (`opencode.db`) holds every session: a session is read at the member path `<store>/<id>`, with no file of its own; rows change in place. Two stores: the user's, read only, and hage's own, where the sessions it creates over `opencode acp` live (`home.py`); a gate that is a config policy, fixed when the process starts; a steer and a FIFO queue (`session.py`); a stop that ends the process tree (`tree.py`). |
| `claude/` | The lowest `order` (the default agent); a queue-only channel with receipts (`queue_prompt(..., pid=, receipt=)`, `close()`); the facts a view reads in `_meta.hage` (`view_facts`). |

### The folder

The folder name is the extension id, and the id is the agent key (`extensions/<agent>/`). A
built-in goes in `app/src/hage/extensions/`; the guards in Part 1 see only the built-ins.

- `extension.json`: `"api": 30` or higher, `"daemon": "daemon.py"`, and `"agents": ["<agent>"]`.
  The `agents` list is required: the host knows an adapter extension by it without running it
  (for "restart needed" and for the rows of an agent that is off). Declare the extension's own
  settings in `settings`, as any extension does.
- `daemon.py`: an `ORDER` and `register(hage)`, in this shape (`extensions/pi/daemon.py`):

  ```python
  def register(hage: Hage) -> None:
      adapter = PiAdapter()
      hage.agents.register(adapter, order=ORDER)
      checks, features = adapter.checks()
      hage.doctor.declare(checks, features)
  ```

- `adapter.py`: the adapter class (step 2), with a `checks()` method for `hage doctor`.
- One module per part, named without the agent prefix: `hook.py` (step 6), `transcripts.py`
  (step 3), `subagents.py`, `jobs.py`, `session.py` (a driver with no ACP), `titles.py`. Import
  them relatively (`from . import hook as agy_hook`).
- `icon.svg`: the official icon (step 7).
- `tested.json`: the tested-with claim (step 9), `{"check": "<doctor check id>", "version": null,
  "date": null}` until a real-agent run passes. `AgentAdapter.tested_with` reads it, and
  `hage doctor` warns when the installed version is newer.
- The agent's own gate or config files that hage passes per spawn (`omp/omp_gate.yml`,
  `omp/omp_ask_off.yml`, `pi/pi_gate.ts`).

### The imports

A module in the folder imports only `hage.extension_api`, `hage.agent_api`, `pydantic`, the
standard library and its own files (relative imports). `test_built_in_extensions_import_only_the_public_api`
in `app/tests/test_extension_load.py` fails any other import. `hage.agent_api` holds:

- the contract: `AgentAdapter`, `AgentSession`, `Capabilities`, `Gate`, `AskSurface`, `HookPart`,
  `HookCall`, `Ending`, `ProcessSignature`, `ProcessHandle`, `Discovered`, `PaneStart`,
  `ForkSource`, `SpawnedProcess`, `UnsupportedOperation`, `OperationUnavailable`, and
  `config_flags` (a session's config as the CLI's own flags, for `pane_start` and `resume_argv`);
- the update vocabulary and the transcript readers: `FileSource`, `text_update`, `said_update`,
  `turn_end_update`, `title_update`, `compaction_update`, `effect_of`, `raw_output_of`, `whole`,
  `part`, `EFFECTS`, `PROVENANCE`, `TURN_END_REASONS`, `read_records`, `head_records`;
- the transcript format that omp and pi share (`omp_identity`, `omp_updates`,
  `pi_family_records`) and the handoff record helpers (`active_branch`,
  `blocks`, `text_of`, `call_text`, `assistant_items`, `NOT_SAID`);
- the subagent and background-job helpers (`Folded`, `by_stat`, `levels`, `subagent_jobs`,
  `job_row`, `one_line`, `STEP_LENGTH`, ...);
- the ACP client (`AcpClient`, `spawn`, `ACP_PROTOCOL_VERSION`, `TextContentBlock`);
- the omp/pi agent extension (`ExtensionHook`, `ExtensionHookPart`, `standing_env`) and the
  helpers of a hook's files (`copy_shim`, `shim_current`, `read_json`, `write_json`, `backup`);
- process and path helpers (`is_alive`, `processes` (None when `ps` did not answer),
  `new_request_id`, `Paths`,
  `is_default_home`, `NO_SESSION_PERSISTENCE`, `names_below`);
- the doctor helpers (`Check`, `Feature`, `Fix`, `Found`, `binary`, `hook`, `folder`, `channel`,
  `extension_loaded`, `needs`, `not_found`, `hook_off`, `diagnose_feature`).

A shared helper that is in core but not in `hage.agent_api` is not yours to import. Add it to
`app/src/hage/agent_api.py` (`__all__` too), in its section. This is an API change, as for
`hage.extension_api`: see [`adding-a-hage-extension.md`](adding-a-hage-extension.md) §7 for the
API level.

### The contract

The adapter subclasses `hage.agent_api.AgentAdapter` (`adapters/base.py`). Each optional member
has the default of an agent that lacks it, so core reads every member directly: set only the
members the agent has. The required members are in `AdapterContract`, a Protocol for the docs;
`seam_problems` (step 2) fails an adapter that lacks one. Core has no branch on an agent name.
When core needs a new per-agent fact, add a member with a default to `AgentAdapter` and read it,
and add a step to Part 1.

The **agent form** is what the page knows of the agent: `agents.form()` makes it from the
adapter's `glyph`, `brand`, `icon`, `pane_asks`, `hook_note`, `interrupt_title` and
`steers_by_position`. The page gets it through `agent.list` and `data-agent-forms`, and an
extension's page through `ctx.agent(name)` and `ctx.agentIcon`. The page has no per-agent table.

Other extensions read the agent only through its adapter and its form: in the daemon,
`hage.agents.get(name)` gives the adapter of an agent that is on (the `handoff` extension reads
`records_reader`, `agent-messages` reads `queue_only_channel`, `artifacts` reads `command_keys`
and `cwd_keys`). A new agent needs no change in them. A built-in that needs a binary declares it
as a doctor need (`inferred` needs `model`). This is not the agent extension `hage.ts` that hage
installs into omp and pi.

### What the extension gets from core

- **Order and default agent.** A lower `order` comes first in each list of agents. The default
  agent is the `defaultAgent` setting, else the agent of the lowest order (claude, 10). The
  built-ins take 10 (claude), 20 (omp), 30 (pi), 40 (agy), 50 (codex), 60 (cursor), 70 (opencode). A name that
  another extension took fails the second extension.
- **Doctor.** `hage.doctor.declare(checks, features)` keeps the ids as given (`pi`,
  `pi-extension`, `<agent>-standing`); an id that core or another extension declared fails
  `hage doctor`. `checks()` builds them (step 2).
- **The Settings tab.** The extension gets one tab in Settings. Core puts the agent's
  `asks:<agent>` (Tools) and `deadline:<agent>` (Deadline) rows at its top when the hook part has
  `ask_tools` or `ask_deadline` (step 6), and the extension's own `settings` below them. An
  agent with neither and no settings has no tab.
- **The icon** is served at `/ext/<id>/<file>` (step 7).
- **Restart, not reload.** The daemon takes the agents at its start. A reload or the off switch of
  an adapter extension shows "restart needed" and changes nothing until the next start. While it
  is off, hage does not see the agent, keeps its rows, and its installed hook lets every call
  through (`hage doctor` names it as `<agent>-off` and `<agent>-hook-off`).

### Outside the folder

These are not core, and a new agent still changes them:

- Tests in `app/tests/`. Import the agent's modules as `hage.extensions.<agent>.<module>`
  (`from hage.extensions.agy.adapter import AgyAdapter`, `from hage.extensions.agy import hook as
  agy_hook`). Use `every_adapter()` (`conftest.py`) where a test means every agent. Add the pair of
  tests that each built-in has in `test_adapter_extensions.py`: the registry gives the agent, its
  `order`, extension and form; `hage doctor` keeps the ids of its checks. A test that needs the
  daemon to take agents from the extensions uses `daemon_with` there.
- The guard tables in `app/tests/test_agent_guards.py` (`WITHOUT`, `NO_COMPANIONS`,
  `NO_SHARED_REAL_TESTS`), the real-agent tests (step 9), the fixture (step 3) and the
  ask-lifecycle drivers (step 6).
- This doc (Part 2 column) and `app/README.md`.

Core places that a new agent can still need (each one is a change to core; prefer to add a hook
point and record it here):

- `_gist` in `inference.py`: the key list of the argument a summary shows for each tool call
  (step 3). It belongs to the model provider ([D7](https://github.com/maxxhuang/hage/issues/312)).
- `_HARNESS` in `extensions/prose/daemon.py`: the tags of harness text (step 3).
- `AGENT_BINARIES` and `AGENT_HOMES` in `launch_agent.py`. A launchd job does not inherit the
  shell, so the install carries only the variables of these two lists (`AGENT_ENVS`).
  `AGENT_BINARIES` holds the variable of each agent binary override (`HAGE_CODEX`, `HAGE_CURSOR`,
  and so on). Add the variable of your agent's binary check (its `Fix(..., override=...)`, step 2).
  **Guarded by `binary_env_problems`**, which reads each binary check's override from the adapter.
  `AGENT_HOMES` holds each variable that moves an agent's home, config or sessions folder
  (`CODEX_HOME`, `CURSOR_DATA_DIR`, `XDG_DATA_HOME`, and so on). Add your agent's variable when
  hage reads the same folder as the agent with it (one exception: `CLAUDE_CONFIG_DIR`, carried for
  the summary `claude` of `inference.py`). Do not add one that only the agent follows
  (`PI_CODING_AGENT_DIR`, `CODEX_SQLITE_HOME`): a launchd daemon would then give it to the agent
  while hage reads the default folder. No guard: each adapter reads its variable inline.
- A helper missing from `hage.agent_api` (above).
- The omp/pi agent extension (`adapters/hage_extension.ts`, `adapters/extension_hook.py`) and their
  shared format (`adapters/pi_family.py`), when a new agent of that family needs a change there.

## Part 1: the procedure

Measure first, then build. Each step says where the work goes and what checks it. A file named
with no folder is in the agent's extension folder (`extensions/<agent>/`). Each place has one of
three tags:

- **Derived**: the adapter declares it, and the code reads it from the adapter. There is no
  other place to forget.
- **Guarded by `test_name`**: a test loops over every registered agent (`every_adapter()` in
  `conftest.py`: the built-in adapter extensions) and fails for one that lacks it. The failure
  names the step to follow. The guards are in `app/tests/test_agent_guards.py`.
- **Manual (measured by / when)**: no code can check it. Write who measured it and when.

### 1. Measure the agent and fill its column

Fill the agent's column in Part 2 before you write code. Use
[`docs/research/cursor-column.md`](../research/cursor-column.md) as the model of a measurement.
It gives version, executable and argv, session files and identity, liveness, title, resume and
fork, Herdr join and platform. It also gives what the normalizer needs. Tool starts and ends: how
they are written and how they pair (§6). What is in flight (§7). The timestamp key and format and
the markers (§8). Subagents, skills and plan (§9, §13).
[`agy-column.md`](../research/agy-column.md) is the model for an agent whose records carry no
call id (§10). Measure whether a call is on disk before it runs (run a `sleep 8` and
watch the file).
Mark each fact *measured* or *read from source*. Do not guess a format
from another agent: `pi` and `omp` look the same and are different packages.
For each undocumented file that the adapter reads, name one cheap format marker and its tested
value in the "Format marker" row, as
[`docs/research/agent-format-markers.md`](../research/agent-format-markers.md) did. Turn the
agent's auto-updater off in a scratch home, or the probe can replace the shared binary (that
note, "How to measure without side effects").

The approval surface (see Part 2) needs its own measurement. Follow the
ask-lifecycle scenarios (map #60) for it. Check that subagent tool calls reach the gate
(scenario S13): omp starts its subagents with no gate, so its declared note must say so (#67).
If a subagent can ask, find the field that names it and show it on the ask (#133).
Also list each tool that can start a process (a code runner such as omp's `eval`, not only the
shell tool) and check that it asks. Check whether the agent's own config (global and project)
can turn its gate off. If it can, the adapter states the gate on every spawn, both ways, so
hage's mode decides it (omp: a `--config` overlay with `tools.approvalMode: null`, scenario
S45, #135).

Agent messages (#275) need two facts: which environment variable the shell tool gets that names
the session (else hage walks up the parent processes to the agent), and the route for a standing
text at create and resume (a system-prompt append, an extension hook). The first prompt is not a
route: it changes the human's turn.

Model and effort (#592): find the agent's own name for each config key hage states (`model`,
`effort`) and map it in the adapter; omp calls the effort `thinking`, pi-acp `thought_level`,
and omp refuses an unknown key. If the efforts depend on the model, state the model first. Check
that a config set over ACP changes the session only, not the agent's global settings (pi: the
`settings.json` md5 is the same before and after, real test
`test_a_pi_config_changes_the_session_and_not_pis_settings`).

A live model change (#595): declare `set_config` in the session capabilities and give the session
`async set_config_option(key, value)` for `model` and `effort`. Core calls it only when no turn
runs, once for each key, model first: a change during a turn is held and applied at the turn's
end, before the next prompt (`Daemon._apply_held`). An agent that takes a change only with a new
process (agy, #596) restarts it there, between turns. Fill the agent's "Model change" cell.
The `set_config` capability is `setConfig` in `agent.list`: with it, hage web's live popover on
the panel header (#597, `web/static/live-pick.js`) offers the spawn rows; without it, the
popover only reads. Nothing in the page is per agent.

A resume's model and effort (#705): an agent that takes them during `resume_session` keeps the
default `config_at_next_prompt = False`, and a refusal there fails the resume. An agent that takes
them only at its next prompt (codex, agy) sets `config_at_next_prompt = True`: `session.resume`
holds the value until that prompt. The old value comes back only when the prompt's error is a
refusal of the model or effort: `config_refusal(error, code)` says so, with `code` the error's
`code` (`OperationUnavailable.code`, or None) (#720). The default says no.
- agy (1.5.8, measured 2026-11-14, `docs/research/agy-models.md` §2): `config_refusal` matches its
  four measured texts: `is not recognized as a known model`, `has no "…" effort`, `invalid
  --effort`, `conflicts with --effort`. Not a refusal: `timed out waiting for available models`
  and `no model configuration is available for this account`. An unknown model's refusal is on
  stderr, then `Available models:` and the list, with no `result`: the session keeps the first
  stderr line that matches, not the last line (#720).
- codex (0.172.0, measured signed in with a ChatGPT account, 2026-11-27, #748 and #749;
  `docs/research/codex-app-server.md` §5). The rule (#720): the turn's `error.codexErrorInfo`
  is `modelNotFound`, or the text has `reasoning.effort`, `reasoning level isn't available` or
  `is not supported for model`. The refusals:
  - an unknown model: `The '<model>' model is not supported when using Codex with a ChatGPT
    account.` with `modelNotFound`;
  - an effort the model does not take: the API's JSON error as the text (`Unsupported value:
    '<effort>' is not supported with the '<model>' model. …`, `param` `…reasoning.effort`)
    with `other`;
  - an effort name the workspace does not have: `unexpected status 403 Forbidden: This
    reasoning level isn't available for the selected model …` with `httpConnectionFailed`
    (an object `{"httpConnectionFailed": {"httpStatusCode": 403}}`; the session keeps its key).
  - Not refused: an effort `model/list` omits for the model, but codex knows (`ultra` on
    `gpt-6-luna`), runs at the model's default effort, with no error.

  Failures that keep the value: no login (`unexpected status 401 Unauthorized …`), the usage
  limit (`You've hit your usage limit for <model>`, `usageLimitExceeded`), `Selected model is
  at capacity` (`serverOverloaded`), and a full context window (`Codex ran out of room in the
  model's context window. …`, `contextWindowExceeded`).

**agy model change (measured 1.5.9, 2026-11-16, #596).** `--model` and `--effort` are fixed for
the life of an `agy -p` process, so `AgySession.set_config_option` only keeps the value; the next
prompt first restarts the process with `--conversation <id>` and the new flags. Both keys of one
change cost one restart, and agy never gets the new model with the old effort (a pair it can
refuse). Measured with `gemini-3.8-flash` → `gemini-3.7-flash` at `low`: the hook `modelName` was
`gemini-3.8-flash-low` on the turn before and `gemini-3.7-flash-low` on the turn after, in the same
conversation. The restart adds about 2.1 s to that turn: stdin EOF to exit 0.1 s, spawn to `init`
2.0 s. A model agy refuses ends the new process before `init`: that prompt fails with agy's error,
the session exits (`session_exit`), and the next prompt resumes with the same stated config.

**agy `SessionStart` (measured 1.4.11, 2026-10-30, #403).** A hook adds text that the model sees, in a new
conversation, with no flag. Shape, flat (no `matcher`), in a named group of `hooks.json`
(user `~/.gemini/config/hooks.json` or workspace `<cwd>/.agents/hooks.json`; agy merges them):
`{"<group>": {"SessionStart": [{"type": "command", "command": "...", "timeout": 10}]}}`. The
command prints `{"injectSteps": [{"systemMessage": {"systemMessage": "<text>"}}]}` (a nested
object, not a string). Facts seen in `agy -p` and in `--input-format stream-json`:
- The model repeated a secret token that only the hook text held. When the hook failed (exit
  126), agy logged the error, went on with no text, and the model answered `NONE`.
- The hook runs once, at the first prompt (its stdin has `lastUserInput`), not at process
  start. agy puts the text as a `SYSTEM_MESSAGE` step (`source: SYSTEM_SDK`), after the first
  `USER_INPUT` step, prefixed "The following system message was injected by a SessionStart
  hook:". The step stays in the transcript.
- stdin: `conversationId` (the same id as the `conversation_id` of the result),
  `workspacePaths`, `transcriptPath`, `artifactDirectoryPath`, `modelName`, `lastUserInput`.
  So the hook can name the session's own id.
- On `--conversation <id>` the hook does **not** run again; the model still had the token
  (the step persists, but the first answer also held it).
- stream-json, with hage's own argv (`agy --input-format stream-json --output-format
  stream-json --mode accept-edits`, one `{"event": "user", ...}` line): the same. stdout has a
  `step_update` `step_type: system_message` at step 1, after `user_input` at step 0, and the
  reply was the token; the hook's stdin was the same shape.
- Not measured: the TUI.

### 2. Write the adapter

A class in `adapter.py` that subclasses `hage.agent_api.AgentAdapter` (see "The contract"
above). The models: `extensions/claude/adapter.py` (ACP and a hook),
`extensions/omp/adapter.py` (ACP of its own), `extensions/pi/adapter.py` (through `pi-acp`),
`extensions/agy/adapter.py` and `extensions/codex/adapter.py` (no ACP). **Guarded by
`seam_problems`**: a registered adapter that lacks a member of the seam fails, with the step
that explains the member.

- `agent_type`: the registry key. **Guarded by `key_problems`** (step 5).
- `static_capabilities` and `session_capabilities(origin)`: declare what hage may do. An agent
  with no control surface returns `Capabilities()`; `"foreign"` returns `read_only(...)`. The
  daemon asks for `"foreign"` for any session that runs in a terminal now, whatever its origin
  (#160), and for `"created"` for one it drives or may resume. `session.new` reads `session_capabilities("created").create` before it
  writes a row, so an agent that cannot start sessions leaves no row.
- `modes`: the hage modes a view may state on a live session (`session.setMode`, offered by
  `hage acp-proxy` as ACP modes, #182). Leave out a mode the agent refuses when stated (claude's
  `bypassPermissions`). Only offered where `set_mode` is a capability.
- `gate(mode)`: what the agent's own permission gate covers. Use `unobserved` when hage never
  drives the agent, not `none`. A gate that the agent reads from its config when its process
  starts (omp: an overlay on argv; opencode: a policy in `OPENCODE_CONFIG_CONTENT`, #1013) is
  fixed for that process: `set_mode` refuses a mode on the other side of the gate, and its
  message says how to get that mode.
- `resume_linger`: the seconds a dead process can still write (claude 5.0, cursor 2.5, opencode 0.5;
  agy, codex, omp and pi 0.0).
  It is also part of the grace after a daemon stop (`resume_linger` + `STOP_WRITE_GRACE`, 3 s,
  counted from the end of the agent's stop): a conversation written later was continued outside
  hage, and the stop's mark clears (#912). The daemon dates each session's mark when that session's
  stop returns, so a stop that waits on a cancel (opencode, cursor: up to `STOP_WAIT`, 10 s) does
  not use up the grace: only a write after the stop returns counts against it (#1169, #1171).
  Measure the agent's writes after a daemon stop (row "Writes after a daemon stop"). An agent
  that keeps every session in one store (a member path) gives `member_written_at(path)`, the
  session's own last write: the store's mtime moves at a write by any session of it, which would
  clear the marks of the others (#1013). Such an agent also gives `member_busy(path)` when a turn
  runs in the session while its activity does not move (a long tool call): the On disk writer
  check refuses a busy session (`hage.transcripts.written`, level 137).
- `session_env`: the environment variable in the agent's shell tool that holds its agent
  session id (claude `CLAUDE_CODE_SESSION_ID`, pi `PI_SESSION_ID`, codex `CODEX_THREAD_ID`), or
  `None`; the CLI sends each one the daemon names (`agent.sessionEnv`). An extension's
  command (`hage <name>`) finds its caller by it, and so does the ban on `hage allow`, `deny`,
  `answer` and `handback` from an agent session (#402); with `None`, core walks up the parent
  processes to the agent's pid. A driven session gives that pid as the `pid` property of
  the `AgentSession` protocol (the process hage started): a session that keeps its process in
  `self._proc` gets it from `SpawnedProcess` (`hage.agent_api`). **Guarded by
  `seam_problems`**.
- `driven_session_env` and `terminal_session_env` (#583): whether the agent process hage
  starts for one session gets `HAGE_SESSION_ID=<s_…>` and `HAGE_HOME=<the daemon's home>`.
  They go together: with an id but no home, the agent's `hage` talks to the default daemon,
  which does not know the id. `driven_session_env`: the session methods take
  `hage_session_id=` and merge `self.session_id_env(hage_session_id)` into the spawn
  environment (every process of the session: a restart after a cancel too). Do not set it
  when one process runs many sessions. `terminal_session_env`: the Herdr pane's shell gets
  `terminal_env(...)` (`herdr tab create --env`), and the agent there inherits it. Set it
  only when the agent's commands run under the pane's own process: codex's TUI runs them in
  its shared daemon, which keeps the environment of the TUI that started it, so codex leaves
  it `False`. The variable only picks one session of the nearest agent process; the parent
  process walk decides (README "Your own session"). In iTerm, in Terminal.app and in no
  terminal host, hage starts no agent process, so there is no variable: the parent
  processes find the session. Fill the row "Own hage session id" in Part 2.
- `create_session` and `resume_session`: over ACP, or raise `UnsupportedOperation`. Spawn the
  ACP agent with `acp_client.spawn(stack, client, command, *args, cwd=...)`, never with
  `acp.spawn_agent_process` directly: it watches the process exit (`session_exit`) and the
  agent's `$/cancel_request` (`permission_withdrawn`), which end open asks (#63). A control
  surface without ACP (agy) sends `session_exit` itself, and its `prompt` returns or raises
  when the turn ends.
- An `_open` (create, resume, fork) closes its `AsyncExitStack` on `BaseException`, not only
  `Exception`, and re-raises. A cancelled open then ends its process
  (`test_cursor_session.py::test_a_cancelled_open_ends_the_process_it_started`, #1086).
- `has_conversation(agent_session_id, transcript_path)` (#407): whether the agent has a
  conversation on disk that a resume can load. Measure when the file appears (at create, the
  first prompt or the first reply) and what a resume does before then: claude-agent-acp says
  "Resource not found", codex "no rollout found for thread id". Look the file up by the id when
  `transcript_path` is `None`: a created session's row gets it only at the next sweep. With
  `False`, the row is not `resumable` (its `notResumableReason` says "has nothing to resume"; the
  daemon's `_not_resumable` is the one source), and a resume, a prompt, Take over and Move to Herdr refuse
  before a process starts or ends. Return `True` when it is not measured, and say so in the
  docstring and in the Part 2 row "Conversation on disk from". agy makes the conversation at
  `init`, so its answer is always `True`. When the conversation is one file, use the shared
  `conversation_on_disk` (`hage.agent_api`), and also give `conversation_ids()`: every id with
  such a file, from one walk of the records with `names_below` and the same file-name rule as
  the lookup by id. `session.list` asks it once for each call instead of a lookup for each row
  (#543); test that both find the same ids (`test_conversation_on_disk.py`). omp's and pi's
  `resume_argv` (step 8) ask `has_conversation`. **Guarded by `seam_problems`**.
- `standing_route` and the keyword `standing` (#349): how the hage extensions' standing text
  reaches a session hage drives. `"system-prompt"` (claude: `_meta.systemPrompt.append` on ACP
  `session/new`, `session/resume` and `session/load`; opencode, #1013: a file of mode 0600 that
  `instructions` in `OPENCODE_CONFIG_CONTENT` names; one file name for each hage session, written at
  each process start and removed at its exit), `"before_agent_start"` (omp, pi:
  `HAGE_STANDING` in the agent's environment, appended by `hage_extension.ts`), `"first-prompt"`
  (cursor, #808: the text goes with the first prompt of a session the adapter creates, since no
  start field takes it and `sessionStart` does not fire under ACP; a resume sends none), or
  `None` (agy): the daemon then asks no extension and passes no `standing`. With a route,
  `create_session`, `resume_session` and `fork_session` take `standing: str | None` and put it
  through at every start, also a resume after a fork. Declare `<agent>-standing` in
  `checks()`: needing the route's check, or `off` with the reason when there is no route.
  **Guarded by `standing_problems`**.
  An agent with no route cannot be the agent of an **Assistant session** (#257): the Assistant
  gives its scope, its commands and what changed through standing text. claude and codex are
  the allowed agents; add a new agent to that setting's choices only when it has a route.
  `hage.session.create` (#411) refuses `standing` for an agent with no route, and gives a
  created session's own standing text again at each resume, through the same route.
- The standing text in sessions hage did not start (#531): the agent's `HookPart` gives
  `standing_session_key` (the payload key of the agent's own session id) and
  `standing_reply(text)` (what the hook prints so the model sees the text; `None`: no route,
  the default). `hage hook install` adds the route with the other entries, its `state()` gives
  `standing` (the route is installed) and counts an install without it as `stale`, and
  `refresh` adds it at daemon start. A shim entry runs `--standing` (the shim waits about 1 s
  for `hook.standing`, then prints nothing) and `--unless-env STARTED_ENV` when the agent has
  another route: set `STARTED_ENV` (`hage.agent_api`) in every process hage starts. Declare the
  pair `terminal_standing(agent, state, ...)` in `checks()`. Facts per agent are in the Part 2
  row "Standing text in sessions hage did not start".
- The hage skill (#532): set `HookPart.skill` to an `AgentSkill(agent, root, root_env)`
  (`hage.agent_api`) that names the agent's own skill root, never `~/.agents/skills`, and a
  `HAGE_<AGENT>_SKILLS` override. Core writes `<root>/hage/SKILL.md` at `hage hook install`,
  rewrites it at daemon start when it is missing or stale, and removes it at uninstall; only the
  default home writes a root that no override names. Add the override to the conftest fixture
  `no_real_skill_roots`, and declare the pair `agent_skill(SKILL)` in `checks()`. Facts per
  agent are in the Part 2 row "The hage skill". If the agent also reads another agent's skill
  root, measure its skill list with both files (listed once or twice, which file wins) and record
  the result in that row.
- Skill compatibility (concern 26, #874): for each session type (driven, foreign, pane), measure
  a linked skill folder, an enabled Claude plugin's skills, duplicate names, invalid YAML, a
  script-backed skill and a missing tool. Check the command list (`available_commands_update`)
  and the model's own skill list apart: in Cursor they differ. Record it in the Part 2 row
  "Skill compatibility", and add a real-agent test where the agent can be driven (the cursor
  ones build their fixtures with `_cursor_skill_fixtures`).
- `question_tool(origin)` (#425): the name of the agent's question tool that reaches the human
  in a session of that origin, or `None` (the default on `AgentAdapter`). Only `"created"`
  names one today: claude
  `AskUserQuestion` (a form elicitation over ACP), omp and pi `ask_user` (hage's own tool,
  `hage.ts`), opencode `question` (a form elicitation over ACP; the gate's policy lets it through
  with no permission ask, #1013); `"foreign"` is always `None` (a terminal session's question stays in its
  terminal). The daemon puts it in the session form as `questionTool` for a session it drives;
  the Assistant sends its standing instruction only where it is set. A named tool needs a
  `standing_route` and the feature `<agent>-question` in `checks()`. **Guarded by
  `question_tool_problems`**.
- `fork_session(parent=ForkSource, ...)` and `static_capabilities.fork` (#146): a session that
  starts from a copy of the parent's conversation, driven by hage, with no model turn and the
  parent never written. Set `fork=True` only where this works; else raise
  `UnsupportedOperation`, and a spawn from the agent's sessions starts blank. Run in
  `parent.cwd` (the agent finds the parent by it). When `parent.busy`, never refuse: fork the
  turns before the open one, with the agent's fork point (claude: `fork_point`), or by writing
  the fork file cut after the last complete turn and resuming it (omp: `omp_fork_copy` in
  `extensions/omp/fork.py`, which writes what omp's `forkFrom` writes). Check the fork where
  the agent can fork an empty session and report success (omp: `omp_parent`).
  Measure what scheduled work the fork carries (#197): if the agent keeps a loop or timer in the
  conversation, a resumed fork runs the parent's loop too, and its turn can hold back the child's
  first prompt (#196). claude: yes (`/loop` is a session-only cron that `--resume` rebuilds from
  the transcript, also over ACP; [claude-fork-cron](../research/claude-fork-cron.md)); omp: no (`/loop` lives only in TUI memory). Fill the "Fork carries the
  parent's loop" row of the support matrix.
  **Fork: does the agent restore scheduled or loop state from the copied session? If yes, the
  fork must drop it** (#200), in `fork_session` before the fork is resumed, so a child in hage
  and a pane child both get it (claude: `drop_session_crons`). Add the agent to the real-agent
  test `test_a_claude_fork_does_not_run_its_parents_loop`.
  Fill the "Fork" row of the support matrix, and add the agent to the real-agent fork test.
- `model_catalog` and `effort_key` (#589): the agent's **model catalog** (ADR 0007). Set
  `model_catalog` to an `async def model_catalog(self) -> ModelCatalog` that asks the agent for
  its own list (a CLI or an app-server call, no session) and raises `OperationUnavailable` when
  that fails; leave it `None` when the agent has no such list (claude). Build each
  `CatalogModel` from the agent's words only: its `efforts` (`None` when not known),
  `default_effort`, and `default` only where the agent names its default model. The daemon calls
  `probe()` first, puts a 30 s timeout around it, keeps one refresh at a time and stores the
  result (`hage.models`); the adapter keeps no cache. `effort_key` is the agent's own name for
  hage's config key `effort` (omp `thinking`, pi `thought_level`). Test with the agent's recorded
  output (codex: `model/list` in `tests/fake_codex.py`; omp, pi, agy: `tests/fixtures/models/`
  in `tests/test_model_catalog_cli.py`), and fill the "Model catalog" row of the support
  matrix. For a CLI list, run it with `list_output(argv)`: it raises the CLI's last stderr line
  on a failed exit and kills the process when the daemon's timeout cancels it. Add the agent's
  binary override to `NO_LISTS` in `tests/test_daemon_log.py`, so a test daemon never runs the
  real list. hage web's spawn picker (#594, `web/static/model-pick.js`) reads the catalog as it
  is: an agent whose models report no efforts at all gets no Effort control (agy: the effort is
  part of the id), a model with `efforts: null` offers the agent's union, and the picked keys go
  to `session.new` `config` as `model` and `effort`; nothing in the page is per agent. `hage doctor`
  gives each agent its line in the `models` group with no more code (#601): it reads the stored
  row, and says "fills from driven sessions" for an agent whose `model_catalog` is `None`.
- `upgrade_companion` (#688): the **companion** that hage pins for this agent (pi: pi-acp). Set it
  to a plain `upgrade_companion(self) -> str | None`. It upgrades the companion only when its own
  package manager installed it and its version differs from the pin, and it returns the report
  line, or `None`. `hage update` calls it after the install, in a new process of the installed
  hage (`hage update-companions`), so it reads the pin of the new install; an exception becomes a
  warning. Pi:
  `PiAdapter.upgrade_companion` (`npm install -g pi-acp@<pin>`). Leave it unset when the agent has
  no companion. `companion_plan` (#707) is its read-only twin: a plain `companion_plan(self) ->
  str | None` that returns the line `upgrade_companion` would print, with no install. `hage update
  --check` and the skip of `hage update` call it; set both or neither. When the control binary's
  `--version` prints no version, pass `version_of` to `binary(...)`: it takes the binary's path and
  returns the version of its install (pi-acp: `_npm_version("pi-acp")`, the `package.json` above
  the real path). The pin's test is in `tests/test_pi_driver.py`.
- **A driven session fills the model catalog** (#591, an ACP agent): take `seen:
  ModelsSeen | None = None` in the adapter's constructor, make
  `SessionModels(self.agent_type, seen, self.effort_key)`, and pass `hage.models.seen` from
  `register`. Call `.reply(created, new=True)` on the `session/new` reply **before** any
  `set_config_option`, `.reply(attached)` on each load, resume and fork reply, and wrap the
  update sink with `.watch(on_update)` (it reads `config_option_update`). An agent that sends
  no `config_option_update` after `session/set_config_option` (claude) also reports that reply.
  The options are found by ACP `category` (`model`, `thought_level`), then by id (`model`,
  `effort_key`). Never feed a pane or a foreign session. Test with `fake_claude_acp.py --models
  [--effort-id=ID]` (`tests/test_model_catalog_seen.py`) and fill the "Catalog from sessions"
  row.
- **A driven session reports its model** (#598): send `reported_update(ReportedModel(model,
  effort))` on the session's `on_update` sink each time the agent says what it runs, also when
  the value is the same (the daemon stamps the time: a report after a `hage config` change is
  what clears "applying"). The daemon keeps it on the row as `reported` and does not journal
  it. An ACP agent gets it from `SessionModels`: pass `on_update=` to each `.reply(...)` (the
  sink of `create_session` / `resume_session` / `fork_session`; claude's session keeps it for
  its `set_config_option` reply), and `.watch(on_update)` reports each `config_option_update`.
  It reads the `currentValue` of the model and effort options; claude's effort `default` is no
  effort. Report the effort only when the agent runs it: codex's thread reply has the thread's
  effort, but a stated `effort` goes on the next `turn/start`, so hage reports none until that
  turn's `turn_context`. A hook that names the model sets `HookCall.model` (agy's `modelName`;
  the daemon keeps it for a session it already has). Fill the "Reported model" row. hage web
  then shows it with no per-agent code: the panel's agent icon, the node icon's tooltip, a pane
  session's read-only popover and a fork's "Default" read the shown value.
- **A pane or foreign session's reported model** (#599): set `reported_model(record)` to a
  reader of one parsed record of the agent's own file: the `ReportedModel` it names (`model`
  None when it names only the effort), else None. Measure which records name the model and the
  effort, and skip what the session itself did not run (claude: subagent replies and
  `<synthetic>` records). Give the ids in the form the agent's ACP or CLI takes (omp and pi:
  `provider/id`). The daemon reads with `newest_reported` at a hook's turn end and at the sweep
  when the file changed, only for a pane or foreign session. An agent whose records name no
  model (agy) leaves it `None` and reports through its hook. An agent whose read path is a
  member path of a store (opencode) also sets `records_backwards(path)`, the records newest
  first, and `member_written_at`; core then reads no JSONL lines and reads again only when the
  session's own time moved (#1087). Test it in
  `tests/test_records_reported_model.py` and fill the "Reported model, pane and foreign" row.
- **A seeded child reads a file outside its directory** (#176): a seeded child's first prompt
  names a handoff file in hage's home. `create_session`, `resume_session` and `pane_start` take
  `read_dirs`; pass them where the agent would ask for a read outside its directory (claude:
  ACP `additionalDirectories`, CLI `--add-dir`; measured: without it claude asks for a read
  below the home folder, not below a temp folder). Add the agent to
  `test_a_seeded_child_reads_its_parents_context_with_no_ask` as a child and a parent.
- **A prompt during a turn** (#145): measure what the agent does with a message sent while a turn
  runs: steer the running turn, queue it as the next turn, or cancel the turn. Send a true steer
  where the agent has one (claude: `_session/steering`; omp: `deliverAs: "steer"` through hage's
  extension, which also loads under `omp acp`), never a plain mid-turn prompt that can
  fold into the turn. Check that the steer shows over the driver's stream; omp's does not. Write the hage web annotation next to Send (one label for all agents; the
  annotation says "steers the turn", "queued, next turn" or "interrupts the turn, then sends"),
  and fill the "Prompt during a turn" row of the support matrix. The page reads the annotation
  from `duringTurn` (`DriveModel.duringTurn` in `drive-model.js`). When Interrupt does more than
  end the turn (agy restarts its process), set `interrupt_title` on the adapter: the agent form's
  `interruptTitle` is the Interrupt tooltip in `drive.js`. In code (#158):
  - Declare `send_during_turn` on the adapter: `"queue"` (agy, pi, codex, cursor, opencode) or `"interrupt"` (claude,
    omp), what the daemon does when no steer is offered or a steer is refused. Where any prompt during a turn joins
    it (codex's `turn/start`), the session keeps its own FIFO queue for `"queue"` (`CodexSession`).
    So does a session whose agent refuses or cancels on a second prompt (`CursorSession`;
    `OpencodeSession`, which steers first over `_session/steering`, as claude). Never leave a plain prompt that can
    fold. **Guarded by `send_during_turn_problems`**: an agent hage can prompt fails without it.
  - A steer over the driver: give the session `can_steer` (from the agent's `initialize`
    reply) and `async steer(text) -> SteerResult` (the type in `hage.agent_api`): `injected`
    joined the running turn; `refused`, a turn runs and the agent would not take the steer (the
    daemon then interrupts, or queues, by `send_during_turn`); `idle`, no agent turn runs (the
    daemon starts the prompt as a new turn). Map a `_session/steering` reply with
    `steer_result_of` (`hage.agent_api`), not a copy of it: `injected` is `injected`, `idle` and
    `promptRequired` are `idle`, any other reply is `refused`. Claude and OpenCode both use it. A
    session is in a turn before the agent names the turn, so `steer` waits for the turn id as
    `cancel` does (`CodexSession`, #1031). A steer that waits for the turn id raises
    `OperationUnavailable` (with the reason) when the session stops or dies first; it never returns
    a result, so the daemon starts no turn on a stopping session. A steer through hage's extension:
    `steers_through_extension = True` on the adapter; the extension answers `session.steer` on
    its held connection with `queued` (injected), `idle`, or `failed` (refused) (`hage_extension.ts`).
  - The daemon shows the steer itself (`user_message_chunk`, `provenance: "steering"`): add it
    to the agent's stream only if the agent echoes none.
  - `cancel()` returns the text of prompts that the interrupt ended before they ran (agy's
    queue), else nothing. Those turns end `not_sent`, never `cancelled`.
  - Add the agent to the real-agent steer tests (`test_real_agents.py`).
- **Live delivery: a prompt into a live session hage does not drive** (#360, #387): find the
  agent's own channel into its running process (a terminal or Herdr pane, or a foreign session),
  if it has one. hage uses it only when the process says, at that moment, that no turn runs and
  the human's editor is empty; it checks and sends in one step in the process, never steers,
  and never types keys into a pane. omp and pi: hage's extension reads the daemon frame
  `session.prompt {text, requestId}` and answers `sent`, `busy` or `typing`; it names the
  frames it reads in its hello (`frames`), so an older file is `no-channel`. At `agent_end` of
  a turn it started, it sends `channel_turn_end {requestId}`. The channel must also:
  - answer a resend of a `requestId` it sent or queued with the same outcome, and not send
    again (core resends under the same id after a `no-answer`, its 2 s timeout);
  - free itself when a send starts no run (omp, pi: no `agent_start` within `START_MS` while
    idle: end the turn);
  - name the turn that still runs in its hello (`channelTurn`), so core recovers it after a
    daemon restart;
  - report a queued text that never starts (`channel_queue_drop {requestIds}`).
  Core takes these events only from the connection that holds the session
  (`live_channel.Channels`), and sends the frame on that connection
  (`Daemon._prompt_through_channel`): an agent whose hook or extension holds one connection per
  session needs nothing per agent in core.
  A channel that can only queue, with no idle or draft check in the agent (claude's socket,
  ADR 0003; codex's queue command), sets `queue_only_channel = True` and gives
  `async queue_prompt(agent_session_id, text, hage_home, *, pid, receipt)`: it puts the text
  into the live process's queue and returns why not, or `None` (`Daemon._prompt_queue_only`).
  `receipt(status)` reports later what the agent did with the text (claude: each status of its
  socket; core keeps the request for `held` and `delivered`, `QUEUE_KEPT`). A member it does not
  use takes `**_` (codex). Then give either `channel_record(record) -> bool` (claude: the record
  is a message this daemon sent) or `channel_match_prompt = True` (codex: match each queued
  request to the indexed turn's prompt key). What the adapter holds open for the channel (a
  listener) it ends in `async close()`, which the daemon awaits at its stop (claude). Add the
  channel's dependency and feature to `checks()` and consult that diagnosis when sending. Fill
  the "Live delivery" row of the support matrix, with the version and the date.
  Set `queue_prompt_is_human = True` only when the agent shows a `queue_prompt` text as the
  human's own (codex's queue): then a prompt that counts as the human's (`origin` on
  `hage.sessions.prompt`, #491) goes there whatever `queue` is. Default `False` (claude: its
  socket shows another session's message, so such a prompt is `no-channel`). Fill the
  "Human prompt into a live session" row. The Assistant's **Send** (#500) uses this path and
  nothing per agent: a `no-channel` gives the human Copy and focus. A channel's turn is read
  from the transcript; core tells its `turn.started` and `turn.ended` with the request's starter
  (source `extension`, `sender`, `hop`, `origin`) from its turn-origin record, so nothing per
  agent there either. Add the agent to the real-agent prepared-reply tests.
  **Queue behind a turn** (#389): find whether the channel has a native follow-up queue that
  the human can see, edit and clear (omp, pi: `deliverAs: "followUp"`). If yes, with
  `queue: true` in the frame and a turn running, queue the text and answer `queued`; when
  the queued text starts its turn, send `channel_turn_start {requestId}` (omp and pi: the
  user `message_start` with that text). If not, answer `busy` as before. Fill the
  "Queue behind a turn" row of the matrix. A native queue that hage can reach only through a
  surface the map rules out (codex: the experimental `thread/queue/add`, through the shared
  daemon while one runs, #390) is no channel.
- **A hook or extension that speaks during `session/new`** (#158): measure whether the agent's
  hook or extension sends its first event (omp: `session_start`) before the ACP reply gives hage
  the session id. If it does, hage must not adopt that session as foreign: the daemon waits for
  its own binding while a creation is in flight (`_until_bound`). Check it with a real agent:
  after `session.new`, exactly one row has the agent's session id
  (`test_omp_steers_a_running_turn_through_hages_extension` does this for omp).
- If the agent has a control binary, read its path from `HAGE_<AGENT>` with the binary name as the
  default, and add a `probe()` that says what to set when it is missing (`HAGE_CLAUDE_ACP`,
  `HAGE_OMP`). Raise `OperationUnavailable(not_found(CREATE, check, command))`, so the error
  names the package.
- **An agent with no ACP of its own** (pi, #155): drive it through a third-party ACP adapter,
  pinned, and check the agent's version in `probe()` (pi-acp needs pi ≥ 0.81). Measure what
  the adapter adds to the stream and drop it in an update filter (pi-acp: startup notes and
  queue notes as `agent_message_chunk`, `PiUpdates`). Measure whether a failed turn comes back
  as a failure; if not, read it from the transcript (pi-acp: `end_turn`, `turn_error`). If the
  agent has no gate, a hage extension can be one: pass it per spawn (pi: `-e`, through a
  `PI_ACP_PI_COMMAND` script, since pi-acp passes no extra argv), never install it globally.
  If the ask names another id than the call (pi-acp: `pi-ui-<id>`), rename it to the real
  call in the client's `annotate` hook (`name_the_call`).
- Add `checks()` to the adapter. It returns the agent's **checks** and **features** for `hage
  doctor`, and `register` passes them to `hage.doctor.declare(checks, features)`, which keeps
  their ids. Build them with the doctor helpers of `hage.agent_api` (`Check`, `Feature`, `Fix`,
  `needs`). Checks: the control binary (`binary`, with the override variable and the current
  install command in its `Fix`), the hook or extension (`hook`), the session folder
  (`folder`), and any other file the agent reads. An agent that hage runs in folders of its own
  needs a sign-in there: check it with no process, and give the exact command in a `warn:` reason
  (opencode: `opencode-login` reads the `credential` table of hage's store, #1013). An agent whose hook is an extension file also
  gets `extension_loaded` (#685): its processes that started before that file last changed, by
  pid, with the fix to restart them. Features, in group `<agent>`: create and
  resume (`required`; keep it as module-level `CREATE` for the create error), then each optional
  one (asks, liveness, titles, discovery) with what the user loses without it. Name a lowest
  version in the requirement when one is needed (pi ≥ 0.81). Use a core check (`python3`) by its
  id; do not declare it again. The fix is the one place for the install text. `hage.doctor.declare`
  is the one route; the base `checks()` returns nothing.
  **Guarded by
  `preflight_problems`**: an agent with `create` and no required feature in its group fails, and
  so does a requirement on a check nobody declares.
- **Presence** (#672): set `presence` on the adapter (`Presence(checks, data)` from `hage.agent_api`).
  `checks` are the ids of the agent's own binary checks (any one found means installed: claude
  `claude` and `claude-agent-acp`); `data` gives the files or folders only the agent writes (a
  sessions folder, its store), read from the adapter's own root attributes so an override such as
  `CODEX_HOME` or `CURSOR_DATA_DIR` still applies. An agent with every binary missing and no data
  is "not installed": `hage doctor` prints one line for it and `hage setup` leaves it alone. Never
  name a folder that hage's own hook install creates. **Guarded by `presence_problems`**: an
  adapter with no `presence`, or one that names a check nobody declares, fails.
- **Automatic fix** (#672): when hage can do a check's fix, pass `auto=` to its `Fix`:
  `hook_fix("<agent>")` for hage's hook and skill (it runs `install_hook` on the adapter's hook
  part), `npm_fix(key, spec)` for an ACP adapter that npm installs (Node.js is a step before it).
  `hage setup` runs each key once; a doctor row then says `hage setup`. Every agent whose checks
  use `hook`, `channel`, `terminal_standing` or `agent_skill` has the hook fix; claude and pi have
  the npm fix; the other fixes stay text. A fix
  that changes the system outside hage's folders is `outside=True` (`npm_fix` sets it): `hage
  setup` asks before it runs one.
- **Agent-started turns** (optional, #231): if the agent can start a turn by itself (after a
  background subagent ends) and ACP does not show it, add `own_turns()`, a reader that takes
  one transcript record at a time and gives the updates to publish (`turn_started` with
  `from: "agent"`, what the agent says, `turn_ended`), and `transcript_for(agent_session_id)`.
  The daemon follows the transcript from when it holds the agent (`tail.py`, which survives a
  writer that rewrites the whole file). Measure what a prompt and a
  cancel do during such a turn: omp fails the one and ignores the other, so hage queues a Send
  (`duringTurn: queue`, unless it can steer) and refuses Interrupt (`ownTurn` on the row).
- **Turns hage did not prompt over ACP** (optional, #300): if ACP streams a turn that hage did
  not prompt (a scheduled prompt's, or one after a background task), add
  `unprompted_turn_end(update, prompted=...)`: the stop reason when this update ends such a
  turn, else `None`; `prompted` is true while a prompt of hage's is in flight (API level 146;
  below it the host calls the hook with the update only).
  Add `scheduled_prompt(record)` too: the prompt text when this transcript record is a scheduled
  prompt, else `None`; and `transcript_for(agent_session_id)` if a new session's row may not
  have its transcript path yet. Before the turn's first text, thought, tool call or plan, the
  daemon reads the transcript records written since it last looked (`tail.py`): with a new
  scheduled prompt it writes `turn_started {from: "scheduled", prompt}` with `transcriptSize` at
  that record, else `{from: "agent"}` with no prompt. It writes `turn_ended` at the update
  `unprompted_turn_end` names, `stopReason: "cancelled"` at an Interrupt, and
  `outcome: "unknown"` when a `usage_update` comes with a newer scheduled prompt in the
  transcript (the old turn missed its end). The turn counts for `turn` on the row and for the
  mid-turn rule of a Send (steer, else `send_during_turn`). Without the hook, such output stays
  outside any turn. The same update during a prompt hage sent marks that run's end: if the
  agent's bridge then holds the prompt open (claude-agent-acp while a background subagent runs,
  #923) and no text, thought, tool call or plan of the main agent comes, an `ifIdle` prompt (an
  agent message) counts the session as idle when it can steer, and steers into the open prompt.
  An update whose `_meta.hage` has `parentCall` (row "Subagents") is a subagent's, not a new
  run.
  Measure too whether the ACP adapter streams such a turn after a resume before any prompt:
  claude-agent-acp does not (#547), so the claude adapter starts its stream with a prompt that
  runs no model turn and hides the answer (row "Agent stream after a resume").
- **Steps the agent holds back between turns** (optional, #545): if the session reads steps
  from a second source on a timer because the live stream holds them back (agy's transcript),
  give the session `catch_up()`, a sync method that sends what that source has now. The daemon
  calls it before it marks a turn start, so a step from before the prompt is not shown inside
  the turn. Share one read offset with the timer.
- **Subagents** (optional, #217, #222, #223): if the agent starts subagents, add
  `subagents(transcript_path, agent_session_id) -> list[dict] | None`. `None` means no
  transcript can be found yet (a created session's path is bound only at the next sweep, so
  find it by the agent's id). Each dict: `id`, `toolUseId` (the call that started it), `type`,
  `description`, `background`, `state` (`running`, `done`, `failed`, `stopped`, or `ended`
  when the agent records no outcome), `lastStep` (newest tool call, else newest text, one line
  of `STEP_LENGTH`; the helpers are in `hage.agent_api`), `startedAt`, `endedAt`,
  `lastAt` (its newest record), `parentId` (the id of the subagent that started it, `None` when
  the session did) and `depth` (1 for the session's own, #253). The daemon turns a
  `running` one of a session that is not alive into `ended` at `lastAt`. `session.subagents`
  gives it to `hage subagents`, the web Activity tab and `hage acp-proxy` (which ends a
  background `Agent` card at a state other than `running`). Over ACP, give a view the facts it
  reads in `_meta.hage` of each update (`subagent`, `background`, `parentCall`: which call starts
  a subagent, which runs in the background, and which call is a subagent's own; the daemon reads
  `parentCall` too, for a held prompt, #923): claude's
  adapter makes them from `_meta.claudeCode` in `view_facts`, which wraps its `on_update`. claude
  (`extensions/claude/subagents.py`) reads `subagents/agent-*.meta.json`, `agent-*.jsonl` for the
  step, and the main transcript: a `<task-notification>` enqueue record ends a background one
  (by `<tool-use-id>`, or by `<task-id>` alone: later ends and a restart notice),
  the `Agent` call's `tool_result` a foreground one (`is_error` = failed, interrupt text =
  stopped). A restart notice ("didn't finish before the previous session ended") names only the
  session's own subagents, so any subagent with no record after it is stopped too. If an agent's
  subagents die with its process, end them at a restart in the same way. omp (`extensions/omp/subagents.py`, #220, #223) reads the `task` call's result,
  else (an inline call before its last subagent ends) the call's `arguments.tasks`; the
  `async-result` messages; and each child's own file for the `yield` (`aborted` = failed), the
  step (`intent`) and the times; one call can start several subagents, and the proxy ends its
  card when all of them ended. agy (`extensions/agy/subagents.py`, #223) reads the parent's
  `subagents/<child>.json`, the child's `conversation_summaries.db` row and transcript, and
  the parent's messages from the child. codex (`extensions/codex/subagents.py`, #394) reads the
  parent's `SubAgentActivity` items and `spawn_agent` calls, and each child's own rollout for
  its newest turn's end; a child's rollout starts with a copy of its parent's history, so only
  the records from `subagent_history_start_ordinal` on (and the items with the thread's own
  `thread_id`) count. pi has none. A reader folds the main transcript with
  `Folded` (it reads again only from where it stopped, and from the start after a
  shrink or a rewrite) and reads each subagent's own file through `by_stat`: `session.list
  {subagents: true}` (#225) calls the reader of every live session on each 2 s poll of a page that
  draws subagents in the tree.
  **A subagent's subagents** (#253, measured 2026-10-19): check where the agent writes them and
  how one names its parent. claude 2.1.285 writes every level into the same `subagents/`
  folder, with `parentAgentId` and `spawnDepth` in `meta.json`; a foreground one's
  `tool_result` is only in its parent's `agent-<parent>.jsonl`, so the reader reads that file
  too. omp 17.4.0 nests by folder: the children of `X.jsonl` are in `X/` (`Outer/Outer.Inner.jsonl`).
  agy 1.4.2 keeps each level as a sibling conversation; the parent's `subagents/<child>.json` and
  the db row (`parent_conversation_id`, `nesting_depth`) link it. codex 0.164.0 writes each level
  as a sibling rollout; the grandchild's `SubAgentActivity` is in the child's rollout (measured
  2026-10-30). When the reader gives one level per call (omp, agy, codex), `levels`
  walks the levels and sets `parentId`/`depth`.
  **A resumed subagent** (measured 2026-10-30): check if the agent can start an ended subagent
  again, and how the new end names it. claude 2.1.293: a `SendMessage` result with
  `toolUseResult.resumedAgentId` makes it `running`; its next notification has the
  `SendMessage` call's `<tool-use-id>` and the subagent's id as `<task-id>`, so the reader takes
  the newest notification or resume by `<task-id>`. Claude 2.1.293 can also write a
  conversation's records into the transcript again, with their old timestamps and without the
  queue operations (measured 2026-12-08), so the reader drops a resume older than the end it
  follows. codex 0.164.0: a subagent's state is that of its newest turn in its own rollout, so a
  new task from the parent runs it again. omp, agy: not measured.
- **Skill uses** (#446): add `skills(transcript_path, agent_session_id) -> list[dict] | None`,
  beside `subagents()`. `None`: no transcript yet. A skill use is one time the session loads a
  skill; each dict has `name` (the best full name, `plugin:skill`), `short`, `origin` (`human`:
  the person's slash command or `$name`; `model`; `scheduled`: a scheduled prompt fired it),
  `at`, `turn` (the agent's turn id, or None), `subagentId` and `subagentLabel` (None for the
  session's own use). Do these steps:
  1. Measure the person's use (a marked record), the model's use (a skill tool, or a read of
     the skill's root `SKILL.md`) and a scheduled use. Do not reuse the turn-source
     classifier (`_claude_source`, `_codex_source`: it never says `skill`), and do not read
     claude's `attributionSkill` (it labels a whole turn).
  2. Use `Uses` (`hage.agent_api`): `turn(key, typed)` at each turn start, `used(origin, name,
     path, at)` for a use the record states, `loaded(name, path, at)` for a model's load. It
     keeps the rules of #448: one use of a skill per turn; a `/name` or `$name` that the person
     typed and the model then loaded is one `human` use; the full name comes from the path
     (`named`: `…/plugins/cache/<market>/<plugin>/<version>/skills/**/<skill>` is
     `<plugin>:<skill>`). Only a skill's root `SKILL.md` is a load (`is_skill_file`; omp
     `skill://<name>` with no further path). Skills and plugin or custom commands count; an
     agent's built-in commands and hage's own prompts do not.
  3. Read the subagents' files too, at every level: `with_subagents` names each use by its
     subagent (concern 11). A subagent's file that starts with a copy of its parent's history
     (codex) must not be read again; a child stored as a session lists none.
  4. Fold the file with `Folded` (in memory, again only when the file changed) and add fixture
     tests built from the measured shapes. A reader of an agent with no skills is not added;
     `WITHOUT["skills"]` in `app/tests/test_agent_guards.py` names the agent and why.
  The measured facts are in the matrix row "Skill uses".
- **Branch** (#575): add `branch(transcript_path, agent_session_id) -> str | None` if the agent
  records the session's branch: the newest one the transcript records (`newest_records` in
  `hage.agent_api` reads the tail, newest first). A detached HEAD, no record, or no transcript is
  `None`. The daemon calls it again only when the transcript changed (stat key), and puts it on
  each `session.list` row as `branch` (the card footer). An agent with none: `WITHOUT["branch"]`
  in `app/tests/test_agent_guards.py` says why. The measured facts are in the matrix row
  "Branch".
- **Plan progress** (#573): if the agent keeps a plan or todo list, add
  `plan(transcript_path, agent_session_id) -> dict | None`, beside `skills()`. Read only the
  root session's own record (a subagent's plan is not the session's progress; a child stored as
  a session gives None). Collect the newest list as `(text, status)` pairs and return
  `plan_progress(items, at)` (`hage.agent_api`); `at` is when the plan last changed. It gives
  `{done, total, current, items, at}` and None for an empty plan, so a view never shows "0/0".
  Statuses: `completed` (or `done`), `in_progress`, `blocked`, others are `pending`;
  `abandoned`, `deleted` and `cancelled` leave the plan. A snapshot tool takes the newest call;
  an incremental one (claude `TaskCreate`/`TaskUpdate`) is replayed; a failed call changes
  nothing. A Markdown checklist file uses `checklist(text)`. Fold a transcript with `Folded`
  and add fixture tests from the measured shapes. An agent with no plan tool gets no reader;
  `WITHOUT["plan"]` in `app/tests/test_agent_guards.py` names it and why. The daemon adds
  `stale` (the newest turn started after `at`). The measured facts are in the matrix row
  "Plan progress".
- **Agent schedules** (#716, optional): if the agent keeps a schedule of its own (a cron, a
  wakeup, a timer) that fires while the agent is idle, add
  `schedules(transcript_path, agent_session_id, cwd) -> list[dict] | None`, beside `skills()`.
  `None`: no transcript yet. Each dict: `id`, `source` (`session-cron`, `durable-cron`,
  `wakeup`, `agy-timer`, `agy-cron`, `opencode-automation`), `cron` (the 5-field text, or None), `prompt`, `recurring`,
  `createdAt`, `nextFireAt` (the agent's own value, epoch seconds, or None), `endState` (`done`,
  `cancelled`, `stopped` or None) with `endedAt`, `fires` (epoch seconds, the newest 50) and
  `createdBySessionId` (a durable one, and every opencode automation) and `expiresAt` (only a reader that knows the agent's own expiry, opencode's `expires_at`; core uses it as given, else a recurring `COMES_BACK` row expires a week after `createdAt`). A schedule the agent keeps in its store, not in its process, is added to `COMES_BACK` in `hage/agent_schedules.py` with a resume note. An agent may add its own facts for its cancel prompt:
  agy's `isDaemon` (the call's `IsDaemon` is true). Each fire's `turnId` is the agent's record the turn
  started from; the normalizer stamps that record id on the turn's start as `_meta.recordId`, and a
  fire links to the stored turn with it (`hageTurnId`, #736). claude: the user record's `uuid`;
  agy has none: its fires are follow-up messages that start no turn, so they link to none.
  A store-backed agent's self-started *scheduled* turn (one with `journal_position`, whose stream
  is no turn) is told by the turn scan, not by a stream: the daemon tells a `scheduled` turn of a driven
  session from `_transcript_turn` (#1111). Such a turn's permission ask comes on no control channel
  either: opencode's comes through hage's plugin in the driven server (#1183). Its `next_turn_offset` must be the offset the scan
  gives the next prompt's record (opencode: after the leading `model-switched` and
  `agent-switched` messages), or the first prompt's turn id names the wrong stored turn. The daemon computes the state (active, asleep,
  ended) and the next fire at each read (`hage/agent_schedules.py`), so the reader gives facts
  only. `cwd` finds a durable schedule kept in the folder. A schedule that does not come back on
  resume (not `session-cron` or `durable-cron`) and is older than the agent's current process is
  ended: if the agent keeps its schedules in its process, set the driven session's
  `process_started_at` (an `AgentSession` member, None in `SpawnedProcess`; epoch seconds, set at
  each spawn, a restart's too; agy's `AgySession`, #798; claude's `ClaudeSession`, for its wakeups, #873). Else `PROCESS_START` in
  `app/tests/test_agent_guards.py` names the agent and why it needs none. For a process hage does not drive, the sweep gives the start (`ProcessHandle.started_at`,
  from `ps` `etime`). Do these steps:
  1. Measure where the agent keeps the schedule (its transcript, a file, process memory) and
     whether it comes back on resume.
  2. Read only a structured record: a tool call by its name, its result by its `tool_use_id`.
     A cron written as text in a prompt or a tool result is not a schedule.
  3. Fold the transcript with `Folded` and add fixture tests from the measured shapes. A file
     outside the transcript is read at most every 30 s, as claude's durable file.
  An agent with no schedule to read gets no reader; `WITHOUT["schedules"]` in
  `app/tests/test_agent_guards.py` names it and why. The measured facts are in the matrix row
  "Agent schedules".
- **Cancel an agent schedule** (#767, optional, needs the reader above): if the agent has a tool
  that cancels one of its schedules, add `cancel_schedule_prompt(schedule) -> str | None` to the
  adapter. It takes a row of `schedules` and returns the prompt that makes the agent call that tool
  for that one schedule, or None where the cancel is not offered (also where the agent keeps the
  session busy while that schedule waits, as agy does for a timer). `session.list {schedules:
  true}` marks a row `cancellable` from it, and the Schedules page shows the button only on such a
  row. hage sends the prompt as a turn
  to a session it drives, live and idle, and never to a terminal-live one; the row shows
  "cancel asked" until the turn ends, and the schedule ends when the reader sees the cancel. Measure
  the cancel live before you offer it. The matrix row "Ask to cancel an agent schedule" holds the
  facts; an agent with no such tool has no method.
- **Background jobs** (optional, #369, #371): if the agent can run a shell command on after its
  tool call returned (the model asks, or the agent's wait limit moves it), add
  `background_jobs(transcript_path, agent_session_id) -> list[dict] | None`, beside
  `subagents()`. `None`: no transcript yet. Each dict: `id` (the agent's handle), `toolUseId`,
  `label` (the call's description, else the command, through `one_line`),
  `command`, `how` (`asked` | `moved`), `state` (`running`, `done`, `failed`, `stopped`; the
  daemon turns `running` into `ended` when the session is not alive), `exitCode`, `output` (the
  file the output goes to), `startedAt`, `endedAt`, `subagentId` and `subagentLabel` (None for
  the session's own job). Measure every end status the agent writes and map it to a state.
  **A job that a subagent starts** (#410) is the session's job, as a subagent's own subagent is
  (concern 11). Do these steps:
  1. Measure where the agent writes such a job, and where it writes its end.
  2. Measure if the agent stops a subagent's running job when the subagent ends.
  3. In `background_jobs()`, also read each subagent's own file with the same reader, at every
     level. `levels` walks the levels, and `subagent_jobs` names
     each row by its subagent (`subagentId`, `subagentLabel`).
  4. A subagent's file must not also become a session (concern 11). If an old row of such a
     file exists, its `background_jobs()` gives no jobs, because the parent lists them.

  The measured facts (2026-10-31):
  - claude 2.1.285 writes the job and its end in `subagents/agent-<id>.jsonl`. It also writes
    the end notification in the main transcript. All 3 jobs that we found had the end in both
    files. So the reader also reads the ends in the main transcript.
  - claude 2.1.293 can write the subagent's Bash result with no `toolUseResult`. Then the
    result text names the job.
  - claude stops a subagent's job at the subagent's final response, and writes no end. The
    reader gives `stopped` with a `note`.
  - codex 0.166.0 writes the job in the child's rollout. That rollout starts with a copy of the
    parent's history. A job that starts before `subagent_history_start_ordinal` is the
    parent's job, and the reader does not read it again.
  - omp 17.4.0 writes the job in `<stem>/<name>.jsonl`.
  - agy 1.4.12 writes the job in the child conversation, and its end in the child's
    `messages/`.

  Keep a background subagent out of the list (and a job out of
  `subagents()`): tell them apart by the id the starting call gave. `session.backgroundJobs`
  gives it to `hage jobs`, the built-in `background-jobs` panel section and that extension's
  row field `ext.background-jobs.running` (the running jobs, so a node and the Assistant show
  a job after its turn ended, #585): a new reader needs nothing more. claude
  (`extensions/claude/jobs.py`, 2.1.285 and 2.1.293, measured 2026-10-30): a Bash `tool_result`
  record with `toolUseResult.backgroundTaskId` starts a job; `run_in_background` = asked, else
  moved (`timedOutAfterMs`: past the call's timeout, 120 s by default; or
  `backgroundedToDeliverMessage`: moved so a message can reach the model). The end is a
  `<task-notification>` with that `<task-id>`, in a `queue-operation`, a `user` message or a
  `queued_command` attachment: `completed` = done (`exit code N` in `<summary>`, 518 of 518 measured; no code when it is
  missing, as agy), `failed` =
  failed with its code, `killed` = stopped (at the 30 min limit of a moved command, or by the
  person). A `TaskStop` (older: `KillShell`) on the id writes no notification, only its own
  result: stopped. A `Monitor` call is a job of kind `monitor` (2.1.293 and 2.1.311, 736 calls,
  measured 2026-12-13): `toolUseResult.taskId`, or in a subagent's file with no `toolUseResult`
  the text "Monitor started (task <id>, …"; always asked. Each event is a `<task-notification>`
  with an `<event>` and no `<status>`, which is no end; the end is a `<status>` (`completed`:
  "stream ended" or "(exit N)"; `failed`: "script failed (exit N)"), the `<event>` "[Monitor
  expired after …]" with no status (stopped), or a `TaskStop`. An agent's event watch is a job:
  an event with no status must not end it.
  Also give `kind` (`bash`, `monitor` for a claude event watch, or `process` for a named process the agent supervises, omp's
  `hub op:"start"`), and for a process whose state is read from its own record (it can outlive
  the session) `outlivesSession: true`, so the daemon does not turn it into `ended`; `note` says
  why a state is a guess. Build each row with `job_row`. A reader of an agent
  with no background jobs is not added; `WITHOUT` in `app/tests/test_agent_guards.py` names
  the agent and why, and the guard fails an agent that is in neither. omp
  (`extensions/omp/jobs.py`, #373): see the matrix row. **When the start record does not name the
  command** (codex 0.164.0 code mode, #395: a script's results are JSON chunks with no call id),
  pair a result with its call only when the pairing is certain, else give the job with no
  command and take the command from the end record. **Measure what the agent writes when it
  kills a job at its own exit or stop** (codex: exit code -1 = stopped; omp: no end, so
  ended): a job that the agent ends must not show as `ended` or `failed`.
- **Slash commands** (optional): an ACP agent's `available_commands_update` is the `/` list a
  view (Toad) shows. claude-agent-acp sends it once at session setup, before the journal starts,
  and again only when it changes, so `LiveSession.commands` keeps the latest and `session.watch`
  replays it. An agent with no ACP sends none unless its adapter builds the update, as agy's
  does from `agy -p /skills` at each spawn.
- **Tool card text** (optional): Toad opens a tool card only when the update has `content`.
  claude-agent-acp and omp send it; agy and codex send only `rawInput` and `rawOutput`, and
  `hage acp-proxy` (`_raw_content`) shows those as text. A driver that sends `content` keeps it.
- **Creates the agent refuses before it starts** (optional): `async check_create(config)` raises `OperationUnavailable`. The daemon calls it after `probe()` and before the session row exists, so a refused create leaves no row (cursor: a model its list does not name, #813).
- **Prompts the agent's control path cannot take** (optional): `refuse_prompt(text) -> str | None`
  on the adapter. The daemon calls it on `session.prompt` and on a spawn's first prompt (not in
  a pane), before any resume or turn, and refuses with the reason. agy: its own CLI commands
  (`CLI_COMMANDS`, measured) end `agy -p` stream-json, so hage does not send them (#229).
- **Sessions hage cannot resume** (optional): `refuse_resume(agent_session_id, transcript_path,
  origin) -> str | None` on the adapter, for an agent whose sessions hage resumes but not every
  one. The daemon asks it for a row's `resumable` and before a resume, a take-over or a prompt to
  a session it does not drive, and refuses with the reason. It runs on the daemon's loop: decide
  from the row's path or a cache, never open a store. opencode: a session of the user's store,
  which hage's OpenCode folders cannot see (#1013).
- **Title outside the transcript** (optional): if the agent keeps its own title in another file,
  add `reported_title(agent_session_id) -> str | None` (agy). The fleet row uses it only when the
  transcript has no `session_info_update` title. It is read on every fleet poll, so cache it on
  the source's stat. Read the agent's private storage read-only; on a format change return
  `None` and log one line per daemon run, never raise. Where the agent keeps it in two places,
  measure which has every title: codex's `session_index.jsonl` lacked 5 of 24 named threads
  that `state_5.sqlite` had, so the index comes first and the database fills the rest
  (`extensions/codex/titles.py`), each with its own doctor check.
- **Processes the agent starts** (cursor, #878, #888; opencode, #1013; concern 43): an agent process that starts a worker or a
  language server, which outlives it, is ended at the session's stop by PID and start time, not
  by name, and never when another session of the agent still uses it. A worker is recorded while
  its process lives (`processes.json`), so the daemon's sweep ends it after the process dies
  without a stop. Build on the process helpers of `hage.agent_api` (`adapters/processes.py`:
  `ProcessKey`, `Proc`, `process_table` (None when `ps` failed), `descendants_of`, `end_processes`, `still_running`,
  `read_process_record`, `write_process_record`), never on a `ps` reader of your own. cursor keeps
  its worker rules in `extensions/cursor/processes.py` (`Tree` and `Reaper`); opencode records the
  whole tree of each `opencode acp`, since no two share a process (`extensions/opencode/tree.py`,
  `Records` and `Tree`). Declare an `<agent>-process-cleanup` feature that needs `ps`. Check the
  agent's process tree with `ps` first (step 1).

### 3. Read its transcripts

Give the adapter a `FileSource` (`hage.agent_api`) as its `files` property: the sessions
root, the directory depth, an **identity** function and a **normalizer**. Put the identity, the
normalizer and the handoff reader in `transcripts.py` (`claude_identity`, `claude_updates`,
`claude_records` in `extensions/claude/transcripts.py`). An agent of the omp/pi format uses the
shared `omp_identity`, `omp_updates` and `pi_family_records` instead. `FileSource`
enumerates the file names that match its `pattern` (default `*.jsonl`). Set a narrower pattern if
the agent keeps other `.jsonl` files near its transcript (agy: `transcript.jsonl`, beside
`transcript_full.jsonl` and an agent-written `scratch/`).

Expose `inventory_sessions() -> Iterable[Discovered]` separately from the normal
`enumerate_sessions(since)` sweep (#330). Route it to `files.inventory()`: all dates, no
2,000-candidate cap, the same depth/pattern/subagent exclusions, no adoption. Inventory
activity is the newest transcript/companion **stat**, not a conversation timestamp or prose.
Leave the normal sweep's cutoff, cap and activity reader unchanged. The optional base
implementation returns no candidates for an agent without disk inventory.
If the normal companion reader folds conversation bodies (codex), supply a header/path-only
reader to `files.inventory(companions=...)` instead. Codex indexes
`session_meta.source.subagent.thread_spawn.parent_thread_id` once per inventory, then stats
each descendant rollout; it does not parse the parent's conversation to find children.

`inventory_label(found) -> {agentTitle: str | None, firstPrompt: str | None}` delegates to
`files.inventory_label(found, self.reported_title)`. The shared implementation reads strict
normalized head and tail windows (64 KiB each), without activity or companion readers. A
record crossing the byte budget is not parsed. It prefers the latest `session_info_update`
title, then `reported_title`, and only with neither returns the head's first prompt. Each label is at
most 1,000 characters. Keep harness/follow-up/subagent/scheduled text out of the prompt
fallback; preserve slash-command names and arguments. No model inference, whole-transcript
read, adoption or first-prompt retention. The title readers and normalizers already supply
each agent's format facts. Cover uncapped old sessions, child exclusion, title precedence
and the bounded fallback through the adapter methods (`tests/test_inventory.py`).

`depth` is the **exact** number of directories between the root and a session file (claude, omp,
pi: 1; agy: 3). Files at any other depth are not sessions, in the sweep and in `owns()`, which
`recognize_process` uses for held files. Check where the agent writes its subagents' transcripts:
omp writes them one level below the parent, each with its own session header, and the parent
process holds them open; they must never become sessions (#194). A subagent at the session depth
needs `FileSource.subagent`, a check on the path, used in the sweep, inventory and `owns()`: agy keeps each
subagent as a conversation of its own (`brain/<child>/`), known by its `conversation_summaries.db`
row's `parent_conversation_id` (~12 s late) or, on agy 1.4.0, by a step 0 that is the parent's
`[Message] … sender=<parent>` (#232). It holds no presence lock, so the process route never binds it.
**Check: does the parent transcript stop while a subagent works?** Run a subagent for a minute
and compare the parent's newest record with the subagent's. If the parent stops (claude, omp, codex), give
`FileSource.companions` the subagents' transcripts: the session's last activity time
(`FileSource.wrote`: the sweep, `recognize_process` and every read) is the newest of all of them.
Else the fleet shows a working session as idle. Fill the Part 2 row "Activity while a subagent
works"; `companion_problems` in `test_agent_guards.py` fails an agent with a `subagents` reader
and no companions, unless `NO_COMPANIONS` says why.

**A handoff reader** (#176): set `records_reader` on the adapter (claude `claude_records`, agy
`agy_records`, codex `codex_records`, pi and omp `pi_family_records`; build it on the handoff
record helpers of `hage.agent_api`); the built-in `handoff` extension
reads it through `hage.agents.get`. It reads the agent's own records from
`hage.transcripts.records` (so the adapter needs `read_records`, which a `FileSource` gives) and
yields the neutral items of the active branch (`user`, `assistant`, `calls`, `result`,
`summary`; the pi family also `id` and `kept-from`). It keeps tool result text, leaves out
thinking, and leaves out a user message whose `said` (from the adapter's normalizer) is
harness text; a summary that is a stub counts as none (omp "Remote compaction").
**Guarded by `handoff_problems`**: a registered agent with no reader, or one that finds no user
and assistant text in its fixture, fails.

**Guarded by `fixture_problems`**: hand-write a small transcript in the measured format at
`app/tests/fixtures/<agent>/transcript.jsonl`, or deeper when the identity comes from the path:
mirror the agent's layout below `fixtures/<agent>/` (agy). Do not use a copy of a real one: it holds real prompts
and paths). The guard runs the adapter's normalizer on it and checks the contract below: the
identity finds an id, every tool call ends, every update except a title has a timestamp,
`_gist` does not show raw JSON, the first user message does not start with a harness tag, every
user message has a provenance, there is a `turn_end`, and every `_meta.offset` is a record's
start byte. Every turn update carries `_meta.offset`: `TurnScan` drops one without it. For the message feed (#323) it also checks that every tool call has an `effect`
from `EFFECTS` (not all `other`) and every result has `rawOutput` text. A
registered agent with no fixture fails.

An agent that keeps every session in one store file (opencode, #1010) has no transcript to
mirror. Its fixture is the SQL of a store, `app/tests/fixtures/<agent>/home/<path of the store
below the home>.sql`, with no real prompt, path or id. The guard builds it at the same path with
`.db` under a scratch HOME (`OPENCODE_DB` and `XDG_DATA_HOME` are cleared), lists it with a fresh
adapter, and reads each listed session at `read_path_for` with the real `TurnScan`. It checks the
same contract with three changes: the identity comes from `Discovered`, the offsets only increase
(they are no bytes), and a call in a turn that has not ended may be running, so the fixture needs
one. `handoff_problems` reads the same sessions with `read_records`. A reader that finds no turn
fails (`store_breaks`).

**What the message feed needs from the normalizer** (#323; codex needs it too):
- **`effect`** on each `tool_call`: map the agent's own tool names to `write`, `read`, `run`,
  `fetch`, `search` or `other` (a `_<AGENT>_EFFECTS` dict in `transcripts.py`, through
  `effect_of`). A `write` also gives `paths`: the input keys that name the files it wrote, as the
  agent wrote them (the feed makes them absolute with the message's cwd, and reads `file://`),
  and `write`: `whole` when the tool makes the whole file (`whole`), `part` when it edits
  one (`part`). The artifacts finder takes no file from a tool call: it uses a write's
  `paths` only as evidence (where a named file is, and "the session wrote it" for the Jev
  judgment), so it knows no tool name. A tool that names its files inside one input text
  (omp 17's `edit` patch) gives a parser as `part(key, more)`.
- **The shell command line** in a `run` call's `rawInput`, for the same evidence (its `cd`s and
  its `>`, `>>` and `tee` targets): the finder and `hage acp-proxy` read the adapter's
  `command_keys` and `cwd_keys` (default `command` and `cwd`: claude `Bash`, omp and pi `bash`;
  agy `CommandLine` and `Cwd`; codex `cmd` and `workdir`). An agent with other keys sets them,
  with a test.
- **`rawOutput`** on each `tool_call_update` that ends a call: the result's text, through
  `raw_output_of`, which cuts it at 64 KB and sets `rawOutputTruncated`. Do not follow a pointer to
  a file (claude's `persistedOutputPath`).
- **Paths in agent text**: the finder reads absolute paths, `~/` and `file://` URIs, relative
  paths and file names (through `extension_api.local_path`, as the feed does for `paths`);
  another form of path needs a test in `tests/test_artifacts_finder.py`.
- **`provenance` on user text**: the url finder keeps a link in user text without Jev unless its
  provenance is in `NOT_HUMAN_PROVENANCE` of `extensions/artifacts/daemon.py` (`injected`,
  `follow-up`, `subagent`, `scheduled`). So a `skill` chunk must hold only the command as the human typed it
  (omp's `skill-prompt` gives `/name args`, not the expanded body), and a skill body or a
  subagent's text must not be `human` or `skill`.
- **`cwd`** in `_meta` when a record carries its own (claude, through its `_cwd`; it follows `cd`;
  codex: a call's `workdir`). A cwd per turn (codex `turn_context`) cannot reach the turn's
  other records: the normalizer sees one record (gap). With none, the feed uses the session's
  cwd, which the identity gives (the head, or agy's workspace). Put each record kind the agent writes in the fixture,
or the guard cannot see the break.

- **Identity** returns the agent session id and the cwd from the file's head. Never rebuild them
  from the directory slug: the slug is lossy for every agent. If the records carry no id or cwd
  (agy), say where they come from: agy's id is the `brain/<id>` directory, which agy names
  itself, and its cwd is in `history.jsonl`, else the first `workspace_uris` entry of
  `conversation_summaries.db`. When no source has the cwd, return `None`: hage shows it as unknown
  (`""`), not as the transcript's directory. A later sweep fills an empty cwd (and files the
  session by rule), but never changes one that is set.
- **The normalizer** maps one native record to ACP `session/update` dicts. Other code depends on
  this contract:
  - Every tool start is a `tool_call` with a `toolCallId`. Every end is a `tool_call_update` with
    the same id and a `status` of `completed` or `failed`. If the ends do not match, `in_flight()`
    reports a finished session as running. If the agent writes no call id (agy), make one that
    the start and the end both give, and measure the pairing rule on many transcripts.
  - A tool the agent moves to the background (agy `RUNNING`) ends the call for hage: the turn
    goes on without it.
  - The record's ISO `timestamp` becomes `_meta.timestamp` (`_stamped`, in the shared reader). If there is no timestamp,
    `last_wrote()` falls back to the file mtime, which agents move without a conversation. A
    title needs none: claude's `ai-title` record has no timestamp (measured 2026-10-07).
    `_stamped` reads only a `timestamp` key. If the agent uses another key (agy `created_at`),
    the normalizer sets `_meta.timestamp` itself.
  - The reader, not the normalizer, adds `_meta.offset`: the record's start byte in the file,
    the evidence an Activity history entry points back to. If the normalizer sets `_meta` itself
    (agy), the reader adds to it. A watch also uses it: it replays the transcript up to the byte
    where the session's journal began, and an update without an offset is replayed in full.
    **The turn scan skips an update with no offset** (`TurnScan._one`, `turns.py`). With no
    offsets the agent has no turns, so it has no Request, no ≈ Session ask (card G's "User"), no
    trail, no turn-end loose ends ("Next"), no `turn.started` or `turn.ended`, and `hage activity`
    says "no turns". This applies to every source that `read_session` reads. When a source has no
    byte offsets (a store), give each update a stable position that increases: cursor gives each
    update its turn's base plus its place in the turn (`store.py`, `_placed`; #854). "No turn scan
    uses it" is never a small gap.
  - Every `user_message_chunk` carries `provenance`, one of `PROVENANCE` (`hage.agent_api`)
    (`human`, `steering`, `skill`, `scheduled`, `follow-up`, `subagent`, `compaction`,
    `injected`, `unknown`): who wrote it. Measure the agent's marks first (Part 2, "Human-written
    marker" and "Steering marker"). Text the human did not write is never agent text: omp's
    `developer` role once was. If the agent marks nothing, use `unknown` (pi). A rule that
    needs an earlier record cannot be in the normalizer, which sees one record: look for a field
    on the record itself (claude's `queuePriority` for a `/loop` wakeup), or leave the rule to the
    turn scan (position-only steering).
  - If the agent has no steering mark, set `steers_by_position = True` on the adapter: the turn
    scan then joins a starting message that comes right after a tool result, before the turn's
    end, to the open turn (pi, agy, codex). An agent that marks steering keeps the default.
  - The agent's end-of-turn record becomes `turn_end` with a `reason` from `TURN_END_REASONS`:
    `completed`, `interrupted`, `error`, or `inferred` when the agent writes no marker (agy). The
    turn scan sets the other two. Put it after the record's other updates. Pass the agent's own
    stop value as the second argument (`turn_end_update("completed", "end_turn")`): it is
    `turn.ended`'s `stopReason` (#256). The turn scan keeps the text after the last tool call
    as the turn's `finalText`. A turn the ACP view ends in error with no end record in the file is
    closed at the ACP end (#894); a turn that ended normally waits for its record.
  - A title the agent gives itself becomes `session_info_update` with `title`.
  - A clean or crashed exit, if the agent records one, becomes `session_exit` (omp only today).
  - A compaction becomes `compaction` (`compaction_update`), with the agent's summary, if there is
    one, as `content` text. Never let the summary become a `user_message_chunk`: claude files it
    as a `type: user` record, and it then shows as the human's first words and steers the
    Subject. Measure the agent's compaction record (Part 2, "Compaction") and add one to its
    fixture. Manual (measured 2026-10-07): no guard can tell a summary from a human message.
  - Set `compaction_markers` on the agent's `FileSource`: bytes that every record of a
    compaction holds as the agent writes it (no spaces, if the agent writes none). Give
    `latest_compaction(path)` as `self.files.latest_compaction(path)`. A replay from the
    latest compaction then searches for it from the end of the file and reads only from there
    (#653). The search normalizes each found line, so a marker inside a tool result does not count.
    A line that holds a compaction and other updates is passed over: the search goes on before it.
    Without the member, the replay reads the whole file. Check the result against the forward scan
    on real compacted transcripts, and add the agent to `app/tests/test_compaction_seek.py`.
  - An agent that reads a store (not bytes) gives `journal_position(path)`: the next turn's
    offset in the store that `read_session` reads for `path`, or `None` for the file's size. The
    journal stores it as a turn's `transcriptSize`, and a replay cuts at it (#868). A store's
    offsets are not bytes, so the replay's byte budget does not apply to them. A refused turn after
    a stored turn is placed by this size in `session.read` and `session.activity` (#890); without it,
    it goes first. The daemon calls it
    off the loop, at each turn boundary and before a journal begins (`Daemon._fresh_size`, #869),
    so it must not depend on loop state. An errored turn is open, not refused, while its store is
    awaited: up to the ACP end's deadline, also while a newer turn runs (#897, #898), and its end
    applies to its own records when they land (#899). Cursor 2026.12.15-99da7c2, 2026-12-22 (#876): in two ACP turns, the store's `USER_STARTED` stamp was 0.72 s and 0.75 s after the prompt was sent, never earlier ([cursor-skills](../research/cursor-skills.md)). These turns do not show if the stamp uses the local clock or a server clock in sync with it. A store also
    gives `journal_turn_end(start)`: where a turn that starts at `start` ends (the next turn's
    start). The daemon reads a turn's end from it, not
    from the store, because the next turn may already be written when the turn ends (#869).
  - `rawInput` holds the tool arguments. The summarizer shows one argument per call from a fixed
    key list, `_gist` in `inference.py` (`intent`, `description`, `command`, `file_path`, …). Add
    the new agent's key names if they differ (a core change: see "Outside the folder"), or each
    call shows as raw JSON. Decode the values
    if the agent encodes them (agy writes each value as JSON text). agy's `toolAction` is a
    phrase the model writes for each call, like omp's `intent`.
- **Harness text.** If the agent adds tagged text of its own before the user's words, add the
  tags to `_HARNESS` in `extensions/prose/daemon.py` (outside the folder); it removes each tag with
  its content. If a tag **wraps** the
  user's words (agy `<USER_REQUEST>`), take the words out in the normalizer instead. Otherwise
  the tags show as the session's first words.
- **Rewritten bytes.** If the agent rewrites any part of the file in place (omp's title slot),
  check that the cursor's head hash still holds (`Cursor`, `adapters/base.py`).
- **Reads from a cursor.** `read_session(path, cursor, budget)` must read on from the cursor,
  set `reset` when it sees that the bytes before it changed, and set `truncated` when the budget
  stopped it. The daemon keeps the cursor of a view's replay and reads only what the agent added
  since (#605); an adapter that reads from the start each time sends the transcript twice.
  `FileSource` (`read_delta`) sets `reset` when the inode changed, the file is shorter, the head
  sample changed, or the byte before the cursor no longer ends a record. An in-place rewrite
  past the head sample that leaves a record end at the cursor is not seen: if the agent does
  that, add a check for it.
- **Two records for one thing.** If the agent writes the same message or call twice in two
  record families (codex: `response_item` and `event_msg` `item_completed`), read one family
  only, or each message shows twice. Measure which family older files have too.
- **A fork whose history is in its parent's file** (codex `history_base`: the parent's file up to
  a byte, then the fork's own): `read_records` reads the parent's records up to that byte first,
  so a handoff from the fork has its whole history (`CodexAdapter.read_records`). The fleet's
  own read of the fork file shows only the fork's records (gap).
- **Subagent files at the session depth that name their source in the head** (codex
  `session_meta.source.subagent`, also its auto-review "guardian" threads): skip them with
  `FileSource.subagent`, cached by path, as the head never changes.

**A store file that holds every session** (#1010, opencode): a session has no file, so the adapter
names it by a **member path**, `<store file>/<key>` (`read_path_for(id)`; `Discovered.path` is
None). A path below a regular file is never a real file, so the member path cannot clash with one.
Every place of core that stats, sizes or keys a read path goes through `store_file(path)`
(`hage.extension_api`): it returns the store when the path's parent is a regular file, else the
path. A new core place that stats a read path must use it, or it sees no file and treats the
session as gone. A cache or an index that keys a session on its read path uses `change_key(path,
activity_at, plain)`: for a member path it is the store's inode and the session's own
`lastActivityAt`, since a write to any session of the store changes the store's stat; the
session's activity comes from `enumerate_sessions`, so give it the session's real last write. For
opencode that is the greatest of `session_v2.time_updated`, `session_v2.time_idle` and the newest
`session_message.time_created`, because `time_updated` is the turn start and a write after it does
not raise it (measured on v2.6.6 stores, 2026-12-22). A read's `activity_at` (`ReadResult`) sets
`lastActivityAt` too, so it must be the same value as the listing's, else the value flips between
reads and sweeps and each flip changes the key (opencode: `snapshot` reads the listing's activity,
#1067). The check for a conversation written after a daemon stop asks `member_written_at(path)` for
the same value, not the store's mtime, so one session's write does not clear the interrupted mark of
another (#1013). **Guarded by `test_member_read_path.py`** (each place it names, and the keys of
prose, inferred and search), `test_opencode_activity.py` and `test_opencode_daemon.py`; a new place that stats a read path is **Manual** (concern
34, checked at review). The store is the whole record: the reader opens it read-only (`?mode=ro`, so the
WAL is read in place), checks the tables and columns it uses and raises `StoreFormatError`
otherwise (doctor `broken`, the read refused, no reduced read). A store written by a newer app is
a doctor warning (`unknown` with a `warn:` reason), and the read goes on. A row written while a
call runs is rewritten in place, so a read re-reads the open turn and sends each changed update
once, keyed by a digest of what it says (#854). A doctor check of a binary runs only when a
feature needs it, so the binary needs a feature (`opencode-version`) for the Tested with row.
When hage runs the agent in folders of its own (opencode, #1013: `<hage home>/opencode/`), the
sessions it creates are in a second store: list both, give each listed id the store that holds
it (`read_path_for`), and keep the process sweep on the user's store, since the driven process
that holds hage's store is the session's own (`LiveSession`).

**A chat whose full record is a store, beside its transcript** (#787, cursor): when the full chat is a SQLite store and the transcript is a lossy view, the adapter reads the store and falls back to the transcript. A created chat has no transcript: `read_path_for(agent_session_id)` names its store, which `session.read` reads (#813). A store's updates carry turn offsets (#854, see `_meta.offset` above), so a store-read chat has turns, Activity and the feed. Core finds a session's file through `Daemon._read_path` (#860): `transcript_path`, else `transcript_for`, else `read_path_for`. When `read_session`, a range read or a turn scan raises `FileNotFoundError` for the session's path, the daemon refuses the read as unavailable (#844). An adapter that can read without that file must not raise it: Cursor reads its store when the transcript is gone. So a created chat with only a store is `readable`, and has Activity, prose, artifacts, git branch and handoff seed like a foreign chat. A store read is incremental (#861): the cursor's `mark` is one past the last update returned, `summary` one past the compaction returned, and `more` says the budget stopped the read. Prose and inferred key their caches on the store file's stat and its `-wal`. `fixture_problems` reads only `transcript.jsonl`, so it does not check a store read: `test_cursor_adapter.py` runs `scan_transcript` on a store read and on a created chat's store. Four facts follow, all measured on cursor-agent 2026.11.22-e9042b2:
- `read_session` reads the store when it passes its guard (`extensions/cursor/store.py`, `chat_updates`), with a snapshot cursor (`head_hash` `store:<digest>` of the store and its WAL), not a byte offset: a change returns only the updates past the cursor's resume point (`mark`, `summary`, `more`), within the budget. Store updates carry `_meta.offset` (`_placed`): a turn's base plus its place in the turn, so a turn's offsets do not move when the chat grows. They are not bytes: a watch replays a store in full. A range read (`session.range`, the Activity text) checks the store against the snapshot its turns were read from (`snapshot_of`, `read_range`), since a file-position check cannot match it. A cursor from the other source resets the read.
- The format guard raises on anything it does not know (a blob that is not its SHA-256, a step of no known kind, a call with no id), and the doctor row `cursor-store` says `broken` for the newest store, so a changed format shows as a row, not as silence.
- The transcript has no call end and no record time for a text or a call. The normalizer synthesizes the end (a call is on disk only after it ends) with an empty result, and stamps only a user message's minute. `test_agent_guards.py` names that in `UNSTAMPED`; add an agent there only with a reason.
- A test home is isolated by `CURSOR_CONFIG_DIR`, `CURSOR_DATA_DIR` and `XDG_CONFIG_HOME` (the autouse `no_real_cursor_roots`), since the roots are read when the adapter is used, not when the extension loads.
- The store's subagents, background jobs, plan and skill uses are read from it too (#791): each reader returns None when the store is not read, and a subagent's own store is read for its last step. The store's summary becomes a compaction, and the transcript's `turn_ended` ends the last turn (#807). A created chat has no transcript: the daemon's ACP turn end ends its last turn (`TurnIndex.scan(ends=...)`, #866), read again for up to `TURN_END_WAIT` until the store holds the turn, and closes its turn before a newer turn's first record (#892, #896, #899). A read that follows an ACP turn end scans the store first, so `hage activity` shows the turn at once (#893).
- A Cursor ACP parent is in the isolated config's `acp-sessions/<id>/store.db`, but its children
  are in that config's `chats/<md5(cwd)>/<id>/store.db`, not beside the parent or under the
  external chats root. The adapter resolves these companion stores for subagent details,
  nested subagents, jobs and skill uses. Measured on 2026-12-04, cursor-agent
  2026.12.02-8b70b6c ([cursor-column §9](../research/cursor-column.md)).

**A reader that falls back to a lossy copy** (#807): when the adapter reads a copy of a session that loses detail, its `fidelity(transcript_path, agent_session_id)` returns `reduced` for that session, else None. The row carries it (`session.list` and `session.read` field `fidelity`, in `_world_of` so a change is hinted); `hage ls` says "reduced fidelity", `hage read` prints a line, and the web panel lists it. The guard reads the whole record, so cache the answer on the record's stat (cursor keys it on `store_cursor`). An agent with no fallback is named in `WITHOUT["fidelity"]` (`test_agent_guards.py`) with its reason.

### 4. Recognize its live processes

**Derived**: declare a `process_signature` (`ProcessSignature` in `adapters/base.py`):

- `names`: the executable names. Make the registry key one of them.
- `interpreters`: what the agent runs under, if it is a script (omp `bun`, pi `node`). `runs()`
  looks past these and no others, so a native binary declares none.
- `live_files`: fnmatch patterns, on the full path, of the files a live process holds open for
  its session (omp and pi `*.jsonl`; agy a `presence/*.lock`). Leave it empty when the route
  from pid to session is something else (claude's heartbeat).

`discovery.sweep` makes one `lsof` call from the union of every signature that has
`live_files`, with no fd range, and keeps only the files that match. `Daemon._looks_like_an_agent`
counts unclaimed processes with `process_signature.matches(handle)`.

The same `lsof` call also gives each asked process its cwd, as `handle.cwd`. Use it when the
records carry no cwd (agy).

`recognize_process(handle)` says whether a process is this agent and which session it holds.
Start it with `self.process_signature.matches(handle)`. It is also the **one-writer guard**
(#160): before every resume the daemon reads the process table again and refuses while a
process this method names runs the session. If it cannot name a live process, hage can resume
the session beside it and make a second writer. `handle.ppid` lets the daemon tell its own
agent processes (its descendants) from a terminal's.

Then find the route from the pid to the session. The routes that exist (the Part 2 row "Live
process → session" says which each agent uses):

- a heartbeat file keyed by pid (claude: `~/.claude/sessions/<pid>.json`);
- a transcript the process holds open (omp), from `handle.open_files`;
- a lock or store file the process holds (agy `presence/<id>.lock`; codex
  `thread-writer-locks/<id>.lock` with its rollout; cursor `chats/<md5>/<id>/store.db`), from
  `handle.open_files`;
- an id on the argv (omp `--resume=<path>`, agy `--conversation <id>`), which covers only resumed
  sessions;
- an extension hage installs that holds one connection per session and sends `sessionId` and
  `pid` (pi, omp; the shared `adapters/hage_extension.ts`, installed by `ExtensionHook`). Its `hook.permission`
  event `session_start` reads as a `hold`. The pid is live while the connection is held, and the
  drop ends liveness at once, also on SIGKILL (#69). The drop ends only the asks whose payload
  named the same `pid` (or no pid): a second process of the session keeps its own (#1113). This is the only route for pi: pi opens its
  session file only to append and closes it again (measured, pi 0.80.3), so `lsof` sees nothing.

**Process recognition takes only files under the agent's own home** (#419). A `live_files`
pattern starts with `*`, so it also matches the files of another home: a daemon of a test home
(or the `verify` instance, with a scratch `HOME`) then adopts the machine's real live sessions as
`foreign` rows, which **Take over**, **Move to Herdr** and a prompt can reach. Check each held
file against the adapter's own root (`files.owns(path)`, or `base.in_folder(path, folder)` for a
lock). Both sides are resolved: `lsof` gives real paths. A process that holds the agent's files
only under another home is not this daemon's. An id from the argv counts only when the
conversation is under this home (agy: `conversations/<id>.db` or `brain/<id>`). **Guarded by
`foreign_home_problems`**: it gives each adapter a process that holds its `live_files` under
another home, with its normalizer fixture as content, and expects no session.

**Measure the route on a new session before its first prompt.** omp opens its transcript only
after the first prompt, so until then only the extension links it.

**Measure who the writer is, and whether it is in the terminal** (codex, #385). codex's TUI runs
its threads in a shared daemon that holds every thread's lock and rollout, with no terminal of its
own, and keeps a thread up to 30 min after its TUI quit. Then:

- A process that holds many sessions gives them all from `recognize_processes(handle) ->
  list[Discovered]` (`recognize_process` gives the first; `adapters/base.py` `sessions_held` reads
  either). Pair the files it holds by session id, and keep only a session whose transcript it
  holds: codex's auto-review prewarm thread holds a lock and never gets a rollout.
- Set `Discovered.terminal`: `own` (the default), `none` for a writer with no terminal (the row
  is `sharedWriter`, and `noTerminal` while no terminal is known: **live with no known
  terminal**), or `view` for a terminal that shows a session it does not write (codex: a TUI
  with `codex resume <id>` on its argv). A `view` gives the row its `terminalPid` (tty, Focus),
  never liveness, and is not a writer for the one-writer guard. hage never ends a `none`
  writer: `session.takeOver` refuses, and `session.moveToHerdr` refuses unless the adapter sets
  `pane_views_shared_writer` and `pane_views_writer(handle)` says its pane only views that
  process (opencode's service): then nothing ends and the session runs in a pane that is a second
  view. hage web offers Fork, and Move where the adapter allows it. Where the adapter sets
  `own_terminal_beats_shared`, an `own` claim of a session beats a `none` claim of another
  process for the same session (opencode: a standalone TUI and its private server). Without it
  the session stays a shared writer's (cursor: a TUI beside a persist agent of the same chat).
  `session.handOverPlan` gives `refused` and no `pid` for a shared writer that a move or a take
  over will not end.
- A process that writes every session of one store file (opencode's `serve`, #1011) holds the
  store, not a file per session. Take the sessions from the store's own claim that a turn runs
  (opencode: `time_busy` later than `time_idle` in the session's row or in a descendant's row, #1100), and count it live only while a process that
  holds the store runs: a killed writer leaves the claim standing. Compare the held path with
  the configured store by real path, and let the signature's `holds()` keep the exact configured
  store (`OPENCODE_DB` may name it anything). A process of another store gives nothing (#419).
  A client that names a session on its argv is that session's `view`, not its writer.
- A helper process of the agent that is no session's (codex's daemon updater, hage's own
  `claude -p --no-session-persistence` model calls) is kept out of the signature
  (`CodexSignature.matches`, `ClaudeSignature.matches`), or it counts as an unattributed live
  agent. A process below the daemon's pid (`scanned["own"]`, as omp's `codex app-server`
  helper) is never counted. A codex managed daemon with no rollout open does not match. An idle
  codex 0.167.0 daemon held prewarm locks but no rollout (measured 2026-11-10).

**Exit bound (Derived).** Every pid hage links to a session (sweep, hook `parentPid`, agy dialog,
the guard's fresh lookup) goes through `Daemon._live`, which puts an exit watch on it
(`exitwatch.py`: kqueue `NOTE_EXIT` on macOS, a pidfd on Linux; #190). The exit is seen at the
exit, also for an unreaped process, and `ExitWatch.wait(pid, timeout)` lets a caller wait for
one pid. A pid that is already gone at registration counts as an exit. Measured 2026-10-13 in a
sandbox daemon: a real claude TUI not live in hage 0.048 s after SIGKILL, 2.08 s after SIGTERM
(claude's own shutdown). With the extension: pi and omp ≤0.02 s (2026-10-10). A session that
never gets linked is never live; nothing bounds that but a route. A new route to a pid must go
through `_live`, not write `live_pids`.

Measure the new agent's time from SIGTERM to exit, and what it writes before it exits
(#157, [fast-exit-signal](../research/fast-exit-signal.md)). Measured 2026-10-11: claude
2.1–2.2 s, omp 0.12–0.24 s, pi 0.06–0.18 s, agy 0.07 s.

`handle.open_files` holds only the files that match a `live_files` pattern. Measured
2026-10-07: the query with no fd range took 0.07 s (with the old `-d 0-99`, 0.12 s).

**hage's own model calls.** Manual. hage runs `claude -p … --no-session-persistence` to infer titles
(`inference.py`). The claude adapter skips those processes. If hage ever calls another agent, that
adapter needs the same filter.

**The one-writer guard** (#145): before any resume or load, the daemon checks for a live process of
the session and refuses if it finds one. Say how this agent's live process is known fast (claude
`~/.claude/sessions/<pid>.json` and `kill(pid, 0)`, omp and pi the extension hold, agy `F_GETLK`
on the presence lock, which is a kernel lock the exit frees while the file stays), and fill it in
for the new agent. Look it up at the moment of the check: the sweep's pids can be 60 s old.

**A file that goes away is not an exit.** claude removes its heartbeat ~1.9 s before it exits and
writes its exit `last-prompt` record after that removal, so `claude agents --json` and the
heartbeat drop early. A resume waits for the process to exit (#157).

### 5. Register it

Name the agent in `extension.json` (`"agents": ["<agent>"]`), and register it in `daemon.py`:
`hage.agents.register(adapter, order=ORDER)`, then `hage.doctor.declare(*adapter.checks())` (see
"The folder" above). Pick an `order` that is free: a lower `order` comes first in each list, and
the lowest is the default agent when no `defaultAgent` is set (claude, 10). A second extension
that registers a taken name fails, and so does a registration of a name that `agents` does not
list. **Guarded by `key_problems`**: the key must equal the adapter's `agent_type`. The web
legend, the agent forms, `agent.sessionEnv` and the `lsof` query come from this registry
(**Derived**).

Add the registry and doctor tests of the agent to `app/tests/test_adapter_extensions.py`, as
each built-in has them (`test_agy_is_the_built_in_agy_extension`,
`test_doctor_keeps_the_ids_of_agys_checks`), and a test that the handoff reads it through its
`records_reader` (`test_the_handoff_reads_agy_through_its_records_reader`).

### 6. Answer its approval prompts, if it can be answered

Manual (measured through maps #60 and #73). Decide the agent's approval surface (Part 2) and
its "question ended" signal, and declare both on the adapter as `ask_surfaces` (`AskSurface`:
surface id H/A/O/N/P/G, origin, the signal, and when it applies). An agent that never asks
declares `N`. **Guarded by `test_ask_surfaces.py`**: an adapter with no declaration, a declared
surface with no driver in `DRIVERS` (`app/tests/ask_lifecycle.py`), or a surface with no row in
`docs/testing/ask-lifecycle-scenarios.md` fails the default run. For an ACP agent,
the gate comes with the adapter (`on_permission`). A gate that is not ACP (codex's app-server,
surface G) also takes `on_permission`: it gets a `Choice` (an `optionId` with `answers`, a
Question's answers by question text) and sends the answer itself; when the agent closes the
request without hage's answer, it sends `permission_withdrawn` and then no answer. What the ask leaves out but the adapter can
read (claude: which subagent asked, #138) goes in through `AcpClient(annotate=...)`, which gets
the agent session id and the tool call before the daemon stores it. An ACP ask ends with no decision
(`ended-elsewhere`, `nobody`) when the agent exits (`not-run`), withdraws the request
(`unknown`), or ends the turn under it (`not-run`): the daemon closes every ask raised before
the oldest turn still in flight (#63). Check whether a new prompt while an ask is open queues
(claude-agent-acp) or cancels the turn (omp 17.4.0); both are covered. For a hook on foreign sessions, give the
adapter a **hook part**: `hook`, an instance of a `HookPart` subclass (`hage.agent_api`; `None`
when the agent has no hook). Put the class in the agent's `hook.py` (`ClaudeHook` in
`extensions/claude/hook.py`, `AgyHook` in `extensions/agy/hook.py`; omp, pi and opencode subclass `ExtensionHookPart`). It must
implement `read`, `install`, `uninstall` and `state`; every other member has the default of an
agent that lacks it, so override only what the agent has. `state()` names the hook's file with
`kind`, a `HookFileKind` (`shim`, `extension` or `plugin`); the doctor, `hage hook status` and `hage hook uninstall`
print it. The part is pure (no store, no daemon) and never decides: `HookCall.action` is the plan. Test it alone with recorded payloads
(`tests/test_hook_parts.py`). The daemon only routes a hook event; every open ask, its waiter and
each way it ends live in the Ask module (`app/src/hage/asks.py`), which also reads the part's
`closed`, `dropped`, `gone` and `watch_dialog`. Test a new ending there, with no daemon
(`tests/test_asks.py`). The shim (`hook_shim.py`, version 7) is agent-neutral: it
takes `--agent <name>` (required: the daemon declines a call that names no agent, so each
entry the hook part writes names its agent) and `--event <name>` when the payload does not
name its event, sends the raw payload as `hook.permission {agent, event, payload, parentPid,
hageHome}`, and prints
the `stdout` object the daemon returns, or nothing. `hook.read(event, payload, parent_pid)`
returns the final `HookCall`; the daemon does not change it, so every
per-agent step of reading an event goes in `read`. `ask` waits for a human, `observe` records
that the agent waits in its own terminal (an ask with no options), `end` closes asks, `bind`
gives an ask the agent's id for its call, `pass` is "no decision" at once. `hook.decision(option, call, answers,
feedback)` builds the whole stdout object (the default refuses: an observe-only hook is never
answered). Rules for what the hook offers and sends back (#64):

- **An ask ends where the agent ends it (#53, #61).** If the agent's own dialog or policy can
  decide while the hook waits, install observing hooks (async, never deciding) and return
  `end` with one `Ending(call_key, result, ended_by, note)` per call: `result` is
  `ran`/`not-run`/`unknown`, `ended_by` is `dialog`/`policy`/`nobody`. The daemon marks the
  ask `ended-elsewhere` and replies "no decision" to the parked shim, so it exits. If the ask
  event carries no call id, set `match_key` on the `ask` and on a `bind` that carries the id
  (claude: `PreToolUse`, keyed on prompt + tool + input; either may arrive first). Close by id,
  never by input (claude's `ExitPlanMode` input differs between events). `hook.state` reports
  `partial` when the ask hook is installed without its observers. An `end` with no endings
  closes observed asks only (by `call_key`, or all of the session's).
- **A hage answer counts only if the agent acted on it (#62).** An `Ending` for an answered
  ask that contradicts it (hage allowed, the call did not run; hage denied, it ran; a
  Question ran with other `answers` than hage's) makes the ask `ended-elsewhere`, with hage's
  try only in the note. So: mark the agent's read-back of hage's own deny `ended_by="hage"`
  (claude: `PostToolBatch` text "The user denied this tool call in hage."), and put the
  answers the agent used on `Ending.answers` (claude: only `PostToolUse.tool_input.answers`;
  the batch's input has none). Test the race live: dialog key and hage answer within 0–100 ms.
- Offer only what the agent's own dialog offers for that call. A standing grant carries only
  the rules for this call, never a session mode or a new directory (claude: only `addRules`
  suggestions).
- A plan approval is its own dialog. claude's `ExitPlanMode` hook payload has no suggestions;
  hage offers claude's own three choices (#117): "Yes, auto-accept edits" (`allow_always`,
  sends `setMode acceptEdits`), "Yes, manually approve edits" (`allow_once`, `setMode
  default`), "No, keep planning" (`reject_once`). An option's `label` is the button text on
  hage web. A claude allow with no `updatedInput` is ignored: claude shows its own dialog.
- Feedback with a deny: mark each deny option the agent can read text with
  `takesFeedback: true`, and send the text in the deny (claude: appended to the `message` as
  "The user said: …"; every claude hook deny, #117). The daemon refuses feedback on any other
  option, so ACP and observe-only asks refuse it.
- A Question is not a Permission. If hage can answer it, offer `answer` (with neutral
  `questions` on the option, so `hage answer` and the daemon check every question) and
  `reject_once`, never `allow_once`; `answers` maps question text to the answer. If hage
  cannot answer it, `observe` it. hage web draws the form from `questions` (`question`,
  `choices`, `multiSelect`) and answers by kind; a kind it does not name gets a button with the
  option's `name`. Nothing in the page is per agent (#37). Two paths make a Question with no
  per-agent code (#425): an ACP form elicitation (`adapters/elicitation.py` reads the schema
  into typed fields and sends the answers back as its content; the `AcpClient` advertises
  `elicitation.form` and shares the permission gate), and a hook event that is an `ask` with
  `hook_only=True`, which the daemon routes also in a session it drives (hage's `ask_user` in
  `hage.ts`: `extension_hook.question_call`, answered by `ExtensionHookPart.decision`). A
  permission ask with `driven=True` comes from the hook inside a process hage drives, whose control
  channel carries asks only while a hage prompt is open (an OpenCode fire, #1183): the daemon takes
  it only for a session it drives and only while `live.turns` is empty, and it cannot be handed
  back. A cancel of such an ask (Interrupt, Stop, any hage cancel) must still answer the agent, or the turn waits
  forever: the OpenCode plugin rejects it (#1189). An
  agent whose own question tool hage turns off (omp's `ask`: `ask.enabled: false` in
  `omp_ask_off.yml` on argv, since omp 18.22.2 offers it under `acp`, measured 2026-12-18, #932) or that has none
  (pi) gets hage's tool: set `HAGE_QUESTION_TOOL` in its process.
- Check whether the agent's own rules can overrule a hook's allow. claude does: under a matching
  `ask` permission rule it ignores a hook `allow` and keeps its dialog, but applies a `deny`
  (measured 2.1.285, #123). `extensions/claude/rules.py` reads the rules (remote, managed, user, project)
  and such a call offers deny only, with the rule named.
- A turn-end event (claude and agy `Stop`, omp and pi `agent_end`) sets `HookCall.turn_end`:
  the daemon reads a foreign session's transcript at once and again every 0.25 s for up to
  10 s, until the turn is closed. Measure whether the end record is on disk when the hook
  runs (claude: not yet; it writes the turn's last records after its `Stop` hook, 2.1.316).
- Check that the agent gives its environment to its hook commands. The shim sends
  `HAGE_HOME`, and a daemon of another home declines the call, so a test that starts the agent
  with its own `HAGE_HOME` is not asked about by the live daemon (agy 1.3.3: measured, #140).
- Find what the agent does when its hook ends with no decision (timeout, Esc, exit), and
  whether the hook's parent is the agent process. Give the hook part `gone(home, age,
  agent_alive)` → `(result, note)` for the record of a shim that went away (agy: always
  `not-run`, the cause in the note, #121; the default: `unknown`). When the shim's
  `parentPid` is the agent itself (agy: measured, no shell between), let `read` set
  `HookCall.agent_pid = parent_pid`, so the 2 s pid check sees its exit and ends the
  session's open asks of that pid (the asking pid is `agent_pid`, else an int `pid` in the
  payload; an ask of no known pid ends at any exit of the session, #1113; the daemon also
  watches the asking pid itself, so its exit ends its asks when no session names it, #1127;
  a pid's hold drop whose settle wait times out keeps every ask of the session for that exit, so a
  holding agent must send its pid with each ask, #1142).
  If the agent records a dialog decision only in a file the hook never
  sees, give it `dropped(transcript_path, call_id)` → `Ending | None` and `drop_wait` (s; default `None`, it records none): the daemon
  looks for that long before `gone` (claude: the transcript rejection on No / Esc, 1 s, #131).
  If the agent's end for a call can reach the daemon before the ask for it opens (it sends the two
  on different connections: opencode's plugin), set `end_may_precede_ask = True`: the daemon keeps
  such an end per session and call key, and the ask ends as it opens. If the process behind the
  hook's held connection writes many sessions (a server), set `held_process_writes_many = True`:
  `_end_terminal` then refuses that pid, whatever the claim and the capabilities say.
- If the hook is a file hage writes into the agent's folder (`ExtensionHook`: omp, pi, OpenCode),
  run the shipped file in a bun test, and keep every test of the daemon side (the hold, the ask
  and its end, the refusals of the held pid) in a module that needs no bun: CI has no bun, and a
  skipped module proves nothing there. `opencode_wire.Plugin` stands in for the plugin on the
  daemon socket; `Plugin.ask(server="driven")` and `Plugin.tell` give the asks and ends of a
  plugin in a server hage drives (`test_opencode_daemon.py`, #1183).
- Find whether the agent shows its own dialog after its hook ends with no decision, and
  whether it hides that dialog while the hook runs (claude: for a subagent's call it waits
  for the hook, then shows the dialog; for the main agent it shows it at once, beside the
  hook; measured 2.1.285, #134). If it shows one after, set the part's `hands_back_to_dialog = True`
  (default `False`; agy: `False`, its no-decision is its *policy*, not a dialog). The daemon
  then lets `ask.handBack` (`hage handback`, "Answer in terminal" on hage web) hand a held
  subagent ask back: it stays pending, refuses answers, and ends from the agent's own events.
  Mark the subagent on the `toolCall` as `subagent: {id, type}` (only subagent asks are handed
  back), and set `HookCall.hand_back` on an ask that hage cannot usefully hold (claude: a
  subagent ask under an `ask` rule) so it is handed back at once. Find the text the agent
  gives a No at the subagent's dialog (claude: `PostToolBatch` "Permission for this tool use
  was denied." → `dialog`, `not-run`).
- Find **an allow whose meaning depends on the agent's policy**: a setting of the agent's own
  (not hage's mode) under which a hook allow does not run the call (agy `toolPermission`
  `request-review` / `strict`: the allow only opens agy's dialog, #162; claude `ask` rules,
  above). Read the policy in the hook part's `read`, for each `ask` (agy: `AgyHook.read`
  calls `by_policy`; the daemon runs `read` off its event loop, as it reads files and the
  argv). It marks the `toolCall` with `agentPolicy:
  {policy, gate, source}` and offers only what means the same under the policy (agy:
  `gating` → `[Deny]` and `HookCall.foreign_pass`, so a foreign session gets no decision at
  once and no ask row; `unknown` → `[Deny]`, and `ask.handBack` is "Let agy decide"). Read the
  files the agent reads, in its order, and the argv flags that override them (agy:
  `--dangerously-skip-permissions` → `always-proceed`, read from the hook's parent pid), and
  measure what the key in no file means (agy 1.3.3: `request-review`, #172). Measure each
  file's effect before trusting it: agy's project files hold only allow grants, and a
  `toolPermission` there does nothing (#173). A file hage cannot read is `unknown`, never a guess. At the Deadline
  a `gating` ask ends `ended-elsewhere` / `policy` / `not-run` (headless soft-deny). The test
  fixture `agy_policy_files` keeps the default suite off the real files.
- Find **a dialog that opens with no hook event**: the agent's own dialog for a call its
  policy gates, after the hook let the call through (agy under `request-review`: `PreToolUse`
  fires before the policy check, and No and Esc send no hook event, #153). Look for the only
  exact open signal, in this order: a hook or extension event, a transcript record, the
  agent's own log. Give the hook part `watch_dialog(agent_pid) -> DialogLog | None` (agy:
  `extensions/agy/dialog.py` reads the log on the agent pid's fd 1,
  `~/.gemini/antigravity-cli/log/cli-<start>.log`; `None` for `-p`, whose fd 1 is a pipe). The
  daemon calls it once per agent pid at its first `PreToolUse` (any tool, listed or not, so it
  needs `HookCall.agent_pid`), keeps the calls by call key, polls every 0.25 s, and makes a
  **Handed back** ask (no options, `toolCall.agentDialog`) only when the open line names a call
  its hook saw, by the same key and tool. `DialogLog.poll()` returns `DialogEvent`s: `open`,
  `answer` (Yes `dialog`/`ran`, No `dialog`/`not-run`, also from the transcript), `esc`
  (`dialog`/`not-run`). A line that does not match exactly shows nothing: a log has no
  contract, and a guess is a false **waiting on you**. Its live test must fail when the lines
  change (agy: S50–S53), and ask the vendor for a real event (#175 holds agy's request).
- The reason the model reads names the user, not the transport: "The user denied this tool
  call in hage." The model repeats it to the human ("denied by the CLI" came from
  `Denied in hage by cli`). If the agent should be asked only about some tools, give the
hook part `ask_tools` (the default list; agy: `run_command`, `send_command_input`, #128, and
`read_url_content`, #174); the daemon keeps the human's list in
`$HAGE_HOME/daemon-settings.json` (`settings.get` / `settings.set`, the Settings panel) and
replies "no decision" at once for any other tool. If the hook **decides first** (the agent
shows no dialog while it waits), give the hook part `ask_deadline` (s, the default **Deadline**;
agy 60): the daemon stores `deadline_at` on the ask, and at it ends the ask `cancelled` /
`ended_by=policy` and replies "no decision". The human sets it per agent (`askDeadline` in
`settings.set`, 10–3000 s, Settings → the adapter extension's tab → Deadline). Core puts the `asks:<agent>` (Tools) and
`deadline:<agent>` rows at the top of that tab by itself, above the extension's own settings;
the extension declares nothing for them. Keep the hook's own timeout above
3000 s: agy **denies** at its hook timeout (measured, #128). The Deadline applies only on a
foreign session (and, for agy, to an app-created ask under a `gating` policy).
- Find **a per-run flag that makes hage's hook the only gate** of a session hage starts, and
  what "no decision" means under it (agy: `--dangerously-skip-permissions`; a deny is final, an
  allow **and no decision** run the call, a hook timeout denies, every unlisted tool runs with
  no ask; measured 1.3.3, #172). Add it to the argv only when this home's hook is installed
  (the daemon sets the adapter's `hage_home`; agy `_hook_gates`), and give such asks no
  Deadline: no decision there would run the call (#174). Widen the default `ask_tools` to what
  the agent's own policy asked in that mode (agy `accept-edits`: commands and URL reads). Put the installer in its own module
(`hook.py`: `extensions/claude/hook.py`, `extensions/agy/hook.py`) on the hook-file helpers of
`hage.agent_api` (`copy_shim`, `shim_current`, `read_json`, `write_json`, `backup`); the daemon calls the part's
`refresh(home, socket)` at start for a stale install (`state()["stale"]`; the default copies the
shim again; omp and pi render their extension again; claude also counts an entry with no
`--agent` as stale, and rewrites it). The agent's hook file is shared by every hage home, so the installer treats an entry
as its own only when it names this home's shim (claude matches the command, agy keys the group
`hage` in `~/.hage` and `hage <home>` elsewhere, omp writes `hage.ts` or `hage-<hash>.ts`);
`install`, `uninstall` and `state` never
touch another home's entry (#70). **Guarded by `hook_problems`**: an adapter's `hook` is `None` or
a complete `HookPart` (no abstract member left); `decision` is needed only where hage can answer. Measure the hook's "no decision" reply: claude and agy want empty stdout (agy reads
`{}` as a deny). Decide the fail rule: for a hook that decides first, silence lets the call run.

**Check whether another agent reads this agent's hook file** (#792, concern 1). Some agents load
another agent's settings: Cursor loads `~/.claude/settings.json` and the project's
`.claude/settings*.json` when one group has a `matcher` key, and runs the entries with its own
payload. If another agent reads the file, the shim must step aside for that agent's payload (as
claude's does for Cursor, `_cursor` in `hook_shim.py`, guarded by
`test_the_claude_shim_steps_aside_for_a_cursor_payload`), and the matrix's Approval row "Other agent
that reads this agent's hook file" names it.

**An agent whose hook entries carry a trust key** (codex, #377, #382): codex runs a hook only when
`[hooks.state."<file>:<event>:<group>:<handler>"] trusted_hash` matches the entry's hash, and the
key counts groups. Write hage's entries where no other tool moves them (codex: a marked block at the
end of `config.toml`, not `hooks.json`), compute the hash yourself (`trust_hash` in `extensions/codex/hook.py`, checked
against `hooks/list` `currentHash`), and let `state` recompute each entry's trust, so
`hage hook status`, `hage doctor` and Needs you name an entry that is `untrusted` or `modified`
(`problem` in the state). The timeout is part of the hash. Keep each entry one plain command so
the shim's parent is the agent. A config that does not parse is left as it is. Check what
`async` and the event's timeout clamp do (codex clamps `Interrupt` to 3 s).

**A deny the agent always applies and records nowhere** (codex: no `PostToolUse` for a denied
call): give the part `answered_result(option)` → the result hage's answer fixes (`not-run` for a
deny). **A turn abort that kills the hook and fires an event** (codex `Interrupt`): set `drop_wait`
so the daemon waits after the shim's end, and return a keyless `end` with `end_result`; a keyless
end also closes an ask whose hook just dropped (and ends a handed-back ask as `dialog` when the
part hands back). A part with `hands_back_to_dialog` and an `ask_deadline` (it decides first, so
no dialog shows while hage holds) can hand back a main agent's ask too.

**Observe only (surface O, omp #66).** If the agent gates in its own terminal and no hook can
answer, install a reporter (omp: an extension, `adapters/hage_extension.ts`, rendered with the
socket path and the agent name by `ExtensionHook` into `~/.omp/agent/extensions/hage.ts` by `extensions/omp/hook.py`; pi gets
the same file in `~/.pi/agent/extensions` by `extensions/pi/hook.py`, for liveness only) that sends the agent's own
gate events as `hook.permission`: open → `observe` (keyed by the agent's call id), close → `end`
with one `Ending` (omp: `tool_approval_resolved` approved → `dialog`/`ran`, "denied by user"
(also Esc and Ctrl-C) → `dialog`/`not-run`, another reason → `policy`/`not-run`; the `ask` tool's
start/end for its questions). Send events one at a time, each after the reply to the one before,
and never make the agent wait on them. Keep one connection per session open with a `hold` event:
the daemon never answers it, and when it drops (exit, SIGKILL, session switch) the daemon ends
that session's observed asks as `nobody`/`not-run`. Report only from the agent's root UI session
(omp: `ctx.hasUI`), so app-created and subagent sessions send nothing. `hage allow`/`deny` on an
observed ask is refused with "answer it in <agent>'s terminal"; hage web shows the same line in
place of the buttons.

If the adapter creates sessions **with no in-band gate** (agy), set the part's `gated_in_band = False`: the daemon
then takes hook asks on app-created sessions too (default `True`: an app-created session is asked
on its own channel, ACP or codex's app-server JSON-RPC, so its hook ask is declined; codex's hooks
also run on app-server threads, #376). Then also give it `closed(reason)`, the stdout for an
ask that hage closed when it cancelled or stopped the session (agy: a deny, so the tool does not
run before the signal lands). With `gated_in_band = True`, the daemon takes a hook ask on an
app-created session only when it is `hook_only`, or `driven=True` while no hage prompt is open
(#1183); hage refuses to hand the second back.

### 7. Give it an icon

Download the favicon from the agent's **official site** (read its HTML for `<link rel="icon">`;
prefer the SVG) into the extension folder, and name the file in the adapter's `icon`
(pi: `icon = "icon.svg"`, the file `extensions/pi/icon.svg`). hage serves it at
`/ext/<agent>/icon.svg`. Read the file before you commit it: no `<script>`, no external
reference. **Guarded by `icon_problems`** and `test_every_supported_agent_has_its_own_icon_served`.

Set `glyph` and `brand` on the adapter: the glyph the agent prints in its own terminal title, on
its brand colour, the fallback when the SVG does not load. They reach the page in the agent
form (`agent.list`, `data-agent-forms`); the page has no table of its own. **Guarded by
`fallback_problems`**. The legend is **Derived**: the page gets the registered agents from the
server (`data-agents` on `<html>`).

Set the other members of the agent form that the agent has (`None` gives the page's default):

- `pane_asks`: what a session in a Herdr pane can do with its asks (claude: "the first answer
  wins"; omp: "only observed here"; agy: only the tools in Settings).
- `hook_note`: `(text, title)` beside an exited session when the agent's hook is not installed
  (pi: "no pi extension: a pi terminal is not seen").
- `interrupt_title`: the Interrupt tooltip, when Interrupt does more than end the turn (agy:
  "restarts agy; the conversation continues"; step 2, "A prompt during a turn").

### 8. Let hage web reopen and find its terminal

**Derived**: the adapter declares both, with no default (`terminal.py` asks the adapter).

- `resume_argv(row)`: the reopen-by-id argv. Measure the flag: `pi` takes `--session`, not
  `--resume`. Return `None` for an explicit "cannot". Measure whether a session that has had no
  reply yet can be reopened: omp and pi in a terminal write the file only at the first reply, and
  their reopen by id says "not found" until then, so their `resume_argv` returns `None` while
  `has_conversation` (step 2) is `False`: it asks that method, so the two cannot differ.
- `herdr_join_field`: the row field that Herdr's `agent_session.value` holds for the agent. Set it
  only after you measure it; `None` is an explicit "not measured", and Focus then finds no pane.
  Herdr learns the session from the agent's own hook, which reads `HERDR_PANE_ID`: check that
  the hook runs below the pane's process. codex's hooks run in its shared daemon, so a codex pane
  on the daemon names no session; hage's own codex terminals (`resume_argv`, `pane_start`) pass
  `--no-daemon` (#385). For a session live with no known terminal, `web/terminal.py`
  `inferred_panes` takes the one Herdr pane of the agent's kind with no session in the
  session's folder, when the session is the folder's one such session; hage web labels it
  inferred.
  A hook that names the session only at start (cursor's `sessionStart`) names a pane only for a chat
  that starts there: a resumed or `/clear`ed chat is not named, and hage keeps its pane by pane id
  (`spawned`, `web/terminal.py`). When the field is set, declare the integration's install state as a
  doctor check and an optional feature, since the join needs it. The install may write `$HOME`, so
  measure it with `HOME` set to a test home (cursor: `herdr integration install cursor`; doctor row
  `herdr-cursor-integration`, #816).
- `pane_start(mode=, prompt=, resume=)` (#187): the argv that starts the agent's own CLI in a
  Herdr pane, as a `PaneStart`, or `None` for "cannot". **Guarded by `seam_problems`.** Measure
  (see [herdr-pane-spawn](../research/herdr-pane-spawn.md)):
  - Can the id be chosen at start? Then mint it and return it (claude `--session-id`): the row is
    bound before the pane starts. Else return `None` as the id; hage binds the row when the
    agent's hook or the sweep first names a session of that agent in that directory.
  - If the id exists only after the first prompt (agy), still start without one: the row waits
    until the agent runs a prompt typed in the pane (#198). The daemon binds it by the agent
    name the bridge gave in Herdr (`hage.herdr.agent_name`), from `herdr agent list`, not by
    directory. Check that Herdr reports the agent's session for the new kind (`agent_session`),
    and that the agent's hook process inherits `HERDR_PANE_ID` (the shim sends it).
    The agent's own Herdr hook reports with that variable too. `hage daemon` and `hage web` drop
    the pane identity (`hage.herdr.PANE_IDENTITY`) at start (#203), so an agent hage drives
    over ACP never claims their pane; start it with `os.environ`, not a copy taken earlier.
    Herdr refuses an argv with a control character (#189): a multi-line first prompt is then
    sent with `herdr agent prompt` after the start; after a dialog or a start timeout, once
    `herdr agent wait --until idle --until done` returns (#198, #196: a turn that ended unseen is
    `done`, never `idle`, measured Herdr 0.9.3). Check that the agent's TUI takes a multi-line
    prompt typed in that way (agy 1.3.3: yes, measured), also typed during a turn (claude queues
    it).
  - The mode flag of the CLI for each hage mode (it can differ from the ACP mode: omp `auto` is
    `--approval-mode yolo`); refuse a mode the CLI has no flag for.
  - With no mode, state the adapter's `DEFAULT_MODE`, the same as over ACP. The CLI's own
    default can gate every tool (claude `default` is manual mode).
  - `resume=` continues a fork that hage made over ACP (step 2, "Fork").
  - `config=` (#593): the session's `model` and `effort` as the CLI's own flags, from a
    per-agent table through `config_flags(agent, config, {key: (flag, value prefix)})`, on a new
    start and on `resume=`. hage passes `config` only when one is stated; with none, add no flag
    (the agent keeps its defaults). Refuse a key the CLI has no flag for. Measure that the CLI
    takes the flags with its resume flag too. `resume_argv(row)` restates `row["config"]` with
    the same table and `refuse=False`, so the resume command always exists.
  - A CLI flag that also writes the user's own default (cursor's `--model` writes `cli-config.json`):
    refuse the whole `config`, not only the keys with no flag, and say why (cursor, #816). Then
    `resume_argv` takes no config flag either.
  - The argv starts with the program, for display; the bridge drops it, because `herdr agent
    start --kind <agent>` runs the agent's own executable. Check that the Herdr kind is the agent
    key (`start_agent(kind=)` in `web/terminal.py` gets the key as it is).
  - Measure the folder trust dialog and whether the first prompt still runs after it. Look for
    other start dialogs too: codex's "Update available" holds the pane until Esc, so its argv
    turns the check off (`-c check_for_update_on_startup=false`).
  - Herdr can call an agent ready while a dialog it shows is open (cursor, #816: `agent start` says
    `idle` and `agent wait` returns at once). A prompt the bridge types after that goes into the
    dialog, and its line break answers the dialog's default (cursor, #819: `[a] Trust this
    workspace`). Measure this for each agent with a start dialog, before you rely on
    `prompt_when_ready`. If the agent names its session only after the dialog (cursor's
    `sessionStart`), set `pane_prompt_waits_for_session = True`: a first prompt with a line break
    is typed only once Herdr binds the pane's session (`HerdrCli.wait_for_session`, up to
    `NAME_WAIT`, then unsent). Set `herdr_names_sessions()` too: when Herdr names no session
    (cursor: no `herdr integration install cursor`), the prompt is unsent at once (`unsentPrompt`).
    The daemon asks `herdr_names_sessions()` off the loop at every pane start, prompt or not, and
    a no adds `paneNote` to the reply, which the spawn notice shows (#1105). Set it for every
    agent whose pane is named only through a Herdr integration (cursor, opencode).
  - `pane_prompt_on_argv` (#1021): `False` when the agent's CLI must not get the first prompt on
    argv (opencode's `-p` ran on a different model than the configured one). The daemon then
    never puts the prompt on argv; the bridge types it with `herdr agent prompt` once the pane
    is ready, as for a prompt with a line break. Default `True`.
    Measured (opencode v2.6.6, herdr 0.9.3, #1124, one `vh` walk with a scripted model): a fork
    into a pane resumes the fork in the pane, and the bridge typed its first prompt with `herdr
    agent prompt`; the model got it (`opencode_herdr.sh` step PFb, `delivered`). In the #1021
    walk, that call on a resume pane answered `agent_not_ready: ... is not an active named agent`;
    a slow start can still hit it, and then the bridge keeps the prompt as not sent
    (`unsentPrompt`), and the user types it in the pane. PFb passes on either outcome and says
    which.
  - When you measure by hand, wait for the new pane's shell prompt: Herdr refuses `agent start`
    until then (`agent_pane_busy`, #195). The bridge retries for up to 10 s; nothing per agent.
  Fill the "Start in a Herdr pane" row of the support matrix.
- **Hand-over** (#156): hage offers a hand-over of a live terminal session only from the adapter's
  facts, never from a list in the UI. **Take over** needs a pid route (`recognize_process`, or the
  extension's hello); **Move to Herdr** needs `pane_start(resume=<existing id>)`; **Fork into hage**
  needs a fork (step 2), else it uses the context handoff (#148). Measure SIGTERM → exit time (the
  wait is 10 s, then hage asks before a SIGKILL), and which argv flag holds the terminal's mode, so
  the new place keeps it. Fill the "Hand over" row of the support matrix. In code (#191):
  - `terminal_mode(argv)`: the hage mode the terminal's argv states, or `None`. Return only a mode
    hage can state again over ACP (claude: `bypassPermissions` and
    `--dangerously-skip-permissions` become `auto`). **Guarded by `seam_problems`.**
  - A flag-less argv gives `None`, not the default, when the CLI's gate also reads a config file
    (cursor's `approvalMode`, #816).
  - `default_mode`: the mode the new place takes when the argv states none.
  - `pane_start(resume=<existing id>)` returns `None` where the agent cannot run in a pane:
    `agent.list` then says `moveToHerdr: false`. A move passes `mode=None` when the terminal
    stated none, so the adapter's pane default applies; a move skips `refuse_resume`, which is
    about hage's own ACP resume.
  - `PaneStart.env` (API level 136): variables the pane's shell gets, over `terminal_env`'s
    (opencode: hage's `XDG_DATA_HOME` for a session of hage's store). Never a token.
  - `pane_views_shared_writer` (API level 136, default `False`) and `pane_views_writer(handle)`:
    set the flag when a pane's agent only views a session that a shared writer runs, so a move
    ends nothing; `agent.list` says `paneViewsSharedWriter`. With it `False` the move of a
    shared writer's session refuses (codex's daemon). A move also passes the one-writer check
    when the only writer left is one the pane views: the pane joins it.

### 9. Test it against the real binary, if hage can drive it

**Guarded by `real_agent_problems`**: each agent whose `static_capabilities` set `create` and
`resume` (step 2) is a key of `AGENTS` in `app/tests/test_real_agents.py`, or a key of
`NO_SHARED_REAL_TESTS` in `test_agent_guards.py` with the reason (empty now: cursor joined `AGENTS`
in #1023, its entry runs under the scratch `cursor_home`, and the recall test requests that fixture).
An agent in both fails. The guard does not run the tests.

If the adapter sets `create` and `resume`, add the agent to `AGENTS` (opt-in, marker `real_agent`;
see `app/tests/REAL_AGENTS.md`). The recall test is parametrized over `AGENTS`, so the agent then
gets the resume-after-`SIGKILL` test. Add one gated-ask test for it too: a call that its gate
stops (Part 2, "Gate coverage"), answered over `ask.answer`, with a check on disk that the answer
had its effect. Run them once and write the date and the result in its column.

Give the folder a `tested.json` that names the doctor check of the agent's own binary (the CLI
that writes the files hage reads, not an ACP bridge), with `null` version and date, and add the
agent's row to the "Tested with" table in `app/README.md` (`not tested yet`). At the end of
`just test-real`, each agent whose real-agent tests were all selected, all ran and all passed gets the
version `hage doctor` reads from that check and the date, in `tested.json`, the README table and
the "Tested with" row below; a test counts for each agent it names in its parameter id or as a
word of its name (`tests/tested_with.py`), so name the agent in each real-agent test; a test that
names none fails the run. A run that was interrupted, names test paths, leaves files out
(`--ignore`, `--lf`), has a module with real-agent tests that failed to collect or skipped whole,
or runs on xdist workers writes nothing. The guard
`version_claim_problems` fails when the agent has no `tested.json`, when it names no binary check,
or when the README or the matrix disagrees with it. The tests read the agent's
pid from the session's `_proc`; an adapter that does not keep its process there needs its own way.
Where the agent reads the user's own hooks and config from a home folder that a variable can move
(codex: `CODEX_HOME`), run its tests in a scratch home with only the login (fixture
`codex_home`): a hage hook there would ask the live daemon, and the user's sessions folder stays
unwritten. When hage reads that variable, add it to `AGENT_HOMES` (see "Outside the folder").
Where hage runs the agent in folders of its own, sign in there under the test home,
never with a copied secret (opencode: fixture `opencode_home`, `opencode auth login claude-agent
--method claude-login --standalone`). Where the agent takes its setting sources per session, leave the user's out (claude:
`ClaudeAdapter(setting_sources=("project", "local"))`, sent as
`_meta.claudeCode.options.settingSources` at each session start, #870): the user's permission rules,
hooks and plugins otherwise decide whether a test sees an ask.

**Schedule sessions (ADR 0015, #850; codex 0.172.0, measured 2026-12-03, `tests/test_real_schedule_sessions.py`).**
The 12 codex cases pass in about 3 min: each target, mode, effort and fork over the pairwise table,
the failed-run case and the kept-reuse case. In `default`, an escalated `touch` raises an ask whose
`toolCall` names the command and a `reason`, and `allow_once` completes the run. The human may create
a `bypassPermissions` schedule session. A `sleep 120` run with `--timeout 1m` ends `failed` with
`timed out after 1 min`; its session stays stopped and is not forgotten. A kept session keeps its id
over runs and is forgotten when its schedule is deleted.

Claude (2.1.311, claude-agent-acp 0.89.1, measured 2026-12-04, #858, #870): the test claude starts
without the owner's user settings (`settingSources: ["project", "local"]`; claude-agent-acp merges
`_meta.claudeCode.options` over its own options, whose default is `user`, `project`, `local`; the
login is not a setting source). 13 of the 14 cases pass in about 1 min on four workers: each
target, mode (the three `default` rows raise the `Write` ask and complete on `allow_once`), model
(haiku, sonnet) and fork, and the kept-reuse case. With the owner's user settings, the `default`
rows raised no ask (a `Write(//tmp/**)` allow rule; the test cwd is in `/private/tmp`), and in one
the owner's plugin hooks made claude run a `grep` that asked first. The hage hook in
`~/.claude/settings.json` no longer loads in a test claude; it also could not reach the live
daemon, which declines a hook from another `HAGE_HOME`. A task that must hold a claude turn
open (#871): claude's Bash tool refuses a foreground command whose first part is `sleep N`
(N of 2 or more; "Blocked: ... use Monitor ... or run_in_background"), and for "Run `sleep 120`"
claude set `run_in_background`, ended the turn at once, and the run succeeded. The failed-run case
gives claude `python3 -c 'import time; time.sleep(90)'` with "in the foreground, do not set
run_in_background": claude ran it in the foreground (Bash `timeout` 150000), the 1-min timeout
cancelled the turn, and with this prompt the case passed 3 of 3 (2.1.311, 2026-12-04). An earlier
run of the same prompt with `sleep 90; echo slept` as the command failed: the run succeeded after
12 s. The steer case
(`test_claude_steers_a_running_turn`, #872) keeps `sleep 15; echo slept`: claude's Bash tool does
not refuse it and claude runs it in the foreground. The steer arrives 1.5 s into the call; claude
then moves the running call to the background ("moved to the background ... so that a message
that arrived while it was running can reach you; it was not interrupted",
`toolUseResult.backgroundedToDeliverMessage: true`) and goes on in the same turn with the steer.
It passed 2 of 2 (2.1.311, 2026-12-04). The
claude ask tests in `test_real_agents.py` (the `Write` ask, `AskUserQuestion`) pass with the hage
hook installed.

Then run the ask-lifecycle suite for it (#72): `uv run pytest -m ask_lifecycle -k <agent>` (see
`app/tests/REAL_AGENTS.md`). Each declared surface has a `DRIVERS` note in
`app/tests/ask_lifecycle.py`; `test_ask_surfaces.py` guards them. The note says where the agent's
rows are (cursor `A`: `test_real_agents.py`; codex `G`: `test_codex_session.py` and
`test_real_agents.py`), or that it has no automated row yet. Add its rows to
`app/tests/test_ask_lifecycle.py` for each declared surface: the scenarios the surface lists, with a
driver for the agent's own terminal where it has one (tmux; `HGAT_DEBUG=1 pytest -s` prints the
screen, which is how the keys are learned). A row that cannot be driven is a skip naming the manual
step; a row for an open bug is a strict xfail naming the ticket. Keep the run's
`docs/testing/results/run-<date>.md` with the change.

### 10. Walk the fleet

Manual. First smoke the extension in an isolated hage (the `verify` skill,
`.agents/skills/verify/`): `agent.list` gives its form, `/ext/<agent>/icon.svg` answers 200,
`hage doctor` shows its group, and `hage hook install --agent <agent>` works. Fakes stand in for
some agent binaries (`tests/fake_*.py`: claude over ACP, codex, agy, cursor, and opencode ACP;
`tests/fake_*_host.ts`: omp's and opencode's hosts); with
no fake of the new agent, a create and a prompt need the real binary.

Then run the daemon and `hage web` against the real agent: its sessions appear in `hage ls` and
both views, live ones show as live, the last action and "last wrote" are right, and Open gives a
command that works. For a foreign session and for one that `hage new` made, after a turn ends:
`hage activity <session>` lists the turn, and card G shows the ≈ Session ask ("User"), "Now" and
"Next". An empty line there means no turns or no readable file (step 3, `_meta.offset`). Write
any gap you find back into this doc.

Also: an ask in the agent's own terminal is answered from hage web (Allow and Deny), and, if hage
can drive it, a session made with `hage new` is prompted, cancelled, stopped, resumed and still
recalls its first turn. A session `hage new` made has no transcript until the next sweep
(`hage discover`), so `hage read` fails before it. An agent may never write a transcript for a
session hage made (cursor over ACP keeps only a store): check that its row becomes `readable`. agy walked on 1.3.3 (#104). codex's read path
walked on 0.164.0 (#381), with a scratch `CODEX_HOME` and `HAGE_HOME`: a daemon thread is live
with no known terminal, a `codex resume <id>` TUI on the daemon becomes its terminal and goes
when it quits, Move to Herdr is refused, and `hage doctor` warns while the daemon runs.

## Part 2: the support matrix

Code paths are under `app/src/hage/`. Each built-in agent has a column. The steps of Part 1 say
how its column was built; the built state of each agent is below. agy is built
(`extensions/agy/adapter.py`, read path on 1.2.17; control path `extensions/agy/session.py`, #103);
walked on 1.3.3 (#104). codex has its read path (`extensions/codex/adapter.py`, #381), measured
and walked on codex-cli 0.164.0 (rollout `cli_version`; the shared daemon updates itself and can run
another version, so the matrix names the rollout's); its control path over `codex app-server`
(`extensions/codex/session.py`) is built (#383), and its approval hook (`extensions/codex/hook.py`,
#382), walked on 0.164.0. cursor is built: its read path (`extensions/cursor/adapter.py`,
`store.py`, #787), its control path over `cursor-agent acp` (`extensions/cursor/session.py`), its
hook (`extensions/cursor/hook.py`, #788) and its Herdr join (#816). opencode is built, on v2.6.6
(#1015). Its parts:
- read path: `extensions/opencode/` (#1010);
- liveness: #1011, measured 2026-12-21 in [opencode-column](../research/opencode-column.md);
- control path over `opencode acp`: `extensions/opencode/session.py`, `home.py`, `tree.py`
  (#1013), measured in [opencode-acp](../research/opencode-acp.md);
- plugin: `extensions/opencode/hook.py` and `hage_plugin.ts`, in OpenCode's `plugins/` folder
  (#1014), walked 2026-12-24 in [opencode-plugins](../research/opencode-plugins.md);
- plan, skill uses and reported model: `extensions/opencode/readers.py` (#1087);
- subagents and background jobs: `extensions/opencode/subagents.py` (#1088);
- schedules: `extensions/opencode/schedules.py` (#1089);
- isolation in the verify skill and a real Question walk (#1090);
- Herdr pane start and Move to Herdr (#1021).

One opencode cell, "Live delivery into a session hage does not drive", is out of scope (map #990:
hage does not drive the user's shared service). The rows "Real-agent tests" and "Tested with" hold
its test runs and versions. The walks
[#790](https://github.com/maxxhuang/hage/issues/790) and
[#818](https://github.com/maxxhuang/hage/issues/818) are closed; the map
[#780](https://github.com/maxxhuang/hage/issues/780) is still open.

When you add a row, follow the back-fill rule in "Keep it current".

### Discovery and reading

| Feature | claude | omp | pi | agy | codex | cursor | opencode |
|---|---|---|---|---|---|---|---|
| Sessions root | `~/.claude/projects`, depth 1 (`extensions/claude/adapter.py`) | `~/.omp/agent/sessions`, depth 1 (`extensions/omp/adapter.py`) | `~/.pi/agent/sessions`, depth 1 (`extensions/pi/adapter.py`) | `~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript.jsonl`, depth 3 ([agy-column §3](../research/agy-column.md)); a subagent's conversation is skipped (`is_child` in `extensions/agy/subagents.py`, #232) | `$CODEX_HOME/sessions` (default `~/.codex`), depth 3 (`YYYY/MM/DD`), pattern `rollout-*.jsonl` (`extensions/codex/adapter.py`); a subagent's (also the auto-review "guardian") rollout is skipped by `source.subagent` in its head (`is_child` in `extensions/codex/adapter.py`). `.jsonl.zst` (cold compression, feature off) is not read ([codex-column §3](../research/codex-column.md)) | `~/.cursor/projects`, depth 3 (`<slug>/agent-transcripts/<id>/<id>.jsonl`); the full chat is `chats/<md5(cwd)>/<id>/store.db` (read in place, `extensions/cursor/store.py`); a subagent's transcript is at depth 4 and skipped (`extensions/cursor/adapter.py`, `files`) | one SQLite store (WAL) for every session: `$OPENCODE_DB`, else `$XDG_DATA_HOME/opencode/opencode.db`, default `~/.local/share/opencode/opencode.db`; read in place, read-only, at the member path `<opencode.db>/<ses-id>` (`extensions/opencode/store.py`; [opencode-column](../research/opencode-column.md) §1-§2, v2.6.6, 2026-12-21). The listing reads `session_v2`; a session's activity (`last_activity_at`, the newest-first order and the `since` filter) is the greatest of `time_updated`, `time_idle` and its newest `session_message.time_created`, since `time_updated` is the turn start (measured on v2.6.6 stores, 2026-12-22). macOS measured; on Linux the path follows XDG from the source, not measured. A session hage creates is in hage's own store, `<hage home>/opencode/data/opencode/opencode.db` (the four XDG folders of its `opencode acp`, `extensions/opencode/home.py`), at the member path `<hage store>/<ses-id>`. The listing and the titles read both stores, newest activity first, and `read_path_for` finds the store that holds the id: hage's, else the user's (#1013) |
| Identity from the head | `sessionId` and `cwd`, first 24 records (`claude_identity`); a head with `entrypoint: "opencode"` (OpenCode's `claude-agent` provider) names none, so the file is no session; another program that sets `CLAUDE_CODE_ENTRYPOINT=opencode` is also left out (#1012; claude 2.1.311, 2026-12-23) | `type: session` record: `id`, `cwd` (`omp_identity`) | same as omp | id from the `brain/<id>` directory; **no cwd in any record** (`agy_identity`, [agy-column §3](../research/agy-column.md)) | first record `session_meta`: `payload.id`, `payload.cwd` (`codex_identity`), also in a fork | none in the transcript; the chat id is the folder name, the cwd is `meta.json` (`extensions/cursor/adapter.py`, `_identity`) | none in a file: the identity is a row of `session_v2` (`id`, `directory`, `title`, `parent_id`), so `Discovered.path` is None and core asks `read_path_for` (`extensions/opencode/adapter.py`) |
| Format marker (#154, [agent-format-markers](../research/agent-format-markers.md)) | transcript: `version` of the newest record that has one (the Claude Code release, not a format): 2.1.311 from the CLI, 2.1.293 from claude-agent-acp 0.89.1; a range for each writer, in `extensions/claude/format.py`, checked by `claude-format` (#962). Measured 2026-12-19 | session header `version` (line 2, after the 256-byte title slot): 3 (`CURRENT_SESSION_VERSION`); daemon `meta.json`: `daemon.state` in omp's 7 states. Checked by `omp-format-session` (the newest session file, and the newest subagent file; `changes.jsonl` is skipped) and by `omp-daemon-record`. omp 18.22.2, 2026-12-19 | session header `version` (line 1): 3. Checked by `pi-format` (the newest session file). pi 1.1.0, 2026-12-19 | `conversation_summaries.db` `PRAGMA user_version` 3 (the column check stays the read guard; `agy-summaries-db` warns on another value); transcript: the first record's keys `step_index`, `type`, `source`, `status`, `created_at`, checked by `agy-format` (the newest transcript; a miss reads on). agy 1.6.0 and 1.6.1, 2026-12-19 | rollout `session_meta.payload.history_mode` `paginated` (not `cli_version`: codex rewrites old rollouts and keeps it); `session_index.jsonl` last-line keys; `state_5.sqlite` the `codex-state-db` column check; hook trust: `trustStatus` from app-server `hooks/list`. Checked by `codex-format` (the newest rollout, by mtime), `codex-session-index`, `codex-state-db` (the migration in its message only) and `codex-hook`. codex-cli 0.172.0, 2026-12-19 | `store.db` `PRAGMA user_version` 1 (read with the WAL; the strict parse stays the read guard); `meta.json` `schemaVersion` 1; transcript: the first record's shape `{message, role}`. Checked by `cursor-store` (`user_version` and `schemaVersion`) and `cursor-format` (the newest transcript's first record). cursor-agent 2026.12.04 and 2026.12.15, 2026-12-19 | the newest `migration` id (`20261218030000_session_doorbell`, `TESTED_MARKER`). The guard checks the tables and columns hage reads with `PRAGMA table_info`: a missing one raises `StoreFormatError` (doctor `broken`, the read refused); a newer marker is a doctor warning and hage reads on ([opencode-column](../research/opencode-column.md) §2, v2.6.6, 2026-12-21) |
| cwd source | transcript head | transcript head | transcript head | the live process cwd (`handle.cwd`), else `history.jsonl` (`workspace`, `conversationId`), else the first `conversation_summaries.db` `workspace_uris` URI, which also covers `-p` runs ([agy-title-storage](../research/agy-title-storage.md), #111) | transcript head (`session_meta.cwd`, as the process saw it: `/private/tmp/...`), never `state_5.sqlite` (#380) | `meta.json` `cwd` of the chat id, the newest `updatedAtMs` (a copy in another folder keeps the id, fact 5); not the slug | `session_v2.directory` |
| All-date inventory (`inventory_sessions`, #330) | `files.inventory()`, uncapped; same project depth excludes `subagents/`; activity from transcript and companion stats; a transcript with `entrypoint: "opencode"` is left out (#1012) | same; deeper subagent files excluded | same; no subagents | same, pattern `transcript.jsonl` and `is_child` exclude child conversations | same, pattern `rollout-*.jsonl` and `is_child` exclude child/guardian rollouts | yes, transcripts only (`files.inventory`, no companions) (#330) | yes: every top-level session of the store (`inventory_sessions`, a child with a `parent_id` is left out); the sweep keeps the 2000 with the newest activity (`SESSION_LIMIT`; activity as in Sessions root) |
| Inventory label (`inventory_label`, #330) | bounded normalized `ai-title`, else first prompt with harness stripped | bounded normalized `title`, else first prompt | same as omp | `reported_title` from summaries, else bounded normalized `USER_INPUT` | `reported_title` from index/database, else bounded normalized user message; provenance excludes injected context | yes: the transcript's title, else `meta.json` `title`, else the first prompt (`inventory_label`) | yes: `session_v2.title`, else the first `user` message's text (`inventory_label`); the titles come from the last listing |
| Claim of a created session (#130) | session id is a uuid, a safe file name for `ledger.py` | uuid-like `id` (measured 17.4.0) | pi's own session id, a UUIDv7 (pi-acp passes it through) | conversation id, a uuid | thread id, a UUIDv7-like uuid; claimed at `thread/start`, also for a fork and a taken-over thread (walked 0.164.0, #384) | yes: a created session's id is the ACP `sessionId`, a UUID (`cursor-acp` §1, measured); its store is `acp-sessions/<id>/store.db` in hage's config folder (`_acp_store`), so the id is a safe file name | yes: a created session's id is the ACP `sessionId` (`ses_<hex><base62>`, [opencode-acp](../research/opencode-acp.md) §2), a safe file name. Its row is in hage's store from `session/new`, before the daemon binds it, so the listing leaves a new id out for 30 s (`CREATE_GRACE`, #1013) |
| Live process → session | heartbeat `~/.claude/sessions/<pid>.json` (`recognize_process`); a heartbeat with `entrypoint: "opencode"` gives nothing (#1012; claude 2.1.311, 2026-12-23: `claude` writes `entrypoint` in each transcript record that has a `cwd` and in the heartbeat, from `CLAUDE_CODE_ENTRYPOINT`) | transcript held open (after the first prompt); argv `--resume=<path>`; hage's extension (`pid`, held connection) | hage's extension only (`hage hook install --agent pi`); pi never holds its file open | holds `presence/<id>.lock` (fd > 99), never the transcript; argv `--conversation <id>` on resume ([agy-column §4](../research/agy-column.md)) | the writer holds `thread-writer-locks/<id>.lock` and, from the first prompt, the rollout (`lsof`); both held = a session (the auto-review prewarm lock never gets a rollout). The shared daemon holds many: `recognize_processes` gives one per thread, `terminal: none`. A TUI on the daemon holds neither; argv `codex resume <id>` names it as the thread's terminal (`terminal: view`), not its writer. Measured on 0.164.0 with a `--no-daemon` TUI and a scratch daemon, 2026-10-30 ([codex-daemon-facts](../research/codex-daemon-facts.md)) | a held `chats/<md5>/<id>/store.db` with a `meta.json` (`recognize_processes`); the id comes from the path, never from argv (`/fork` moves the process). Linux (measured 2026-12-03, cursor-agent 2026.12.02-8b70b6c, [cursor-linux §5](../research/cursor-linux.md)): the process's `/proc` exe, cwd and fds are unreadable even for root, and `lsof -p` lists them as NOFD, so a held `store.db` is not seen; no Cursor session on Linux is matched to its process | a server process that holds the store file (`lsof`, real paths compared) writes every top-level session in it whose own row or any descendant row is busy (`time_busy` set and later than `time_idle`, `BUSY_SQL`, #1100; the child row itself is not given): `recognize_processes` gives one per busy session, `terminal: none`. The store names no writer, but hage's plugin names the server of each turn (its held `pid`): a server's claim of a session whose turn the plugin named for another pid yields, also after that connection dropped, so a killed private writer reads not live while the service holds the store (#1073; measured on v2.6.6, 2026-12-24: a `run --standalone` child `serve --stdio` loads the user's plugin folder and holds the turn with its own pid). The plugin's turn end clears that name. A store write newer than the drop of the named hold (the session goes on in another server, or the service's next start continues it) ends the yield (#1095). **Known limit** without the plugin, or for a writer killed while the daemon was down (a running turn's plugin holds again within 5 s of a restart): while any server holds the store, every busy row reads live, also one whose own private server was killed (only the next service start continues that turn). A writer killed with no other server of the store reads not live. A TUI, `mini` (the minimal interactive client) or `run` with `-s <id>` / `--session <id>` of a top-level session names it as its terminal (`terminal: view`, `terminalPid`), not its writer; a client with `--fork` names none (it makes a new session whose id the argv does not give); a bare TUI, `acp`, `run` with no `-s`, other subcommands, `opencode-pty` and the `claude` child name nothing; of those, only `acp` counts as an unmatched live process (a client with no `-s` writes nothing: its server holds the store, #1073) (`Invocation` in `extensions/opencode/processes.py`; [opencode-column](../research/opencode-column.md) §4, §5; measured on v2.6.6, 2026-12-21). A session hage created is live while its own `opencode acp` lives, which the daemon holds; that acp's `serve --stdio` holds hage's store, not the configured one, so it gives no row (#1013) |
| Process signature | `claude` (or under `node`); no live file; hage's model calls with `--no-session-persistence` do not match (`ClaudeSignature`); a process whose heartbeat says `entrypoint: "opencode"` does not match, so it is not an agent hage cannot name (#1012) | `omp` under `bun`; `*.jsonl` | `pi` under `node`; `*.jsonl` | native `agy`; `*/antigravity-cli/presence/*.lock` | native `codex` (the daemon's argv[0] is a full path); `*/thread-writer-locks/*.lock`, `*/sessions/*/*/*/rollout-*.jsonl`; the updater `codex app-server daemon …`, `codex sandbox …`, and a managed daemon without an open rollout do not match (`CodexSignature`, measured 0.167.0, 2026-11-10) | `cursor-agent` or `agent`, or a node running `…/cursor-agent/versions/<v>/index.js`; `worker-server` is left out; `live_files` `*/chats/*/*/store.db`. Linux (measured 2026-12-03, cursor-agent 2026.12.02-8b70b6c, [cursor-linux §5](../research/cursor-linux.md)): argv is `…/cursor-agent --disable-sigusr1 --use-system-ca …/versions/<v>/index.js [args]` and matches; `ps -o comm` is `MainThread`, so a match on comm would fail | `OpencodeSignature`: `opencode` or `opencode-cli` (the desktop app's service; `ps` splits a path with a space, such as `…/Application Support/…/opencode-cli`, which the signature reads as one path: a piece that ends in `/opencode` or `/opencode-cli` when the joined path is an executable file, #1134, #1148; **known limits**: a path with two spaces in a row or a tab is not read, since `ps` joins argv with one space; a split-path binary that was deleted while it runs, such as an old desktop CLI version after an update, is not read); `live_files` `*/opencode*.db`, and `holds()` also keeps the exact configured store (`OPENCODE_DB` of any name, read at each sweep). `matches()` is true only for `acp` and a client that names a session with `-s` (TUI, `mini`, `run`): a client with no `-s` or with `--fork` writes nothing, since its server claims the busy row (#1073); an idle server and a subcommand that runs nothing (`models`, `service`) are never an unnamed live agent (codex #539). `opencode-pty` and the `claude` child are not `opencode` programs ([opencode-column](../research/opencode-column.md) §5) |
| Recognized only by files under its own home (#419, `foreign_home_problems`) | yes: the heartbeat is read from `~/.claude/sessions` of this `HOME` only | yes: a held transcript counts only when `files.owns` it | same as omp | yes since #419: a presence lock only in `<home>/presence`; a process that holds one only elsewhere is not this home's; an argv `--conversation <id>` only when `conversations/<id>.db` or `brain/<id>` is under this home. Before #419 a `verify` instance adopted 8 live agy sessions of the real home (measured 2026-11-01) | yes since #419: a lock only in `$CODEX_HOME/thread-writer-locks`, a rollout only when `files.owns` it; `codex resume <id>` looks up the rollout under this home only | yes: the store must sit under the adapter's own chats root (realpath) | yes: only a server that holds the configured store (real paths compared) writes its sessions, and a client names a session only when it is a top-level session of that store; a server of another store gives nothing |
| Tool start / end | `tool_use` block / `tool_result` block in a `user` record | `toolCall` block / `toolResult` **message role** | same as omp | `tool_calls` in `PLANNER_RESPONSE` / `GENERIC` record; no call id, call `i` of step `s` ends at step `s+1+i`; `RUNNING` = moved to background ([agy-column §10](../research/agy-column.md)) | `response_item` `function_call` / `custom_tool_call`, ended by `function_call_output` / `custom_tool_call_output`, paired by `call_id`; `tool_search_call` / `_output` the same; `web_search_call` and `image_generation_call` are one record each (start and end, id = `id` or `<type>-<ordinal>`). `item_completed` turn items are not read (`codex_updates`) | store: one step per call, written at its end, with `tool_call_id`, `started_at_ms`, `completed_at_ms`; JSONL: `tool_use` only, so the end is synthesized (`completed`, empty result) | `session_part` `type=tool` with `call_id` and `state.status` `running` → `completed` or `error`: written when the call starts and rewritten in place at the end, so one part gives a `tool_call` and, once it ended, a `tool_call_update`; a read sends each change once ([opencode-column](../research/opencode-column.md) §6, v2.6.6, 2026-12-21) |
| Tool `effect` (message feed, #323) | `_CLAUDE_EFFECTS`: `Write`, `Edit`, `MultiEdit` (`file_path`), `NotebookEdit` (`notebook_path`) → write; `Read`, `Grep`, `Glob`, `LS` → read; `Bash`, `BashOutput`, `KillShell` → run; `WebFetch` → fetch; `WebSearch` → search. Measured 2026-10-25, claude 2.1.285 | `_OMP_EFFECTS`: `write` (`path`), `edit` (one patch `input`, a `[path#hash]` line per file; `_omp_patch_paths`) → write; `read`, `grep`, `find`, `ls`, `glob` → read; `bash` → run; `fetch`, `web_fetch` → fetch; `web_search` → search. Measured 2026-10-25, omp 17.4.0 | same map; pi's `edit` names its file in `path`. Measured 2026-10-25 on pi transcripts, pi 1.1.0 installed | `_AGY_EFFECTS`: `write_to_file`, `replace_file_content`, `multi_replace_file_content` (`TargetFile`), `write_file`, `edit_file` (`Path`) → write; `read_file`, `view_file`, `view_file_outline`, `view_code_item`, `list_dir`, `grep_search`, `find_by_name`, `codebase_search` → read; `run_command`, `command_status`, `send_command_input` → run; `read_url_content`, `view_content_chunk` → fetch; `search_web` → search. Measured 2026-10-25, agy 1.4.7 (it writes both name sets) | `_CODEX_EFFECTS`: `exec_command`, `write_stdin`, `shell`, code-mode `exec` → run; `view_image` → read; `web_search_call`, `tool_search_call` → search; `apply_patch`, or an `exec` script that calls `tools.apply_patch`, → write, paths from its `*** Add/Update/Delete File:` lines. Measured on 129 rollouts, 0.164.0, 2026-10-30 | `EFFECTS_BY_TOOL` (`extensions/cursor/transcripts.py`): Shell, AwaitShell, WriteShellStdin → run; Read, Grep, Glob, Ls, ReadLints, SemSearch → read; Edit → write part; Write, Delete → write whole; WebFetch, Fetch → fetch; WebSearch → search; the rest → other. Gaps: the feed re-sends the whole chat on each store change (#861) | `EFFECTS_BY_TOOL` (`extensions/opencode/transcripts.py`): shell → run; read, glob, grep → read; write → write whole `path`; edit, patch → write part `path`; webfetch → fetch; websearch → search; the rest `other`. Only `shell` and `write` are measured; the other names are from the source ([opencode-column](../research/opencode-column.md) §6) |
| Shell command line (artifacts evidence, #357) | `Bash` `rawInput.command`; the record's `cwd` | `bash` `rawInput.command`; the session's cwd | same as omp | `run_command` `rawInput.CommandLine` and `rawInput.Cwd` (quoted JSON strings, unquoted by `agy_arg`) | `exec_command` `rawInput.cmd` and `rawInput.workdir`; in code mode both are read out of the `exec` script (`tools.exec_command({cmd: …, workdir: …})`) | `command` in `rawInput`; the folder in `working_directory` (`cwd_keys`) | `command` in `rawInput`; no folder per call, so the session's `directory` (§6) |
| Written or edited (`write`: `whole` / `part`, #324) | `Write` → whole; `Edit`, `MultiEdit`, `NotebookEdit` → part. Measured 2026-10-25, claude 2.1.285 | `write` → whole; `edit` → part. Measured 2026-10-25, omp 17.4.0 | same as omp. pi 1.1.0 | `write_to_file`, `write_file` → whole; `replace_file_content`, `multi_replace_file_content`, `edit_file` → part; paths in tool input and agent text can be `file:///` URIs. Measured 2026-10-25, agy 1.4.7 | a patch of only `Add File` → whole, else part. Measured 2026-10-30, 0.164.0 | store `Edit` `args.path` (measured, 2 edits) and `Delete` `path`; JSONL `Write` `{path}` (measured, a new file); no JSONL `Edit` is `part`: no `Edit` call is in the owner's transcripts (their other tools are), so the JSONL claims nothing for it | `write` input `path` (measured, a whole file); `edit` and `patch` `path` are from the source only, not measured |
| Tool result text (`rawOutput`, #323) | `tool_result` `content` (a string, or text blocks joined). claude 2.1.285, 2026-10-25 | `toolResult` message `content` text blocks. Measured 2026-10-25, omp 17.4.0 | same as omp. Measured 2026-10-25 on pi transcripts, pi 1.1.0 installed | `GENERIC` record `content`, a string (with agy's "Created At" header). Measured 2026-10-25, agy 1.4.7 | `output`, a string or `input_text` blocks joined. Measured 2026-10-30, 0.164.0 | store: `stdout` and `stderr` of a shell call, `content` of a read, `diff_string` or `message` of an edit, else the text fields; JSONL: none, so empty (`rawOutput` is present, the text is not) | `state.content[].text` of a completed call, else `state.error.message` of a failed one; the shell exit code in `state.metadata.exit` is not read |
| Message cwd (#323) | each record's own `cwd` (`_meta.cwd`). claude 2.1.285, 2026-10-25 | none per record (only the `session` head has `cwd`): the session's. Measured 2026-10-25, omp 17.4.0 | same as omp. Measured 2026-10-25, pi 1.1.0 installed | none per record: the session's (workspace). Measured 2026-10-25, agy 1.4.7 | a call's `workdir` (`_meta.cwd`); other records: the session's. `turn_context.cwd` is per turn, but the normalizer sees one record, so it is not carried to the turn's records (gap) | a shell call's `working_directory` only; the session's cwd otherwise | the session's `directory`; no part carries a folder ([opencode-column](../research/opencode-column.md) §6) |
| In-flight marker | none | `custom` `tool_execution_start`, with `intent` | same as omp | none; `toolAction` on each call | none (no `exec_command_begin` on disk); a call is on disk before it ends (measured, `sleep 8`) | none: a call is on disk only after it ends (`docs/research/cursor-column.md` fact 3) | the `running` tool part, until it is rewritten ([opencode-column](../research/opencode-column.md) fact 4). A dead writer's row looks the same (fact 1), so liveness needs the writer's process (`recognize_processes`, #1011) |
| Exit marker | none (the exit writes a `last-prompt` record ~1.8 s before the process ends, #157) | `custom` `session_exit` (`normal`, `fatal`, `signal`), written by omp core before the process ends | none: pi 0.80.3 writes no exit record at SIGTERM or `/quit` (#157) | none (SIGTERM checkpoints the conversation `.db` before the exit) | none: `/quit` and SIGTERM write nothing | none: SIGTERM and Ctrl-C write nothing (§7) | none: Ctrl-C writes nothing ([opencode-column](../research/opencode-column.md) §7) |
| Compaction | two records: `system` `compact_boundary`, then a `user` record with `isCompactSummary` that holds the summary (21 of 21 a string); both become `compaction` (`claude_updates`, #49) | one `compaction` record, summary in `summary` (`omp_updates`, #49) | same as omp (measured on 24 pi files) | `CHECKPOINT` record, summary in `content` (517 of 519 open with "have been truncated"; `agy_updates`, #49) | `compacted` (`message` empty in 7 of 7; the summary is `encrypted_content`) → `compaction` with no text; `replacement_history` and `ContextCompaction` are not read | store root `6 summary` with its archive `13` (`_summarized`, `chat_updates`, #807): a `compaction` update after the last turn whose query the archive holds, matched in order (none matched: after the last turn). Measured 2026-11-30 on cursor-agent 2026.11.22-e9042b2 ([cursor-column §7](../research/cursor-column.md)); the JSONL has no compaction record | `session_message` `type=compaction`: first written not done, then rewritten with `status: completed` and a `summary`; a completed one is a `compaction` update. Measured for `/compact` ([opencode-column](../research/opencode-column.md) §7, v2.6.6, 2026-12-21); automatic compaction not measured |
| Replay from the latest compaction (#267) | needs `compaction` with `_meta.offset`; measured 2026-10-21 on a 33.6 MB transcript, 6 compactions: 3,896 + 1,328 replayed updates became 1 + 713 | shared JSONL reader (`read_delta`) stamps the offset; not measured. A "Remote compaction" stub is passed over (`REMOTE_STUB`): the replay starts at the summary before it | same as omp | same reader stamps the offset; not measured | shared reader stamps the offset; not measured | yes: the store's summary update has `_meta.offset` (#854), and a replay from it reads the whole store (a store read is whole, so no bytes are saved). The journal cut from the summary is built (#868): a store turn's `transcriptSize` is `journal_position`, the next turn's offset. Not measured on a real chat | yes: the compaction update has its offset (`latest_compaction`), and a replay from it reads the session from its start with `reset`, as cursor does: `_read` takes the resume point from the cursor's `mark`, not its `offset` |
| Latest compaction from the end (`latest_compaction`, #653) | `FileSource.compaction_markers` `"subtype":"compact_boundary"` and `"isCompactSummary":true` (both records of a compaction; the search walks back from the summary to its boundary). Equal to the forward scan on 5 of 5 compacted transcripts (16-118 MB; 118 MB: first scan 1.67 s → 0.09 s). claude 2.1.311, 2026-11-20 | `"type":"compaction"`; a "Remote compaction" stub is passed over, and one just before the summary is kept, as the forward scan does. Equal on 5 of 5 (23-54 MB). omp 18.22.2, 2026-11-20 | same marker as omp. Equal on 5 of 5 (41-300 MB; 300 MB: 2.5 s → 0.02 s). pi 1.1.0, 2026-11-20 | `"type":"CHECKPOINT"`. Equal on 5 of 5 (1.0-1.6 MB). agy 1.5.13, 2026-11-20 | `"type":"compacted"`. Equal on 5 of 5 rollouts (2.8-5.8 MB). codex-cli 0.169.0 installed, 2026-11-20 | store: `latest_compaction` returns the summary's offset (#867), found by reading the whole store, so there is no backward search. Root `6 summary` after the archived turn (`cursor-column.md` §7). JSONL: none, no compaction record. Not measured on a real chat | `latest_compaction`: the newest completed `compaction` message by `seq`, found without a read of the earlier turns; it returns the offset of its update |
| Branches in one file | `uuid`/`parentUuid`; a `parentUuid` repeats in 124 of the newest 400 files, cause not checked. A handoff walks back from the leaf, not in byte order ([pi-fork-compaction](../research/pi-fork-compaction.md)) | `id`/`parentId` tree (`/tree`, `branch_summary`); 1 of 206 files branches | same as omp; 0 of 300 files branch | none: a flat step list | none in one file (`thread_rolled_back` is read from no record; 0 in 129 files); a fork is another file whose history starts in the parent's (`history_base`), read first by `read_records` (the handoff) | no: `/fork` copies the store to a new chat folder with the title `<title> (forked)` (measured §7) | no: `run --fork -s <id>` makes a new session with `fork_session_id` ([opencode-column](../research/opencode-column.md) §7) |
| Reported title | `ai-title` record (`aiTitle`) | `title` record | same as omp | model-made, not in the transcript; `conversation_summaries.db` `title`, opened in place with `mode=ro`, one query for all rows cached on the `.db` + `-wal` stat, through the optional `reported_title` (`extensions/agy/summaries.py`, #101, #111). A missing column or a read error: no title, no cwd, one log line per daemon run | not in the rollout: the last line for the id in `session_index.jsonl`, else `state_5.sqlite` `threads.name` (`mode=ro`, columns `id`, `name` guarded), cached on their stat (`extensions/codex/titles.py`, #380). 5 of 24 named threads had no index line (measured 2026-10-30) | yes: `meta.json` `title`, model-made after the first TUI turn, none for `-p` (`reported_title`, read again only when `meta.json` changes) | yes: `session_v2.title`, null until a model side call 4-10 s into the first turn; `reported_title` reads the cache that each listing fills, so no store is opened on the daemon's loop (concern 30) |
| Human-written marker | `origin.kind: "human"`, with gaps. Normalized as `provenance` on each `user_message_chunk` (`_claude_source`, #94): `human` (origin human, or `promptSource: sdk`); `skill` (`<command-message>` / `<command-name>`, no origin); `scheduled` (`turnOrigin: scheduled`, or no origin + `queuePriority: later` + a command: a `/loop` wakeup before 2.1.285); `follow-up` (task notification, `peer`, `auto-continuation`, "Another Claude session sent a message:"); `subagent` (`isSidechain`, `<teammate-message`); `injected` (`isMeta`, interrupt text, local command output); else `unknown`. Measured on 114.5K records ([turn-boundaries](../research/turn-boundaries-per-agent.md)) | `attribution: "user"` → `human`, `"agent"` → `subagent`. The `developer` role → `injected`, never agent text (its "You stopped with N incomplete todo" continuation → `follow-up`). `custom_message`: `skill-prompt` → `skill`, text = the command as typed (`/<details.name> <details.args>`); `async-result`, `goal-continuation` → `follow-up`; others → `injected` | none: every user message → `unknown`; `custom_message` → `injected` (the omp normalizer) | `USER_INPUT` + `source: USER_EXPLICIT` → `human` (else `unknown`), the `<USER_REQUEST>` body; `SYSTEM_MESSAGE` (a background task is done) → `follow-up`; a `SYSTEM_MESSAGE` from a schedule's task (a fire) → `scheduled`, with its step as `recordId` (#761); `EPHEMERAL_MESSAGE` (plugin and hook text) → `injected` | `internal_chat_message_metadata_passthrough.content_item_metadata[i].provenance.type` per content item: `user` → `human`, others (`agents_md`, `harness`, `skills`, `tool`, `model`) → `injected`; `<subagent_notification>` / `<task-notification>` → `follow-up`. With no metadata (older rollouts): known start tags → `injected`, else `human`. `developer` messages are left out, but a hook's text (`harness`, `hook: true`) → `injected` | store: `user_message.mode` 1 is `human`, `is_simulated_msg` is `injected`, neither is `unknown`; JSONL: `unknown` for all (no mark) | `user` message → `human`; `synthetic` → `injected`, or `subagent` when `metadata.source` is `subagent` ([opencode-column](../research/opencode-column.md) §8) |
| End-of-turn marker | `stop_reason: end_turn` → `turn_end` `completed` with `messageId`: one per content-block record, so the same id is one end; a later record of it moves the end and, with a new final text, tells `turn.ended` again (#524). Measured on 2.1.316, 2026-11-09: the final message is often a `thinking` record, then a `text` record, with the same id and each with `end_turn` (real test `test_a_claude_final_message_is_one_end_turn_record_per_content_block`). The other agents write the text and the end in one record (omp, pi, agy) or the text before the end (codex). An interrupt record (`interruptedMessageId`, or text "[Request interrupted by user") → `turn_end` `interrupted`. `turn_duration` is CLI only and not read ([turn-boundaries](../research/turn-boundaries-per-agent.md)) | `stopReason` `stop` → `completed`, `aborted` → `interrupted`, `error` → `error` unless `retryRecovery.status: recovered`. A normalizer sees one record, so an `error` that a retry follows is still emitted: the turn scan reopens the turn (#93) | same as omp | none; a `PLANNER_RESPONSE` with no `tool_calls` → `turn_end` `inferred` | `event_msg` `task_complete` → `completed` (`error` when it has `error`); `turn_aborted` → `interrupted` | the transcript's last record, when it is `turn_ended` (`success`, `error`, `aborted`), ends the store's last turn (`_turn_end`, #807; the transcript keeps that record for the last turn only); each other turn ends `inferred`; a created chat has no transcript, so its ACP turn end (`end_turn` → `completed`, `cancelled` → `interrupted`, a refusal or error → `error`) ends its store's last turn (#866); a turn still running has no marker; a later ACP turn can end `end_turn` with thoughts and no reply text, in the stream and the store alike (`composer-2.5`, measured 2026-12-23 on cursor-agent 2026.12.04-3564be9 and 2026.12.15-99da7c2, with and without hage, #1069), and hage reads it as a turn with no final text (`completed` when it is the store's last turn) | an `idle` message: `succeeded` → `completed`, `failed` → `error`, other → `inferred`; each `idle` ends a turn and the next message starts the next. A killed writer writes none ([opencode-column](../research/opencode-column.md) §8) |
| Reported model, records (`reported_model`, #599) | see Control | see Control | see Control | see Control | see Control | none: the JSONL names no model, and the store's `meta.lastUsedModel` is one value per chat (set in 10 of 25 stores here; no turn names a routed model), so `reported_model` is not set. Measured 2026-11-30 | reader (`extensions/opencode/readers.py`, #1087): `records_backwards(path)` gives one record, the newest `assistant` message whose `data.model` has an `id`, else the `session_v2.model` column; `reported_model(record)` reads `{id, providerID, variant}` as `providerID/id` and effort `variant` (`default` or none: no effort). A `model-switched` message (`{model{id, providerID, variant?}, previous?}`, written by a change of the model with or without a later turn; `previous` is not read) counts as an `assistant` message: the newest of the two wins (#1093). Each record names the whole model, so one record is enough. v2.6.6 ([opencode-column](../research/opencode-column.md) §8, [opencode-acp](../research/opencode-acp.md) §7) |
| Reduced fidelity, when the store fails its guard (#786) | n/a: no store fallback | n/a | n/a | n/a | n/a | `fidelity` (`extensions/cursor/adapter.py`, #807): `reduced` when `chat_updates` raises on the chat's store, cached on `store_cursor`; a chat with no store but a transcript is `reduced` too (#780). The row field `fidelity` (`session.list`, `session.read`, hinted in `_world_of`), `hage ls` "reduced fidelity", the `hage read` line and the web panel's facts. Measured 2026-11-30 on cursor-agent 2026.11.22-e9042b2: the guard reads a 392 KiB store in 8 ms | none: the store is the whole record. A store that fails its guard is refused (`OperationUnavailable`), not read in part (`WITHOUT`) |
| Steering marker | `attachment/queued_command` holds the full text: `commandMode: prompt` with a human (or no) origin → `steering`; `task-notification` → `follow-up`. 3 of 336 are also written later as a `type: user` record (sent during the turn, delivered after it) ([turn-boundaries](../research/turn-boundaries-per-agent.md)) | `steering: true` → `steering` | none (position only: the turn scan's rule, #93) | none (position only: the turn scan's rule, #93) | none (position only: `steers_by_position`) | none marked: a typed message mid-turn is a turn of its own (§8); `steers_by_position` | not measured ([opencode-column](../research/opencode-column.md) §8) |
| Turns (turn scan, `hage activity`) | each record's start byte (`_meta.offset`, shared reader); `fixture_problems` scans the fixture | same as claude | same as claude | same as claude | same as claude | the transcript fallback: yes. The store, read first, carries turn offsets (#854), so a store-read chat has turns; a created chat (store only) has them too (#860) | yes: `_meta.offset` is `(turn + 1) << 32 \| message index << 12 \| place`, so an offset never moves when a later row is written; the cursor is a snapshot key of the session's own rows (`extensions/opencode/store.py`) |
| Record timestamp | ISO `timestamp` | ISO `timestamp` | ISO `timestamp` | ISO `created_at`, seconds (stamped by `agy_updates`) | ISO `timestamp`, milliseconds, `Z` | store: epoch milliseconds on each user message, step and call (`_meta.timestamp`); JSONL: the minute of a user `<timestamp>`, nothing for a text or a call (exempt in `UNSTAMPED`) | epoch ms of each message (`data.time.created`) and each part (`state.time`), sent as seconds in `_meta.timestamp` |
| hage's own calls filtered | yes, `--no-session-persistence` | not needed | not needed | not needed | not needed: hage's own `codex app-server` holds its thread's lock and rollout, and the sweep takes it as the driven session's writer, not a second one (real test, #383) | none needed: hage's one Cursor call that the chat folders could see, `cursor-agent --list-models`, wrote no store (chat folders counted before and after, 2026-11-30) | none needed: the sessions hage creates are in hage's own store, and they are its created rows; hage runs no other OpenCode command (the doctor reads the stores with SQLite, read-only). The Claude Code transcripts that the `claude-agent` provider writes under `~/.claude/projects/` are not filtered here (the claude-agent filter is #1012) |

### Control

| Feature | claude | omp | pi | agy | codex | cursor | opencode |
|---|---|---|---|---|---|---|---|
| Presence (#672, `presence`) | binaries `claude` and `claude-agent-acp`; data `~/.claude/projects` | binary `omp`; data `~/.omp/agent/sessions`, `~/.omp/run/daemons` | binaries `pi` and `pi-acp`; data `~/.pi/agent/sessions` | binary `agy`; data `~/.gemini/antigravity-cli` | binary `codex`; data `$CODEX_HOME` or `~/.codex`, then `/sessions` | binary `cursor-agent`; data `$CURSOR_DATA_DIR` or `~/.cursor`, then `/projects`, and the chats folder | binary `opencode`; data the user store (`$OPENCODE_DB`, else `$XDG_DATA_HOME/opencode/opencode.db`) |
| Control surface | ACP via `claude-agent-acp` (`HAGE_CLAUDE_ACP`) | `omp acp` (`HAGE_OMP`) | ACP through the third-party `pi-acp` 0.0.34 (`HAGE_PI_ACP`), which runs `pi --mode rpc` (`HAGE_PI`, ≥ 0.81) per session; hage sets `PI_ACP_PI_COMMAND` ([pi-acp §#155](../research/pi-acp.md)) | `agy --input-format stream-json --output-format stream-json -p=`, one long-lived process per session, one stdin line per prompt; an `AgySession` (`extensions/agy/session.py`), no ACP; `HAGE_AGY` names the binary ([agy-stream-json](../research/agy-stream-json.md), #100, built in #103) | `codex app-server` (stdio JSON-RPC; `[experimental]` in 0.164.0), one process per session, behind a `CodexSession` (`extensions/codex/session.py`, built in #383); `HAGE_CODEX` names the binary. `clientInfo.name` `hage` is the rollout's `originator` | `cursor-agent acp` (stdio JSON-RPC, protocol 1), one process per session, behind a `CursorSession` (`extensions/cursor/session.py`); `HAGE_CURSOR` names the binary. The root flags go before `acp` ([cursor-acp §1](../research/cursor-acp.md), #789). A model the `--list-models` list does not name is refused before a create's spawn (a resume sends its stored or typed model as typed, and cursor-agent refuses an unknown one when it loads the session, #1061); a spawn whose `initialize` is not answered in 20 s, or a session cursor refuses, is an error with cursor's stderr (`spawn(intercept=)` in `adapters/acp_client.py`, #808). Linux (measured 2026-12-03, cursor-agent 2026.12.02-8b70b6c, [cursor-linux §3](../research/cursor-linux.md)): `acp --help` exits 0 and is hidden from `--help`; `initialize` is answered with no sign-in | `opencode acp` (stdio JSON-RPC, protocol 1), one process per session, behind an `OpencodeSession` (`extensions/opencode/session.py`, #1013); `HAGE_OPENCODE` names the binary. The process gets the four XDG folders under `<hage home>/opencode/` and none of the caller's `OPENCODE_*` variables (`process_env` in `extensions/opencode/home.py`), so its store, config and saved rows are hage's, not the user's. It starts its own `opencode serve --stdio --port 0` and never joins the user's shared service ([opencode-acp](../research/opencode-acp.md) §1). An `initialize`, `session/new`, load, resume or fork that is not answered in 30 s, or that OpenCode refuses, is an error with the last lines of its stderr (`_answered`). At each create, resume and fork hage writes its plugin, `hage.ts`, into that config home (`_write_plugin` in `adapter.py`, only when the text differs, through `os.replace`), so the private server sends a fire's asks to hage (#1183) |
| Create, prompt, cancel, resume | yes, app-created only | yes, app-created only. Config: `set_config_option` after `session/new`, `session/resume` or a fork, model first; hage's `effort` is omp's `thinking` (omp refuses `effort`, #592) | built (#155): create, prompt, cancel, resume on app-created only. Resume = `session/load` (no `session/resume`), in the transcript header's cwd (pi-acp takes any cwd); its replay is dropped unless asked. No `set_mode` (pi-acp's is the thinking level). Config (#592): `set_config_option` after `session/new` and `session/load`, model first; hage's `effort` is pi-acp's `thought_level`. It writes a `model_change` / `thinking_level_change` entry in the session file and never pi's `settings.json` (#552). A failed turn comes back `end_turn`; hage reads `stopReason: error` from the transcript and fails the turn. pi-acp's own text (startup notes, queue notes) is dropped (`PiUpdates`) | built (#103): create, prompt, cancel, resume on app-created only; no `set_mode`, `load`. Config: `--model`/`--effort` at spawn; `set_config` (#596) restarts the process before the next turn. **Cancel restarts the process**: SIGINT (agy has no per-turn cancel), wait for exit, start again with `--conversation <id>` and the same argv; the session stays `alive`, the turn and queued prompts end `cancelled`. Stop: stdin EOF if idle, SIGTERM in a turn. Exit before `init` or during a turn: `OperationUnavailable` with agy's error; an exit during the session sends a hage-only `session_exit` update (`kind: fatal`), the daemon marks it `exited-crashed`, and the next prompt resumes. An exit right after an error `result` is agy's own end of a failed turn ("Spend cap breached", measured 2026-12-13), not a crash: the session stays `alive`, agy starts again with `--conversation`, and prompts sent after that `result` go to the new process (`AgySession._go_on`). Cancel while idle does nothing. Resume with `replay` is refused (agy prints only new steps). Measured on agy 1.3.1 (#103): after every restart, also one after a clean EOF, agy adds a `SYSTEM_MESSAGE` step ("subagents and background tasks have been stopped") before the reply; the cut reply of a cancelled turn stays in the conversation. Live `step_update`s go through `agy_stream_updates`: `text_delta` → `agent_message_chunk`, a `tool` step → `tool_call` (id = step index) then `tool_call_update` at `DONE`; user input is not echoed | built (#383): create, prompt, cancel, resume and fork on app-created only; `set_config` (#595) keeps the change for the next `turn/start`; no `set_mode`, `load`. `thread/start`, `thread/resume {threadId}` or `thread/fork` in a new process; a turn is `turn/start`, its end `turn/completed` (`completed` → `end_turn`, `interrupted` → `cancelled`, `failed` → the prompt fails with codex's error). **Cancel** = `turn/interrupt`, sent only while a turn runs and its reply never awaited (on an idle thread it gets no reply until the next turn ends); a command the turn started runs on (#376); queued prompts end `not_sent`. Stop: stdin EOF (exit 0), a kill after 5 s. An exit hage did not ask for sends `session_exit` (`fatal`); the next prompt resumes. Resume with `replay` is refused. Live updates come from turn items, keyed by the item id (an approval names it; the rollout's `call_id` differs): `commandExecution` → `exec_command`, `fileChange` → `apply_patch` (a write with its paths), `mcpToolCall`, `dynamicToolCall`, `webSearch`; `agentMessage` and reasoning-summary deltas; `userMessage` items are not echoed. Config: `model` (on the thread), `effort` (on each turn). Measured on 0.164.0, 2026-10-30 | built (#789): create, prompt, cancel and resume on app-created only. `session/new`, `session/prompt`, `session/cancel`, `session/load` (replay before the reply). No `session/resume`, no fork ([cursor-acp §2–3](../research/cursor-acp.md)) Fixed (#813): `check_create` runs before the session row is made, so a `--model` the list does not name leaves no row. Linux (measured 2026-12-03, cursor-agent 2026.12.02-8b70b6c, [cursor-linux §3](../research/cursor-linux.md)): with no sign-in, `session/new` answers `-32000 Authentication required`; no Linux session is created, and the Linux sign-in is not measured | built (#1013): create, prompt, cancel, resume and fork on app-created only. `session/new`, `session/prompt`, `session/cancel`; resume by `session/load` when hage wants the replay (its frames are marked `replay`), else `session/resume` (no replay). After the start and at each resume, hage states the model, then the effort, then the mode. The model is always pinned: the catalog can grow about 8 s after `session/new`, and a new session's default model follows the store ([opencode-acp](../research/opencode-acp.md) §1, §7). A session of the user's store is not resumed: hage's folders cannot see that store. `refuse_resume` says so from the row's path, else the listing, else the origin (it opens no store on the daemon loop), and the daemon refuses a resume, a prompt, a setting, a mode, a cancel, a stop and a take-over of such a row before any process starts or ends; `resume_session` also checks hage's store off the loop before the spawn. A missing binary is refused before the spawn (`probe`); a model or effort that OpenCode refuses ends the process |
| Prompt during a turn (#145) | queued FIFO, or folded into the turn at a tool boundary (turn 1 ends early with a guessed `end_turn`); true steer: `_session/steering` (`InitializeResponse._meta.steering`); hage sends it with `idleBehavior: promptRequired`; measured (#158): joins the running turn, no echo over ACP; 2.1.311 moves a running foreground `Bash` call to the background to take the steer (`backgroundedToDeliverMessage`), and the call goes on (#872) | cancels the running turn, then runs as a new turn; no steer over ACP. True steer through hage's extension in the `omp acp` process (measured #152): `pi.sendUserMessage(text, {deliverAs: "steer"})` during the turn joins it after the current tool batch (`steering: true`), one `end_turn`; no `user_message_chunk` for it; sent while idle it starts a run ACP never shows, so send it only during a turn and check `ctx.isIdle()` first ([omp-true-steer](../research/omp-true-steer.md)) | queued as the next turn by pi-acp; each prompt ends with its own `end_turn`; no steer over pi-acp (pi RPC has `steer`, unused) ([pi-acp §#155](../research/pi-acp.md)) | queued as the next turn, never a steer; a cancel ends queued prompts `cancelled` although they never ran (hage reports them `not_sent`, with their text) | hage's own FIFO queue (`send_during_turn = "queue"`): a `turn/start` during a turn would join it. A Send during a turn is a true steer, `turn/steer {expectedTurnId}` (`can_steer`); codex echoes it as a `userMessage` item, which hage does not show (the daemon shows what it sent). A steer while idle fails (`-32600`), so the Send starts a turn. Real test passed 2026-10-30 (#383) | hage holds the prompt FIFO behind the running turn (`send_during_turn = "queue"`); Cursor cancels a running turn on a second prompt, so hage never sends one. `cancel` ends the queued prompts unsent (`notSent`) [M] | hage steers first: `_session/steering` replies `injected` during a turn (the model answers it in the same turn, and OpenCode sends no `user_message_chunk` for it) and `promptRequired` when idle; `initialize` offers it in `_meta.steering.supported`. A prompt that hage does not steer waits in hage's FIFO queue (`send_during_turn = "queue"`), because OpenCode refuses a second `session/prompt` with `-32603` ("Session already has an active ACP prompt"). `cancel` ends the queued prompts unsent (`notSent`). Measured on v2.6.6 ([opencode-acp](../research/opencode-acp.md) §3) |
| Modes | `auto` (default) and `bypassPermissions` ungated; others gate everything (`UNGATED_MODES`) | `MODES` map; the gate is on argv: `--approval-mode=yolo` (`auto`), else `--config=<omp_gate.yml>` (`approvalMode: null`, so omp's own yolo config cannot turn it off, #135) | `MODES` map: `auto` (default) no gate; `default` loads hage's gate extension (`pi_gate.ts`, `-e`) through a `PI_ACP_PI_COMMAND` script, one per home, pi path and gate in `$HAGE_HOME/pi/<hash>/` (#432) | agy's own names on argv at every spawn: `accept-edits` (default), `plan`; `--model`/`--effort` the same way. Never `--sandbox` or `--dangerously-skip-permissions`. No mode changes the gate (#100) | `MODES` (#379) on `pane_start`: `auto` = `-a on-request -s workspace-write -c approvals_reviewer="auto_review"`, `default` = the same with `"user"`, `bypassPermissions` = `-a never -s danger-full-access -c approvals_reviewer="user"` (all three from one table, `_MODES`); `terminal_mode` maps them back (also `--dangerously-bypass-approvals-and-sandbox` and `--approve-for-me`; for `never`, the policy and sandbox are enough); a session hage drives states the same three modes as params of `thread/start`, `thread/resume` and `thread/fork` (`APP_MODES`): `approvalPolicy`, `sandbox`, and `approvalsReviewer` (`user` in `bypassPermissions`, accepted with `never`: measured 0.164.0, 2026-10-30). No `set_mode` (#383) | `default` = the ACP gate, with `--trust` before `acp` (`plan` too): with no trust flag, `session/new` in a folder that Cursor has not trusted fails "Workspace Trust Required". `--trust` writes a marker that stays, `projects/<slug>/.workspace-trusted` in `CURSOR_DATA_DIR` (the user's `~/.cursor`, not hage's `CURSOR_CONFIG_DIR`), so a later `acp` with no trust flag in that folder passes `session/new` (#1057, measured 2026-12-23, 2026.12.15-99da7c2) and a later TUI shows no trust dialog (inferred, the same marker); `auto` (the default, as claude, codex, omp and pi, #808) and `bypassPermissions` = `--force` before `acp` (no gate; it trusts the folder for its process only and writes no marker); `plan` by `session/set_mode`, live only from a gated session (`default`, `plan`); a live switch to `plan` from `auto` or `bypassPermissions` is refused, and the message says to start the session in plan mode (#808: cursor accepts it, measured 2026-11-30, but the process keeps `--force`, so the plan's tool calls would run with no ask). The process keeps the gate it started with: a live change between `default` and `auto` is refused. `--auto-review`, `--sandbox` and `--mode` have no effect [M]. A plan turn writes `~/.cursor/plans/<name>.plan.md` in the real home, though the process runs with hage's own `CURSOR_CONFIG_DIR` (walk, 2026-12-01: one plan file per plan turn). A test home keeps it out of the live `~/.cursor`: its `HOME` is a scratch folder (the `cursor_home` fixture), since the plan follows `HOME`, not `CURSOR_CONFIG_DIR` (#863, measured 2026-12-03) | `MODES` (`extensions/opencode/session.py`): `auto` (agent `build`, no policy; the default, as cursor and omp), `default` (`build`, gated) and `plan` (agent `plan`, gated), set by `session/set_mode`. The gate is `policies` in `OPENCODE_CONFIG_CONTENT`: `experimental.tool.auto` deny on `*`, then allow on `question:*`. The last match wins, and a policy beats the user's rules and saved "always" rows ([opencode-acp](../research/opencode-acp.md) §4). The gate is fixed when the process starts: a live change between `auto` and a gated mode is refused, and the message says to start in plan mode or to resume in that mode; `default` and `plan` change live. No root flag reaches `acp`. In `plan`, OpenCode edits only `~/.opencode/plan/*` of the real `HOME` ([opencode-acp](../research/opencode-acp.md) §7). A fire's tool call asks under the same policy, but `opencode acp` listens for server events only while a `session/prompt` is open, so that ask comes through hage's plugin (#1183, row "Surfaces") |
| Resume linger | 5.0 s | 0.0 s | 0.0 s | 0.0 s (one process; hage waits for its own process to exit before it restarts it; an exit hage did not watch is not measured) | 0.0 s: one process. `thread/resume` right after a SIGKILL of hage's app-server works; the lock file stays, held by nobody (measured 0.164.0, #383) | 2.5 s: the acp exits 2.15 to 2.23 s after its stop and may write its store until then (cursor-agent 2026.12.15-99da7c2, measured 2026-12-22, #1048) | 0.5 s: a standalone TUI's private server exits 0.07 to 0.17 s after its stop (measured, #1021); `opencode acp` not measured. A load in a new process 0.28 s after a `SIGKILL` works, and the next prompt clears the busy mark ([opencode-acp](../research/opencode-acp.md) §2) |
| Writes after a daemon stop (#912; conversation mtime minus the mark's `at`) | at most 0.043 s alone, 0.183 s as the third of three sessions mid-turn (claude 2.1.311, claude-agent-acp 0.89.1, 2026-12-19) | none when idle (omp 18.22.2, 2026-12-19); mid-turn not measured: not signed in | not measured | 0.006 s alone, 0.193 s as the third of three sessions mid-turn (agy 1.6.0, 2026-12-19) | none when idle (codex 0.172.0, 2026-12-19); mid-turn not measured: not signed in | none when idle, and none alone in a 40 s shell call. At most 1.744 s (`store.db-wal`) with three sessions in a chain of 4 s shell calls. When these were measured (before #1171) the daemon stamped the mark before the stop: hage closed the ACP connection 0.07 to 0.15 s after the mark, and each `cursor-agent acp` process ended 2.15 to 2.23 s after it (one run; cursor-agent 2026.12.15-99da7c2, 2026-12-22). The mark is now stamped when the stop returns, so these numbers do not give the window. Not measured: how long Cursor takes to end a cancelled turn. | the session's own last activity counts, a write by another session of the store does not: core asks `member_written_at` for a member path (the greatest of `time_updated`, `time_idle` and the newest `session_message.time_created`), and a session with no row there counts as not written. Mid-turn (a 40 s shell call), `opencode acp` writes its last activity (`member_written_at`) 0.007 to 0.009 s after the mark, alone and as each of three sessions; nothing more in 25 s, and every mark stays at the next start (opencode 2.6.6, scripted model, 2026-12-26, #1169). No real model provider was used (a sign-in in the scratch home is not allowed), and that run stamped the mark before the stop. Not measured: a stop while the model streams |
| Conversation on disk from (`has_conversation`, #407) | the first prompt: `~/.claude/projects/<slug>/<id>.jsonl` (`transcript_for`). Before it, a resume over ACP fails `Resource not found: <id>` (measured claude-agent-acp 0.89.1, claude CLI 2.1.285, 2026-10-31: `session/new`, stop, resume in a new process, no prompt) | an omp that hage starts (`omp acp`): the session file at `session/new` (title, session and `model_change` lines, no turn), so `True`, and an ACP resume before the first prompt works (measured 17.4.0, 2026-10-31). An omp in a terminal: the first reply (`transcript_for`); before it, `omp --resume <id>` says "Session not found" (seen 2026-10-11, version not recorded; step 8) | the first reply (`transcript_of`); before it, `pi --session <id>` says "No session found matching" (seen 2026-10-11, version not recorded; step 8). A pi that hage starts over pi-acp also has no file before the first reply, but `session/load` of it succeeds: pi-acp keeps its own record (`~/.pi/pi-acp/session-map.json`) of the id and the planned file. A prompt after that load in a new process keeps the ACP id and writes the file at the planned path, but pi starts a new session in it: the header `id` is a new id, not the ACP id. So `pi --session <id>` says "No session found matching", and hage, which reads a pi file's id from its header (`omp_identity`), would take the file for another session. hage keeps `False` until the first reply (measured pi 1.1.0, pi-acp 0.0.34, 2026-11-01, #413) | an agy that hage starts: id at `init`, `brain/<id>/` made, no transcript until the first turn ([agy-stream-json §6](../research/agy-stream-json.md)); `agy --conversation <id>` resumes it before the first prompt: one prompt then ran with the same id, `SUCCESS`, and the transcript came at that turn (measured 1.4.11, 2026-10-31), so `True`. A TUI or pane agy has no id before its first prompt, so its row is not resumable | the first prompt ([codex-column §3](../research/codex-column.md)). Over `codex app-server`: `thread/start` makes the lock file, no rollout; `thread/resume` then fails "no rollout found for thread id" (measured 0.164.0, 2026-10-31, #407) | the first prompt (`acp-sessions/<id>/store.db`, in hage's config folder); a load before it fails `-32602` [M] Fixed (#813): `read_path_for` names the chat's store, so `session.read` (`hage read`, the page) reads a created chat. A store is no transcript: a turn scan reads its turn offsets (#854), a range read checks the store against its turns' snapshot, and a replay reads the journal, which starts at creation. Such a row is `readable`, with Activity, prose, artifacts, branch, handoff seed and turns (#860). | `session/new`: the row is in hage's store at once, and a load of a session with no prompt works (empty replay), so `has_conversation` is True for a session in hage's store ([opencode-acp](../research/opencode-acp.md) §2). It is False for a session known to be in the user's store, which hage's folders cannot load; `refuse_resume` gives that row's reason. A `session/close` of a session with no message deletes it, so a stop never sends one |
| Real-agent tests (`tests/test_real_agents.py`) | recall after `SIGKILL`; `Write` ask allowed. Not run yet: `claude-agent-acp` was not installed (2026-10-07) | recall after `SIGKILL`; `bash` ask denied. Passed 2026-10-07, omp 17.4.0 | recall after `SIGKILL`; `bash` ask denied. Passed 2026-10-12, pi 1.1.0, pi-acp 0.0.34 | recall after `SIGKILL` (mode `accept-edits`); `run_command` ask allowed through the test home's hook group. Passed 2026-10-10, agy 1.3.3 (#104) | recall after `SIGKILL` (mode `auto`, effort `low`); an escalation ask allowed (mode `default`); a steer; a fork; a real sweep finds no second writer. Each in a scratch `CODEX_HOME` with only `auth.json` (fixture `codex_home`). Passed 2026-10-30, codex 0.164.0 (#383) | `test_a_cursor_session_is_created_gated_and_resumed_in_a_new_process` (`test_real_agents.py`): an ask with Allow and Deny only, then a new process loads the chat; `test_a_cursor_plan_is_a_question_and_its_approval_is_accepted`: a plan is a Question, and its approval is accepted; `test_a_cursor_shell_ask_denied_is_not_run`: a Deny is sent back and the call does not run; `test_a_cursor_plan_rejected_is_a_question_and_the_turn_ends`: a Reject ends the turn (#790). Passed in the test home 2026-12-01, cursor-agent 2026.11.22-e9042b2. `test_a_cursor_chat_moved_to_a_pane_resumes_the_same_chat_after_sigterm` (#816, in tmux, no Herdr). `test_a_new_cursor_chat_lists_the_hage_skill_once_from_the_cursor_root` (#817): with the claude copy too, a new chat's store lists `hage` once, from `~/.cursor`. The run's HOME is a scratch folder (a Keychains link, and a read-only copy of the user's CLI state, since a bare HOME waits past the turn limit on plugin load). Passed 2026-12-01, cursor-agent 2026.12.01-2cce722. Not added: a new chat in a pane (its id needs Herdr's integration; walked in #818), a chat that a TUI wrote resumes in a second pane with `pane_start`'s argv and the same id, and SIGTERM ends the first TUI. Passed 2026-12-01, cursor-agent 2026.11.30-6facbbb. `test_a_cursor_run_reaches_its_hook_and_claudes_shim_steps_aside` (#864) runs under the scratch `cursor_home`, so its hook file is the scratch `~/.cursor/hooks.json`, and it passes with the live hage entries in place (2026-12-03, cursor-agent 2026.12.01-2cce722). Its first run syncs cursor's plugin repo over ssh, which hangs with no keys, so the scratch `.gitconfig` rewrites `git@github.com:` to https. `test_a_new_cursor_print_chat_lists_linked_plugin_duplicate_and_broken_skills` and `test_a_driven_cursor_chat_runs_a_script_skill_and_reads_a_linked_skills_file` (#874): the skill list of a print chat and of a driven chat, and a script-backed skill run. Written 2026-12-06 from measurements on 2026.12.04-3564be9. Both passed 2026-12-22 and 2026-12-23, cursor-agent 2026.12.15-99da7c2 (#876). The print-mode cursor tests and the #874 driven test pass `--model` `HAGE_CURSOR_TEST_MODEL` (default `composer-2.5`): 2026.12.04 refuses `auto-smart`. `test_a_driven_cursor_chat_with_no_model_shows_a_plan_refusal_as_an_error` (#877): a driven chat with no model ends its turn as an error with the plan refusal's text, and no reply shows it. Passed 2026-12-06, cursor-agent 2026.12.04-3564be9; skips on an account that answers normally. `test_a_stopped_cursor_session_ends_its_worker_and_what_the_worker_started` (#878) and `test_a_cursor_worker_whose_acp_died_without_a_stop_is_ended_by_a_sweep` (#888) pass on 2026.12.04-3564be9 (2026-12-06). `cursor` is a key of `AGENTS` (#1023): the shared recall after `SIGKILL` (mode `auto`, model `composer-2.5`) runs in the scratch `cursor_home`. Passed 2026-12-22, cursor-agent 2026.12.15-99da7c2. | `test_a_word_is_recalled_after_the_agent_is_killed_and_resumed[opencode]` (`AGENTS["opencode"]`): a create in `auto`, one prompt, `SIGKILL`, a resume in a new daemon, the word recalled. `test_a_fork_remembers_what_its_parent_was_told[opencode]`: the fork knows what its parent was told. `test_a_bash_ask_denied_is_not_run[opencode]`: in mode `default` the `bash` ask is denied, and the file the command would make does not exist. `test_opencode_steers_a_running_turn`: a second prompt during a `sleep` tool call is steered through `_session/steering`. They run under the `opencode_home` fixture: hage's four folders in the test home, signed in to `claude-agent` with `opencode auth login claude-agent --method claude-login --standalone` (no copied secret), model `claude-agent/haiku` (`HAGE_OPENCODE_TEST_MODEL`). Passed 2026-12-24, opencode 2.6.6. The control path is also tested on a fake `opencode acp` (`app/tests/fake_opencode_acp.py`; `test_opencode_session.py`, `test_opencode_daemon.py`, `test_opencode_processes.py`), and the read path on stores built from SQL (`app/tests/test_opencode_adapter.py`). The plugin has its own tests: `test_opencode_hook.py` (the installer, the doctor row and the table that reads its messages), `test_opencode_daemon.py` (the daemon side, with a stand-in for the plugin: the hold, the ask and its end in both orders, and that no hage action signals the held pid; it needs no bun, so it runs in CI) and `test_opencode_plugin.py` (the shipped file under bun in a fake OpenCode server, against a real daemon; skipped where bun is not installed). The verify walk `.agents/skills/verify/scripts/opencode_plugin.sh` runs the real v2.6.6 under `opencode acp` with a scripted model |
| Tested with (`just test-real`) | not tested yet | not tested yet | `pi` 1.1.0, 2026-12-19 | not tested yet | not tested yet | `cursor-agent` 2026.12.15, 2026-12-26 | `opencode` 2.6.6, 2026-12-26 |
| Fork | ACP `session/fork` (unstable) replies `{sessionId}` only: `session/resume` it before prompt or `set_mode`. Copies the transcript as it is, also mid-turn; a fork point (`_meta.jetbrains.air.fork`, `messageId` = last `end_turn` `message.id`) cuts at the last complete turn. CLI `--resume <id> --fork-session [--session-id <uuid>]` needs a model turn and writes no parent link ([session-fork](../research/session-fork.md), [native-fork](../research/native-fork.md)) | ACP `session/fork` (unstable) returns a session open on the connection. Refused while the same process runs a prompt; from another process it copies the file with the open tool call, so for a busy parent hage writes the fork itself, cut after the last complete turn (`omp_fork_copy`), and resumes it (measured, #146). Pass the parent header's `cwd` and check the fork's `parentSession` is the parent id: a missing source file gives an empty fork that reports success. CLI `--fork` ([native-fork](../research/native-fork.md)) | CLI `--fork <path\|id> [--session-id <id>]` only; pi-acp has no `session/fork`, so a child of a pi session starts blank | none outside the TUI | `thread/fork {threadId, lastTurnId?}` in a new app-server (#383): an idle parent whole; a busy parent cut at its last `task_complete` turn (`lastTurnId` is inclusive, #376), refused when it has none. The child's rollout has only `history_base` (the read path follows it). Real test passed 2026-10-30 (idle parent); a fork of a parent mid-turn in hage's other process is not measured. A thread that codex's shared daemon holds forks too, and the daemon keeps it (Fork into hage, walked 0.164.0, #384). CLI `codex fork <id>` needs no turn | none: `session/fork` gives `-32601` [M] | `session/fork` of a session in hage's store (#1013): a new id with `fork_session_id` set, and the parent's history ([opencode-acp](../research/opencode-acp.md) §2). A parent that runs a turn is refused, since the copy would carry the open turn (a busy fork is not measured); a session of the user's store is refused too. Model, effort and mode are stated after the fork. CLI `run --fork -s <id>` ([opencode-column](../research/opencode-column.md) §7) |
| Fork carries the parent's loop (#197) | yes: `CronCreate` jobs are session-only but rebuilt on `--resume`; every fork fires `system/scheduled_task_fire` with the parent's `taskId` (measured 2.1.285). Also over ACP (`session/resume`, SDK 2.1.293), with no `session/update` for the scheduled prompts' turns (claude-agent-acp 0.89.1 does stream them: see "Scheduled prompts over ACP"). The rebuild reads the `CronCreate` `tool_use` plus the record-level `toolUseResult` `{id, durable: false}` of its result; deleting that key in the fork stops it and keeps the conversation. `CLAUDE_CODE_DISABLE_CRON=1` also stops it, but per process and with `/loop` off ([claude-fork-cron](../research/claude-fork-cron.md)). **Dropped**: `drop_session_crons` deletes that key (and empties `session_cron_carry`) between `session/fork` and `session/resume` (#200; real-agent test passed 2026-10-16, SDK claude 2.1.293, CLI 2.1.285) | no: `/loop` (repeat the last prompt) is TUI memory only, `loopModeEnabled` set only by `handleLoopCommand` (code read, 17.4.0) | no fork | no fork (agy has wakes; not forkable by hage) | not measured | n/a (no fork) | [S] + row shape (#1089, v2.6.6): an automation keeps the creator's `session_id`, and its prompt target is pinned to the creator (`action.to.session`, measured), so a fork has a new id, lists no automation and receives no fire. The vh walk checks that the fork lists none and that the `automation` table is unchanged |
| Seed a child (handoff reader, #176) | `claude_records`: active branch by `parentUuid`, a compaction starts a new chain; reads outside cwd ask below the home folder, so hage passes `additionalDirectories` / `--add-dir` (measured 2026-10-12, claude-agent-acp 0.89.1) | `pi_family_records`: `parentId` branch, `compaction` + `firstKeptEntryId`; a "Remote compaction" summary is a stub; a gated child reads the handoff with no ask (measured 2026-10-12) | same as omp; a gated child reads with no ask (measured 2026-10-12, pi 1.1.0) | `agy_records`: flat list, `CHECKPOINT` is the summary; as a child not measured | `codex_records`: `response_item`s in order; a fork's records start with its parent's up to `history_base.end_byte_offset` (`CodexAdapter.read_records`); no summary (encrypted). As a child (`--start seed`): reads the handoff with one `exec_command` and no ask in `default` (the sandbox reads everywhere); walked 0.164.0 (#384) | yes: `records_reader` is `cursor_records` (`transcripts.py`): the transcript's user and assistant text and its calls, `turn_ended` skipped; `test_the_handoff_reads_the_transcript_text_and_calls` reads a transcript's records. A foreign chat is read from its transcript, a created chat from its store (`store_record`, #860); neither seed has tool result text | yes: `records_reader` is `opencode_records`: user and assistant text, calls, results and a compaction summary; `read_records` gives the records of a session |
| Slash commands in a view (`available_commands_update`) | at session setup (before the journal starts) and when the list changes; measured 2026-10-17, ~186 commands with skills | not measured | not measured | built by the adapter (#230): `AgySession` runs `agy -p /skills --output-format json` in the cwd beside each spawn (create, resume, each cancel restart; ~3 s, no model turn) and sends its skills, the scope after the description (built-in, plugin, project, user); a failed or slow run (30 s) sends none and logs one line. Skills only: the set is fixed at process start. Built-in `/help` commands on stream-json stdin end the process with exit 2 (measured agy 1.4.0, 2026-10-17, [agy-slash-commands](../research/agy-slash-commands.md)); hage refuses them before they reach agy (`refuse_prompt`, `CLI_COMMANDS`: 38 names, measured 1.4.0, #229) | built (#383): `skills/list {cwds: [cwd]}` once per process; enabled skills only, the scope after the description (`user`, `repo`, `system`, `admin`, or `plugin`). codex's own `/` commands are the TUI's: over the app-server a `/name` is model text (#376) | `available_commands_update` after `session/new` and `session/load`: skills and commands, no input hints [M] | `available_commands_update` after `session/new`, `session/load`, `session/resume` and `session/fork`: the built-ins, OpenCode's own skills, and the skills in `~/.claude/skills` and `~/.agents/skills` of the real `HOME`; no input hints ([opencode-acp](../research/opencode-acp.md) §6) |
| Agent-started turns (#231) | not measured: claude may start a turn after a background subagent's `<task-notification>`. claude-agent-acp 0.120.1 sends its own `/compact` to an idle session over 200K tokens (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`) 0.9 h after the last model request, when the prompt cache has a 1 h TTL and the rate-limit status is `allowed` (read in its source): the `Compact conversation` tool call opens a `from: "agent"` turn, and no `usage_update` with a cost comes, so `unprompted_turn_end` ends it at the compaction's report with `rawOutput.trigger: "idle"` (#1289). A failed idle compaction sends the `Compact conversation` `tool_call`, then a `tool_call_update` with `status: "failed"` and only `rawOutput.error` (no trigger), and nothing after it: no cost update (measured on the real 0.120.1 with a local API that refused the summary request, 2027-01-02). Its `rawOutput.error` starts `Error during compaction: ` (the `/compact` command's wording). A failed automatic compaction sends the same report with the bare error (`API Error: 400 ...`, `aborted`, a session limit), and the run goes on: in a run claude started after a background task, Claude Code tried the compaction again before each model request, and each failure came with more work after it (Claude Code 2.1.355 with a local API that refused only the summary, 2027-01-02, #1301). So `unprompted_turn_end` ends a turn at a failed report only with that prefix and with `prompted` false (#1295, #1301). Not measured: whether an idle `/compact` can fail with no prefix (Claude Code also has "Compaction canceled." and "Not enough messages to compact."); such a turn would stay open until the next cost update, a Send or an Interrupt. A run that fails before any model reply sends only its error text, and no cost update if no model reply came since the last prompt began (such as a prompt that failed the same way). So each session start asks for the SDK `result` (`_meta.claudeCode.emitRawSDKMessages`), and a result with no tokens ends the turn through a `session_info_update` with `_meta.claudeCode.runEnded` (measured on the real 0.120.1 with a local API that refused the requests, 2027-01-02; a session limit gives the same stream in two live journals, its `result` is not measured). Five idle compactions in four live journals, 2027-01-02 | after a background subagent ends while omp is idle, omp writes an `async-result` `custom_message` and runs a turn; ACP sends nothing of it (no `session/update`). It ends at an assistant `stopReason` (`stop`, `aborted`, `error`). A result during that turn joins it (one turn for two); a result during a prompt's turn joins that turn, which ACP shows. Each record reaches the file within 0.05 s of its `timestamp`; a message only when it ends. A `session/prompt` during it fails at once ("Internal error") and is lost; `session/cancel` does nothing; a steer through hage's extension joins it after the running tool. omp also rewrites the whole file during a turn (an older `read` result becomes "[Superseded by a newer read of this file]"), so the file can shrink: `tail.py` sees that its last line moved and goes on after that record's `id`. Read by `extensions/omp/own_turns.py` (`own_turns()`), polled every 0.25 s. 17.4.0, 2026-10-17; real tests (turn pair and card; a Send waits) | none (no subagents) | a background task's `SYSTEM_MESSAGE` joins a turn, never starts one (`follow-up`); a schedule's fire starts one (#761) | not measured | none outside a prompt: a background completion runs inside the open prompt [S] | none measured in a live `opencode acp` outside a prompt ([opencode-acp](../research/opencode-acp.md) §8); hage has no `unprompted_turn_end` for OpenCode. A background result wakes an idle session ([opencode-column](../research/opencode-column.md) §8), and its turn is read from the store like any other. A schedule's fire also starts a model turn in hage's own driven `opencode acp` (measured v2.6.6, 2026-12-25, #1089: a `synthetic` message `msg_aut_<id>_1`, then assistant and idle messages), with no ACP update (#1111). hage tells it from the store scan as a `scheduled` turn, up to one sweep (60 s) late (row "Scheduled prompts over ACP"). In `default` or `plan` its tool calls ask through hage's plugin (#1183) |
| Scheduled prompts over ACP (#300) | a `/loop` or `CronCreate` run sends no `user_message_chunk` and no prompt reply: first a `usage_update` without a cost, then the agent's text and tool calls, and at its end the `usage_update` of the SDK `result`, the only one with `cost` (its `_meta._claude/origin` is absent; a typed prompt's is `{kind: human}`). The transcript's `turnOrigin: "scheduled"`, `isMeta` user record (text = the cron prompt) is written about 2.5 s before the first update (`scheduled_prompt` reads it; the turn's `transcriptSize` is its offset, so a compaction at the run's start comes after it). `unprompted_turn_end` ends the run at the cost update (an idle compaction has none: row "Agent-started turns"). No record means a turn claude started by itself (`from: "agent"`; not measured live). Raw capture with claude-agent-acp 0.89.1, 2026-10-25; 152 runs in one live journal | none: `/loop` lives in the TUI only, and own turns come from the transcript (row above) | not measured | none over ACP. A cron's runs: a `schedule` without `IsDaemon` holds the prompt's turn open until its last run (agy 1.4.3 and 1.5.5); in agy 1.5.5 one with `IsDaemon` true ends the turn at once and the cron runs between turns, shown with no turn (row "Output held back") | n/a (no ACP) | none: no schedule record is read; Cursor's `loop` and goal skills were not observed here (`cursor-column` §9) | a fire is a `synthetic` message `msg_<automation id>_<run>` with `metadata.source` `automation` that starts a model turn (measured v2.6.6, 2026-12-25). `transcripts.message_updates` gives it provenance `scheduled` and `_meta.recordId` = the message id, so the turn scan starts a `scheduled` hage turn, and the fire's `turnId` links to it as `hageTurnId` (#1111; row "Agent schedules"). OpenCode sends no ACP update for a fire (measured v2.6.6, 2026-12-25): the daemon tells the fire's `turn.started` and `turn.ended` from that scan, with the stored id, up to one sweep (60 s) after the fire. It sends no `session/request_permission` for a fire's ask either (five walks, v2.6.6, 2026-12-25): hage's plugin in the private server sends it (#1183) |
| Prompt held after its run's end (#923) | claude-agent-acp 0.89.1 does not answer `session/prompt` while a background subagent that the turn started runs (`settleOrDefer`); a subagent started during the hold extends it. The run's end still comes as the `usage_update` with `cost`, so `unprompted_turn_end` names it, and a steer into the held prompt starts the next run. An `ifIdle` prompt steers in then. The background subagents' `tool_call`s come into the main stream 1 to 50 s after the run's end, each with `_meta.claudeCode.parentToolUseId` (so `parentCall`); they do not end the hold. No text or thought chunk has that tag. After a steer, the cost `usage_update` of the cycle the steer cut off comes about 5 ms after the steer and before the steered cycle's first main-stream update (8.6 s later in one live journal), so hage counts a steered prompt as held again only after a main-stream start and then a cost update. Residual: a task-notification cycle's start has no visible update until its first text or main-stream tool call, so a message in that gap can steer into a running cycle; hage cannot see that start without a signal from the bridge. Live journals, 2026-12-18 | not measured | not measured | not measured | n/a (no ACP) | none: cursor-agent 2026.12.15-99da7c2 has no run end inside a prompt. A job that the model watches keeps the open `session/prompt` until the job ends, with no update in between. The follow-up comes in that prompt, so hage sees one turn and queues a prompt (row "Prompt during a turn"). A turn that starts a background shell command or a background subagent (`isBackground`) ends `end_turn` while the job runs. Cursor then answers the next `session/prompt` at once (1.7 to 2.3 s, four runs), and no update comes when the job ends. Raw ACP probes, 2026-12-22 ([cursor-acp §5](../research/cursor-acp.md)) | not measured: from the source, background shells and subagents outlive a cancelled turn and still send updates and asks ([opencode-acp](../research/opencode-acp.md) §3) |
| Agent stream after a resume, before any prompt (#547) | claude-agent-acp reads claude's SDK stream only from the first `session/prompt` (`ensureConsumer`); `session/load` and `session/resume` do not start it. So after a resume, a `/loop` run or the reply after an ask answered between prompts runs (the transcript grows) but sends no `session/update` until the next prompt, then all at once inside that turn. Read in 0.89.1 (`dist/acp-agent.js`), 0.106.0 and 0.106.1-preview.6 (`dist/v1/acp-agent.js`; the only other caller, from 0.106.0, is the adapter's own `/remote-control`); measured live in 0.89.1, 2026-11-12: 130 s after a resume, no update while the transcript grew 56 KB. `/context` starts the stream: claude answers it with no model turn (the cost stays the same), as a `## Context Usage` `agent_message_chunk` and a `usage_update` with `_claude/origin {kind: human}`; the held runs then stream. When claude writes `<command-name>/context</command-name>` and `<local-command-stdout>` to the transcript, `_claude_source` marks both `"injected"` so they neither open a turn nor overwrite `session_ask`. `resume_session` sends it at once (`STREAM_START`, an eager task, so it is queued before any prompt) and does not wait for it. A prompt sent meanwhile is queued, not refused: `startTurn` pushes each prompt on `turnQueue` and the SDK input in order (0.89.1, code read). The answer has two shapes (0.89.1, measured 2026-11-12): with no held run, the `## Context Usage` chunk (it came twice) and then the reply, with no human-origin `usage_update`; with a held run in the stream, the reply first (the run's result settled it), then the chunk and a `usage_update` with `_claude/origin {kind: human}`. `StreamStartAnswer` hides each chunk that starts with `## Context Usage` and later chunks of its `messageId`, and that human-origin `usage_update`. It stops hiding at the reply if the answer came before it, at that `usage_update`, when the request fails or ends other than `end_turn`, or when a later prompt's reply returns (the answer, queued first, came before); `stop()` cancels a pending request. A `/context` the user sends is never hidden. `fork_session` sends none: a fork drops the parent's session crons, so it has no run to start. Real-agent test `test_a_resumed_claude_shows_its_loop_run_with_no_prompt` | not measured | not measured | not measured | n/a (no ACP) | the replay comes before the load reply; hage drops it unless asked (`Frames`); after the reply only `available_commands_update` [M] | `session/load` sends the replay before its reply, and hage marks those frames `replay`; `session/resume` sends none. After either reply only `available_commands_update` came (5 s watched, [opencode-acp](../research/opencode-acp.md) §2) |
| Live tool call status over ACP (#266) | not measured | `tool_call` comes as `pending` at `tool_execution_start`, so the tool already runs; `in_progress` comes only with output, so a silent tool (`sleep 1800`) stays `pending` until it ends. The ask runs inside the tool, and its frame can reach hage before or after the ask. `omp.ToolStatus` wraps the sink and the gate: the frame is sent as `in_progress`, as `pending` while its ask is open, and as `in_progress` again after an allow (code read, 17.4.0, 2026-10-20) | not measured | not measured | n/a (no ACP) | `pending` then `in_progress` at the tool's start, `completed` at its end. Cursor sends no final frame for a cancelled call: at a cancelled turn's end hage ends each open call as `stopped` (#780) | `pending` (empty `rawInput`), then `in_progress` with `rawInput` at the tool's start, `completed` at its end; `failed` after a Deny or a cancel, as a final frame that Cursor does not send ([opencode-acp](../research/opencode-acp.md) §3) |
| Output held back on stdout (#264, #545) | not measured | not measured | not measured | yes. agy 1.4.3: stdout keeps step order, so a `schedule` (cron) step stays `ACTIVE` and holds every later step and the `result` until the cron's last run; then all come in one burst. The turn stays open until `result`, as agy queues new prompts behind it (measured 2026-10-20). agy 1.5.5: without `IsDaemon` the same as 1.4.3; with `IsDaemon` true the `schedule` returns at once and the turn ends, and the cron's steps between turns come on stdout only when the next prompt goes to stdin (measured 2026-11-11). In both, the transcript has each step when it is done, and a background `run_command` (`RUNNING`) holds nothing. `AgySession` reads `transcript.jsonl` every 2 s for the life of the process, from its size at spawn, and sends new steps (not `USER_INPUT`, not `RUNNING`, no inferred turn end). Each step index shows from the source that has it first, stdout or transcript; the other's copy is dropped. The daemon calls the session's optional `catch_up()` before it marks a turn start, so a step written since the last read shows before the turn, not in it. A transcript that shrinks is read again from its start (one warning). Residual: a background `RUNNING` tool's step gets no later transcript record, so its card closes only from stdout's `DONE`, which comes in the next turn's burst ([agy-stream-json §13](../research/agy-stream-json.md)) | not measured | none: stdout carries JSON only [M] | none: stdout carries JSON only (33 runs, [opencode-acp](../research/opencode-acp.md) §1) |
| Extra context at start | first prompt (ACP); CLI `--append-system-prompt[-file]` | first prompt (ACP); CLI `--append-system-prompt=<text\|file>` | CLI `--append-system-prompt <text\|file>`; a pi JSONL file can be opened with `--session` or `/import` | first prompt only; no system-prompt flag in `agy --help` ([pi-fork-compaction](../research/pi-fork-compaction.md)) | `developerInstructions` at `thread/start` (built, #383) | first prompt of a created session (ACP `session/new` has no text field and `sessionStart` does not fire; an `AGENTS.md` in the folder works too [M]). `standing_route` is `first-prompt` (#808) | the standing text's file in `instructions` of `OPENCODE_CONFIG_CONTENT`, at every start (row "Standing text"); also an `AGENTS.md` in the folder, or a `resource` block in the prompt, which is stored in the user message ([opencode-acp](../research/opencode-acp.md) §6) |
| Agent messages (#275); `session_env` (#348) | `hage message` through the shell tool; caller from `CLAUDE_CODE_SESSION_ID` (in a subagent probably the parent's id); standing text by ACP `session/new` `_meta.systemPrompt.append` | caller by parent-pid walk: bash gets no session variable (`PI_SESSION_FILE` only in the eval executor, read from source 17.4.0); standing text by hage's extension `before_agent_start` | caller from `PI_SESSION_ID` (`exposeSessionEnvironment`, on by default, read from source 1.1.0); standing text by hage's extension `before_agent_start` | caller by parent-pid walk; the binary has `ANTIGRAVITY_CONVERSATION_ID`, not measured in the shell tool; standing text: a `SessionStart` hook works in `-p` and stream-json (1.4.11, 2026-10-30, #403), built as the route for every agy session (#531) | `session_env = "CODEX_THREAD_ID"` (measured in the shell tool; `CODEX_SESSION_ID` is the root's); standing text by `developerInstructions` (#383) | `session_env = "CURSOR_CONVERSATION_ID"`, `driven_session_env = True`: `HAGE_SESSION_ID` is in the spawn env [M] | `session_env` is `OPENCODE_SESSION_ID` (measured, [opencode-column](../research/opencode-column.md) §12); `driven_session_env = True`: `HAGE_SESSION_ID` and `HAGE_HOME` are in the `opencode acp` environment (#1013) |
| Live delivery into a session hage does not drive (#360, #387) | no idle delivery (#392): claude has no atomic "idle, then start a turn" and no draft signal, and a default (`next`) send in a turn is a steer. Without `queueInTurn` always `no-channel` ("not driven; claude has no channel"); with it, see the next row. Route: core `Daemon._prompt_queue_only` and claude's `queue_prompt`, `extensions/claude/channel.py` (#393) | hage's extension: frame `session.prompt`; in the process, `ctx.isIdle()`, `ctx.hasPendingMessages()` and `ctx.ui.getEditorText()`, then `pi.sendUserMessage(text, {expandPromptTemplates: false})`, which starts a turn when idle (no `deliverAs`); the turn ends at `agent_end`. Types read 2026-10-30, omp 17.4.0; tested through the daemon with the real `hage.ts` under bun (`test_live_delivery.py`), not with a real omp | same as omp; the same calls are in pi 1.1.0's extension types (2026-10-30) | **never**: only Herdr keystrokes reach agy, and hage cannot know whether the human is typing. Always `no-channel` | No idle delivery (#390): hage cannot see the TUI's draft and `turn/start` in a turn steers. With `queueInTurn`, see the next row; otherwise `no-channel` ("not driven; codex has no channel"). codex 0.164.0, 2026-10-31, [`codex-live-delivery.md`](../research/codex-live-delivery.md) | no channel: `queue_only_channel` is off; a send to a session hage drives waits in its queue | out of scope (map #990: hage does not drive the user's shared service): the plugin's hello sends no frames, so the daemon has no channel into the server, and a send to a foreign OpenCode session is `no-channel` ("not driven"). The one thing that goes back into OpenCode is the answer to an ask (`ctx.permission.reply`; #1014) |
| Queue behind a turn (`queueInTurn`, #360.9, #389) | the cross-session socket (`messagingSocketPath` in `~/.claude/sessions/<pid>.json`), API level 24: for **every** send, idle or not, one `user` frame with `priority: "later"`, `msgV: 1`, a UUID `msg_id`, `from: "uds:<claude socket folder>/<daemon pid>.sock"` and the body in `<cross-session-message from-name="hage">`; `sent` is `queued` ("queued in claude"). `later` never steers (6 of 6 sends in a turn waited for its end) and a draft stays in the box; the human cannot see or clear the queue. Only 2.1.285 to 2.1.316 (`VERSIONS` in `extensions/claude/channel.py`), `peerProtocol: 1`, a socket present; a failed send turns the channel off for that pid. No turn events: the record starts at the next transcript turn start whose transcript has the message's own record since the send (`channel_record` on the adapter: `type: user`, `origin.kind: peer`, `origin.name: hage`, `origin.verifiedPeerPid` the daemon's pid, measured #391), so a turn the human types while the message waits is not taken for it; subagent transcripts are not read. Registry folder: `HAGE_CLAUDE_SESSIONS`; a test home without it reaches no session. Receipts on hage's socket only on the hold path: `held` ("waiting in claude's dialog"), then `delivered` ("queued in claude" again), or `expired`/`denied`/`refused`/`dropped` (held again, `letGo`, no automatic retry), core event `channel.receipt`. hage sends no `hold`, asserts no `from-mode`, reads no `.key`. Measured live on claude 2.1.285, 2026-10-30 ([#391](https://github.com/maxxhuang/hage/issues/391)); recorded frames in `test_claude_channel.py`, one live test against a scratch TUI in `test_real_agents.py` | hage's extension: with `queue` in the frame and `!ctx.isIdle()`, `pi.sendUserMessage(text, {deliverAs: "followUp", expandPromptTemplates: false})` and `queued`, no draft check; the queue shows in the pane's editable pending list. Follow-ups run one at a time after the turn (`followUpMode` default `one-at-a-time`), each in a new `turn_start` whose user `message_start` has the text; the extension matches it by text and sends `channel_turn_start`. Read from omp 17.4.0 source (`pi-agent-core` `agent-loop.ts`), 2026-10-30; tested with the real `hage.ts` under bun, not with a real omp | same as omp; `deliverAs: "followUp"` and `message_start` are in pi 1.1.0's extension types (2026-10-30) | never (no channel) | With `queueInTurn`, `codex queue --thread <id> --message <text>` queues every send if `$CODEX_HOME/app-server-control/app-server-control.sock` is absent; with a socket, `no-channel`. It preserves drafts, hides the queue, and a no-daemon TUI may take 10 seconds to start; each queued turn is matched to its user text and only the parent transcript is read. `hage doctor` checks codex 0.164.0 or newer; this route uses experimental `thread/queue/add`. A custom hage home needs explicit `HAGE_CODEX_QUEUE_HOME` equal to `CODEX_HOME`; test homes set both to a scratch directory. Measured codex 0.164.0, 2026-10-31, [`codex-live-delivery.md`](../research/codex-live-delivery.md) (#409) | hage's own FIFO queue (`send_during_turn = "queue"`), not a channel [M] | hage's own FIFO queue behind a steer (`send_during_turn = "queue"`), not a channel |
| Human prompt into a live session (`origin` on `hage.sessions.prompt`, `queue_prompt_is_human`, #491; the Assistant's Send, #500) | **never** (`queue_prompt_is_human = False`): the socket shows a `<cross-session-message>` from another session, not the human's text; always `no-channel` | hage's extension, as "Live delivery" (the same idle and draft checks; `queue` as given) | same as omp | never (no channel) | `codex queue` whatever `queue` is (`queue_prompt_is_human = True`): the queued text is a plain user message; still `no-channel` with the shared daemon socket. Decided in #261, built 2026-11-07 (#491). Measured 2026-11-08 on real TUIs (`test_a_prepared_reply_*`): claude 2.1.316 `no-channel`, nothing on the socket; omp 17.4.0 and pi 1.1.0 `started`; codex 0.166.0 `queued`, and an idle TUI runs it at once. Each turn is told sender human, hop 0 | none: a session hage drives takes a prompt only through its own queue (`prompt`); a session hage does not drive has no channel (`queue_only_channel` is off, see Queue behind a turn) | none: a session hage drives takes a prompt only by a steer or through its own queue (`prompt`); a session hage does not drive has no channel (#1014) |
| Standing text (`standing_route`, #349) | `system-prompt`: `_meta.systemPrompt.append` on `session/new`, `session/resume`, `session/load` and the resume after a fork (read from claude-agent-acp 0.89.1 source); doctor `claude-standing` needs `claude-agent-acp` | `before_agent_start`: `HAGE_STANDING` in the `omp acp` process; `hage.ts` appends it to the `systemPrompt` list (17.4.0 types), not twice; doctor `omp-standing` needs `omp-extension` | `before_agent_start`: `HAGE_STANDING` in the `pi-acp` process, which `pi --mode rpc` inherits; `hage.ts` appends it to the `systemPrompt` string (1.1.0 types); doctor `pi-standing` needs `pi-extension` | `None`: no system-prompt flag; doctor `agy-standing` is `off`. The `SessionStart` hook is built as the route for every agy session (#531, see the next row): its `injectSteps` `systemMessage` reaches the model, and its stdin has `conversationId` (measured in `-p` and stream-json, 1.4.11, 2026-10-30, #403; see the agy `SessionStart` note in step 1) | `system-prompt`: `developerInstructions` on `thread/start`. codex keeps it on resume and fork (measured #376), so hage does not send it again; a foreign session that hage resumes gets none. Doctor `codex-standing` needs `codex` | `first-prompt` (#808): `CursorSession` puts the text before the first prompt that runs, and a cancelled prompt leaves it for the next one; a resume sends none, since the chat has it. No field takes it over ACP [M]. Doctor `cursor-standing` says so | `system-prompt` (#1013): hage writes the text to `<hage home>/opencode/standing/<hage session id>.md` (mode 0600) at each process start, and names it in `instructions` of `OPENCODE_CONFIG_CONTENT`. OpenCode reads it at each prompt, and it is not stored in the transcript ([opencode-acp](../research/opencode-acp.md) §6). The file goes when the process stops; a resume writes the same name again. A new path makes OpenCode add a `<system-update>` user message (measured 2.6.6), so never give the file a name that changes between processes of one hage session; a fork has its own hage session id, so its first prompt gets that message (measured, not worked around). Doctor `opencode-standing` |
| Standing text in sessions hage did not start (#531; `HookPart.standing_session_key` and `standing_reply`) | a `SessionStart` entry (no matcher, timeout 10 s) runs the shim with `--standing --unless-env HAGE_STARTED`; stdin `session_id`; reply `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": <text>}}`. Comes again at start, resume, `/clear` and compaction (claude docs; not measured). hage sets `HAGE_STARTED` on the `claude-agent-acp` process (inheritance by the claude child not measured; the daemon also gives nothing for a bound session it drives). Doctor `claude-terminal-standing` needs `claude-standing-route`, `python3` | `hage.ts` at each `before_agent_start`, when neither `HAGE_STANDING` nor `HAGE_STARTED` is set (`created_env` sets `HAGE_STARTED`): `hook.standing` with `sessionId`, 1 s wait, reply `{text}`. Each agent turn. The handler is async; that omp awaits it is not measured (the fake host awaits). Doctor `omp-terminal-standing` needs `omp-standing-route` | as omp (pi 1.1.0 types); doctor `pi-terminal-standing` needs `pi-standing-route` | a `SessionStart` handler in hage's `hooks.json` group runs the shim with `--standing` (no `--unless-env`: agy has no other route, so an agy session hage starts gets it too); stdin `conversationId`; reply `injectSteps` `systemMessage`. At the first prompt only, not on `--conversation` resume (#403). Doctor `agy-terminal-standing` needs `agy-standing-route`, `python3` | none yet (#374: codex's `SessionStart` hook needs the user's trust) | a `sessionStart` entry (timeout 10 s; `--standing --unless-env HAGE_STARTED`, so hage's own sessions get none); stdin `conversation_id`; reply `{"additional_context": <text>}` (Cursor's form, measured in `-p`, where it reached the model; the TUI fires `sessionStart` too). Claimed for a new chat only: `--resume` and `/clear` are not part of the claim. Doctor `cursor-terminal-standing` needs `cursor-standing-route`, `python3` ([cursor-hooks §7](../research/cursor-hooks.md)) the `sessionStart` hook (#788), which does not fire under ACP [M] | `hage.ts` (`hage-<8 hex>.ts` in another hage home; `extensions/opencode/hage_plugin.ts`): `ctx.session.hook("context")` appends the standing text to the system text at each model step. `hook.standing` carries the top-level session's id (a subagent asks for its parent's); 1 s wait; the text is kept for the session while the process runs, and after a failure the next step asks again after 30 s; the plugin adds nothing and never throws. It skips a text the system text already holds (a reload, or a second hage home's file). In a server hage drives (`HAGE_STARTED`, but never the shared service: `--service` in argv; `serverKind` gives `driven`) it registers no `context` hook: that process gets the text from `instructions` (`content_config`). Measured with real opencode 2.6.6 under `opencode acp`, 2026-12-24 (`.agents/skills/verify/scripts/opencode_plugin.sh`): the text reached the scripted model, and with `HAGE_STARTED=1` it did not. Doctor `opencode-plugin` (optional) is about the user's install only; the copy hage writes into its own config home has no row |
| The hage skill (#532; `HookPart.skill`) | `~/.claude/skills/hage/SKILL.md` (`HAGE_CLAUDE_SKILLS`); a live session picks up a change (file watcher, #398); doctor `claude-hage-skill` needs `claude-skill-file` | `~/.omp/agent/skills/hage/SKILL.md` (`HAGE_OMP_SKILLS`); read at process start (#398); doctor `omp-hage-skill` | `~/.pi/agent/skills/hage/SKILL.md` (`HAGE_PI_SKILLS`); read at process start (#398); doctor `pi-hage-skill` | `~/.gemini/config/skills/hage/SKILL.md` (`HAGE_AGY_SKILLS`); read at process start (#398); doctor `agy-hage-skill` | none yet: #401 names `~/.codex/skills/hage/` (live reload); not built with #532 | `~/.cursor/skills/hage/SKILL.md` (`HAGE_CURSOR_SKILLS`); doctor `cursor-hage-skill` needs `cursor-skill-file`. cursor-agent lists the skills when a chat starts: a resumed chat (new process) and a live ACP session keep the list of their creation, and the model reads the file at each use. With `~/.claude/skills/hage` also present, a new chat lists `hage` once, and the Cursor file is the one listed (2026.11.30, 2026-12-01, #817; probes with distinct names in both roots show both are read). A chat hage did not start reads the file with its Read tool, and `session.list` records the use as a model use (2026-12-01, #818) | none: the plugin writes no skill file. Where OpenCode reads skills is not measured; the standing text names the CLI |
| Skill compatibility (#874, concern 26) | not measured | not measured | not measured | not measured | not measured | measured on 2026.12.04-3564be9, 2026-12-05, with synthetic skills in a scratch HOME ([cursor-skills](../research/cursor-skills.md)). A folder linked into `~/.cursor/skills` and `~/.claude/skills` is one skill, at the `~/.cursor` link path, and a file next to its `SKILL.md` is read by a relative path. A script-backed skill runs from its full path and its output comes back; a missing Python module comes back as the script's `ModuleNotFoundError`, with no Cursor message. Invalid YAML: a standalone skill is listed to the model with no description and left out of the commands; a Claude plugin skill is dropped with no entry; no error shows. An enabled Claude plugin's skills reach a print-mode chat only: `cursor-agent acp` (the chats hage drives) lists none. One name in several roots: the model gets the `~/.cursor`, project `.cursor` and (print mode) plugin copies; the ACP commands show one, with the `~/.claude` copy's description, and no project skills. A skill that names a tool Cursor does not have runs with a substitute (the shell) and no warning. A skill added after the start: a live chat sees nothing; a resumed chat gets it as a command, but the model's list stays that of the chat's start. Measured again on 2026.12.15-99da7c2, 2026-12-22 (#876): `/hv-linked` reads the file next to a linked `SKILL.md` and the reply has the token, in print mode and in a hage-driven chat. The script skill runs from its full path in print mode, the driven chat and the TUI, and its output comes back; a missing module comes back as the `ModuleNotFoundError` in print mode too. Print mode and the TUI list an enabled Claude plugin's skill, and `/hv-plugin-ok` works in print mode; the driven chat still lists none, and its command list has no plugin skill and no skill with invalid YAML. `/hv-dup` with copies in several roots runs the `~/.claude` copy in all three session types, though the model's list does not have that copy. A skill that names a Claude-only tool: in print mode the model gets Cursor's tool error `Built-in tool "Monitor" not found in namespace "cursor"`, then uses the shell; no warning when the skill loads. A resumed print chat runs a skill made after the chat started. `cursor-agent acp` sends the command list after `session/new` answers (0.9 s and 0.8 s later in two runs); the driven real-agent test waits up to 30 s for it. Not measured: the skill roots outside #874 (nested skills, `~/.agents/skills` and `~/.codex/skills` as user roots, project `.claude/skills` and `.codex/skills`, `disable-model-invocation`) and Linux | not measured: no skill file is written |
| Plan or usage-limit reply (#877, concerns 1, 9) | not read: `claude/transcripts.py` ends a turn `completed` on `end_turn` and reads no API-error field | `stopReason: error` with no recovery → `turn_end` `error` with its `errorMessage` (`extensions/omp/own_turns.py`) | `stopReason: error` → the prompt fails with its `errorMessage` (`extensions/pi/adapter.py`) | an `ERROR` step is a failed tool call, not a turn error (`extensions/agy/transcripts.py`) | `turn/completed` `status: failed` fails the prompt with codex's error text (`codex/session.py`); a usage limit keeps the held model (`config_refusal`) | plan refusal, measured 2026-12-06 on cursor-agent 2026.12.04-3564be9: the reply text `Upgrade your plan to continue` with `end_turn`; no field marks it, and the chat's store is 0 bytes for that turn, so the live ACP stream is the only source. Team usage limit over ACP, measured 2026-12-23 on cursor-agent 2026.12.15-99da7c2 (#1049): the limited default (`auto-smart[optimize_for=balanced]`, no `--model`) sent the plan refusal, one chunk `\n\nUpgrade your plan to continue` with `end_turn`, not the usage-limit text that the TUI and print mode show (`Your team has reached its usage limit`, `ActionRequiredError`). `composer-2.5` was not limited and answered. hage matches the whole plan refusal, or a whole reply that is `Your team has reached its usage limit` (print-mode text) with at most a short one-line tail that ends in `return on <date>`, and a final period (`USAGE_LIMIT_REPLY`), and fails the prompt with that text (`Frames.end_turn`, `extensions/cursor/session.py`). A refused first turn writes no store (the chat has none): `session.read` and `session.activity` read the turn from the journal (prompt, then the error), and the Conversation replay says `the turn failed` (#886). A driven chat with no model keeps ACP's default: `--list-models` `auto` is refused too | a failed provider call is a JSON-RPC error on the prompt: `-32603` with `data.errorName` (`provider.free-limit`, `status` 429; measured on v2.6.6, [opencode-acp](../research/opencode-acp.md) §1). hage fails the prompt with OpenCode's text and the name (`prompt_error` in `extensions/opencode/session.py`). The error of another provider is not measured |
| Own hage session id (`HAGE_SESSION_ID`, `driven_session_env`, `terminal_session_env`, #583) | driven: yes, in the `claude-agent-acp` process (one per session), which the SDK's `claude` and its shell tool inherit; pane: yes. Measured 2026-11-15: two real claude sessions in one folder each ran `hage describe` and set only their own description | driven: yes, in the `omp acp` process (one per session); pane: yes. A process that omp's daemon broker starts (`hub op:"start"`) has the broker's environment, not measured | driven: yes, in the `pi-acp` process, which `pi --mode rpc` inherits (as `HAGE_STANDING`); pane: yes | driven: yes, in each `agy -p` process (a cancel's restart too); pane: yes, not measured | driven: yes: hage's own `codex app-server` runs one session. Pane: **no**: the TUI's commands run in the shared app-server daemon, which keeps the environment of the TUI that started it (`codex-daemon-facts.md` §4), so a pane variable would name the wrong session. A codex pane finds itself by `CODEX_THREAD_ID` | driven: yes, `driven_session_env = True`: `HAGE_SESSION_ID` is in the spawn environment (`session_id_env`, checked by the spawn test). Pane: yes, `terminal_session_env = True` (#862): the pane's shell gets `HAGE_SESSION_ID` and `HAGE_HOME`. Measured 2026-12-03: a `cursor-agent -p` shell tool echoed the id from its process environment (scratch HOME). The TUI in a Herdr pane is not measured | driven: yes, `driven_session_env = True`: `HAGE_SESSION_ID` and `HAGE_HOME` are in the `opencode acp` environment (`session_id_env`). Pane: none: a new pane and a resume in a pane set no `HAGE_*` variable (`terminal_session_env` `False`); a session of hage's store resumes with `XDG_DATA_HOME` only (`PaneStart.env`) |
| `hage doctor` checks (`checks()` and `hage.doctor.declare`, #221) | `claude-agent-acp`, `claude-hook`, `claude-sessions`, `claude-channel` (the running sessions in the registry have a usable socket: broken when sessions run and none has one; not applicable in a test home without `HAGE_CLAUDE_SESSIONS`), `claude-format` (the newest transcript's version against its writer's range, in `extensions/claude/format.py`: warn only, with the found and tested values); feature `claude-format` (optional, `show_found`) needs it; feature `claude-live-delivery` needs it and the check `claude` at 2.1.285 to 2.1.316 (`needs(at_least=, at_most=)`: too old below, broken above; that is PATH's claude, a send checks its own process's version); the check `claude` (the CLI, for reopen; claude's own since #423); uses core `python3` (hook) | `omp`, `omp-extension`, `omp-channel` (too old when the file is from an older hage: "hage's extension is out of date; reinstall"; broken while a running omp has an old one loaded: "restart the agent process"; only feature `omp-live-delivery` needs it), `omp-sessions`, `omp-format-session` and `omp-daemon-record` (warn only, with the found and tested values; feature `omp-format`, optional, `show_found`) | `pi-acp`, `pi` (≥ 0.81 for create), `pi-extension`, `pi-channel` (as omp; feature `pi-live-delivery`), `pi-sessions`, `pi-format` (warn only; feature `pi-format`, optional, `show_found`) | `agy`, `agy-hook`, `agy-summaries-db` (warn when `user_version` is not 3), `agy-sessions`, `agy-format` (warn only; feature `agy-format`, optional, `show_found`); uses core `python3` (hook) | `codex`, `codex-sessions`, `codex-session-index` (warn when the last line lacks `id` or `thread_name`), `codex-state-db` (broken when `threads` lacks `id` or `name`, and the `_sqlx_migrations` maximum is named in that message (64 tested, 0.172.0); ok otherwise; names another `state_<n>.sqlite` when `state_5.sqlite` is missing), `codex-format` (the newest rollout by mtime; warn when its first record has `session_meta.payload.history_mode` other than `paginated`; the warning quotes its `cli_version`, which is not checked), `codex-daemon` (warn while the shared daemon runs; suggests `codex --no-daemon` and `[features] daemon_auto_start = false`, writes nothing); features `codex-create` (required) and `codex-standing` need `codex` (#383), `codex-format` (optional, `show_found`) needs `codex-format`, and `codex-queue` needs codex 0.164.0 or later (cached diagnosis per daemon); `codex-hook` (hage's four tables in `config.toml`; warn when codex's own `trustStatus` from the app-server's `hooks/list` is not `trusted` for an entry, or the entry is not listed; hage's computed hash is the answer when codex is not on PATH or does not answer in `PROBE_TIMEOUT`, 5 s), feature `codex-asks` (needs `codex-hook`, `python3`; off under `[features] hooks = false`) | checks: `cursor-agent` (binary), `cursor-projects` (folder), `cursor-store` (the newest CLI store and the newest ACP store pass the guard; warn when `PRAGMA user_version` is not 1, or the newest CLI store's `meta.json` `schemaVersion` is not 1; the store is read all the same), `cursor-format` (warn when the first record of the newest transcript is neither `{message, role}` nor `{type: turn_ended, status}`), `cursor-acp` (`acp --help` exits 0), `cursor-login` (`cursor-agent status --format json` has `isAuthenticated: true`; the exit code is 0 signed out too), `cursor-process-files` (broken on Linux, NOFD; ok on macOS), `cursor-hook`, `cursor-standing-route`, `cursor-dead-hooks`, `herdr-cursor-integration` (`herdr integration status` lists cursor as current); features: `cursor-read`, `cursor-store`, `cursor-format` (optional, `show_found`), `cursor-resume`, `cursor-create` (required), `cursor-standing`, `cursor-terminal-standing`, `cursor-no-dead-hooks`, `cursor-herdr-join`, `cursor-live` (needs `cursor-process-files`: "See which cursor-agent sessions are running", unavailable on Linux). Linux facts: [cursor-linux](../research/cursor-linux.md), #865 | `opencode` (binary, override `HAGE_OPENCODE`), `opencode-db` (the user's store file), `opencode-store` (the format guard, for the user's store and hage's), `opencode-login` (an active row in the `credential` table of hage's store, read with SQLite; else `unknown`, with a `warn:` that says whether the store is missing, has no active row or cannot be read, and prints `opencode auth login --standalone` with hage's four XDG folders; a provider that only a config file or an environment variable sets is not seen), `opencode-plugin` (hage's plugin file: `missing` when none is installed, `too old` when its text differs from a fresh render with its own socket, else `ok`; fix `hage hook install --agent opencode`), `herdr-opencode-integration` (`herdr integration status` lists opencode as current; `unknown` with a `warn:` when `XDG_CONFIG_HOME` is not `~/.config`, with no plain install fix then for any status but `current`; the value is read once as a login shell sees it (`$SHELL -lic`, its own session, 5 s, `HAGE_SHELL_PROBE=1` set; the shell writes it to a temp file and hage waits for the shell only, so a daemon its rc files start cannot hold the read; one shell at a time, under a lock, and a caller that waited takes its answer; a fish login shell cannot run the POSIX read), else hage's own environment, and the warning names which (#1105, #1124)); features `opencode-read`, `opencode-store`, `opencode-plugin` (optional), `opencode-version`, `opencode-create` (required), `opencode-login`, `opencode-standing`, `opencode-question`, `opencode-process-cleanup` (needs `ps`) and `opencode-herdr-join` (needs `herdr` and `herdr-opencode-integration`; Focus in Herdr finds a pane hage opened by its pane id until `hage web` restarts, so the plugin is needed after a restart and for a pane hage did not open). `opencode-create`, `opencode-standing`, `opencode-question` and `opencode-version` need the binary check, which the Tested with row needs |
| Model catalog (`model_catalog`, `effort_key`, #589) | no list hage can ask for: `model_catalog` is `None`; filled from driven sessions (#591) | `omp models --json` (omp 18.20.3, 2026-11-16): each model's `thinking` list; the default is `modelRoles.default` (its `:level` suffix the default effort), `defaultThinkingLevel` the default effort of the rest (`extensions/omp/models.py`). `effort_key` `effort` (#592 maps it to `thinking`) | `pi --list-models` (pi 1.1.0, 2026-11-16), a text table: `off`..`max` where `thinking` is yes, `off` only where no; the defaults from `settings.json` `defaultProvider`/`defaultModel`/`defaultThinkingLevel` (`extensions/pi/models.py`). `effort_key` `effort` (#592 maps it to `thought_level`) | `agy models` (agy 1.5.9, 2026-11-16), `<id>\t<label>` lines from the server: one entry for each suffixed id, `efforts` `null`, catalog `efforts` empty; the default is the `model` label in `settings.json` (`extensions/agy/models.py`) | app-server `model/list` with no thread (codex 0.169.0): per-model `supportedReasoningEfforts` and `defaultReasoningEffort`; the default is `config.toml` `model`, else `isDefault` (`extensions/codex/models.py`). `effort_key` `effort` | `cursor-agent --list-models` (cursor-agent 2026.11.22, 2026-11-30, #808): `<id> - <label>` lines, the default labelled `(default)` (`extensions/cursor/models.py`); no efforts in it. A model is checked against it before the spawn (`id` before any `[...]`). Efforts: the `thought_level` option of the ACP `session/new` reply with the parameterized picker (`clientCapabilities._meta`), [M] | none: `model_catalog` is None, so hage checks no model before the spawn, and the catalog fills from driven sessions (next row); `opencode models` lists `provider/model` ([opencode-column](../research/opencode-column.md) §11). Effort: the `thought_level` option of the session reply (`effort` in v2.6.6), per model ([opencode-acp](../research/opencode-acp.md) §7) |
| Catalog from sessions (`hage.models.seen`, `SessionModels`, #591) | `session/new`, `session/load`, `session/resume` (also the resume after a fork) replies, `config_option_update`, and the `session/set_config_option` reply (claude-agent-acp sends no update for it); options `model` and `effort` (category `thought_level`, present only for a model with efforts, with a `default` row) | `session/new`, `session/load`, `session/resume`, `session/fork` replies and `config_option_update` (omp pushes one after each change); effort option `thinking` | `session/new` and `session/load` replies and `config_option_update`; effort option `thought_level` | never (no ACP) | never (no ACP; its catalog is `model/list`) | `SessionModels` on each reply and each `config_option_update` (`hage.models.seen`) [M] | `SessionModels` on each `session/new`, load, resume, fork and `set_config_option` reply, and on each `config_option_update` (`hage.models.seen`). The `claude-agent/*` models of a new sign-in come about 8 s after `session/new`, as a `config_option_update` ([opencode-acp](../research/opencode-acp.md) §1) |
| Reported model, driven (`reported_update`, `HookCall.model`, #598) | `currentValue` of the `model` and `effort` options in the `session/new`, `session/load` and `session/resume` replies, the `session/set_config_option` reply and `config_option_update`; the `model` value is claude-agent-acp's own (`default`, `opus`, …), effort `default` is none | the same replies and `config_option_update` (omp pushes one after each change); effort option `thinking` | `session/new` and `session/load` replies and `config_option_update`; effort option `thought_level` | the hook's `modelName` on every event (`gemini-3.7-flash-high`): the base id and the effort of its suffix (`low`, `medium`, `high`, `xhigh`, `max`); also for a foreign session hage already has a row for | the `thread/start`, `thread/resume` or `thread/fork` reply's `model` (and `reasoningEffort` when hage states no effort), then the newest `turn_context` of the rollout at each turn's end (`newest_turn_model`); a `thread/settings/updated` (the effort codex applied, which can differ from the stated one; `settings_model`, #750) replaces both for that turn. Measured 0.172.0, 2026-11-27 | the `configOptions` of each reply, through `reported_update` [M] | the `configOptions` of each reply and each `config_option_update`, through `reported_update` |
| Reported model, pane and foreign (`reported_model`, #599) | the newest assistant record with no `isSidechain`, `parent_tool_use_id` or `parent_agent_id`: `message.model` (not `<synthetic>`), and the top-level `effort` (claude 2.1.x, 2026-11-16) | `model_change.model` or an assistant message's `provider`/`model`, as `provider/id`; effort: `thinking_level_change` `configured`, else `thinkingLevel` (omp 18.20.3) | `model_change` `provider`/`modelId`, or an assistant message's `provider`/`model` and `thinkingLevel`; effort also `thinking_level_change.thinkingLevel` (pi 1.1.0) | none: the records hold no model; the hook's `modelName` (row above) | `turn_context` `payload.model` and `payload.effort` (`turn_model`) | none, as the record row above: `meta.lastUsedModel` is one value per chat, so no per-turn model is read | the same reader, for every origin: core reads a member path through `records_backwards` and takes its change time from `member_written_at`, so a write by another session of the store does not read again (#1087; v2.6.6). Proved on a fake store (`tests/test_opencode_readers.py`, `tests/test_records_reported_model.py`) |

### Approval

The surfaces, from the ask-lifecycle map (#60) and map #95 (#99):

- **hook (races the dialog)**: a hook on a foreign session sends the ask to hage while the
  agent's own dialog stays open; the first answer wins, and a silent hook leaves the dialog.
- **hook (decides first)**: a hook runs before the agent's own permission check and blocks the
  agent while it waits; the terminal cannot answer, so the hook needs a fail rule.
- **ACP gate**: an app-created session sends `session/request_permission`; only hage answers.
- **observe only**: the agent stops to ask, and hage can only show that it waits.
- **no gate**: the agent never stops to ask.

| Feature | claude | omp | pi | agy | codex | cursor | opencode |
|---|---|---|---|---|---|---|---|
| Surfaces | hook (races the dialog) on foreign; ACP gate on app-created | ACP gate on app-created; observe only on foreign in `always-ask` (built #66: `hage hook install --agent omp` installs the extension); no gate on foreign in yolo | ACP gate on app-created in `default` (hage's gate extension → `ctx.ui.confirm` → pi-acp's `session/request_permission`); no gate in `auto` and on foreign | hook (decides first) on foreign and on app-created `-p` when the hook is installed, else no gate (the daemon declines a hook ask only where the session has an ACP gate, `gated_in_band`, not by origin: #100, built in #103; cancel and stop close open hook asks with the ACP reasons and reply a deny with that reason); observe only for `ask_question`. Built (#102, `extensions/agy/hook.py`); install with `hage hook install --agent agy` | hook (decides first) on foreign (built #382, `extensions/codex/hook.py`; `hage hook install --agent codex`), which steps aside on app-created (`gated_in_band`); N on foreign with no hage hook, under `approvals_reviewer = "auto_review"`, `-a never` or `codex exec`. App-created: the app-server gate (G) in `default`, built (#383); no gate in `auto` and `bypassPermissions` | no gate on foreign, as pi: hage's Cursor hook never asks, and Cursor's own dialog answers in its terminal. App-created (#789): the ACP gate (`session/request_permission`); a hook ask in a session hage drives is declined (`gated_in_band`). Built #788 (`extensions/cursor/hook.py`, `hage hook install --agent cursor`) | app-created (#1013): the ACP gate (`session/request_permission`) in `default` and `plan`, and no gate in `auto` (hage sets no policy). Foreign with the plugin (built #1014, `extensions/opencode/hook.py` and `hage_plugin.ts`; `hage hook install --agent opencode`): hook, which races the dialog. The plugin asks the daemon at `permission.asked`, OpenCode's own dialog stays open beside it, and an answer in either place ends the ask. `N` with no plugin. App-created, a fire (#1183): ACP carries no ask outside a `session/prompt`, so hage writes its plugin into its own config home. In that server (`HAGE_STARTED`, `serverKind` `driven`) the plugin sends only `permission.asked` and the ends of the asks it sent, with `server: "driven"`. The daemon takes the ask (`HookCall.driven`, `_driven_hook_ask`) only for a session it drives and only while no hage prompt is open (`live.turns` empty; `live.in_turn` would also count a fire's `own_turn`). Else it declines it, and the plugin forgets a declined ask, so the ACP gate is the one ask in a prompt |
| What hage asks about | every gated call | every gated call | every tool call except `read`, `grep`, `find`, `ls` (built-in tools carry no read-only annotation) | only tools on hage's list (`settings.set`, Settings → agy → Tools); default `run_command`, `send_command_input` (#128), file writes opt-in; asks are answered in hage web or the CLI (`hage pending` / `hage allow`); the daemon replies "no decision" at once for the rest | Foreign (hook, #382): every `PermissionRequest` (codex fires it only for a call that needs approval: an escalation, an `apply_patch` outside the writable roots, MCP and network approvals); no `ask_tools`. Under `approvals_reviewer = "auto_review"` (an Agent policy, read from the payload turn's `turn_context.approvals_reviewer` in `transcript_path`, the child's rollout for a subagent; codex writes it before the hook fires, also on the shared daemon, whose argv and config lack what its client stated (measured 0.164.0, 2026-10-30, [codex-permission-hook §9](../research/codex-permission-hook.md)); only when that record is missing, the hook parent's argv `-c approvals_reviewer=`, `--approve-for-me`, `-p <name>` → `<name>.config.toml`, then `config.toml` and its legacy `[profiles.<name>]`, in the rollout's codex home) the daemon replies "no decision" at once with no ask (`foreign_pass`); a value hage cannot read is an ask (#378). Measured 0.164.0, 2026-10-30 (#377, walk #382). App-created (G, #383): what codex sends in `default` (`approvalsReviewer: user`): `item/commandExecution/requestApproval`, `item/fileChange/requestApproval` (the diff comes from the item's `item/started`) and `item/tool/requestUserInput` (a Question). Other server requests (`item/permissions/requestApproval`, MCP elicitation, `item/tool/call`) get a JSON-RPC error | none: the hook asks about no call (`ask_tools` None). It passes `preToolUse`, `postToolUse`, `postToolUseFailure` and `stop` on, and `stop` is the turn end | Created: every tool call in `default` and `plan`: the policy makes each tool ask (shell and write measured, the other tool names from the source, [opencode-acp](../research/opencode-acp.md) §4), except the `question` tool, which gives only its form. `auto`: none. Foreign with the plugin: every `permission.asked`, that is each ask OpenCode itself raises by its `permissions` rules (a call its rules allow raises none). A question form (`form.created`, `metadata.kind` `question`) is an observed ask. Created, a fire with no hage prompt open: each `permission.asked` the policy raises, through the plugin; a fire's question form is not forwarded |
| Fail rule | silence leaves the terminal dialog | n/a | n/a | daemon not reachable: print nothing (agy's own policy). **Deadline** (#128): `ask_deadline` 60 s, `askDeadline.agy` 10–3000 s; at it the ask ends `cancelled` / `policy`, note "no answer in N s; agy's policy decided", the shim prints nothing and agy's policy decides; a later `PostToolUse` for the step learns `ran`, a `PostInvocation` / `Stop` without it `unknown`. `hooks.json`'s 3600 s timeout is a backstop: agy SIGKILLs the hook and **denies** (measured 1.3.2, #128). agy **blocks** the call on every shim end with no decision: the timeout, Esc, its own exit (measured 1.3.1–1.3.3, #121); a hook that fails (for example exit 126) also blocks it (measured 1.3.1, #73, [codex-agy-ask-surfaces](../research/codex-agy-ask-surfaces.md)). So the ask is `unreachable` / `nobody` / `not-run`, note "agy's hook timeout (N s) blocked the call" (ask age ≥ the installed timeout), "agy exited" (its pid is gone) or "the turn was interrupted (Esc)" (`gone` in `extensions/agy/hook.py`). A reply of `{}` is a deny, so "no decision" is empty stdout | Foreign (hook, #382): daemon not reachable: print nothing (codex's dialog or auto-review). **Deadline** `ask_deadline` 60 s, `askDeadline.codex` 10–3000 s; at it `cancelled` / `policy`, note "no answer in N s; codex's own dialog or reviewer decides", the shim prints nothing and codex opens its dialog; a later `PostToolUse` learns `ran`, `Interrupt` `not-run`. The entry's `timeout` 3600 s (part of the trust hash): at it codex kills the shim and opens its dialog (`gone`: `unknown`). A shim end with codex alive is Esc or Ctrl-C (`not-run`); with its parent gone, "the codex process that ran the hook exited" (`not-run`). The parent is the shared daemon or a `--no-daemon` TUI, so a closed TUI leaves the ask open (#385); no `agent_pid`. Walked 0.164.0 (#382): the kill of a `--no-daemon` TUI → `unreachable` / `not-run` in < 4 s. G (#383): none needed: codex waits for hage. hage's interrupt or stop answers `cancel` | none needed: the hook never decides. Each entry prints nothing and exits 0; a daemon that does not answer within 10 s is SIGTERMed and the call runs (Cursor's fail-open) | created: none needed: OpenCode waits for an answer with no limit (60 s measured, [opencode-acp](../research/opencode-acp.md) §4). A cancel or a turn's end withdraws the ask (`$/cancel_request`), and a late answer is refused. Foreign: none needed. The plugin decides nothing and never throws: each event waits at most 2 s for the daemon, with no daemon it sends nothing, and only an ask waits with no clock (`ask_deadline` is None). A dropped connection closes the ask, and OpenCode's dialog still answers. A fire's ask through the plugin: no deadline (`_clocked` is false on a driven row); it ends when the server pid in the payload exits. A daemon restart drops it with no new ask (not measured) |
| Answer options | hook: Yes; Yes and remember (only `addRules` suggestions); No (`hage deny -m <text>` adds "The user said: <text>", #117). `ExitPlanMode`: auto-accept edits / manually approve edits / keep planning, each allow with its `setMode` (#117). `AskUserQuestion` is a Question: `hage answer`, sent as `updatedInput.answers` (measured on 2.1.285, #64). The model sees "The user denied this tool call in hage." ACP: the agent's options | the agent's options | Yes (`allow_once`), No (`reject_once`); No blocks the call with "<tool> was not approved" | Allow, Deny; the model sees "The user allowed/denied this tool call in hage." (#64; was `Denied in hage by <who>`). No `ask`/`force_ask`: agy's dialog is not measured, and under `always-proceed` it would run the call | Foreign (hook, #382): Allow (`allow_once`), Deny (`reject_once`, `takesFeedback`); the reply is `hookSpecificOutput.decision` `{behavior: allow}` or `{behavior: deny, message}` with no other field (codex rejects unknown fields, also `updatedInput`). The model reads "The user denied this tool call in hage. The user said: …" (TUI: "Blocked by hook"). No standing grant: codex refuses `updatedPermissions`. The ask shows the payload's `description` (`toolCall.description`): an allow runs the call out of the sandbox. Walked 0.164.0 (#382). G (#383): Yes (`accept`, `allow_once`), No (`decline`, `reject_once`; the turn goes on), No and stop the turn (`cancel`, kind `cancel`); `acceptForSession` and `acceptWithExecpolicyAmendment` are not offered (not measured). A Question: `hage answer`, sent as `{answers: {<question id>: {answers: [text]}}}`; a decline sends no answers (not measured) | none: `decision` raises. Cursor's dialog takes Run (once), Add to allowlist, Run Everything or Skip, and answers in the terminal ([cursor-hooks §3](../research/cursor-hooks.md)) | created: Allow (`allow_once`) and Deny (`reject_once`) only (`GATE_KINDS`, `OpencodeClient.request_permission`): the policy removes `always`, and hage drops it too if a later OpenCode sends it, since it writes a `permission` row to the store. A Deny ends the whole OpenCode turn (`stopReason: cancelled`), not just the call ([opencode-acp](../research/opencode-acp.md) §4). Foreign: `allow_once` (reply `once`) and `reject_once` (reply `reject`) only, with no feedback text. Never `allow_always`: OpenCode's `always` writes a rule for the whole project into the user's store ([opencode-plugins](../research/opencode-plugins.md)), so the plugin's `replyFor` returns nothing for it and `decision` raises. A fire's ask: as foreign, `once` or `reject` through `ctx.permission.reply`; a hage cancel sends `reject` (#1189) |
| Gate coverage | `full` in a gating mode, `none` in `auto` | `partial`: only `bash`, `delete`, `move` (and an `edit` that deletes or moves) ask; `eval`, `task`, `browser`, MCP, file writes and every subagent call run with no ask (#67); standing grant `per-tool` | `full` in `default` (all but `read`, `grep`, `find`, `ls`); `none` in `auto`; `unobserved` foreign | `partial` in every `--mode` (the mode does not change agy's policy); standing grant `agent-defined` | `partial` in `default`: only what codex escalates out of its `workspace-write` sandbox asks, a command inside the sandbox runs with no ask; `none` in `auto` (codex's reviewer decides) and `bypassPermissions` (#383) | `unobserved` on foreign: hage sees no ask. Cursor's dialog or `-p` gates each call; a skipped or rejected shell call still reports `postToolUse` with exit 0 ([cursor-hooks §2](../research/cursor-hooks.md)) | `partial` in `default` and `plan` (`gate`): every tool asks except the `question` tool, whose form is its ask; a subagent's ask and a background shell after a cancel are not measured. `none` in `auto`: OpenCode's own rules decide, and its default rules ask only for a `.env` read ([opencode-acp](../research/opencode-acp.md) §4). `unobserved` on foreign: hage does not drive it. With the plugin hage sees only the calls OpenCode asks about on foreign: a call its rules allow runs with no ask and no event hage reads |
| Which subagent asked | hook (#133, measured on 2.1.285): `PermissionRequest` carries `agent_id` and `agent_type` only for a subagent; description and `requestShape: "background"` from `<transcript>/subagents/agent-<id>.meta.json`. ACP gate (claude-agent-acp 0.89.1, measured): no subagent field; `toolCall._meta.claudeCode.parentToolUseId` is the `Agent` call's id (= `toolUseId` in that `meta.json`); hage matches it through the adapter's `annotate` hook on `AcpClient` (#138, live S13-A) | n/a: its subagents never ask (#67) | n/a | not measured | hook: `agent_id`, `agent_type` on a subagent's `PermissionRequest` (parent's `session_id`, the child's `turn_id`) → `toolCall.subagent` `{id, type}` (#377 §7); no description; G: not measured | none: the hook asks nothing (`ask_tools` None), so no ask names a subagent | the plugin marks it: an ask or form of a subagent goes to the top-level session's row (it follows `parentID` through `ctx.session.get`, at most 16 hops, and asks each instance's ctx in turn until one finds the session; OpenCode's source reads `session.get` from one store by id, whatever the project folder, so the first ctx is expected to find it and the others are a fallback that no measurement needed: inferred from the source, not measured with two project folders on a real service), with `subagent: {id, type}` (the subagent's agent name). `ctx.permission.reply` goes to the subagent's own `sessionID`. Tested with a fake host; not walked with a real subagent. A fire's subagent ask goes to the driven row with `subagent` and cannot be handed back (`Asks.why_not_hand_back`): the driven session shows no OpenCode dialog. The subagent list and tree: see "Subagents" (#1088) |
| "Question ended" signal | hook (#61, measured on 2.1.285): `PostToolUse` / `PostToolUseFailure` → ran, `PostToolBatch` rejection text → not-run (No + feedback), `PermissionDenied` → not-run by policy, all by `tool_use_id` bound from `PreToolUse`; No / Esc stop the hook, and the transcript `tool_result` for the bound id holds the rejection text (written 0.02 s before the drop; hage looks for 1 s) → `dialog`, `not-run` (#131); exit or kill write none → `unreachable`, `nobody`, `unknown`. ACP (#63): `$/cancel_request` → `nobody`, `unknown`; process exit or turn end → `nobody`, `not-run`; a second prompt queues | ACP (#63): process exit or turn end → `nobody`, `not-run`; a second prompt cancels the turn under the ask and sends nothing, so the turn end closes it. Foreign (#66, measured on 17.4.0): extension `tool_approval_resolved` by `toolCallId` → `dialog` `ran` / `not-run` (Esc and Ctrl-C are Deny), other reasons `policy`; `ask` tool end → `dialog`; the hold connection drops on exit or SIGKILL → `nobody`, `not-run`. All within 0.3 s | ACP: the permission reply, the turn's cancel or the process exit; the ask's `pi-ui-<id>` is renamed to the real call id (`name_the_call`) | `PostToolUse` with the same `stepIdx`; a denied call sends none, so the next `PostInvocation` or `Stop` ends it. An ask answered in hage learns its result the same way (#141): `PostToolUse` → `ran`, the next `PostInvocation`, `Stop` or `PreInvocation` with none → `not-run`; a result against hage's answer overrules it. The daemon keeps these asks in memory, so an ask answered before a restart keeps no result. An ask past its Deadline learns `ran` or `unknown`. For `ask_question`, `PostToolUse` says that it ended, not how. Measured in #102 on agy 1.3.1: the observed ask closed when the question was answered in the TUI (now `ended-elsewhere`, #61). Esc sends no event (#121): a question left open ends at the next `PreInvocation` (`nobody`, `not-run`; no model call runs while agy waits at a question), so with no new prompt it stays open until agy exits. agy's exit (pid check every 2 s, the pid comes from the shim's parent) ends every open ask of the session; SIGKILL to agy alone leaves its hook under pid 1, so the shim leaves when its parent changes | Foreign (hook, #382): hook (#378, walked 0.164.0 in #382): bound to the `tool_use_id` of the `PreToolUse` with the same `turn_id`, `tool_name`, `tool_input.command` (`match_key`; the session is in the key). `PostToolUse` → `ran` (also a non-zero exit). A hage deny → `not-run` at once (`HookPart.answered_result`: codex always applies a hook deny and fires no `PostToolUse`). Esc / Ctrl-C SIGKILL the shim and fire `Interrupt` within 0.1 s: the daemon waits `drop_wait` 1 s after the shim's end, and the keyless `Interrupt` end closes the dropped ask → `ended-elsewhere` / `nobody` / `not-run`. A subagent ask (no `Interrupt`, it is root-only): the shim's end → `unreachable` / `not-run` (not walked). A handed-back ask: `PostToolUse` → `dialog` / `ran`, `Interrupt` → `dialog` / `not-run`. The shared daemon's exit ends its asks (#385). G (#383): `serverRequest/resolved` with no hage answer (an interrupt, the turn's end) → `permission_withdrawn` → `ended-elsewhere` / `nobody`; hage then sends nothing (codex drops a late answer silently, #376), so a later `hage allow` is refused. The item's `item/completed` records the outcome; the app-server's exit ends the rest | none for an ask (there is none). The post hooks cannot tell a user's No from a command that printed nothing: the transcript or ACP must say what the human chose | created, ACP: at a cancel, OpenCode withdraws an open ask with `$/cancel_request` (`permission_withdrawn`); a turn end or the process exit ends the rest, as omp ([opencode-acp](../research/opencode-acp.md) §4). Foreign with the plugin: `permission.replied` ends the ask (`once` and `always` → `ran`, `reject` → `not-run`; `endedBy` `dialog`; walked with a real opencode 2.6.6, 2026-12-24). The plugin sends an ask on its own connection and every end on the turn's, so an end can reach the daemon before its ask opens; the part declares `end_may_precede_ask`, and the daemon keeps that end and ends the ask as it opens, so both orders give `endedBy` `dialog` with no timing guess (tested by delaying the ask until its end arrived). For a question form: `form.cancelled` → `not-run`, `session.tool.success` of its tool call → `ran`, `session.tool.failed` → `unknown`, each `dialog` (event shapes read from [opencode-plugins](../research/opencode-plugins.md)). Walked with a real opencode 2.6.6 (`opencode_plugin.sh`, steps Q0 to Q8, 2026-12-24): OpenCode sent each question to the ACP client as `elicitation/create`; an answer there ended the ask `ended-elsewhere` at its tool call's end (`dialog`, `ran`), and a decline ended it at `form.cancelled` (`dialog`, `not-run`; the turn ends `cancelled`). `session.tool.failed` → `unknown` is tested under bun with a fake host, not walked. A fire's ask through the plugin: the plugin has no turn connection there, so it sends each end on a connection of its own (`sendOnce`), and an answered ask learns `ran` or `not-run` |
| Question tool (#259, #425, [agent-question-tools](../research/agent-question-tools.md)); `question_tool` | Created: `AskUserQuestion` reaches the human as a Question ask. hage advertises `elicitation.form` and claude-agent-acp (0.89.1, read from source 2026-11-02) sends each call as one form elicitation: `question_<n>` (`oneOf`; `array` of `anyOf` for multiSelect) and `question_<n>_custom` ("Other") per question; `decline` = the user skipped (empty answers), `cancel` aborts the tool. Every other form (an MCP server's, "Retry with <model>?") is a Question ask too; url elicitations are declined. Foreign: answerable on the hook (`-p`: "disabled for this session"). Doctor `claude-question` needs `claude-agent-acp` | Created: hage's `ask_user`, registered by `hage.ts` when the process has `HAGE_QUESTION_TOOL`; hage turns off omp's own `ask` with `--config=<omp_ask_off.yml>` (`ask.enabled: false`) in both modes: omp 18.22.2 offers it under `acp`, and the model picked it in 3 of 7 runs (measured 2026-12-18, #932; on 17.4.0 it was off, `hasUI` false). The tool opens the ask on its own connection (`hook.permission`, event `question`, `hook_only`) and waits; its result carries the answers, a decline with feedback, or a cancel. An `ask_user` option is a string or `{label, description}`; the choice is the label, and `hage acp-proxy` shows the description from `rawInput`. omp's validator JSON-encodes an object where the schema says string (`tryCoerceString` in `@oh-my-pi/pi-ai`), so the schema must allow the object (omp 18.22.2, 2026-12-18, #433). omp's extension `ui.select`/`confirm`/`input` and its plan approval go out as single-field forms: Question asks too. Foreign: `ask`, observe only. Doctor `omp-question` needs `omp-extension` | Created: hage's `ask_user`, as omp (pi-acp 0.0.34 has no elicitation; `ui.select` → `session/request_permission`, `ui.input` cancelled, so the tool does not use pi's UI). Foreign: none. Doctor `pi-question` needs `pi-extension` | `None`: `ask_question` is observe only; `-p` auto-skips it ("User Skipped"); no system-prompt flag | `None`: `request_user_input` exists only in Plan mode (0.166.0); hage starts threads in default. Revisit when `default_mode_request_user_input` is stable ([codex-agy-ask-surfaces](../research/codex-agy-ask-surfaces.md)) | `None`: no hook sees `AskQuestion` (measured in the TUI, [cursor-hooks §1](../research/cursor-hooks.md)), so hage does not show it on a foreign session, as codex's `request_user_input`. Created: plan approval (`cursor/create_plan`) is a Question ask (#808, concern 20). The SDK answers that method `-32601`, so `spawn(intercept=)` in `adapters/acp_client.py` takes it out of the stream below the SDK's routing; the ask's options are `answer` (Approve or Reject) and a decline, and the plan's markdown is `rawInput.plan`. Approve is `accepted`; Reject and a decline are `rejected` with a reason (the model reads it); no decision is `cancelled`. Measured in plan mode, cursor-agent 2026.11.22, 2026-11-30. Over ACP the model has no `AskQuestion` [M] | `question` on created (`question_tool`, #1013): OpenCode's `question` tool is a form `elicitation/create` (one `oneOf` property for each question, and a `<key>_custom` free-text property), which the shared `AcpClient` makes a Question ask (`adapters/elicitation.py`). The answer reaches the model, and a decline ends the turn `cancelled`. The gate's allow on `question:*` keeps a permission ask from coming before the form. Doctor `opencode-question`. Foreign: `question_tool` gives `None`; foreign with the plugin: a Question ask that hage only observes (`observe`, no options), with the question text; the person answers at OpenCode's dialog. It ends at `form.cancelled` or at the end of its tool call. Walked with a real opencode 2.6.6 (`opencode_plugin.sh`, steps Q0 to Q8, 2026-12-24, [verify skill](../../.agents/skills/verify/features/opencode.md)): a foreign session whose ACP client declares form elicitation gets the form as `elicitation/create`; `hage pending` shows one ask (`kind` `other`, no options, not handable back), `hage show` has the question text; an answer at the form ends the ask `dialog` `ran`, a decline `dialog` `not-run` |
| agy's own dialog | n/a | n/a | n/a | under `request-review` (measured 1.3.3, #153, [agy-approvals §8](../research/agy-approvals.md)): opens for commands, URL reads and (in `default`) file writes, **also after a hage allow** or a hook `allow`; only a hook `deny` skips it. Yes → `PostToolUse`; No and Esc send no hook event (No writes a transcript `ERROR` record, Esc nothing). No hook or transcript signal at its open; only agy's log (`Surfacing tool confirmation … at step N`). `-p` soft-denies the call whatever hage answers (`denied_actions`). Not built: hage shows no **waiting on you** for it | n/a: codex's dialog opens only after the hook (`hands_back_to_dialog`) | n/a: a hook never allows, so no dialog opens after it, and hage does not watch Cursor's dialog | n/a |
| Turn end with no wait (#256, `HookCall.turn_end`) | hook `Stop` (async, installed with the others; an install without it is stale and the daemon adds it at start); not measured with a real claude | hage's extension sends `agent_end` (`TURN_END_EVENT`) at omp's `agent_end` in a terminal session (`hasUI`); not measured with a real omp | same as omp | hook `Stop` (already installed, it also ends observed asks) | none: the 60 s scan is the only turn end | hook `stop` (`turn_end`): the daemon reads the transcript at once for a session it knows, with `status` `completed`, `aborted` or `error`. No `stop` in `-p` ([cursor-hooks §1](../research/cursor-hooks.md)). The store's turn offsets (#854) let the scan find the turn, so `turn.ended` comes at once | the plugin sends `session.execution.succeeded`, `failed` or `interrupted` with `turn_end`, and closes the turn's hold, so the row is not live at once (`succeeded` walked with real opencode 2.6.6; `interrupted` is read from research logs only). The scan stays the fallback for a server with no plugin. **Known limit** (the reload is measured, its effect on a turn only with the fake host): OpenCode reloads a plugin file on every change ([opencode-plugins](../research/opencode-plugins.md), R1), and the daemon rewrites an outdated file at its start. The cleanup of a reload closes the hold of a turn that runs, and the new instance holds only from the next `session.execution.started`: until then the row reads not live and its open hage asks end, while OpenCode's own dialog stays open. `test_known_limit_a_reload_during_a_turn_drops_its_hold_until_the_next_turn_starts` pins it; a reload in the middle of a turn of a real OpenCode is not walked |
| Other agent that reads this agent's hook file (#792) | Yes, Cursor: it loads `~/.claude/settings.json` and `<project>/.claude/settings*.json` when one group has a `matcher` key (Herdr's `"matcher": "*"` makes the live file load). Its `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `Stop`, `SubagentStop`, `SessionStart`, `SessionEnd` and `PreCompact` entries run with Cursor's payload and camelCase event names. The shim exits silently for `--agent claude` on such a payload (`cursor_version`, or a camelCase `hook_event_name`): no daemon call, no standing text, no decision. `hage doctor` `claude-hook` is "too old" while the installed shim differs from the shipped one. Measured 2026-11-30, cursor-agent 2026.11.22-e9042b2 ([cursor-hooks §5](../research/cursor-hooks.md)). Guard: `test_the_claude_shim_steps_aside_for_a_cursor_payload`. OpenCode's `claude-agent` provider (#1012): hage's hook does not load in its `claude` child, because its argv has `--setting-sources=` (and `--settings {"disableAllHooks":true}`), which leaves out the user settings that hold hage's hook. Measured with claude 2.1.311, 2026-12-23: a probe hook in the user settings ran at SessionStart, UserPromptSubmit and SessionEnd of a plain `claude -p`, and at no event with OpenCode's argv. The hook that [opencode-column](../research/opencode-column.md) §13 saw in the child came from the organization's managed settings, which neither flag turns off. Known limit: an OpenCode that drops `--setting-sources=` would load hage's hook there | none measured | none measured | none measured | none measured | Runs claude's hook file (above) when one group has a `matcher` key; its entries get Cursor's payload. Claude's shim steps aside for it: its install writes `--skip-if-key cursor_version --skip-if-event-case lower`, so no hage hook runs in a Cursor session through the claude file (#792). Measured 2026-11-30, cursor-agent 2026.11.22-e9042b2 ([cursor-hooks §5](../research/cursor-hooks.md)) | none measured: no other agent in this guide reads OpenCode's `plugins/` folder. Its provider's `claude` child does not load hage's claude hook (claude column, #1012) |
| Dialog after a hook with no decision (`hands_back_to_dialog`) | `True`: a subagent's dialog shows only after the hook ends (main agent: at once, beside the hook); a subagent ask is handed back at once under an `ask` rule, else on demand (`hage handback`, #134) | `False` (not measured) | `False` | `False`: no decision lets agy's policy decide | `True`: silence opens codex's dialog, and none shows while hage holds the call, so any held ask (main or subagent) can be handed back (`hage handback`, "Answer in terminal"); the daemon allows a main agent's ask where the part has an `ask_deadline` (it decides first). Walked 0.164.0 (#382): Yes at the dialog → `dialog` / `ran` | `False`: the hook never decides and holds no call, so no dialog waits behind it | `True`: OpenCode's dialog is open beside the ask, and hage's answer withdraws it. The plugin never decides first, so there is no deadline and no hand-back step. Walked with real opencode 2.6.6 under `opencode acp`: the client got `session/request_permission`; after `hage allow` the shell call ran and OpenCode sent `$/cancel_request` (`params.requestId`) within a few ms of `permission.replied`; an answer the client still sent was ignored (no error, no notification, the turn had ended `end_turn`). Answered at the dialog first, the ask ends in hage as `ended-elsewhere`, `endedBy` `dialog` |
| Processes a driven session starts (stop ends them, #878; a sweep ends them when the process dies without a stop, #888) | not measured | not measured | not measured | not measured | not measured | measured 2026-12-06 on 2026.12.04-3564be9 in a scratch HOME (no turn): `cursor-agent acp` starts a `worker-server` in its folder a few seconds after `session/new`, the worker starts `typescript-language-server` (`npm exec`, then `node`). The worker outlives the `acp` process (SIGTERM ends it; the worker is then pid 1's child). A second `acp` in the same folder reuses the worker and starts none. Stop ends the owned tree by PID and start time, except a worker another cursor-agent in its folder uses (folder by `/proc/<pid>/cwd`, else `lsof` cwd; a worker whose folder cannot be read is kept). The acp's workers are recorded in `<hage home>/cursor/config/processes.json` while it lives; the daemon's 30 s sweep ends a worker whose acp died without a stop once no cursor-agent in its folder is left, and a daemon start does the same at its first sweep (`extensions/cursor/processes.py`). Linux (folder by `/proc`, `ps -ww`): not measured (#888) | each `opencode acp` starts its own `opencode serve --stdio --port 0`, which starts the provider's process (`claude` for `claude-agent`), its own `opencode-pty daemon` (the shell tool's host) and the shell commands. Two acp processes share nothing, also in one set of folders (measured on v2.6.6, #1013). After stdin EOF they were all gone within 2 s; after a `SIGKILL` the server, `claude` and the command were gone within 3 s, and the pty daemon is not listed for that case ([opencode-acp](../research/opencode-acp.md) §5). hage still records each acp's descendants by PID and start time in `<hage home>/opencode/processes.json` while it lives, and ends what is left after the acp exits; the daemon's 30 s sweep ends what a dead acp left, and a later daemon does the same at its first sweep, 30 s after its start (`extensions/opencode/tree.py`, on the process helpers of `hage.agent_api`). A failed `ps` read ends nothing and drops no record. A stop sends `session/cancel` when a turn runs and waits up to 10 s for the prompt's reply before it closes the process: stdin EOF or a kill during a turn leaves the store row busy, for a later service to take up. It never sends `session/close`, which deletes a session with no message. Doctor `opencode-process-cleanup` (needs `ps`) |

### Terminal and web

| Feature | claude | omp | pi | agy | codex | cursor | opencode |
|---|---|---|---|---|---|---|---|
| Reopen by id (`resume_argv`) | `claude --resume <id> --permission-mode <mode>` ([session-restore-by-id](../research/session-restore-by-id.md)) | `omp --resume <id>` | `pi --session <id>` (`--resume` is a picker) | `agy --conversation <id>` ([agy-column §6](../research/agy-column.md)) | `codex resume --no-daemon <id>`: the terminal is the thread's writer, so Herdr can name it (#385). On a thread the daemon holds, it fails "already has an active writer"; the command carries the live warning. Measured 0.164.0, 2026-10-30 | `cursor-agent --resume=<id>` once a store or transcript exists (`resume_argv`, `has_conversation`); none before the first prompt | `opencode -s <id>` for a session of the user's store (`resume_argv`, #1011): without `--standalone`, so it opens in the user's shared service; measured ([opencode-column](../research/opencode-column.md) §11). None for a session in hage's store, which `opencode -s` would not find (#1013) |
| Start in a Herdr pane (`pane_start`, #187) | `claude --session-id <new uuid> --permission-mode <mode> [prompt]`; id chosen; a fork: `--resume <fork id>`. Trust dialog in an untrusted folder ([herdr-pane-spawn](../research/herdr-pane-spawn.md)) | `omp --approval-mode yolo\|always-ask [--resume <fork id>] [prompt]`; id learned; `plan` refused | `None`: hage starts no pi session | `agy --mode <mode> [-i <prompt>]`; id learned at the first prompt; blank allowed (#198); trust dialog in every new folder | `codex --no-daemon -c check_for_update_on_startup=false <mode flags> [prompt]`, resume: `codex resume --no-daemon … <id>`; id learned (Herdr's codex hook reports it after the first prompt, only with no daemon); the update check is off, as its dialog holds a new pane. Measured in tmux, 0.164.0, 2026-10-30 (no trust dialog in a trusted folder) | `cursor-agent [--resume=<id>] [--plan \| --force] [prompt]`; `default` has no flag; a new chat's id comes from Herdr's integration at start, a resumed chat keeps its id (`pane_start`, #816). No `--trust`: the user answers the trust dialog in the pane, and Herdr reports the agent ready while it is open, so a prompt typed then goes into the dialog; a first prompt with a line break waits until the pane names its chat (`pane_prompt_waits_for_session`, #819; walk #818 item 5), and is unsent at once without the integration. `--add-dir` is not passed: measured 2026.12.01-2cce722 (#816), a write into an added folder stays blocked under the default gate, with or without the flag, and reads outside the folder work with no flag. Measured 2026-12-01, 2026.11.30-6facbbb and 2026.12.01-2cce722 ([cursor-herdr Q2](../research/cursor-herdr.md)) | new session only (#1021, [opencode-herdr](../research/opencode-herdr.md), opencode 2.6.6, herdr 0.9.3): hage chooses the id in OpenCode's own form (`ses_` + 12 hex + 14 base62, the hex falling with time) and `-s <id>` makes the row at the first prompt: `opencode -s <id>` for `default` (the mode of a start with no mode; the user's folders, so the session joins the shared service), `opencode --auto -s <id>` for `auto` and `bypassPermissions` (recorded `auto`); `plan` is refused. The first prompt is never on argv (`pane_prompt_on_argv = False`: `-p` ran on another model, twice of two); the bridge types it. No trust or first-run dialog, so `pane_prompt_waits_for_session` stays `False` (Herdr names a new session only at its first prompt: waiting would never end). No hage marker in the pane (`terminal_session_env` `False`): the service gives a session's tools the pane's environment. `pane_start(resume=)` is built (row "Hand over"). A resume states no model or effort: which model a resumed TUI uses is not measured, and a row's config is not a refusal there |
| Model and effort in a pane (`pane_start(config=)`, `resume_argv`, #593) | `--model <m> --effort <e>`, also with `--resume` (a flag beats the model the transcript kept) [#549] | `--model <m> --thinking <e>`, also with `--resume` (an explicit model replaces the saved one); a row's own `thinking` key is `effort` here [#551] | no pane start; the resume command: `pi --session <id> --model <m> --thinking <e>` (flags beat the recorded model) [#552] | `--model <m> --effort <e>`, also with `--conversation`; a suffixed id and `--effort` must agree, else agy exits 1 [#553] | `-m <m> -c model_reasoning_effort=<e>` (no effort flag), also on `codex resume`, before the id (`codex resume [OPTIONS] [SESSION_ID]`) [#550] | none for a new chat: refused. cursor-agent's `--model` writes the user's `cli-config.json` default model, so `pane_start` refuses a stored model or effort (#816); a partial `[effort=…]` makes it exit. A resume takes none: `--resume` keeps the chat's own model, so **Move to Herdr** of a row with a model or effort moves it (#816). Measured 2026-12-01 ([cursor-herdr Q2](../research/cursor-herdr.md)) | none at a new start: `pane_start` refuses a stated `model` or `effort` and `plan`. The TUI has no `--model` or `--agent` flag, and `OPENCODE_CONFIG_CONTENT` works only with `--standalone`, which would take the session out of the shared service; the service ignores it in default mode. Not measured: effort in a pane |
| Model change (`session.setConfig`, `hage config`, #595) | ACP `set_config_option` (`model`, `effort`) | ACP `set_config_option`; `effort` goes as `thinking` (`effort_key`) | ACP `set_config_option` through pi-acp (session entry only, not `settings.json`); `effort` goes as `thought_level` | `AgySession.set_config_option` keeps it; the next prompt restarts `agy -p` with `--conversation <id> --model … --effort …` (about 2.1 s, #596) | `CodexSession.set_config_option` keeps it; `model` and `effort` go on every next `turn/start` (not the experimental `thread/settings/update`) | `set_config_option` (model and effort) live, on argv at spawn for `--model`. Both write hage's own `cli-config.json` (`CURSOR_CONFIG_DIR` = `<home>/cursor/config`), never `~/.cursor`: `--model` writes its folder's `selectedModel` when it is applied, so hage's processes have their own folder ([cursor-acp §6](../research/cursor-acp.md), #808). No restart | `set_config_option` (model and effort) live, for the session only: no config file changes, but the change moves the default model of the next new session in that store, hage's store for a driven session ([opencode-acp](../research/opencode-acp.md) §7). The effort goes to the `thought_level` option of the current model; a model with no effort refuses one. No restart; hage states the model again at each resume. A session of the user's store takes no change: the daemon refuses it (`refuse_resume`) |
| Ready before the first prompt; trust dialog (#477) | `~/.claude/sessions/<pid>.json` with `status: "idle"`, then `SessionStart` `startup`; both only **after** the trust dialog. At the dialog only `<pid>.<hash>.key` exists, so a `.key` with no `.json` means a start dialog (inferred). Measured 2.1.316 ([agent-readiness-signals](../research/agent-readiness-signals.md)) | extension `session_start` at start; no trust dialog (17.4.0, #185) | n/a (no pane start) | none: `SessionStart` and the presence lock come at the first prompt; the log's `CLI ready for user input` comes **before** the trust dialog. No sign at the dialog's open; at its end agy adds the folder to `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`. Measured 1.5.2 | none: `SessionStart` and the rollout come at the first prompt's submit. Trust dialog only in a git repository; no sign at its open; at its end `config.toml` gets `[projects."<path>"] trust_level = "trusted"`. Measured 0.166.0 | the trust dialog holds a new folder (`--trust` skips it); `meta.json` exists before a prompt and no store (§11). An interactive `cursor-agent` in a new folder stops at "Workspace Trust Required" (`[a] Trust this workspace`) until a key is sent (tmux capture, 2026-12-01, cursor-agent 2026.11.22-e9042b2); print mode (`-p`) needs `--trust`. Linux (measured 2026-12-03, cursor-agent 2026.12.02-8b70b6c, [cursor-linux §4](../research/cursor-linux.md)): signed out, the TUI prints "Signing in" and a login link, and no trust dialog appears before sign-in; the Linux dialog is not reached | no trust dialog: `session/new` answers in 0.4 to 1.3 s ([opencode-acp](../research/opencode-acp.md) §1); a new TUI showed its prompt bar after 10 s, with no trust dialog ([opencode-column](../research/opencode-column.md) §11) |
| Hand over (#156): Take over / Move to Herdr / Fork into hage | yes / yes / ACP fork; SIGTERM → exit ≈2.1 s | yes / yes / ACP fork; <0.25 s | with the extension / with a pane start / context handoff; no extension: fork only | yes / yes (`--conversation <id>`) / context handoff; <0.25 s | a `--no-daemon` or `exec` writer: yes (SIGTERM, then `thread/resume`; walked 0.164.0, #384) / yes / `thread/fork`. A daemon thread: none / none / `thread/fork` while the daemon holds the thread (walked 0.164.0, #384); hage never ends the daemon (`session.takeOver` and `session.moveToHerdr` refuse, `sharedWriter` on the row). SIGTERM → exit 0.011 s (`--no-daemon` TUI) | Take over: no. Move to Herdr: yes: SIGTERM (≈0.34 s), then `cursor-agent --resume=<id>` and the mode flag of the terminal's argv (`--force`, `-f`, `--yolo` → auto; `--plan`, `--mode plan` → plan; no flag → default, the gate on, so a flag-less chat never moves with `--force`), kept by pane id (#816). Fork into hage: no (`session/fork` gives `-32601`). Measured 2026-12-01, 2026.11.30-6facbbb ([cursor-herdr Q3](../research/cursor-herdr.md)) | Take over and Fork into hage: no, for a session of the user's store (hage's folders cannot see that store, so it is read only); both are refused before any process ends or starts, and the row's `takeOver` is false, so hage web offers no Take over; a session in hage's store forks over `session/fork` (row "Fork"). Move to Herdr (#1021, [opencode-herdr](../research/opencode-herdr.md), 2.6.6, herdr 0.9.3), three kinds. **A service session** (written by `serve --service`, `terminal="none"`): nothing ends, no signal; the pane runs `opencode -s <id>` (a second view; the user's TUI may stay open), default mode (`--auto` only when asked: it would approve the user's asks), the user's folders, no env. `pane_views_shared_writer = True`, and `pane_views_writer` accepts only a process with `--service` (a private `--stdio` server or a plain `serve` is never viewed: the pane would join the service and write the conversation beside it, so the move refuses). `session.handOverPlan` says `endsNothing: true` and `pid: null`, and the dialog says nothing ends. There is no Take over for a service session: `session.takeOver` refuses (`refuse_resume`: not in hage's store), sends no signal, and the row stays live. **A standalone `-s` TUI** (`opencode --standalone -s <id>`): `recognize_processes` claims the session with `terminal="own"` and the TUI's pid, so the hand-over sends SIGTERM to that exact pid (its `serve --stdio` child exits 0.07 to 0.17 s after it; `resume_linger = 0.5` keeps the one-writer check from seeing it) and the pane runs `opencode -s <id>` (`--auto` when the TUI's argv stated it). Its session reads as live in that terminal. SIGTERM in mid-turn leaves the store row busy, so the user's service then claims the session (`none`); the move does not refuse on it, since the pane joins that service as a view (a lingering `--stdio` child still refuses). Any other process that also writes the session (not the TUI's child, and not a service the pane views), such as the private server of a second standalone TUI, refuses the hand-over before anything ends: `session.handOverPlan` says `refused`, and core reads it in the same scan as the writer (`Writer.beside`). A standalone TUI with **no `-s`** stays "live with no known terminal" and Move is refused; `session.handOverPlan` says `refused` with `pid: null`, and the dialog shows the reason with its button disabled. **A session hage made** (hage's store): `opencode [--auto] --standalone -s <id>` with `XDG_DATA_HOME` = hage's data home only (`PaneStart.env`; default mode with that variable would make a second session with that id in the user's store); a fork into a pane of such a session resumes the same way. `recognize_processes` claims that pane's TUI (`--standalone -s <id>` where the id is in hage's store, `_owns`) as `own`, with the hage-store member path, so the row stays live in the pane and hage does not resume it beside the pane. `pane_start(resume=<id>)` returns `agent_session_id=<id>`. Limit: a standalone TUI in which the user opens another session keeps its `own` claim on the `-s` id it started with. `plan` is refused before anything ends (no measured way): `session.handOverPlan` says `paneRefused`, and the Move dialog shows it with its button disabled. A move states no mode of its own: with no `--auto` on the terminal's argv the kept mode is `default`, and `pane_start(mode=None)` applies the pane default. `has_conversation` is true for every session (the conversation is on disk); `refuse_resume` still refuses hage's own resume of a session of the user's store, and a move skips it |
| Herdr join (`herdr_join_field`) | `agentSessionId` | `transcript` | `None`, not measured | `agentSessionId` ([agy-column §8](../research/agy-column.md)) | `agentSessionId` (with `--no-daemon`; none on the daemon, [codex-column §13](../research/codex-column.md)) | `agentSessionId`, only for a chat that starts in the pane, with Herdr's cursor integration (`herdr integration install cursor`; doctor row `herdr-cursor-integration`). `sessionStart` fires at start, not on `--resume` or `/clear`, so a resumed chat is not named; hage keeps its pane by pane id. Measured 2026-12-01, 2026.11.30-6facbbb ([cursor-herdr Q1](../research/cursor-herdr.md)) | `agentSessionId` (#1021): Herdr's optional opencode integration reports `herdr:opencode` with the `ses_` id, a new session at its first prompt and a resumed one at start. Doctor: `herdr-opencode-integration` reads `herdr integration status`'s `opencode:` line (`herdr_names_sessions`), and warns when `XDG_CONFIG_HOME` is not `~/.config` (Herdr installs into `$HOME/.config/opencode`, OpenCode reads `$XDG_CONFIG_HOME/opencode`); feature `opencode-herdr-join` |
| Writer with no terminal (`Discovered.terminal`, #385) | no: `own` | no: `own` | no: `own` | no: `own` | codex's shared daemon: `none`, so the thread is **live with no known terminal** (`noTerminal`, `sharedWriter` on the row; no tty, no Focus). Its terminal, in this order: a TUI with `codex resume <id>` on its argv (exact, `terminalPid`, `terminal: view`); else the one Herdr pane of kind `codex` with no session in the thread's folder, when it is the folder's one such thread (inferred, labelled; `web/terminal.py` `inferred_panes`); else none | `none` for a persist agent (`--cursor-persist-restore`) and a headless `-p` run; `own` for a TUI | a server that holds the store (the shared `serve --service`, the desktop app's `opencode-cli`, a private `serve --stdio`): `none`, so a busy session is **live with no known terminal** (`noTerminal`, `sharedWriter`; hage never ends it). The process of a held plugin connection is refused whatever the claim and the capabilities say: the part sets `held_process_writes_many`, and `_end_terminal` refuses that pid with no claim, with a `none` claim and with an `own` one (#1014). Its terminal: a TUI, `mini` or `run` with `-s <id>` on its argv, and no `--fork` (exact, `terminalPid`, `terminal: view`); a bare TUI and a `--fork` client name no session. Measured on v2.6.6, 2026-12-21 ([opencode-column](../research/opencode-column.md) §4, §5) |
| Icon | `extensions/claude/icon.svg` | `extensions/omp/icon.svg` | `extensions/pi/icon.svg` | `extensions/agy/icon.svg` (`https://antigravity.google/favicon.svg`) | `extensions/codex/icon.svg` (the favicon of `https://openai.com/codex/`, saved from a browser: the site answers 403 to `curl`, WebFetch and headless Chrome; black on white, the colours flip in dark mode) | `icon.svg`, from cursor.com's own favicon (SVG, no script, no external reference); a Cursor trademark; the owner accepted this icon ([#787 comment](https://github.com/maxxhuang/hage/issues/787#issuecomment-7655507880), 2026-11-30) | `extensions/opencode/icon.svg`, from `https://opencode.ai/favicon-v3.svg` (SVG, no script, no external reference); an OpenCode trademark; the owner has not reviewed this icon yet |
| Spawn picker in hage web (#594): Effort control | from the catalog; empty until #591 fills it | from the catalog (#590) | from the catalog (#590) | none: one Model row for each suffixed id | per model (`efforts`, `defaultEffort`) | from the catalog's effort: the `thought_level` option of the session reply (`effort_option_id`), set live with `set_config_option`. `--list-models` names no efforts | from the catalog's effort: the `thought_level` option of the session reply (`effort_option_id`), set live with `set_config_option`; the catalog fills from driven sessions (`model_catalog` is None) |
| `glyph` / `brand` (agent form) | yes (`✳`, `#D97757`) | yes | yes | yes (`◆`, `#3186FF` from the icon) | yes (`◎`, `#000000` from the icon) | `▲` on `#000000` | `▣` on `#131010` (the icon's background) |
| Subagents (`subagents`, #217, #222, #223; in the fleet tree through `session.list {subagents: true}`, #225) | reader (`extensions/claude/subagents.py`): `meta.json`, task notifications (background), the `Agent` call's `tool_result` (foreground), last step from `agent-<id>.jsonl`; 2.1.293, claude-agent-acp 0.89.1, 2026-10-17; real tests for a background and a foreground subagent | `extensions/omp/subagents.py`: the `task` call's result (`details.progress`, inline: `details.results`), else the call's `arguments.tasks` while an inline call runs (a repeated name gets `-2` on disk, only the result has it); the end from the child's `yield` result in `<stem>/<id>.jsonl` (`success` = done, `aborted` = failed), else an `async-result` message, else its `session_exit` (written at the parent's exit: `kind: signal` = stopped, else ended); last step = `tool_execution_start.data.intent` (not `yield`); times from record `timestamp`s. Over ACP only the `task` card's `rawOutput.details.progress[]` comes, until the turn ends. 17.4.0, 2026-10-17; real test (background); the inline timing measured by hand | none (pi has no subagents) | `extensions/agy/subagents.py`: parent's `.system_generated/subagents/<child>.json` (`subagentDescriptor.role`, `typeName`, `state` `SUBAGENT_STATE_KILLED` = stopped), the child's `conversation_summaries.db` row (`status`, `not_fully_idle`, `killed`; older agy: the row alone, named by `preview`) and its transcript (step = newest `toolSummary`, not `send_message`; `ERROR_MESSAGE` last = failed). Done = row idle and the parent got the child's report near its last step, or "Subagent <id> has gone idle"; else ended. All background. 1.4.0, 2026-10-17; real test. The sweep still adopts each child as a session (#232) | `extensions/codex/subagents.py`: the parent's `item_completed` `SubAgentActivity` (`kind: started`, `id` = the `spawn_agent` call, `agent_thread_id`; `completed` / `interrupted` give the state only while the child has no rollout) and the `spawn_agent` arguments (`task_name` = description, `agent_type` = type, else the head's `agent_role`); the child's own rollout (`source.subagent.thread_spawn`, at the same depth, found by thread id): its newest turn is `running` after `task_started`, `done` at `task_complete`, `failed` at a `task_complete` with `error`, `stopped` at `turn_aborted` (`interrupt_agent`). The rollout starts with a copy of the parent's history (with the parent's `turn_aborted`): records before `subagent_history_start_ordinal` are skipped (0.133 and 0.146 write the file's full length there, so then none is). Last step = the newest call (code mode: the `exec` script's command), else the newest text; `startedAt` = the head's `timestamp`. All background (`spawn_agent` returns at once; `wait_agent` waits). Nested: the grandchild's `SubAgentActivity` is in the child's rollout (`levels`). `close_agent` was not offered. 0.164.0, 2026-10-30; fixture tests (from measured `codex exec` runs) and a real test | `subagents` (#791, `extensions/cursor/subagents.py`): the parent's `Task` call (typed call 19) names its child chat in its result; root `16 subagent_states` lists a child whose call has not ended. State `done` when the call ended, else `ended` (cursor records no other end; no `running` is seen). Type, last step and times come from the child's own store (`subagentInfo`); a child has no `meta.json` and is no session (concern 11). Measured 2026-11-30, cursor-agent 2026.11.22-e9042b2 ([cursor-column §9](../research/cursor-column.md)) | reader (`extensions/opencode/subagents.py`, #1088; opencode 2.6.6, 2026-12-24, measured with a scripted model: parent, child and grandchild). A subagent is a `session_v2` row with a `parent_id` (hage leaves it out of the listing) and an `agent` column (`general`: the row's `type`); its description, `toolUseId` and id are in the parent's `subagent` tool part (`input.description`, `call_id`, `state.metadata.sessionID`). A child's own subagents are listed under it (`levels`, key = the child session id). State: `running` while a `job` row (`kind` `subagent`, `child_session_id` = the child) stands or the child row is busy (`time_busy` > `time_idle`); else from the newest `<background-result kind="subagent" sessionID=...>` in the parent: its `state="..."` attribute `completed` = `done`, `error` = `failed`, `cancelled` = `stopped` (end time = that message), `running` (the child is idle, its own shell or grandchild runs) = `running` while a `job` row of its subtree stands, else `ended`; no result, or any other value = `ended` (`_SUBAGENT_STATES`; measured 2026-12-25, #1100). `metadata.state` is `error` or `cancelled` at those ends and `completed` also in a `running` result, so only the `state` attribute is read. Last step = the child's newest tool or text part. No `job` table: no running row. A store this reader does not know: `None`. Tests: `test_opencode_subagents.py` (`test_a_running_subagent_has_the_type_the_call_and_the_last_step`, `test_a_grandchild_is_listed_under_its_child`, `test_a_subagent_whose_last_result_is_completed_is_done_at_that_message`, `test_a_result_that_says_running_with_no_work_left_is_ended_not_done`, `test_a_store_with_no_job_table_...`) Limits: a foreign parent reads live while its own row or any descendant row is busy (`BUSY_SQL`, #1100), so a working subagent and its jobs read `running` while a row of the parent's tree is busy, also after the parent's own turn ended (the daemon reads `running` only for a live session). A background job that runs after every row of the tree went idle reads `ended` until its result arrives: a standing `job` row does not make the session live. A writer killed with `kill -9` leaves a child row busy, so that parent and child read live and `running` while a server holds the store. |
| Activity while a subagent works (`FileSource.companions`) | the parent transcript stops (measured on a live session, 2026-10-30: parent 19:47, `subagents/agent-<id>.jsonl` 20:12); companions: every `subagents/agent-*.jsonl`, all levels in one folder (`transcripts` in `extensions/claude/subagents.py`); fixture test and a real test (foreground) | the parent stops while it waits on the subagent (17.4.0, measured 2026-10-30 on the #253 run: a `hub` wait wrote nothing for 23 s of `Outer`'s 26 s; an inline `task` call too, with `async.enabled: false`: omp's default `true` makes every `task` a background one); companions: `<stem>/**/*.jsonl`, a nested subagent one folder down (omp's `subagents.transcripts`); fixture test and a real test (inline) | none (pi has no subagents) | none: each subagent is a conversation and a session of its own (#232), with its own activity time (`NO_COMPANIONS`) | the parent rollout stops while `wait_agent` waits (0.164.0, measured 2026-10-30: the parent fell 20.1 s behind its child's `sleep 3` steps); companions: the child rollouts the parent's `SubAgentActivity` `started` items name, and their own children, every level (`transcripts` in `extensions/codex/subagents.py`); fixture test and a real test (`wait_agent`) | yes: `_subagent_transcripts` counts the parent's `subagents/*.jsonl` as its activity (`extensions/cursor/adapter.py`, #791) | yes: the store's `ACTIVITY` expression (the listing and `member_written_at`) takes the newest write of the session and of every descendant session (a recursive CTE over `parent_id`: `time_updated`, `time_idle`, newest message). Measured (opencode 2.6.6, 2026-12-24): the parent's own rows stop for about 9 s while its child writes, and the child's writes are the only activity in the store; one long foreground tool in the child writes nothing. Liveness of a parent whose turn ended while a child runs is not built. Tests: `test_the_listing_activity_of_a_parent_follows_a_child_that_writes_after_it`, `test_the_activity_of_a_member_follows_a_grandchild_too`, `test_the_idle_time_of_a_child_counts_as_activity_of_its_parent` `ACTIVITY` reads the newest message of each descendant, because OpenCode leaves a session's `time_updated` at the turn start: `test_a_child_message_with_no_change_to_its_time_updated_is_the_parent_activity`. |
| Skill uses (`skills`, `session.skills`, `hage skills`, #446, #448) | reader (`extensions/claude/skills.py`): the person: a `user` record whose text starts `<command-message>` with `origin.kind:"human"` (a skill, a plugin command or a bundled skill; the `isMeta` child with `Base directory for this skill:` shows the path); scheduled: the same shape with `turnOrigin:"scheduled"` and no `origin` (`/loop`, `/nightly-triage`); a built-in (`/model`, `/compact`, `/clear`) starts `<command-name>` and counts for nothing; the model: a `Skill` tool_use (`input.skill`, short or full; a refused call has an `is_error` result and is no use; the `isMeta` body with `sourceToolUseID` or `toolUseResult.commandName` gives the full name); turn = `promptId`; subagents: every `subagents/agent-*.jsonl`; 2.1.316, 2026-11-05; fixture tests, daemon test | reader (`adapters/pi_family_skills.py`): the person: a `custom_message` `customType:"skill-prompt"` (`details.name`, `details.path`, the plugin only in the path); the model: a `read` with `path:"skill://<name>"` (a name can hold spaces; `skill://x/…` is inside a skill) or of a `SKILL.md` path; turn = the record `id` of the newest user message or skill prompt; a plain `/herdr` is a user message and the model then reads `skill://herdr` (one `human` use); a `skill://` read names the skill short, unless the file's skill prompt gave its path; subagents: `<stem>/<name>.jsonl`, every level; 17.4.0, 2026-11-05; fixture tests | reader (`adapters/pi_family_skills.py`, same file format): the person: a user message that starts `<skill name="x" location="…/SKILL.md">`; the model: a `read` of a `SKILL.md`; `/exit` and other commands stay plain text; no subagents; 1.1.0, 2026-11-05; fixture tests | reader (`extensions/agy/skills.py`): the person: a `USER_INPUT` step with `/x is a [Slash Command]:` and `<SKILL>The user has explicitly invoked the (x) skill`; `[Slash Command]` for `<PLAN>`, `/goal`, `/teamwork-preview` has no `<SKILL>` and counts for nothing; the model: a `PLANNER_RESPONSE` `view_file` (`AbsolutePath`) or `read_file` (`Path`) of a `SKILL.md` (a `file://` prefix is possible); the plugin is in the path `…/config/plugins/<plugin>/skills/<dir>/SKILL.md` and the directory name can differ from the skill's own name; turn = the step index of the newest `USER_INPUT`; a `/babysitter:call` that agy did not expand and the model then loads is one `human` use; subagents: each child conversation, every level; 1.4.12, 2026-11-05; fixture tests | reader (`extensions/codex/skills.py`): the person: a user message `$name`, then a user-role message that starts `<skill>\n<name>…</name>\n<path>…</path>` (the name is full); the model: no tool, an `event_msg` `item_completed` `CommandExecution` whose `parsed_cmd` has a `read` of a `SKILL.md` (the name from the path: `…/plugins/cache/<market>/<plugin>/<version>/skills/<skill>/SKILL.md`); a `/name` that hage sends is plain text and is not expanded (the model then reads the skill: one `human` use); turn = `turn_id`; subagents: each child rollout (`subagent_history_start_ordinal`: the copy of the parent's history is skipped); 0.166.0, 2026-11-05; fixture tests | `skills` (#791, `extensions/cursor/skills.py`): a `Read` call (typed call 8) on a `SKILL.md` is a use, by the model; a query that names the skill (`/name`) is the person's. Cursor writes no other skill record. Measured 2026-11-30 with a probe skill (the model read its `SKILL.md`); a subagent's uses carry `subagentId` | reader (`extensions/opencode/readers.py`, #1087): each `tool` part named `skill`, id in `state.input.id`; a call whose state is `error` is no use; a turn ends at each `idle` message (a turn woken by an agent has no `user` message); such a use is `model`. Time is the part's `time_created`. The person (#1093): each `id` of a `user` message's `skills` list (`[{id, name, text, mention?}]`, a skill sent with `POST /api/session/{id}/prompt`; the TUI's pick uses the same route, from its client code, not driven), and the `skill` of a `skill` message (`{skill, name, text}`, from the experimental activate route); each is a `human` use, at the row's `time_created`; a model call of the same skill in that turn is no second use. `opencode run "/probe-skill"` stores plain text and makes no skill call, so it is no use. Measured on v2.6.6 ([opencode-column](../research/opencode-column.md) §9). With subagents (#1088): `OpencodeAdapter.skills` returns the session's own uses plus each subagent's, every level, through `with_subagents` (as cursor); each subagent's uses are `skill_uses(store, child_id)` and a row has `subagentId` and `subagentLabel`. A subagent's `user` message, written by the parent's `subagent` tool, has no `skills` list even when its prompt names `/probe-skill` (plain text; measured v2.6.6, #1175), so a mention in a task prompt is no use; the child model's `skill` call is. The plan stays the parent's own. Test: `test_the_skill_uses_of_a_child_and_a_grandchild_show_with_their_subagent`. |
| Branch (`branch`, `session.list` `branch`, #575) | `gitBranch` on each record, follows a checkout in the session; `"HEAD"` when detached (read as none); the newest record that has it; 2.1.311, 2026-11-16; fixture tests | none: the session header has `cwd` only; 18.20.0, 2026-11-16 | none, as omp; 1.1.0, 2026-11-16 | not measured (no agy conversation on the measuring machine) | `session_meta.payload.git.branch`, written once when the session starts (`git: {commit_hash, branch}`); 0.167.1, 2026-11-16; fixture tests | yes: `branch` (`extensions/cursor/branch.py`): root field 21 repeats `{1: repo folder, 2: branch}` per git repo the chat tracked; the repo that holds the chat's cwd, else the first. Measured 2026-11-30 in a scratch git repo on branch `feature-probe`; root field 19 (`active_branch_name`) was absent there. A created chat too (#860): core reads its branch from its store | none: the store has no branch ([opencode-column](../research/opencode-column.md) §10); `WITHOUT` |
| Plan progress (`plan`, `session.plan`, `hage plan`, `session.list {plan: true}`, #573) | reader (`extensions/claude/plan.py`): `TodoWrite` `input.todos[{content, status, activeForm}]`, a snapshot; `TaskCreate` `{subject, description}` with its id in the result (`toolUseResult.task.{id, subject}`) and `TaskUpdate` `{taskId, status?, subject?}` (`deleted` leaves), replayed; the tool used last is the plan; `isSidechain` records and `is_error` results skipped; root transcript only; 2.1.311, 2026-11-15 (`TaskCreate`/`TaskUpdate` measured, `TodoWrite` from its known shape: no use on this machine); fixture tests | reader (`extensions/omp/plan.py`): each `todo` `toolResult` `details.phases[{name, tasks[{content, status}]}]`, a snapshot whatever its `op`; statuses `pending`, `in_progress`, `completed`, `blocked`, `abandoned`; phases flattened; root file only; `user_todo_edit` not found, not read; 18.20.0, 2026-11-15; fixture tests | none (no plan or todo tool) | reader (`extensions/agy/plan.py`): `brain/<id>/task.md`, a Markdown checklist (`[ ]`, `[/]`, `[x]`), written only in planning mode; `at` is its mtime; a child conversation gives none; from the prompt template, no planning-mode run found (0 `task.md`, 2026-11-15); fixture tests | reader (`extensions/codex/plan.py`): each `response_item` `function_call` `update_plan`, `arguments` `{explanation?, plan[{step, status}]}`, a snapshot; root rollout only (a child gives none); 0.133.0, 2026-11-15; fixture tests | `plan` (#791, `extensions/cursor/plan.py`): the root's todos, root field `3` (one `TodoItem` reference each; status 1 pending, 2 in progress, 3 done). A plan made in plan mode is the Question ask (#808, above), not a todo list. Measured 2026-11-30, cursor-agent 2026.11.22-e9042b2 | reader (`extensions/opencode/readers.py`, #1087): the newest `todowrite` tool part that has `state.input.todos[{content, status}]` and no `error` state (each call sends the full list), through `plan_progress`; `at` is the part's `time_updated`. An empty list is no plan. v2.6.6 ([opencode-column](../research/opencode-column.md) §9); `todowrite` was seen in one first run, and a model may be offered no such tool |
| Background jobs (`background_jobs`, `session.backgroundJobs`, #369, #371) | reader (`extensions/claude/jobs.py`): Bash `toolUseResult.backgroundTaskId` (`run_in_background` = asked; `timedOutAfterMs` or `backgroundedToDeliverMessage` = moved), the end from `<task-notification>` (`completed`, `failed` with `exit code N`, `killed` = stopped) or a `TaskStop` result; 2.1.285 and 2.1.293, 2026-10-30; fixture tests and a real test. A subagent's job (#410): each `subagents/agent-<id>.jsonl` with the same reader, `subagentId` = its id, `subagentLabel` = its `meta.json` description; the end from that file, else the main transcript's `queue-operation` (claude writes both, 3 of 3); 2.1.293 (through `claude-agent-acp`) writes the subagent's Bash result with no `toolUseResult`, so the result text ("in background with ID: X") names the job; claude terminates a subagent's job at the subagent's final response and writes no end, so a job with no end whose subagent ended is `stopped` at the subagent's `endedAt`, with a `note`; 2.1.285 and 2.1.293, 2026-10-31; fixture tests and two real tests (an exit code; stopped with its subagent) | reader (`extensions/omp/jobs.py`, #373): `kind: "bash"`: a `bash` result with `details.async.state: "running"`, `type: "bash"` (`async: true` = asked, else moved by `bash.autoBackground`); `bg_N` is reused in a file, so a start pairs with the next end of its id; the end is an `async-result` message (`details.jobs[]`, no status: "Command exited with code N" or "Command timed out" in the job's text = failed, else done), a `hub` `wait`/`jobs` result (`completed`, `failed`) or `cancel` (stopped); `session_exit` after a running job = ended (omp's exit kills it); output = the cited `artifact://N` file (`<stem>/N.bash*.log`); a `task` job is a subagent. `kind: "process"`: a `hub op:"start"` result's `details.daemon` (`id`, `name`), later `hub` results and `launch-completion` by `id`; state from the broker's `~/.omp/run/daemons/<scope>/daemons/<name>/meta.json` when its `id` matches (`outlivesSession`: the daemon keeps it `running` after the session; a dead `pid` = ended; another `id` under the name = ended), else from the session file with `note`. A process row can be `ended` while the session lives: the broker, not the session, owns it, so its record decides. The broker writes `meta.json` for every `hub op:"start"` process, also with no `persist` or `detached` (a `sh -c "sleep 5; exit 3"` process: `state: "failed"`, `exitCode: 3`, `exitedAt`, no `pid` after the exit), so a process row has `outlivesSession: true` while that record lasts. 17.4.0, 2026-10-30; fixture tests, daemon tests (a session that is not alive: a running `bash` job and a process with no record are `ended`, a process with a record keeps its state), and a real test for each kind. A subagent's job (#410): its own file `<stem>/<name>.jsonl` with the same reader, every level (2 of 212 subagent files had one, 17.4.0, 2026-10-31); fixture tests and a real test | none: pi's `bash` has no background mode (#370) | reader (`extensions/agy/jobs.py`): a `run_command` past `WaitMsBeforeAsync` (always moved) gives the result step "Tool is running as a background task with task id: `<cid>/task-<step>`" (it stays `RUNNING`; step `p + 1 + k` is call `k` of planner step `p`; a `schedule` timer gets a task too and is no job); label = `toolSummary`, else the Task Description, else the command; output `tasks/task-<step>.log`. The end is `messages/*.json` from sender `<cid>/task-<step>`: "finished with result" with "(The) command exited with code N" (0 = done, else failed), "was canceled" = stopped (a `manage_task` kill or the person), or `sender: "system"` "[Notice] All your subagents and background tasks have been stopped due to server restart" stops every earlier unfinished job at the earliest restart notice after its start; other notes ("output has stabilized") and senders do not count, `read.json` is ignored; no message at agy exit (ended). 1.4.10, 2026-10-30; fixture tests and a real test. On 1.5.19 and 1.5.23 (on disk, 2026-12-04) a `messages/*.json` file still has a top-level `sender` (a job end, a schedule fire, the restart notice): only the transcript's `SYSTEM_MESSAGE` step moved it into its content, so the job reader is unchanged (#798). A subagent's job (#410): the child conversation with the same reader (its own steps and `messages/`), every level (5 of 13 child conversations had one, 16 jobs, 1.4.12, 2026-10-31); fixture tests and a real test | reader (`extensions/codex/jobs.py`, #395): a command past its `yield_time_ms` (codex's "background terminal", always moved) returns a `session_id`, not an `exit_code`. Code mode: a JSON chunk in the `exec` script's `custom_tool_call_output`, paired with the script's `tools.exec_command` / `write_stdin` calls in text order only when the counts match (else the command is unknown, label "background terminal N", until the end item names it); older rollouts: a `function_call` `exec_command` result with the header line "Process running with session ID N" (only the lines before `Output:` count, not the command's output). A poll (`write_stdin`) that names a running id adds no job. The end is the `item_completed` `CommandExecution` with that `process_id` (`command` argv, `exit_code`, `started_at_ms`, `completed_at_ms`; written only at the end, also after the turn ended; a job that ends while its `exec` script still waits on a parallel call gets it before the script's result that starts the job, so the reader keeps such an end and applies it when the job starts, if `started_at_ms` is not before the script call: a `process_id` can come again, #621, 0.164.0, 2026-11-12): 0 = done, -1 = stopped (codex killed it: at `codex exec`'s end, and at stdin EOF of hage's `codex app-server`), else failed. A thread with `history_mode: legacy` (started by an older codex, `rollout/src/policy.rs`) gets no `CommandExecution`: there the end is the paired `write_stdin` chunk with `exit_code`, at that output's time (measured: a resumed legacy thread); older rollouts: a `write_stdin` result with the header line "Process exited with code N". An end after a `write_stdin` that sent Ctrl-C (`\u0003`) to that session = stopped, no exit code (#369: stopped = killed; codex writes exit 1). No output file (codex keeps it in memory). 0.164.0, 2026-10-31; fixture tests (measured `codex exec` runs), a daemon test (not alive: `ended`) and two real tests (an exit code; stopped at `session.stop`). A subagent's job (#410): the child's own rollout (`extensions/codex/subagents.py`, every level) with the same reader; the rollout starts with a copy of the parent's history, with the parent's job calls but not their `CommandExecution`, so a job that starts before `subagent_history_start_ordinal` is not read from the child; `subagentLabel` = the `task_name`. The writer process holds its children's locks and rollouts too, so `recognize_processes` skips a child rollout (`is_child`); before that, 10 child threads were stored as sessions, and such an old row lists no jobs. 0.166.0, 2026-10-31; fixture tests (a measured `codex exec` run) and a real test | `background_jobs` (#791, `extensions/cursor/jobs.py`): a shell call whose result holds the shell id (field `9`) and the pid (`11`) is a job; state, exit code and output come from `projects/<slug>/terminals/<n>.txt` (a footer with `exit_code` and `ended_at` ends it; no footer: `running` while the pid runs, `ended` when it is gone; no file: `ended`). While the job runs, cursor rewrites the header in place: `running_for_ms` changes at the same offset (measured 2026-12-21, #1025). The file grows without limit, so the reader reads the file's tail (#1025). The header holds the command, so it can be longer than the tail window (a heredoc of 70 KB). The header ends at the first `\n---\n`; the reader finds that end with a scan from the file start that stops there, then reads from the later of the header end and the start of the tail window (#1032). A subagent's job carries `subagentId`. Measured 2026-11-30 (two background shells). A killed job's footer has `exit_code: unknown` (header `status: failed`): `stopped`, no exit code, the end time from `ended_at`. A job with no footer whose pid (`11`) is gone is `ended` (seen after a resumed chat; `kill(pid, 0)`, not a `ps` read). `hage stop` of the chat kills the job and writes no footer; the chat is then not alive, so the job is `ended`. Measured 2026-12-22, cursor-agent 2026.12.15 (#1033) | reader (`extensions/opencode/subagents.py`, #1088; opencode 2.6.6, 2026-12-24). A job is a `shell` tool part with `input.background` true and `state.metadata.shellID` (`sh_...`; how = `asked`); `label` = `input.description`, else the command. `running` while a `job` row (`kind` `shell`, `id` = the shell id) stands, in the session that ran it (a child's job row has the child as `session_id`, and stays when the subagent's own row is gone). The row is deleted at the end; the session that ran the shell then gets a `synthetic` message (`metadata` `{source: shell, shellID, jobID, state, exit}`, text `<background-result kind="shell" id=... state="completed" ...>`): `completed`: `signal` set (a kill) = `stopped` with no exit code, `exit` 0 or none = `done`, other `exit` = `failed` with `exitCode`; `cancelled` = `stopped`; `error` = `stopped` (measured only from `DELETE /api/shell/{id}`, a removal; #1120); any other state = `ended` (`_SHELL_STATES`; measured 2026-12-25, #1100). Output = the text in the tags (last 16 KiB), end time = that message. The tag ends after ` command="<description>">` (OpenCode does not escape the command); **known limit**: a result whose `description` is not the command is cut at the first `>` of the tag, so the tail of a command with `>` shows in the output (in every measured result `description` is the command; `test_known_limit_a_shell_result_whose_description_is_not_the_command_cuts_at_the_first_greater_than_sign`, #1136). No row and no result = `ended`. A subagent's jobs are listed with `subagentId` and `subagentLabel` (`subagent_jobs`). Tests: `test_the_jobs_of_a_session_run_while_their_job_row_stands`, `test_a_job_whose_result_exits_zero_is_done_with_its_output`, `test_a_job_whose_result_exits_non_zero_is_failed`, `test_the_jobs_of_a_grandchild_are_named_by_it` Limits: a foreign parent reads live while its own row or any descendant row is busy (`BUSY_SQL`, #1100), so a working subagent and its jobs read `running` while a row of the parent's tree is busy, also after the parent's own turn ended (the daemon reads `running` only for a live session). A background job that runs after every row of the tree went idle reads `ended` until its result arrives: a standing `job` row does not make the session live. A finished job can read `ended` for a moment: its `job` row is gone and its result message is not written yet (seen in a #1100 walk; #1120). A writer killed with `kill -9` leaves a child row busy, so that parent and child read live and `running` while a server holds the store. |
| Agent schedules (`schedules`, `session.list {schedules: true}`, #716) | reader (`extensions/claude/schedules.py`): session crons from the transcript (`CronCreate` tool_use; its result's `toolUseResult.id`, `recurring`, `nextFireAt` on 2.1.311; `CronDelete` ends one), wakeups (`ScheduleWakeup`, `toolUseResult.scheduledFor`; a later one ends the last; `stop: true` cancels), fires (user records `turnOrigin: "scheduled"` with `scheduledTaskId`, deduped by `scheduledFireId`), durable crons from `<cwd>/.claude/scheduled_tasks.json` by `createdBySessionId` (read at most every 30 s); a cron named in text is not one; root transcript only; 2.1.311, 2026-11-20 (the shapes of #647); fixture tests. Real tests (#738, through claude-agent-acp, claude 2.1.293, 2026-11-29): a session cron with its fire and its `CronDelete`, a `ScheduleWakeup` with its fire, and the folder lock (`{sessionId, pid, procStart, acquiredAt}`, measured; taken once a cron is made). A durable cron's real test skips where claude keeps the cron session-only (the `durable` flag is server-side). Over ACP a fire names no task: it is matched by its prompt (one open schedule with it). A wakeup dies with claude's process: made, then the session stopped and resumed, it does not fire (none 60 s after its time; claude 2.1.311, 2026-12-04, #873). So `ClaudeSession.process_started_at` (each spawn: create, resume, fork) ends a wakeup made before it; a session cron comes back on resume (`test_a_resumed_claude_shows_its_loop_run_with_no_prompt`) and is not ended by it. Real test `test_a_claude_wakeup_shows_ended_after_its_session_is_stopped_and_resumed` | none: omp's `/loop` repeats a prompt after each turn, with no clock (`extensions/omp/adapter.py` has no reader; 18.22.2, 2026-11-20) | none: pi has no scheduler; the user's own extension is outside hage (1.1.0, 2026-11-20) | reader (`extensions/agy/schedules.py`): the planner call `schedule` with `DurationSeconds` (a timer; next = the step's time plus it) or `CronExpression` (a cron); its result step is `RUNNING` with task `<cid>/task-<step>`; fires are the `SYSTEM_MESSAGE` steps from that sender, "completed after reaching its maximum" ends a cron, a timer ends at its fire, a `manage_task` kill's result `Task "<id>" cancelled.` cancels either (1.5.23, #768); agy's schedules die with the process (no file); 1.5.13, 2026-11-20; fixture tests. On 1.5.19 (2026-11-30) a `SYSTEM_MESSAGE` has no top-level `sender`: it is in the content (`[Message] ... sender=<cid>/task-N`), read by `transcripts.system_sender` (#738; before, every fire was missed). A fire starts a `scheduled` turn at its step (`recordId`, so `hageTurnId`; #761); the turn ends as agy's turns do (`inferred`, `turnState` `unknown`). Real tests (#738) run live on agy 1.5.19, 2026-11-30: a cron (`IsDaemon true`, `MaxIterations 1`) and a timer (`DurationSeconds 60`) read their fires, each linked to its turn; the link comes at the next turn sweep (about 60 s). `IsDaemon` with `DurationSeconds` is refused by agy ("IsDaemon cannot be used with DurationSeconds"). Measured 1.5.19, 2026-11-30: (a) a timer made in a child conversation (`invoke_subagent`) is in the child's own transcript and fires there; the parent's list stays empty. (b) A cron (`IsDaemon true`) is stopped with `session.stop` and resumed with `session.resume`: it does not fire after the resume (no fire in about 2.5 min; again on 1.5.23, 2026-12-04, no fire in 75 s). #798: the row reads `ended` once resumed, because `AgySession.process_started_at` (each spawn) is after its `createdAt`; at the resumed process's first prompt agy writes a `SYSTEM_MESSAGE` from `system`, "[Notice] All your subagents and background tasks have been stopped due to server restart" (not at the resume itself), and the reader ends every schedule before it as `stopped` (1.5.23, 2026-12-04; real test `test_an_agy_cron_shows_ended_after_its_session_is_stopped_and_resumed`). An agy in a terminal hage does not drive: the sweep's `ps` start of its process (`ProcessHandle.started_at`) does the same, from the next sweep. | none in the CLI: schedules live in the desktop app's `automations` table (0.169.0, 2026-11-20) | none: no schedule reader; no Cursor schedule record was observed, so none is read (`cursor-column` §9) | reader (`extensions/opencode/schedules.py`, #1089; v2.6.6, measured 2026-12-25): the session's `automation` rows (`session_id` = the creator) give `id`, name, trigger (`at`, `cron`, `every`), action (`prompt`, `shell`), `status` (`active`, `paused`, `done`; a pause keeps `next_due_at`, measured #1111, and the row reads `paused`, not ended; only `done` is an `endState`), `next_due_at`, `expires_at`, `tz`. The row also gives `every`/`at` (the trigger's text), `periodSeconds` (`every` parsed), `tz` (the trigger's, else the row's column), `command` (a shell action) and `paused`; a row whose `trigger` or `action` is not JSON is skipped, and a malformed `synthetic` message hides no fire (#1111). Fires are the `synthetic` messages with `metadata.source` `automation` (`msg_<automation id>_<run>`, newest 50); a shell fire writes no message, so `last_run_at` is the one fire. A deleted automation has no row and leaves the list. The row is in the store, so the schedule comes back: any opencode that uses the store fires it (source `opencode-automation` in `COMES_BACK`, note "Fires in any opencode that uses its store."), and `expiresAt` is the row's own. `event` triggers, `code` actions and `{subagent}` targets are not measured. Config `automations: false` is not read (hage does not read OpenCode's layered config): such rows still list as cancellable, and an ask ends with the schedule still running |
| Ask to cancel an agent schedule (`cancel_schedule_prompt`, `ask-cancel`, `cancellable`, #767, #768) | offered: a session cron (`session-cron`) by `CronDelete` with its id, sent as a prompt to a driven, live, idle session (`ifIdle`, never woken, `channel: false`). The reader ends the cron at the `CronDelete` result (measured 2.1.293 over ACP in #738); a durable cron, a wakeup: not offered, not measured | none: no reader, so no cancel | none: no reader, so no cancel | offered: a cron (`agy-cron`) by `manage_task` with `Action "kill"` and its `TaskId`. The kill's result step (planner step `p + 1 + k`) says `Task "<cid>/task-N" cancelled.` and no message follows; the reader ends the cron there as `cancelled`, and it fires no more. A `schedule` cron with `IsDaemon` true ends its turn, so the session is idle and can be asked; one without it holds its turn until its last run, so it is not offered (the reader's `isDaemon`, from the call's arguments). A timer (`agy-timer`): not offered, because agy holds its turn on the stream until it fires (the session stays busy; `manage_task` kills it in the transcript all the same). A cron made by an earlier agy process is not open (#798). Measured on agy 1.5.23, 2026-12-04 (live), and on the kills of schedules in on-disk transcripts (2026-11-11 to 2026-12-03); fixture tests and a real test | none: no schedule in the CLI (desktop app only), so no cancel | none: no schedule reader | offered: `opencode-automation` rows, by the `execute` tool (Code Mode) with `return await tools.automation.delete({id: <id as JSON>})` (the id is `json.dumps`-escaped); a `paused` row is offered too, and its delete removes the row (measured #1111); the delete removes the row (measured v2.6.6, 2026-12-25, #1089, with a scripted OpenAI-compatible model and the default config, where Code Mode is on and the model is offered `execute`, not `automation_*` tools). The prompt needs Code Mode's `execute`. A real model cancels one in `test_opencode_automation_is_made_listed_and_cancelled_by_a_real_model` (`claude-agent/haiku`, mode `default` with each ask allowed, 2026-12-25); with the `claude-agent` provider, the model is told after each call that it was denied ("don't ask" mode), but OpenCode ran it. In mode `auto`, the model then refused the cancel call (#1130: the row removed in `auto` 0 of 3 runs, in `default` 2 of 2; the denial text is the same in both; why the modes differ is not measured). The `auto` runs came from a temporary `parametrize(["default", "auto"])` of the real test, which is not in the tree |
| Normalizer fixture | `tests/fixtures/claude/` | `tests/fixtures/omp/` | `tests/fixtures/pi/` | `tests/fixtures/agy/` (mirrors `brain/<id>/…`, with `history.jsonl`) | `tests/fixtures/codex/transcript.jsonl` | `app/tests/fixtures/cursor/projects/workspace-example/agent-transcripts/<id>/transcript.jsonl`; the store reader is tested in `app/tests/test_cursor_adapter.py` | `app/tests/fixtures/opencode/home/.local/share/opencode/opencode.sql`, a store built from SQL at test time (`store_breaks` in `test_agent_guards.py`); the reader is tested in `app/tests/test_opencode_adapter.py` |

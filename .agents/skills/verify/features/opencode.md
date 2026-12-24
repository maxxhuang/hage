# OpenCode

hage reads every OpenCode session from OpenCode's one SQLite store (`~/.local/share/opencode/opencode.db`) and tells which sessions are live (#1011). It also creates and drives sessions of its own, one `opencode acp` process for each, in its own OpenCode folders (`<hage home>/opencode/{data,config,state,cache}`), so they are in hage's store, not the user's (#1013). Only a server process holds the store: the shared service (`opencode serve --service`) or a private `opencode serve --stdio --port 0` (a child of `run --standalone`, `acp` or a `--standalone` TUI). A session is live when its row is busy (`time_busy > coalesce(time_idle, -1)`) and a server of hage's store runs; it shows as `live, no terminal`. The store names no writer, and a `kill -9` of the writer leaves the row busy. hage's plugin names the server of each turn, so with the plugin a killed private writer's row is not live, also while the service holds the store (#1073). Facts: `docs/research/opencode-column.md` §4, §5 and §12.

## Sub-features

- `opencode-live-service`: a turn in the shared service (a default-mode `opencode run` joins it) is `live, no terminal` in `hage ls` while it runs.
- `opencode-live-private`: a turn in a private writer (`opencode run --standalone`) is `live, no terminal` while it runs.
- `opencode-writer-killed`: after a `kill -9` of the only writer, the row stays busy in the store, and `hage ls` shows the session not live.
- `opencode-writer-named` (#1073): with hage's plugin installed, the `serve --stdio` of `run --standalone` holds its turn with its own pid (`hook.channels`); after a `kill -9` of it, the row is not live although the shared service still holds the store.
- `opencode-writer-continued` (#1095): the plugin names a `run --standalone` writer, then a `kill -9` of it, then a default-mode `opencode run -s <id>` continues the session in a service that has no plugin (it started before `hage hook install`). The killed writer's row is not live, and the continued turn is `live` while it runs (its `-s` client is the session's terminal).
- `opencode-service-resume` (#1095): a `kill -9` of a service that has the plugin during a turn, then `opencode service start`. The next boot resumes the busy session (a synthetic "server restarted" message and a new model turn). The walk measures whether, and how soon, the plugin in the new service holds the session, and expects `live, no terminal` while the resumed turn runs. G2 passes also without the #1095 daemon fix: no process holds the store for about 5 s before the new service starts, so a sweep then drops the old name. `test_a_gone_writer_name_yields_once_the_store_shows_a_later_write` proves the case where the new service claims the session before such a sweep.
- `opencode-unmatched-clients` (#1073): a client with no `-s` (default-mode `run`, `run --standalone`) is not counted in `hage discover`'s "could not be matched" line while its turn runs.
- `opencode-idle`: after a clean turn end, the session is not live, also while the service still holds the store.
- `opencode-create` (#1013): `hage new --agent opencode --mode default --model <provider/model>` starts a created session; its path is in hage's store, and the user's store is untouched. The acp process has hage's four XDG folders and a gate policy in its content config.
- `opencode-gate`: in `default` and `plan` a shell command opens an ask that offers Allow and Deny only (no "always"). Allow runs it. A Deny ends the whole turn, and the command does not run. The `question` tool opens no permission ask: its form is the ask.
- `opencode-steer`: a prompt during a turn is steered into it (`_session/steering`: "steered the running turn"), reaches the model, and the turn ends `end_turn`. A prompt that is not steered waits in hage's queue, and a cancel gives its text back (proved by `test_opencode_session.py`; a walk cannot make one, since the steer always succeeds during a turn).
- `opencode-cancel-stop`: a cancel ends the turn `cancelled`; a stop during a turn leaves the row idle (`time_idle` set, `time_suspended` empty) and ends every process under the acp (server, pty daemon, command), by pid and start time.
- `opencode-resume-fork`: a resume starts a new acp on the same OpenCode session and the model sees the earlier turns; a fork (`hage new --parent <id> --start fork`) is a new session with `fork_session_id` set.
- `opencode-model-mode`: `hage config <id> --model <m>` changes the model of the next turn; a live change from `default` to `plan` (through `hage acp-proxy`, as Toad does) makes OpenCode's agent `plan`. A change across the gate (`auto` and a gated mode) is refused.
- `opencode-question`: the `question` tool is a Question ask (`hage answer <ask> 1=Blue`), and the answer reaches the model.
- `opencode-plan` (#1087): the newest `todowrite` call of an OpenCode session is its plan: `hage plan <id>` prints `0/2  now: <the in_progress item>` for two todos, one `in_progress`, one `pending`.
- `opencode-skills` (#1087): each `skill` tool call of the session is a skill use: `hage skills <id>` lists `probe-skill`.
- `opencode-reported-model` (#1087): the model of the newest assistant message (`providerID/id`) is the session's `reported` in `hage ls --json` (`reported.model` `hvfake/scripted`).
- `opencode-subagents` (#1088): a subagent of an OpenCode session (a `session_v2` row with `parent_id`) is in `hage subagents <id> --json` with its `type` (`general`), `description`, state `done` and its nested subagent under it (`parentId`).
- `opencode-jobs` (#1088): the session's background shell job and a subagent's job are in `hage jobs <id>`, `done`, with their output in `session.backgroundJobs`; the subagent's job names its subagent.
- `opencode-subagents-live` (#1100): while a subagent works and the parent's own turn has ended, the parent row is `live` in `hage ls --json`, its subagent reads `running` in `hage subagents` and its shell job reads `running` in `hage jobs` (walk check H5).
- `opencode-subagent-activity` (#1088): while a subagent works and the parent's own rows stand still, the parent's `lastActivityAt` in `hage ls --json` follows the subagent's writes.
- `claude-agent-reader`: a Claude Code transcript that OpenCode's `claude-agent` provider wrote (`entrypoint: "opencode"`) is no claude row in `hage ls` (#1012).
- `claude-agent-process`: a live `claude` that OpenCode's `claude-agent` provider started is no live claude session and no unmatched claude process (#1012).
- `claude-agent-hook`: hage's claude hook does not answer in that `claude` (#1012).
- `opencode-plugin-install`: `hage hook install --agent opencode` writes one file, `hage.ts` (`hage-<8 hex>.ts` in another hage home), into `$XDG_CONFIG_HOME/opencode/plugins` and keeps every other entry (#1014).
- `opencode-plugin-doctor`: `hage doctor` reads the plugin `ok`, and `too old` (a `warn` row, `hage's shim is out of date; reinstall`) once its text differs from a fresh render (#1014).
- `opencode-plugin-live`: a foreign `opencode acp` session is live in `hage ls` while its turn runs, and not live after it, with its process still running (#1014).
- `opencode-plugin-ask`: a foreign session's ask is in `hage pending`; `hage allow` runs the call and OpenCode withdraws its ACP dialog (`$/cancel_request`); an answer at the dialog first ends the ask in hage as `ended-elsewhere`, `endedBy` `dialog` (#1014).
- `opencode-plugin-standing`: the model of a foreign session gets hage's standing text in its system text (#1014).
- `opencode-plugin-question` (#1090): a foreign session's `question` form (the ACP client declares form elicitation, so OpenCode sends it as `elicitation/create`) is one observe-only ask in `hage pending` (no options), with the question text in `hage show`; an answer at the form ends it `ended-elsewhere`, `endedBy` `dialog`, `ran`; a decline ends it `dialog`, `not-run` (`form.cancelled`).
- `opencode-plugin-aside`: with `HAGE_STARTED=1` in the OpenCode process the plugin does nothing: no ask in hage, no standing text, no session adopted from a plugin event (#1014).
- `opencode-herdr-pane` (#1021): `session.new` with `runsIn: "pane"` starts `opencode -s <ses_ id hage chose>` (`--auto` for `auto`) in a Herdr pane, with no `-p`; the bridge types the first prompt; the store row, Herdr's `agent_session.value` and the hage row all carry that id. `plan` and a model are refused before a pane opens. `hage doctor` row "Focus in Herdr finds an OpenCode pane after hage web restarts, or one hage did not open" needs `herdr-opencode-integration`, and warns when `XDG_CONFIG_HOME` is another folder. Move to Herdr (`session.moveToHerdr`) opens `opencode -s <id>` in a pane for a session the shared service holds (nothing ends) and for a standalone `-s` TUI (that TUI ends first; `--auto` is kept), and `opencode --standalone -s <id>` with only `XDG_DATA_HOME` (hage's OpenCode data folder) for a session hage made (its acp ends). A standalone TUI with no `-s` is refused. No Take over for a service session.

## How to get to it (user POV)

- CLI: `hage ls` (the STATE column), `hage discover` (a sweep now; it also counts the live OpenCode processes it could not match to a session).
- Page: the fleet row of the session.

## Driving it with vh

Preconditions: a real `opencode` (tested with v2.6.6). No model is called: the script runs `scripts/opencode_fakemodel.py`, an OpenAI-compatible server on a free local port, as the provider `hvfake` in the instance's `opencode.json`. A prompt `RUN:<command>` makes one shell tool call.

The whole walk is one script. It starts its own instance with `vh up` and ends with `vh down`:

```sh
.agents/skills/verify/scripts/opencode_liveness.sh [--opencode PATH]
```

It runs the OpenCode processes under `env -i` with the instance `HOME` and the four XDG folders inside it, so the store is the one the instance daemon reads. Before the service starts, it sets the scratch service to a free port (`opencode service set port`, never 49374) and checks it with `service get port`. Steps, each with a `hage discover` and a `hage ls --all` per poll:

- A: `opencode service start`, then `opencode run --auto "RUN:sleep 25"` (it joins the scratch service): expect `live, no terminal`. A2: `hage discover` names no unmatched live opencode process.
- C: after that turn ends: expect not live (the service still runs).
- F: `hage hook install --agent opencode` while the service runs, with no restart, so the service has no plugin (a running server loads a new plugin file only at its next start). Then `opencode run --standalone --auto "RUN:sleep 40"`; its `serve --stdio` child starts after the install and loads the plugin. F1: `hook.channels` gives that child's pid for the session. Then `kill -9` of that child. F2: expect not live (the row is busy and the service holds the store). Then `opencode run --auto -s <id> "RUN:sleep 30"` (default mode, so it joins the service). F3 expects `live` while that turn runs (the `-s` client is the session's terminal, so not `live, no terminal`). When the service runs no turn for the prompt, F3 fails and quotes what OpenCode said.
- E: a restart of the service, so it loads the plugin, then `opencode run --auto "RUN:sleep 40"` in the service. E1 expects `live, no terminal`; E2: `hook.channels` gives the service's pid for the session; E3, after the turn ends: not live.
- G: `opencode run --auto "CHILD: run the commands, then answer"` in the service. When the turn's first 4 s shell call runs and the plugin holds the session with the service's pid, `kill -9` of the service, then `opencode service start`. The script logs whether a store writer came back with no start, and the model requests after the kill (`G-model-requests.jsonl`). One loop then samples, until the resumed turn ends: `MEASURED G1` (no pass or fail) is whether, and how many seconds after `service start`, `hook.channels` gives the new service's pid for the session; G2 expects `live, no terminal` from a sweep while the resumed turn keeps the row busy. A `CHILD:` prompt makes the scripted model count the tool results after that prompt, so the resumed turn goes on with two more 4 s shell calls and a subagent. After a `RUN:` prompt the model would answer the restart notice with text at once.
- D: with the plugin, `opencode run --standalone --auto "RUN:sleep 40"` while the service still runs, so two servers hold the store. D1: the daemon's `hook.channels` gives the `serve --stdio` child's pid for the session. D2 expects `live, no terminal`; D3: no unmatched live opencode process. Then `kill -9` of that child; the service still holds the store and the row is still busy. D4: expect not live. Then `hage hook uninstall --agent opencode`, so B runs without the plugin.
- B: `opencode service stop`, then `opencode run --standalone --auto "RUN:sleep 40"`; its `serve --stdio` child is the only process that holds the store. B1 expects `live, no terminal`. Then `kill -9` of that child (found as the child of the `run` client). B2: `sqlite3 -readonly` shows the row still busy. B3: expect not live.

Each `kill -9` (F, G, D, B) goes to a pid only when its start time and argv are the same as when the script found it; else the walk stops as a failed setup.

It prints one `PASS`/`FAIL` line per check (and one `MEASURED` line for G1) with the `hage ls` state and the row's `live`, `noTerminal`, `liveness` and `livenessReason`, then `DONE CHECK: PASS` or `DONE CHECK: FAIL (<n>)`. Exit 0 only on PASS, 1 on a failed check, 2 when the walk could not be set up. Evidence is in `<evidence>/opencode/`: `journey.txt`, each sweep's `discover` and `ls` output, `A-processes.txt`, `F-processes.txt`, `G-processes.txt`, `D-processes.txt` and `B-processes.txt`, `G-model-requests.jsonl`, the `run` outputs, the scripted model's log and OpenCode's log without password lines. Waits: `HV_OC_LIVE_WAIT` (default 15 s) and `HV_OC_WAIT` (default 40 s).

On main at 7dcad39 (before #1011) it fails A and B1: the rows read `unknown`, and `hage discover` says `2 live opencode process(es) could not be matched to a session`. On main at c03dec1 (before #1073) it fails A2 and D3 (`1 live opencode process(es) could not be matched to a session`) and D4 (`live, no terminal` through the service's pid). On main at 858bae4 (before the #1095 daemon fix) F3 fails: the service runs the continued turn (`sleep 30`), and `hage ls` reads `unknown` all through it. G2 passes, and G1 measured no hold: the new service resumed the turn about 5.5 s after `service start` was called, and `hook.channels` named no pid for the session in 5 samples up to the end of that turn (+13.9 s). After the `kill -9`, no process held the store for 5 s (`service start` leaves a detached `serve --service` with parent pid 1; `launchctl list` has no OpenCode job), so nothing restarts the service by itself. The cleanup records a run's processes only while the run is still a child of the script, so it never signals a pid that the system gave to another process.

### The sessions hage creates (#1013)

One script, with its own `vh up` and `vh down`:

```sh
.agents/skills/verify/scripts/opencode_driven.sh [--opencode PATH]
```

hage starts the `opencode acp` itself, so the script gives the daemon only the binary (a link in the instance's `bin/`) and a provider in hage's config folder, `<hage home>/opencode/config/opencode/opencode.json`: the scripted model `opencode_fakemodel.py` with two models, `hvfake/scripted` and `hvfake/scripted2`. A prompt `RUN:<command>` makes one shell call, `ASK:` one `question` call. The scripted model logs, for each request, the model, the offered tools and the user messages, so the walk can tell that a steer, a model change or an earlier turn reached it. `opencode_set_mode.py` changes a live session's mode through `hage acp-proxy`, because no `hage` command does. Steps, one `PASS` or `FAIL` line each, with the evidence in the line:

- A: `hage new --agent opencode --mode default --model hvfake/scripted`: row `created`; the path is in hage's store, none in the user's; the acp process has `XDG_DATA_HOME` in hage's folder and the gate policy in `OPENCODE_CONFIG_CONTENT` (checked on its `ps eww` line, never printed).
- B: a shell prompt opens an ask with `allow_once` and `reject_once` only; `hage allow` runs the command.
- C: `hage deny` ends the turn `cancelled`; the command did not run; the model got no further request.
- D: `hage prompt` during a `sleep` turn prints `steered the running turn`, the model sees the text, and the turn ends `end_turn`; `hage cancel` during another turn ends it `cancelled` and the row is idle.
- E: `hage stop` during a turn: the row is idle (`time_idle` set, `time_suspended` empty); the acp, its server, its pty daemon and the command are gone (each pid with its start time); `processes.json` holds no entry for the acp.
- F: `hage resume`: a new acp pid on the same OpenCode session, and the model sees the first turn; `hage new --parent <id> --start fork`: a new session whose `fork_session_id` is the parent's, which also continues its conversation.
- G: `hage config <id> --model hvfake/scripted2`: the next request names `scripted2`; `plan` through `hage acp-proxy`: `hage ls` says `plan`, and the store's `session_v2.agent` is `plan`.
- H: a second session (`default`): `ASK:` opens one ask, the `question` tool, with `answer` and `reject_once`, and no permission ask before it; `hage answer <ask> 1=Blue` reaches the model.
- END: after the stops, no process with the instance's OpenCode data folder in its environment is left.

It ends with `DONE CHECK: PASS` or `DONE CHECK: FAIL (<n>)` (exit 0, 1; 2 for a failed setup or a leftover process). Evidence is in `<evidence>/opencode-driven/`: `journey.txt`, one file per step (`*-prompt.out`, `B-pending.json`, `H-show.txt`, `E-processes.txt`, `E-store-row.txt`, the store rows), the scripted model's log, hage's `opencode.json` and `processes.json`, and OpenCode's log without password lines. Wait: `HV_OCD_WAIT` (default 40 s). The walk takes about 80 s.

On main at ef745f8 (before #1013) it fails at step A: `hage new --agent opencode` says `unsupported operation: opencode cannot start sessions; its sessions can only be read`.

### The plugin (#1014)

```sh
.agents/skills/verify/scripts/opencode_plugin.sh [--opencode PATH]
```

One walk with a real `opencode acp` (tested with v2.6.6; every step, the Question steps included, measured on 2026-12-24), driven by `scripts/opencode_acp_client.py`, and the scripted model, which now also lists in its log (`seen`) which marker strings the request's system text holds. The OpenCode processes run under `env -i` with the instance `HOME` and the four XDG folders inside it, so the plugins folder is the one `hage hook install --agent opencode` writes to. A permission rule in the instance's `opencode.json` (`"permissions": [{"action": "shell", "resource": "echo hvask*", "effect": "ask"}]`) makes `RUN:echo hvask1` ask. No `HAGE_STARTED` is set, so the session is one hage did not start. Steps, one `PASS`/`FAIL` line each:

- I1: the install wrote one hage file next to a `herdr-opencode.ts` it left byte-identical. D1: `hage doctor` reads `ok`.
- A0: OpenCode raised its first dialog at the ACP client. A1, A2: `hage pending` shows the first ask, and `hage ls --all --temp --json` shows the session live (the work folder is under a temp folder, so `--temp`).
- B1, B2: the ACP client answers its dialog first: the ask ends in hage, `ended-elsewhere`, `ended by: dialog`, `result: ran`.
- C0 to C6: the second ask (C0: it reached the ACP client): `hage allow` answers it; the ACP client gets `$/cancel_request` (its `params.requestId`, not `id`); the scripted model sees the shell output; `hage show` says `(answered)` and nothing is pending; an answer the client still sends after the cancel (`HV_ANSWER_AFTER_CANCEL=1`) changes nothing: no notification, the ask stays answered. C6 is judged after the client has ended (OpenCode reads its input in order, so its clean exit comes after the late answer): that exit is the event the check waits on, not a sleep.
- L1, L2: with the `opencode acp` process still running (`HV_HOLD`) after both turns, the session is not live; the client then ends with exit code 0.
- S1: the model's system text had hage's standing text. H0 to H3: a second `opencode acp` with `HAGE_STARTED=1`: its ACP client gets the ask (H0), `hage pending` shows none (H1), the daemon log gains no `adopted ... from a permission hook` line (H2), and the model got no standing text (H3). H2 does not read the row's `live`: hage's own store scan (#1011) may show a busy server's session live whatever the plugin does. H1 and H2 look after a fixed window (3 s plus twice what A1 measured, at most 10 s counted): nothing is sent from such a server, so no event marks that nothing came. H1 to H3 fail when H0 failed, so a missing ask never reads as a pass.
- Q0 to Q8 (#1090, a third `opencode acp`, also no `HAGE_STARTED`; its client sets `HV_ELICIT=1`, which adds `elicitation: {form: {}}` to its capabilities, since without it OpenCode cancels a question form at once). Two prompts, `ASK:` and `ASK:`; the scripted model answers each with one `question` call (`Which color do you prefer, red or blue?`, options Red and Blue). Q0: the client got the form as `elicitation/create` (`mode` `form`, `message` `Questions`, `sessionId`, `toolCallId`, `requestedSchema` with `q0` (a `oneOf` of the options) and `q0_custom`; the raw line is in `acp3/raw.jsonl`, the parsed step in `acp3/acp.jsonl`). Q1: `hage pending --json` has one ask (`name` `question`, `kind` `other`, `kinds` empty, `canHandBack` false, title "OpenCode waits for an answer at its own dialog"), and `hage show` of it has the question text and `(pending)`. Q2 to Q4: the client replies `{action: accept, content: {q0: Blue}}`; the ask ends `ended-elsewhere` ("OpenCode's tool call finished"), `ended by: dialog`, `result: ran`; the scripted model's next request holds `User has answered your questions: ... "Blue"`. Q5 to Q8: the second form; the client replies `{action: decline}`; the ask ends `ended-elsewhere` ("cancelled at OpenCode's own dialog"), `dialog`, `not-run`, and the turn's `stopReason` is `cancelled` (the tool call update is `failed`, after `form.cancelled`).
- O1: after one line is appended to the plugin file, the `opencode-plugin` row of `hage doctor` (its header and detail lines, not the whole output: the `watch-views` row can read `too old` too) says `too old`.

Every check runs, whether an earlier one failed or not, and a `TALLY: <n> passed, <m> failed` line comes before the verdict. It prints `DONE CHECK: PASS` only when every check passed (exit 0), `DONE CHECK: FAIL (<n>)` (exit 1) otherwise, and exit 2 only when the walk could not be set up (no `opencode`, `vh up` or the scripted model failed) or a process of the instance is left over. At the end the script stops only the pids it recorded (with the start time they had, so a reused pid is never signalled), waits until each is gone, and runs `vh down` only when none is left over: with a leftover it keeps the instance folder, its daemon and web, names each pid, and leaves the cleanup to you (`vh down` would delete the folder under a live process). Evidence is in `<evidence>/opencode-plugin/`: `journey.txt`, `acp1/`, `acp2/` and `acp3/` (`acp.jsonl`, and `raw.jsonl` with every line OpenCode sent), `Q-pending.json`, `Q-show-pending.txt`, `Q-show-answered.txt` and `Q-show-declined.txt`, the scripted model's log, the plugin file as installed, and the `hage show`, `ls` and `doctor` outputs. `HV_OC_WAIT` (default 40 s) is the wait for each condition.

Negative control of the Question steps (2026-12-24): with `ENDS` in `hage_plugin.ts` cut to `permission.replied` (no `form.cancelled`, no tool end), the walk ended `TALLY: 29 passed, 2 failed`, `DONE CHECK: FAIL (2)`: Q3 and Q8 fail (the asks ended "the opencode process ended with this question open" when the turn ended, not at the dialog), and Q2 and Q7 still pass, since the ask ends at the turn's end anyway. The file was restored with `git checkout`.

Negative controls of the earlier steps, measured on an earlier build: with `stepsAside` always true in `hage_plugin.ts` the plugin never reports, and the walk ends with `TALLY: 11 passed, 11 failed` and `DONE CHECK: FAIL (11)` (exit 1; A1, A2, B1, B2, C1 to C6 and S1 fail, and O1 still passes, so the instance folder lasts to the end). With it always false, a `HAGE_STARTED` server reports too, and `TALLY: 19 passed, 3 failed` shows H1, H2 and H3 failing. Keep the `cleanup` trap out of pipeline subshells: bash 3.2 runs the EXIT trap in a subshell when a pipeline hits an unbound variable under `set -u`, and `vh down` then deletes the instance in the middle of the run. The trap runs only in the main shell, and the helpers default their arguments (`${1:-}`).

A guard note: `vh_guard.py` refuses a foreign session's ask for `hage allow`, `deny`, `answer`, `handback` and `show` unless that session's process runs with the instance's `HOME` (here the `opencode acp` process, whose `HOME` is the instance's). An ask that has ended is not in `hage pending`, so `hage show` of it is not checked.

### The readers (#1087)

```sh
.agents/skills/verify/scripts/opencode_readers.sh [--opencode PATH]
```

One script with its own `vh up` and `vh down`, a real `opencode` (tested with v2.6.6) and the scripted model. The OpenCode processes run under `env -i` with the instance `HOME`, the four XDG folders, `OPENCODE_DISABLE_AUTOUPDATE=1` and `OPENCODE_DISABLE_CLAUDE_CODE=1`; the scratch project is under the instance (`$HV_ROOT/work/opencode-readers`), because OpenCode walks the skill folders up to `/`. No service starts, so no port is used. The probe skill is `<project>/.agents/skills/probe-skill/SKILL.md`.

`todowrite` is not offered by default: the first run of this walk got `No tool named "todowrite" is currently available` and a `todowrite` part with status `error`. The tool sits behind the flag `todo` (the binary's own text: "Off by default in every build ... opt in with `OPENCODE_FLAGS=todo` or `experimental.todo: true`"), so the instance's `opencode.json` has `"experimental": {"todo": true}`. The script logs the offered tools of the request (`edit,execute,glob,grep,question,read,shell,skill,subagent,todowrite,webfetch,websearch,write`).

A foreign session: one `opencode run --standalone --auto "PLAN: ..."` in the instance's own user store. On `PLAN:` the scripted model makes a `todowrite` call (`load probe skill` `in_progress`, `reply` `pending`), then a `skill` call (`probe-skill`), then ends with the text `plan done`. After the run ends, `hage discover` adopts the row (`origin: foreign`). One `PASS`/`FAIL` line each, with the evidence in the line:

- S1, S2, S3 (store, `sqlite3 -readonly`): the `todowrite` part has two todos with the in-progress one named; the `skill` part has input id `probe-skill`; the newest assistant message has `model` `hvfake/scripted` (`variant` null).
- H1: `hage plan <id>` first line is `0/2  now: load probe skill`. H2: `hage skills <id>` names `probe-skill`. H3: the row in `hage ls --all --temp --json` has `reported.model` `hvfake/scripted` (the same `reported` object `hage config <id>` prints as `reported:`).

This session is foreign. `vh hage plan` and `vh hage skills` may name it, because `vh_guard.py` lets the read-only verbs `plan` and `skills` through for any row; a verb that drives a session is still refused.

The person's skill pick and a change of the model (#1093): `opencode run "/probe-skill"` is plain text (no `skills` list, no skill call), so the walk starts a private `opencode serve` (no `--service`) on a free port with a fresh `OPENCODE_SERVER_PASSWORD` (HTTP basic auth, user `opencode`). It makes a session with `POST /api/session`, sends `POST /api/session/{id}/prompt` with `skills: [{id: "probe-skill", mention}]`, waits for the `idle` message, then changes the model with `POST /api/session/{id}/model` (`hvfake/second`, variant `high`) and runs no later turn. It stops the server before `hage discover`.

- S4, S5 (store): the `user` message has `skills[0].id` `probe-skill`; the newest `model-switched` message has model `hvfake/second` variant `high`.
- H4: `hage skills <id> --json` gives one use, `probe-skill`, origin `human`. H5: the row's `reported` is model `hvfake/second`, effort `high`.

Evidence is in `<evidence>/opencode-readers/`: `journey.txt`, `A-store-tools.txt`, `A-store-message-types.txt`, `A-plan.txt` and `.json`, `A-skills.txt` and `.json`, `A-ls.json`, `A-reported.txt`, `B-prompt.json`, `B-model.json`, `B-store-*`, `B-skills.*`, `B-ls.json`, `B-reported.txt`, the scripted model's log, OpenCode's `opencode.json` and log without password lines. It ends with `DONE CHECK: PASS` or `DONE CHECK: FAIL (<n>)` (exit 0, 1; 2 for a failed setup or a leftover process). Wait: `HV_OC_WAIT` (default 40 s). The walk took about 50 s at a 1-minute load of 250.

On main at c03dec1 (before #1087) S1, S2 and S3 pass and it fails H1 (`no plan`), H2 (`no skill uses`) and H3 (`reported` is null): `DONE CHECK: FAIL (3)`. Before #1093 (d015634 plus the walk) every check but H4 (no uses) and H5 (`reported` stays `hvfake/scripted`) passes: `DONE CHECK: FAIL (2)`.

### The subagents and jobs (#1088)

```sh
.agents/skills/verify/scripts/opencode_subagents.sh [--opencode PATH]
```

One script with its own `vh up` and `vh down`, a real `opencode` (tested with v2.6.6) and the scripted model, set up as the #1087 walk is (`env -i`, instance `HOME` and four XDG folders, scratch project `$HV_ROOT/work/opencode-subagents`, no service, no port). One foreign turn, `opencode run --standalone --auto "SUB: delegate"`, runs about 40 s. The scripted model (`opencode_fakemodel.py`): the parent makes a `subagent` call (`general`, "child task") and a background `shell` (`sleep 30; echo parent-bg`), then ends its turn; the child makes a background `shell` (`sleep 8; echo child-bg`), a `skill` call (`probe-skill`, a project skill the script writes), three foreground `shell` calls (`sleep 6`) and a nested `subagent` call ("grandchild task"; the child is offered `subagent`, the grandchild is not). The run client stays up (`waiting for N background jobs`) until the last job ends. Measured shapes: `docs/research/opencode-column.md` section 9.

During the run the script samples every few seconds: the `job` rows (`jobs-polled.txt`), the parent's own newest write, the newest write below it (the recursive `parent_id` tree), and `lastActivityAt` of the adopted row after a `hage discover` sweep (`samples.tsv`). The parent turn ends first; the parent's rows then stay still for about 18 s while the child works. One `PASS`/`FAIL` line each, with the evidence in the line:

- S1 (store): the child row has `parent_id` = the parent, `agent` `general`, title `child task`; the grandchild row has `parent_id` = the child. S2: while the run went, the `job` table had a `subagent` row of the parent, a `shell` row of the parent and a `shell` row of the child (`session_id` = the child); the table is empty at the end. S3: the parent has a `synthetic` subagent result with `state="running"` (the child went idle with work left; `metadata.state` says `completed` even then, so the text attribute decides), a final one with `state="completed"`, and a shell result `completed` with the output `parent-bg`.
- H1: `hage subagents <id> --json` lists the child (type `general`, description `child task`, state `done`) and the grandchild under it (`parentId` = the child, state `done`).
- H2: `hage jobs <id>` lists the parent's shell job `done` (label `parent background`, the call's description) and the child's `done`, `(in subagent child task)`; `session.backgroundJobs` (through `vh rpc`) has the output `parent-bg` and `child-bg`.
- H5 (#1100): the last sample taken while the child row is busy and the parent's own row is not (the script samples every sweep and stops at the first sample that passes; a sample counts only when that window stood before and after its reads): the parent's `hage ls` row is `live`, `hage subagents <id> --json` has the child `running`, and `hage jobs <id>` has a job `running` (files `mid-run-subagents.txt`, `mid-run-jobs.txt`, with the row's `live`, `liveness` and `lastActivityAt` in their first line). The base before #1100 reads the parent not live and the child `ended`. When no sweep fell into that window the check prints `INCONCLUSIVE H5` (not a pass, not a failure; `TALLY` counts it, `DONE CHECK: INCONCLUSIVE`, exit 2): rerun on a less loaded host.
- H3: a pair of samples where the parent's own newest write is the same, the newest write below it is later, and hage's `lastActivityAt` is later. The measurement showed the parent does stop writing while the child works (`docs/research/opencode-column.md` section 9), so this is a real check.

`vh_guard.py` lets `subagents` and `jobs` (CLI) and `session.subagents` and `session.backgroundJobs` (RPC) name any row, like `plan` and `skills`: they only read. The guard test is `app/tests/test_verify_guard.py`.
- H4: `hage skills <id> --json` has `probe-skill` with `subagentId` = the child (the child used the skill; the parent did not).

A fact, not a check: while the child is busy the script records `mid-run-subagents.txt` (`hage subagents <id> --json`) and `mid-run-jobs.txt` (`hage jobs <id>`), each with the row's `live`, `liveness` and `lastActivityAt` at that time.

Evidence is in `<evidence>/opencode-subagents/`: `journey.txt`, `samples.tsv`, `mid-run-subagents.txt`, `mid-run-jobs.txt`, `skills.txt`/`.json`, `jobs-polled.txt`, `store-sessions.txt`, `store-synthetic.txt`, `store-tools.txt`, `subagents.txt`/`.json`, `jobs.txt`/`jobs.json`, `live-ls.json`, `final-ls.json`, the scripted model's log and tool schemas, OpenCode's `opencode.json` and log. It ends with `TALLY`, then `DONE CHECK: PASS` or `DONE CHECK: FAIL (<n>)` (exit 0, 1; 2 for a failed setup or a leftover process). Wait: `HV_OC_WAIT` (default 40 s).

On main at 7ca40f3 (before #1088, with this walk, the scripted model and `vh_guard.py` copied in) S1, S2 and S3 pass and H1 (`no subagents`), H2 (`no background jobs`), H3 (`lastActivityAt` stays at the parent's own write) and H4 (`no skill uses`) fail: `TALLY: 3 passed, 4 failed`, `DONE CHECK: FAIL (4)`.

### The agent's own automations (#1089)

```sh
.agents/skills/verify/scripts/opencode_schedules.sh [--opencode PATH]
```

One script with its own `vh up` and `vh down`, a real `opencode` (tested with v2.6.6) driven by hage over `opencode acp` (as in #1013, in hage's own OpenCode folders) and the scripted model. Through Code Mode the model creates automations (`execute` with `tools.automation.create`): the `JS:` rule of `opencode_fakemodel.py` makes one `execute` call with the code after `JS:`, and a user text with `return await tools.automation.<verb>(...)` (hage's cancel prompt) makes one `execute` call with that code. Waits: `HV_OCS_WAIT` (default 40 s) for a turn or a condition, `HV_OCS_FIRE` (default 100 s) for the first fire. The walk takes about 2.5 minutes. One `PASS`/`FAIL` line each, with the evidence in the line:

- S1 (store): after the turn, the `automation` table has a cron (`* * * * *`, prompt `AUTOFIRE ping`) and an `at` ("in 1 minute") row with the OpenCode session's id.
- S2: `session.list {"ids":["<s>"],"schedules":true}` lists both with source `opencode-automation`, state `active` and `cancellable: true`.
- S3: a fire. The walk waits for a synthetic `msg_<automation id>_<n>` message in the session, records which process fired it (S3 fact line: processes of the instance outside the driven acp and its children) and the message types after it, and checks that the listed cron row has a `fires` entry. If no fire arrives within `HV_OCS_FIRE` the walk says so (`S3 fact: NO automation fire arrived ...`) and skips S3; it never fakes one.
- S4: `hage schedule ask-cancel <session> <automation id>` exits 0; the model runs the `automation.delete` call; the row is gone from the store and from `session.list` schedules.
- S5: after a new cron automation, `hage new --parent <s> --start fork`, one fork turn: the parent lists the automation, the fork lists none, and the `automation` table has the same row count (no copy for the fork).

`vh_guard.py` needs no change: every call names a session the instance created.

Measured on v2.6.6: a cron `* * * * *` fired within about 20 s to 60 s of creation in the hage-driven `opencode acp` alone (no service, no other OpenCode process: the acp holds the automation leader lease, and its `serve --stdio` child is the only other process). The fire is a `synthetic` message with a model turn after it (`assistant`, `idle`), and the row then reads `run_count` 1, `last_outcome` `fired`. So while hage keeps the session's acp running, a fire arrives with no other OpenCode on the store.

Evidence is in `<evidence>/opencode-schedules/`: `journey.txt`, `S1-automation.json`, `S2-schedules.json`/`.txt`, `S3-*` (messages, automation rows, processes), `S4-*`, `S5-*`, the scripted model's log, OpenCode's `opencode.json` and log. It ends with `DONE CHECK: PASS` or `DONE CHECK: FAIL (<n>)` (exit 0, 1; 2 for a failed setup or a leftover process).

On base bfbb0ad (before #1089, no reader) S1 passes and S2 fails (`listed: 0`, no schedule is listed), then S3 (no `fires` entry), S4 (`no open agent schedule ... open: none`) and S5 (the parent lists nothing) fail: `DONE CHECK: FAIL (4)`.

### The claude-agent provider (#1012)

```sh
.agents/skills/verify/scripts/claude_agent_sessions.sh [--claude PATH]
```

No OpenCode runs. The script starts a real `claude` (tested with 2.1.311) under the instance `HOME`, with no sign-in and no model call, and sets `CLAUDE_CODE_ENTRYPOINT` for each one. OpenCode's argv is in `docs/research/opencode-column.md` section 13. It installs hage's claude hook in the instance first (`hage hook install --agent claude`). Checks:

- A1, A2: an OpenCode-argv `claude` (stream-json, one message on stdin) and a control `claude -p` each write a transcript. After a sweep, `hage ls --all --temp --json` has a claude row for the control (A1) and none for the OpenCode one (A2).
- C1, C2: hage answers the SessionStart of the control run with its standing text, which claude keeps in the transcript as a `hook_additional_context` attachment (C1). The OpenCode-argv run has none (C2): `--setting-sources=` leaves out the user settings that hold hage's hook.
- B1, B2, B3: two live stream-json `claude` processes, each held on a fifo: the control is a live claude session (B1), the OpenCode one is no claude row (B2), and the count of claude processes that hage cannot name stays at its baseline (B3). The machine's own claude processes are in that count, so the check compares and never expects 0. Each process ends by its exact pid.

On main at ef745f8 (before #1012) it fails A2 and B2: the OpenCode transcript and the live process are claude sessions. C and B3 pass there too. Evidence is in `<evidence>/claude-agent/`.

### Herdr pane (#1021)

`scripts/opencode_herdr.sh [--opencode PATH]` (tested with opencode v2.6.6 and herdr 0.9.3) starts its own `vh up --env HERDR_SESSION=hv1021-<pid>` and a private Herdr server `herdr --session hv1021-<pid> server` under `env -i` with the instance `HOME` and four XDG folders, so the pane's OpenCode uses the instance store and the user's Herdr is never reached. It sets the scratch service port before any pane starts. One `PASS`/`FAIL` line per check: D1a/D1b the doctor row before and after `HOME=<instance home> herdr integration install opencode`; D2 the row with `XDG_CONFIG_HOME` elsewhere (added to `extra.env` for one `vh hage doctor`, since `hage doctor` checks in the CLI process); P1 `agent.list`; P2/P3 a `session.new` through `vh rpc` (default, then `auto`): the reply, the pane process argv, the typed prompt in the scripted model's log, the new store row, `herdr pane get`, and the hage row; E1 no `HAGE_STARTED`, `HAGE_SESSION_ID` or `HAGE_HOME` in the pane process or the shared service (`HERDR_PANE_ID` is the control that proves `ps eww` shows the environment); P4a/P4b `plan` and a model refused, with no new hage row, pane or store row. Walked 2026-12-24: all `PASS`, evidence `.verify-evidence/20261224-172219-hv.Du43B4/`.

The Move part (#1021 PR 2) starts its sessions in tmux on a private socket (`$HV_ROOT/tmux.sock`, same `env -i` environment), never in the instance Herdr, and moves each through `vh rpc session.moveToHerdr`, so hage web opens the pane from the reply (`pane.argv`, `pane.env`) as the page's Move button does. P1 now expects `moveToHerdr` true. Checks:

- M1, a service session: a default-mode `opencode -s <id>` TUI makes one turn, then a `RUN:sleep 50` turn. An idle service session has no writer (a view TUI is not one), so its row is not live and the page offers Open in Herdr, not Move; the walk moves it while the turn runs and the row's pid is the service. M1a the reply (`opencode -s <id>`, no `--auto`, no `--standalone`, no env); M1b the service and the first TUI still alive; M1-pane the new pane TUI's argv and Herdr's `agent_session.value`; M1-row the row `runsIn` pane; M1c the service has the same pid.
- M2 and M2auto: `opencode --standalone [--auto] -s <id>` after one typed turn. a the reply (`opencode [--auto] -s <id>`, no env); b the exact TUI pid and its `serve --stdio` child gone; pane and row as in M1; c the store keeps the earlier messages and the first prompt.
- M3, a session hage made (`hage new --agent opencode`, one `hage prompt`): M3a the reply (`opencode --standalone -s <id>`, env keys exactly `XDG_DATA_HOME`, its value compared with `<hage home>/opencode/data` in the script, never printed); M3b hage's acp gone; M3c the pane TUI has that data folder; M3d a prompt typed in the pane (`herdr pane send-text`, then Enter) is in hage's store and reached the scripted model; M3e the user-scratch store has no row with the id.
- M4: `opencode --standalone` with no `-s`, during a `RUN:sleep 51` turn: refused with `no known terminal`, the TUI and its server child alive, no pane in the reply, the row not `runsIn` pane (`herdr pane list` counts only the focused workspace, so the count is shown, not checked).
- E2-<check>: no `HAGE_*` variable name in each moved pane's TUI (`HERDR_PANE_ID` is the control).
- T1 (Take over of the service session) is not walked: `vh_guard.py` refuses `session.takeOver` for every session. `test_a_service_session_has_no_take_over_and_the_service_keeps_running` in `test_opencode_liveness.py` proves it.

It prints `TALLY: <n> PASS, <m> FAIL` before `DONE CHECK`. Needs `tmux` on `PATH`. A TUI with no `-s` opens on its home screen with a "What's new" dialog that takes the typed keys; the walk sends Escape first, and saves the screen of any try whose text did not show (`<window>-screen-untyped-<n>.txt`).

Walked 2026-12-25 on 2343d4e (opencode v2.6.6, herdr 0.9.3): `TALLY: 47 PASS, 1 FAIL`, evidence `.verify-evidence/20261224-235957-hv.g1QANW/`. M4 fails on the product: during the turn the row is live with the `serve --stdio` child's pid, and `session.moveToHerdr` answers `ended: true` with `opencode -s <id>` and opens a pane, while the TUI and its child still run (two writers). Reproduced in two runs (also `20261224-235649-hv.b0m3lT/`).

## Gotchas

- hage web sends no non-peek `session.read`: the Conversation view uses `session.watch`, which writes no activity. Only `hage read <s>` moves `lastActivityAt` from a read, and `vh hage read` refuses an OpenCode row hage did not create. So no walk reaches the read path of a discovered OpenCode session; the one activity value of sweeps and reads (#1067) is proven by `test_opencode_activity.py`, which sends `session.read` to a real daemon.
- `claude -p` and a stream-json `claude` record their entrypoint as `sdk-cli` whatever `CLAUDE_CODE_ENTRYPOINT=cli` says. Only `opencode` is kept as set.
- Never start an OpenCode service in a scratch home before `opencode service set port <p>`: the default port 49374 is the user's own service. `opencode models` with no flag also starts a detached service.
- `vh` gives every process it starts the four XDG folders under the instance `HOME`, and no `OPENCODE_*` variable of the caller; the daemon's own OpenCode processes get `<hage home>/opencode/{data,config,state,cache}`, also inside the instance. `vh up --env` refuses a name that starts with `XDG_` or `OPENCODE_` (#1090). `vh_guard.py` refuses every `vh hage` and `vh rpc` call, and `vh doctor` fails, when a process of the instance has an OpenCode folder outside the instance, or a TCP socket on port 49374 or on a listen port of a `serve --service` process that is not of the instance (`test_process_check_*` in `app/tests/test_verify_guard.py`). The check reads `ps eww` and `ps` without `e` (the env is the part after the argv), which hides the environment of Apple binaries, so it cannot see those.
- Never read either `service.json`: the one under `XDG_STATE_HOME` and the one under `XDG_CONFIG_HOME` hold the service password. `opencode service get port` reads only the port.
- The OpenCode shell tool runs `/bin/zsh -c` and reads `~/.zshenv`. With the instance `HOME` it reads none, but never run `env`, `printenv` or `set` through it.
- `vh` refuses `session.takeOver`, so "hage never ends the service" is proven by a daemon test, not by this walk. The same holds for the plugin: that no hage action signals the process of a held plugin connection is proven by `test_no_hage_action_signals_the_process_of_a_held_plugin_connection` and, with every adapter check before it allowed (capabilities, the store check, the conversation), by the `_end_terminal` and hand-over tests next to it, all in `test_opencode_daemon.py` (no bun, so they also run in CI). The order of an ask and its end is proven by `test_an_ask_that_hage_opens_after_its_end_arrived_still_ends_at_the_dialog`, in that module and, with the shipped plugin, in `test_opencode_plugin.py`.
- Known limit of the plugin (inferred): a plugin reload during a turn (OpenCode reloads a plugin file on every change, which `docs/research/opencode-plugins.md` R1 measured, and the daemon rewrites an outdated file at its start) closes that turn's hold, so the row reads not live and its open hage asks end until the next `session.execution.started`, while OpenCode's own dialog stays open. A fake-host test (`test_known_limit_a_reload_during_a_turn_drops_its_hold_until_the_next_turn_starts`) measures the drop; this walk does not reload a plugin mid-turn.
- `XDG_CONFIG_HOME` also moves Herdr's own sessions folder: with it set to another folder, `hage doctor` says `herdr: broken (its server is not running)` for a server under `$HOME/.config/herdr` (measured 2026-12-24). The D2 call of `opencode_herdr.sh` gives `HERDR_SOCKET_PATH` too, so only the plugin warns.
- The first turn of a new home downloads `opencode-pty` into `XDG_CACHE_HOME` (a few seconds, needs the network).
- The model of a session is `provider/model` (`hvfake/scripted`). `hage doctor` warns `opencode-login` in the walk: a provider that a config file sets is not in the credential table, and the warning says so. Never report it as a failure.
- A resume adds no `<system-update>` message: the standing file has one name for each hage session (F1 checks it). A fork has its own hage session id, so its first request holds one that names the old and the new file (F2 records it in `F-fork-system-update.txt`, not as a check). A mode change to `plan` adds a `<system-update>` message with OpenCode's own plan-mode text. A walk that counts user messages sees these.
- `hage discover` in an instance also counts the user's own `claude` and `cursor-agent` processes as unmatched. Do not report them as part of this walk.

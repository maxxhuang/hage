# OpenCode

hage reads every OpenCode session from OpenCode's one SQLite store (`~/.local/share/opencode/opencode.db`) and tells which sessions are live (#1011). It also creates and drives sessions of its own, one `opencode acp` process for each, in its own OpenCode folders (`<hage home>/opencode/{data,config,state,cache}`), so they are in hage's store, not the user's (#1013). Only a server process holds the store: the shared service (`opencode serve --service`) or a private `opencode serve --stdio --port 0` (a child of `run --standalone`, `acp` or a `--standalone` TUI). A session is live when its row is busy (`time_busy > coalesce(time_idle, -1)`) and a server of hage's store runs; it shows as `live, no terminal`. The store names no writer, and a `kill -9` of the writer leaves the row busy. Facts: `docs/research/opencode-column.md` §4, §5 and §12.

## Sub-features

- `opencode-live-service`: a turn in the shared service (a default-mode `opencode run` joins it) is `live, no terminal` in `hage ls` while it runs.
- `opencode-live-private`: a turn in a private writer (`opencode run --standalone`) is `live, no terminal` while it runs.
- `opencode-writer-killed`: after a `kill -9` of the only writer, the row stays busy in the store, and `hage ls` shows the session not live.
- `opencode-idle`: after a clean turn end, the session is not live, also while the service still holds the store.
- `opencode-create` (#1013): `hage new --agent opencode --mode default --model <provider/model>` starts a created session; its path is in hage's store, and the user's store is untouched. The acp process has hage's four XDG folders and a gate policy in its content config.
- `opencode-gate`: in `default` and `plan` a shell command opens an ask that offers Allow and Deny only (no "always"). Allow runs it. A Deny ends the whole turn, and the command does not run. The `question` tool opens no permission ask: its form is the ask.
- `opencode-steer`: a prompt during a turn is steered into it (`_session/steering`: "steered the running turn"), reaches the model, and the turn ends `end_turn`. A prompt that is not steered waits in hage's queue, and a cancel gives its text back (proved by `test_opencode_session.py`; a walk cannot make one, since the steer always succeeds during a turn).
- `opencode-cancel-stop`: a cancel ends the turn `cancelled`; a stop during a turn leaves the row idle (`time_idle` set, `time_suspended` empty) and ends every process under the acp (server, pty daemon, command), by pid and start time.
- `opencode-resume-fork`: a resume starts a new acp on the same OpenCode session and the model sees the earlier turns; a fork (`hage new --parent <id> --start fork`) is a new session with `fork_session_id` set.
- `opencode-model-mode`: `hage config <id> --model <m>` changes the model of the next turn; a live change from `default` to `plan` (through `hage acp-proxy`, as Toad does) makes OpenCode's agent `plan`. A change across the gate (`auto` and a gated mode) is refused.
- `opencode-question`: the `question` tool is a Question ask (`hage answer <ask> 1=Blue`), and the answer reaches the model.
- `claude-agent-reader`: a Claude Code transcript that OpenCode's `claude-agent` provider wrote (`entrypoint: "opencode"`) is no claude row in `hage ls` (#1012).
- `claude-agent-process`: a live `claude` that OpenCode's `claude-agent` provider started is no live claude session and no unmatched claude process (#1012).
- `claude-agent-hook`: hage's claude hook does not answer in that `claude` (#1012).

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

- A: `opencode service start`, then `opencode run --auto "RUN:sleep 25"` (it joins the scratch service): expect `live, no terminal`.
- C: after that turn ends: expect not live (the service still runs).
- B: `opencode service stop`, then `opencode run --standalone --auto "RUN:sleep 40"`; its `serve --stdio` child is the only process that holds the store. B1 expects `live, no terminal`. Then `kill -9` of that child by its exact pid (found as the child of the `run` client, checked by argv). B2: `sqlite3 -readonly` shows the row still busy. B3: expect not live.

It prints one `PASS`/`FAIL` line per check with the `hage ls` state and the row's `live`, `noTerminal`, `liveness` and `livenessReason`, then `DONE CHECK: PASS` or `DONE CHECK: FAIL (<n>)`. Exit 0 only on PASS, 1 on a failed check, 2 when the walk could not be set up. Evidence is in `<evidence>/opencode/`: `journey.txt`, each sweep's `discover` and `ls` output, `A-processes.txt` and `B-processes.txt`, the `run` outputs, the scripted model's log and OpenCode's log without password lines. Waits: `HV_OC_LIVE_WAIT` (default 15 s) and `HV_OC_WAIT` (default 40 s).

On main at 7dcad39 (before #1011) it fails A and B1: the rows read `unknown`, and `hage discover` says `2 live opencode process(es) could not be matched to a session`.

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

### The claude-agent provider (#1012)

```sh
.agents/skills/verify/scripts/claude_agent_sessions.sh [--claude PATH]
```

No OpenCode runs. The script starts a real `claude` (tested with 2.1.311) under the instance `HOME`, with no sign-in and no model call, and sets `CLAUDE_CODE_ENTRYPOINT` for each one. OpenCode's argv is in `docs/research/opencode-column.md` section 13. It installs hage's claude hook in the instance first (`hage hook install --agent claude`). Checks:

- A1, A2: an OpenCode-argv `claude` (stream-json, one message on stdin) and a control `claude -p` each write a transcript. After a sweep, `hage ls --all --temp --json` has a claude row for the control (A1) and none for the OpenCode one (A2).
- C1, C2: hage answers the SessionStart of the control run with its standing text, which claude keeps in the transcript as a `hook_additional_context` attachment (C1). The OpenCode-argv run has none (C2): `--setting-sources=` leaves out the user settings that hold hage's hook.
- B1, B2, B3: two live stream-json `claude` processes, each held on a fifo: the control is a live claude session (B1), the OpenCode one is no claude row (B2), and the count of claude processes that hage cannot name stays at its baseline (B3). The machine's own claude processes are in that count, so the check compares and never expects 0. Each process ends by its exact pid.

On main at ef745f8 (before #1012) it fails A2 and B2: the OpenCode transcript and the live process are claude sessions. C and B3 pass there too. Evidence is in `<evidence>/claude-agent/`.

## Gotchas

- `claude -p` and a stream-json `claude` record their entrypoint as `sdk-cli` whatever `CLAUDE_CODE_ENTRYPOINT=cli` says. Only `opencode` is kept as set.
- Never start an OpenCode service in a scratch home before `opencode service set port <p>`: the default port 49374 is the user's own service. `opencode models` with no flag also starts a detached service.
- Never read either `service.json`: the one under `XDG_STATE_HOME` and the one under `XDG_CONFIG_HOME` hold the service password. `opencode service get port` reads only the port.
- The OpenCode shell tool runs `/bin/zsh -c` and reads `~/.zshenv`. With the instance `HOME` it reads none, but never run `env`, `printenv` or `set` through it.
- `vh` refuses `session.takeOver`, so "hage never ends the service" is proven by a daemon test, not by this walk.
- The first turn of a new home downloads `opencode-pty` into `XDG_CACHE_HOME` (a few seconds, needs the network).
- The model of a session is `provider/model` (`hvfake/scripted`). `hage doctor` warns `opencode-login` in the walk: a provider that a config file sets is not in the credential table, and the warning says so. Never report it as a failure.
- A resume adds no `<system-update>` message: the standing file has one name for each hage session (F1 checks it). A fork has its own hage session id, so its first request holds one that names the old and the new file (F2 records it in `F-fork-system-update.txt`, not as a check). A mode change to `plan` adds a `<system-update>` message with OpenCode's own plan-mode text. A walk that counts user messages sees these.
- `hage discover` in an instance also counts the user's own `claude` and `cursor-agent` processes as unmatched. Do not report them as part of this walk.

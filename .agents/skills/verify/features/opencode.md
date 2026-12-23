# OpenCode

hage reads every OpenCode session from OpenCode's one SQLite store (`~/.local/share/opencode/opencode.db`) and tells which sessions are live (#1011). Only a server process holds the store: the shared service (`opencode serve --service`) or a private `opencode serve --stdio --port 0` (a child of `run --standalone`, `acp` or a `--standalone` TUI). A session is live when its row is busy (`time_busy > coalesce(time_idle, -1)`) and a server of hage's store runs; it shows as `live, no terminal`. The store names no writer, and a `kill -9` of the writer leaves the row busy. Facts: `docs/research/opencode-column.md` §4, §5 and §12.

## Sub-features

- `opencode-live-service`: a turn in the shared service (a default-mode `opencode run` joins it) is `live, no terminal` in `hage ls` while it runs.
- `opencode-live-private`: a turn in a private writer (`opencode run --standalone`) is `live, no terminal` while it runs.
- `opencode-writer-killed`: after a `kill -9` of the only writer, the row stays busy in the store, and `hage ls` shows the session not live.
- `opencode-idle`: after a clean turn end, the session is not live, also while the service still holds the store.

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

## Gotchas

- Never start an OpenCode service in a scratch home before `opencode service set port <p>`: the default port 49374 is the user's own service. `opencode models` with no flag also starts a detached service.
- Never read either `service.json`: the one under `XDG_STATE_HOME` and the one under `XDG_CONFIG_HOME` hold the service password. `opencode service get port` reads only the port.
- The OpenCode shell tool runs `/bin/zsh -c` and reads `~/.zshenv`. With the instance `HOME` it reads none, but never run `env`, `printenv` or `set` through it.
- `vh` refuses `session.takeOver`, so "hage never ends the service" is proven by a daemon test, not by this walk.
- The first turn of a new home downloads `opencode-pty` into `XDG_CACHE_HOME` (a few seconds, needs the network).
- `hage discover` in an instance also counts the user's own `claude` and `cursor-agent` processes as unmatched. Do not report them as part of this walk.

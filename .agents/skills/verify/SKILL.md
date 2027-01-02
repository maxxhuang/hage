---
name: verify
description: Drive a real, isolated hage instance (daemon, `hage` CLI, `hage web`) built from the current worktree, and capture proof that a change works. Use to prove hage CLI or web behavior end to end, before a PR, or when many agents verify in parallel. Never touches the live ~/.hage daemon or the user's sessions.
---

# Verify hage

hage is a daemon (`hage daemon`, a unix socket in `$HAGE_HOME`), a CLI (`hage …`) that talks to
it, and a browser page (`hage web`, `http://127.0.0.1:<port>`) that forwards an allow-list of
the same socket methods through `POST /api/rpc`. Other surfaces: `hage acp-proxy` (an ACP view
for Toad), agent hooks (`hage hook …`), and hage extensions (daemon half plus page half under
`/ext/<id>/`).

All driving goes through one helper. Put it in a variable once:

```sh
VH="$(git rev-parse --show-toplevel)/.agents/skills/verify/scripts/vh"
```

## Hard rules

- **Only `$VH`.** Never run `hage`, `uv run hage` or `.venv/bin/hage` bare in a verification:
  with no `HAGE_HOME` it talks to the user's live `~/.hage` daemon. `$VH hage …` runs the CLI
  with a scratch `HOME` and `HAGE_HOME`, and nothing of your environment.
- **One instance per agent, started by you.** `$VH` refuses an instance that another worktree
  started. Never set `HV_ROOT` to a folder you did not get from your own `$VH up`.
- **Only sessions you created.** A daemon recognizes only agent processes whose files are under
  its own `HOME`. A foreign row can still appear, and it can be a real conversation. So `$VH hage`
  and `$VH rpc` refuse any argument that names a session whose `origin` is not `created`, except
  in the read-only verbs `hage plan` and `hage skills`, which add no writer. Those verbs can
  copy a real conversation's plan or skill names into evidence, so name only sessions the walk
  started. They also refuse `session.takeOver`, and `session.moveToHerdr` unless the session's
  process runs with this instance's `HOME`: its `pid` row, or the instance daemon for a chat
  hage drives. An ask verb (`allow`, `deny`, `answer`, `handback`, `show`; `ask.answer`,
  `ask.handBack`, `ask.show`) on an ask of a session that is not `created` follows the same rule: allowed only when that session's `pid` runs
  with this instance's `HOME`, so a walk can answer the asks of a foreign agent it started itself.
  A `read` (`$VH hage read`, or `session.read`) of a foreign session whose `transcript` is under
  this instance's `HOME` is allowed: it reads that store only. Do not work around a refusal.
- **Never copy `~/.hage/hage.db`** or any file from `~/.hage` into an instance.
- **Kill only the PIDs `$VH up` recorded**, through `$VH down`. Never `pkill`, `killall` or
  kill by name or pattern; the user's own hage and agents run on this machine.
- **Never use Herdr from an instance** (`runsIn: "pane"`, Watch in Herdr, `/api/focus`,
  `/api/open`): Herdr is the user's real terminal.

## Launch

```sh
eval "$("$VH" up)"               # fake codex and agy (default): no model calls
eval "$("$VH" up --agents real)" # real agent binaries; see Gotchas before you use it
```

`up` runs `uv sync` in this worktree's `app/`. It then makes `/tmp/hv.XXXXXX/` with:

- `home/`: the instance's `HOME`.
- `h/`: its `HAGE_HOME`.
- `bin/`: wrappers for `tests/fake_codex.py` and `tests/fake_agy.py`.

It starts the daemon, then `hage web` on a free port, and keeps each exact PID. It sets
`HAGE_INFERENCE=off` (no model calls) and `HAGE_NOTIFY=off` (no macOS notifications). It is
ready when it prints `export HV_ROOT=…`, because the daemon has answered `hage ls` and the page
has served its token. The `eval` exports `HV_ROOT`, and every
other `$VH` command needs it. Keep one shell, or export `HV_ROOT` again in each new shell.

The evidence folder is `<worktree>/.verify-evidence/<run-id>/`. It is printed on stderr, and
`$EVIDENCE` in `$HV_ROOT/instance.env` gives it too.

## Doctor

```sh
"$VH" doctor
```

Read-only. Every line must say `ok`:

- The daemon PID is alive and holds this instance's `daemon.lock`.
- The daemon runs this worktree's build.
- The web PID is alive and owns its port.
- The web answers with this run's token.
- The daemon is not the live daemon.
- No process of this instance uses the user's OpenCode folders or service port (`vh_guard.py
  processes`).

On any `FAIL`, run `$VH down`, then `$VH up` again. After `"$VH" hage daemon stop` and
`"$VH" hage daemon start`, the doctor fails on the daemon lines for good, because the daemon PID
that `up` recorded is gone. Run `$VH down` and `$VH up`. Do not drive an instance that fails
doctor.
`$VH hage doctor` is hage's own feature check, inside the instance. It is not this check.

## Drive

| Surface | How |
|---|---|
| CLI | `"$VH" hage <args>`. The same arguments as `hage`. For example: `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name demo` prints the new `s_…` id as its only stdout line; the rest (name, agent, `agentSessionId`, gate) goes to stderr. |
| Web API | `"$VH" rpc <method> '<json params>'`. This is the call the page makes, sent through hage web with the token. Allowed methods are `FORWARDED` in `app/src/hage/web/__init__.py`. List rows with `"$VH" rpc session.list '{"tempCwd":"show"}'`. |
| Web page | `"$VH" shot <name> [path] [wait-ms]` makes a headless Chrome screenshot of `http://127.0.0.1:$PORT<path>` at `<evidence>/<name>.png`. Use a wait of 6000 ms for the fleet. Then read the PNG and look at it. |
| Proof of a command | `"$VH" record <name> <cmd…>` saves the command, its output and its exit code at `<evidence>/<name>.txt`. It runs `<cmd…>` in your own environment, so a hage command goes in as `"$VH" record <name> "$VH" hage …`; a bare `hage` there reaches the live daemon. It runs `<cmd…>` as its own process, not in your shell: a shell function does not work there. Put the steps in a script file and record the script. |

Make the agent's work folder `mkdir -p "$HV_ROOT/work"`. The fake agents act on the text of
a turn:

- **codex:** `echo:<text>` replies `<text>`. `slow` runs until it is interrupted. `ask` and
  `patch` wait for an approval, in every `--mode` (`ask:<command>` names the command). `question`
  asks a codex question (`questions:<n>` asks n in one Question ask).
  `fail` fails the turn. `crash` ends the process. See the docstring of `tests/fake_codex.py`.
- **agy:** `echo:<text>`, `slow`, `tool`, `crash` (an exit with no result) and `spent` (an error
  result, then an exit, as a spent quota). See `tests/fake_agy.py`.

Feature recipes are in [`features/README.md`](features/README.md). Use the feature file
for each user path that the change touches.

## Evidence

Put all proof in the evidence folder. Use `record` for CLI output and `shot` for the page.
Proof standards:

- Go through the real user path: the CLI, or the page's own `/api/rpc` method. Do not call
  internal setters, write to `hage.db`, or call the daemon socket directly.
- Capture the action and the state after it. For example, the `prompt` output, then
  `watch --no-follow` that shows the turn and its end.
- Check side effects with a second, read-only view. For example: the session's row in
  `session.list`, the journal (`hage watch`), the fake agent's request log
  (`$HV_ROOT/fake-codex.jsonl`, copied to `logs/` at `down`), or files in the work folder.
- A fake agent replaces only the agent binary, at the same process boundary as the real one.
  A claim about how a real agent behaves needs `--agents real`, or else say that it is not proven.

`down` copies `h/daemon.log` (the daemon's log), `daemon.out`, `web.out` and the fake agents' logs to `<evidence>/logs/`. It also
writes `logs/live-daemon.txt`, the live daemon's PID at `up` and at `down`
(`live daemon at up: N; at down: N`). The two must be the same.

## Cleanup

```sh
"$VH" down
```

`down` stops the web PID first. Then it
stops the daemon PID, with TERM and then KILL after 10 s. It also stops the process whose pid
`daemon.lock` in the instance's home names (a daemon that `hage daemon start` made). It stops
each of these pids only while that process runs this instance's `HAGE_HOME`: after a process ends,
another process can take its pid. `restart-web` does the same check on the web PID. A daemon stop also ends the agents that it drives. `down` fails, and kills nothing, if any process still holds the lock or still
has this instance's `HAGE_HOME`. It names those processes. Read each one, then stop it by its
exact PID. `down` then removes `$HV_ROOT` and keeps the evidence folder. Run `down` after every
failed attempt too.

## Helpers

- `scripts/vh`: run it with no arguments for usage. Its subcommands are `up`, `doctor`,
  `hage`, `rpc`, `shot`, `record`, `restart-web` and `down`.
- `scripts/page_steps.mjs`: drives one page in headless Chrome through a list of steps (`nav:`,
  `click:`, `press:`, `type:`, `read:`, `shot:`, `wait:`, `key:`, `chord:`, `size:`) and writes the shots and a JSON of
  each `read`. Use it for a click path that no feature script covers.
- `scripts/settings_open.mjs`: presses Settings in each view of a scrolled page and checks that the
  panel opens inside the window. See "Settings in sight" in `features/fleet-page.md`.
- `scripts/page_steady.mjs`: one region of the hage web page, held under the pointer (#832).
  `node "$(git rev-parse --show-toplevel)/.agents/skills/verify/scripts/page_steady.mjs" "$PORT"
  "$HV_ROOT/chrome-<n>" <region> [row name] > "$EVIDENCE/steady-<region>.json"`. The region is
  one of `header` (Settings, a filter, the View toggle), `panel` (the session panel, after a pick
  of the codex plate), `ledger`, `lanes`, `constellation` (a plate) or `schedules` (a row and the
  state chip; the row name, default `nightly`, names the schedule that the instance has). Per
  target it counts, over `HOVER_MS` (20000; `0` skips it), the same-text replacements and moved
  ancestors under the pointer. Then it presses the target `N` times (20), each held `HOLD` ms (250),
  and counts the clicks that land on the element that took the press. It prints one JSON and exits
  1 on any replacement, move or lost click. `HOVER_MS=0` runs the press check alone, which is the
  #832 proof: `presses` must read `20/20` in every region. The hover counts are the flicker that
  the region tickets (#827 to #831) remove. It finds its targets by text, so the instance needs a
  codex session (`"$VH" hage new --agent codex …`) and, for `schedules`, a schedule with the row
  name; it creates neither.
- `fakes/launchctl`: the one fake `launchctl` for every recipe that runs hage's LaunchAgent code.
  Link it into a bin folder that goes first on `PATH`. It needs only `/bin` on `PATH`, so it
  works under `env -i`. It appends each call to `launchctl.calls` next to the link, and keeps the
  loaded jobs in `launchctl.jobs/` there. `bootstrap` loads the job that its plist names, `bootout`
  unloads it, and `print` exits 113 (launchd's "not loaded") for a job that is not loaded, else 0.
  A `kickstart` of a job that is not loaded exits 1 with `-k` and 113 without it, else 0. Each of
  those two codes comes from one run on one Mac, not from a test (#1296). Each other call exits
  0: a `bootstrap` of a loaded job and a `bootout` of an unloaded job do not fail as on launchd,
  so the recipes do not drive those branches. A fake whose `print` exits 0 after `bootout` makes
  each service fix wait 25 s and fail; `app/tests/test_verify_fakes.py` drives it through
  `launch_agent`.
- `scripts/upgrade_source_walk.sh <outdir> <step>...`: the source steps of `features/upgrade.md`
  and the drain steps of `features/update.md` on a scratch source install, with its own `up` and
  `down`. Run it from the worktree root. Its header lists the steps.
- `scripts/fake_claude_session_ask.py` and `scripts/codex_user_turn.py`: the fake model and the
  human turns of `features/session-ask.md`.
- Headless Chrome: the drivers (`scripts/*.mjs`, through `scripts/chrome.mjs`) and `vh shot` pass
  `--use-mock-keychain`, and they stop their Chrome on exit, uncaught error, SIGINT or SIGTERM.
- `scripts/vh_guard.py`: `vh` calls it before each `hage` and `rpc` call, in the doctor, and at
  `down`. You do not call it yourself. A `hage` call reads the sessions and asks from the daemon
  through the CLI (`hage ls --json`, `hage pending --json`), so it works with hage web stopped.
  The reads run with `HAGE_AUTOSTART=0`: they never start a daemon. With no daemon and no
  `daemon.stopped` mark, the call is refused, since it would start a daemon the guard did not
  read. To prove that a command starts no daemon, run it with `--home "$HV_ROOT/<new folder>"`
  while the instance daemon runs. `hage daemon …` and `hage web …` get no reads. An
  `rpc` call reads them through hage web, as it must. It also refuses every call, and fails the
  doctor, when a process of the instance has an OpenCode folder (`XDG_CONFIG_HOME`,
  `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME`, or its default under `HOME`) outside the
  instance, or a TCP port of the user's OpenCode service (49374, or a port of a `serve --service`
  process outside the instance). A connection to 49374 counts only when a process outside the
  instance listens on it, because 49374 is in the ephemeral range. A process of the instance has
  an instance path in `HOME`, `HAGE_HOME` or an `XDG_*` folder, or its program is OpenCode
  (`opencode` or `opencode-cli`, read as hage reads it, and also a relative `…/opencode` argument
  after an absolute program) and it runs under the web or the daemon that `up` started (each
  while its pid runs the instance home), or the daemon that holds the lock of the instance home. `down` runs
  the process check before it stops anything; on a refusal it still stops and cleans, then
  exits 1.

## Gotchas

- **`--agents real`:** it uses the agent binaries on `PATH`, with the scratch `HOME`. A
  binary that keeps its login under `HOME` is not logged in there. This mode costs model
  usage. Real agy turns work with the keychain link below. When a real agent fails to
  start for a login reason, report that. Never point `HOME` at the real home to fix it.
- **Real agy sign-in:** with `--agents real`, `hage new --agent agy` fails with "authentication
  failed or timed out" until the scratch `HOME` links the real keychain folder:
  `scratch="$HV_ROOT/home" && mkdir -p "$scratch/Library" && ln -s "$HOME/Library/Keychains" "$scratch/Library/Keychains"`.
  Link it after `up`, only for a walk that needs a real agy turn, and `unlink` it before `down`
  (measured 2026-12-13). `agy models` in the daemon log still says "Please sign in"; turns work.
- **`hage web stop` in a test:** it stops the web that `up` started, and the page and `vh rpc`
  stop answering. `hage` calls still work. The doctor then fails on the web lines. Run
  `"$VH" restart-web` to serve the same port again; its token changes.
- **Real `pi` and `cursor-agent` at daemon start:** every instance, also with the fake agents,
  runs the real `pi --list-models` and `cursor-agent --list-models` from `PATH` with the scratch
  `HOME`. Both fail sign-in there. `app/tests/fake_cursor_agent.py` exists, but `vh` wraps only
  `fake_codex.py` and `fake_agy.py`, so the real `cursor-agent` runs. There is no fake pi. Do not
  report the sign-in failures as a bug.
- **OpenCode isolation:** `vh` sets the four `XDG_*` folders to their defaults under the
  instance `HOME` and drops every `OPENCODE_*` variable of the caller. `vh up --env` refuses
  `HOME`, `HAGE_HOME` and any name that starts with `XDG_` or `OPENCODE_`. A recipe that starts an OpenCode service must pin a
  free port itself: never use 49374.
- **`$HV_ROOT/extra.env`:** each `$VH` call reads it. It holds the `--env` values of `vh up`, and
  a recipe that acts as an agent appends `CODEX_THREAD_ID=<agentSessionId>` to it. To act as the
  human again, delete only your `CODEX_THREAD_ID` line. Do not empty the file: that drops the
  `--env` values.
- `hage ls` and the doctor say "agy: not installed" with the fake agy. Sessions on the fake
  agy work anyway.
- `$VH hage allow|deny|answer` run as the human. In a test instance that is correct: you
  are the test's human. On the live daemon an agent must never answer an ask.
- `vh` keeps `HAGE_INFERENCE=off`. Subject, Activity and History text stay empty, and so do
  artifact descriptions. Do not report them as broken.
- Meaning search needs the `search` extra, which a plain `uv sync` removes, and the model
  switch on: `HV_UV_ARGS="--extra search" "$VH" up --env HAGE_INFERENCE=on`. With the switch on,
  the daemon also calls `claude` for its summaries: put a stub that exits 1 in `$HV_ROOT/bin/claude`
  right after `up`, so the instance makes no model call. The first meaning search fetches the
  model (about 130 MB) into the instance's home. See `features/search.md`.
- An extension page change needs the daemon from this worktree, because `/ext/<id>/…`
  serves from the folder that the daemon reports. `vh up` always does this. A rebuild needs
  `$VH down`, then `$VH up`.

# codex's shared daemon: facts for "live" and "which terminal"

> Research for ticket [#385](https://github.com/maxxhuang/hage/issues/385), part of map
> [#374](https://github.com/maxxhuang/hage/issues/374). Date: 2026-10-30. Version: `codex-cli
> 0.164.0` (`/opt/homebrew/bin/codex`). Builds on [codex-column](codex-column.md) (#375), which
> found that a plain TUI runs its threads in a shared app-server daemon.

Each fact has a tag:

- **[M]** measured here on 2026-10-30 in a scratch `CODEX_HOME` (see "Method").
- **[S]** read in the codex source at tag `rust-v0.164.0` (github.com/openai/codex, commit
  `6aaac69`), paths relative to `codex-rs/`.
- **[I]** inferred from [M] and [S].

No quota, usage-limit or spend-cap error happened. All turns ran.

## Answer in short

1. **A user can turn off auto-start**: `[features] daemon_auto_start = false` in `config.toml`
   [M]. With no daemon running, the TUI then runs like `--no-daemon`: it holds its own
   `thread-writer-locks/<id>.lock` (from the start) and its rollout (from the first prompt), and
   hooks are its children [M]. **But it is not `--no-daemon`**: when a daemon already listens on
   `$CODEX_HOME/app-server-control/app-server-control.sock`, the TUI attaches to it [M][S]. Only
   `--no-daemon` (or another exclusion) ignores a running daemon.
2. **Daemon off, the user loses** [S][M]: thread survival after the TUI quits; several clients on
   one thread (`codex resume` into a live thread); the `codex agents` dashboard (it starts a daemon
   itself, also with the feature off); the managed `codex remote-control` (it runs a foreground
   server instead); the daemon's self-update. **`codex queue` still works** with no daemon [M]:
   the TUI that holds the thread ran the queued message.
3. **No API links a thread to a client.** The protocol has no client list, no connection id, no
   pid and no tty per thread [S]. `thread/loaded/list` gives only thread ids [M]. `lsof` links a TUI
   pid to the daemon (one unix socket pair), not to a thread [M]. Two weak links exist: the TUI
   sets the terminal title (default: thread name + project), and `[tui] terminal_title =
   ["thread-id", ...]` puts the first 29 characters of the thread id in it [M][S].
4. **The daemon is the hook's parent** [M]. The hook gets the daemon's environment, not the
   TUI's (no `TMUX`, no pane variable) [M]. When the TUI is killed (SIGKILL) or quits (`/quit`)
   while a `PermissionRequest` hook waits, the hook **keeps running** under the daemon and the turn
   stays `active` [M]. A silent hook then falls through to the approval request: the thread waits
   with `activeFlags: ["waitingOnApproval"]` and no client. The next TUI that attaches (`codex
   resume <id>`) shows the same approval dialog [M].

## 1. Turn off `daemon_auto_start`

- **[S]** `features/src/lib.rs:1054-1059`: key `daemon_auto_start`, `Stage::Stable`,
  `default_enabled: true`. It is a normal `[features]` key, so `config.toml` can set it.
- **[M]** `[features] daemon_auto_start = false` in the scratch `config.toml` → `codex features
  list` shows `daemon_auto_start  stable  false`.
- **[S]** `tui/src/startup_orchestration.rs:548-552`: the TUI starts a daemon only when the feature
  is on, the connection is implicit, and there is no `--no-daemon`. But **before** that,
  `startup_orchestration.rs:341-356` probes the default socket (`maybe_probe_default_daemon_socket`,
  `tui/src/lib.rs:540`) and `app_server_target_for_launch` (`tui/src/lib.rs:1064-1100`) selects
  `LocalDaemon` when the socket answers. The feature does not take part in that probe. The
  telemetry names the two cases: `existing_daemon` and `auto_start_disabled`
  (`startup_orchestration.rs:709-717`).
- **[M] M1, feature off, no daemon**: `codex -s workspace-write -a on-request` (pid 84450) had no
  child app-server. Before the first prompt it held `thread-writer-locks/<id>.lock`; after the
  prompt it also held `sessions/.../rollout-...-<id>.jsonl`. The hooks had `ppid` 84450 and the
  TUI's environment (`TMUX`, `TMUX_PANE`, a test variable). After `/quit` the lock file was gone.
- **[M] M2, feature off, daemon running** (started with `codex app-server daemon start`): the new
  TUI (pid 86017) held only unix sockets. The daemon (pid 85806) held the lock and the rollout.
  The hooks had `ppid` 85806.
- **[S]** Exclusions that ignore a running daemon (`tui/src/daemon_startup.rs:60-123`):
  `--no-daemon`, `--oss`, workload identity, `CODEX_EXEC_SERVER_URL`, `--profile`, a non-default
  config loader, `--strict-config`, `--dangerously-bypass-hook-trust`, and `-c` overrides **other
  than** `features.<name>=<bool>`, `tui.fullscreen_transcript` and
  `suppress_unstable_features_warning`. Correction to codex-column §1: a feature-only override
  (`--enable`, `--disable`, `-c features.x=true`) does not exclude the daemon. The TUI compares it
  with the daemon's features and, on a mismatch, runs embedded or offers a daemon restart
  (`daemon_startup.rs:128-200`, `startup_orchestration.rs:619-641`).
- **[S]** Other paths start a daemon also with the feature off: `codex agents`
  (`cli/src/main.rs:2536-2550`, unconditional `LifecycleCommand::Start`), the "Start background
  server" item in the TUI's agents view (`tui/src/app/agents_overview.rs:101-116`), the `/daemon`
  menu, and `codex app-server daemon start`. After one of them, all later TUIs attach.
- **[I]** For hage: "the feature is off" does not prove "this TUI owns its thread". Only
  `--no-daemon` in argv proves it. Otherwise, read the lock holder with `lsof`, as before.
- **[I]** The lock alone is not a session: every writer also holds a second lock with no
  rollout, most likely the auto-review prewarm thread ([codex-column §4](codex-column.md)). So
  `recognize_processes` takes a thread only when its writer holds both the lock and the rollout
  (from the first prompt). A thread with no prompt yet is not live in hage.

## 2. What the user loses with the daemon off

| Feature | With daemon | Feature off, no daemon | Source |
|---|---|---|---|
| Thread survives TUI quit / kill | yes: turn goes on; unload after `thread_unload_delay_secs` (1800 s default, a `config.toml` key) with no client and no active turn | no: the thread ends with the TUI; lock file removed at `/quit` [M] | [S] `app-server/src/request_processors/thread_lifecycle.rs:58-65`, `core/src/config/mod.rs:4071`, `config/src/config_toml.rs:352` |
| Reattach to a live thread from another terminal | yes: `codex resume <id>` joins; pending approvals come back [M] | no: a second writer fails "already has an active writer" (codex-column §11) | [M] |
| `codex agents` dashboard | yes | it starts a daemon itself | [S] `cli/src/main.rs:2501-2550` |
| `codex remote-control` | managed daemon with remote control | foreground server until Ctrl-C (`daemon_eligible` needs the feature) | [S] `cli/src/remote_control_cmd.rs:75-120`, `:148-166` |
| Daemon self-update | updater loop, after 5 min then hourly; settings in `app-server-daemon/settings.json` | no updater; the TUI's own update check (`check_for_update_on_startup`) is separate | [S] `app-server-daemon/README.md` |
| `codex queue --thread <id> --message ...` | sends `thread/queue/add` to the daemon | **works** [M]: the queue command ran an embedded server, the message went to `queue_1.sqlite`, and the TUI that held the thread ran it ~2 s later | [M] M5; [S] `tui/src/session_queue_commands.rs:27-50`, `session_archive_commands.rs:273-293` |
| `/daemon` menu, "Background server" status card | yes | "Not connected to the local background server" | [S] `tui/src/app/daemon_menu.rs:51` |

- **[S]** `codex queue --no-daemon` is refused: "Queuing must discover the shared server to avoid
  writing through a separate server" (`session_queue_commands.rs:32-35`). With a daemon running,
  `codex queue` through an embedded server is refused too (`:41-50`).
- **[S]** The daemon README says: "Shared clients use the environment inherited when the daemon
  started ... per-client environment isolation is not provided." This is why Herdr's hook gets no
  pane (codex-column §13) and why hook env is not per terminal.

## 3. Thread → TUI client (pid, tty)

- **[S]** The socket is a WebSocket over a unix socket
  (`app-server-transport/src/transport/unix_socket.rs:1`). Path:
  `$CODEX_HOME/app-server-control/app-server-control.sock`
  (`app-server-transport/src/transport/mod.rs:56-73`).
- **[S]** No request returns clients. The full method list (`app-server-protocol/src/protocol/
  common.rs`) has no connection or subscriber list. The nearest:
  - `thread/loaded/list` → `{data: [thread id], nextCursor}` only (`v2/thread.rs:1665-1685`).
  - `thread/read` → `Thread` (`v2/thread_data.rs:204-290`): `status`, `cwd`, `path`, `source`,
    `originator`, `name`; no client field.
  - `server/diagnostics` (experimental) → the daemon's own pid and gauges
    (`core.threads.live`, `core.turns.active`, `mcp.connections.live`).
  - `remoteControl/client/list` lists paired remote devices, not local TUIs.
- **[S]** The daemon tracks subscribers per thread (`app-server/src/thread_state.rs:640-675`,
  `connection_ids`) but does not expose them. It does not read the peer's pid: no
  `getpeereid`/`LOCAL_PEERPID` in the app-server.
- **[M]** Read-only probe on the scratch daemon (`initialize`, `thread/loaded/list`,
  `server/diagnostics`, `thread/read`): `thread/loaded/list` gave 2 ids, the TUI's thread and a
  second thread with no rollout (the "second lock" of codex-column §4). `thread/read` gave
  `originator: "codex-tui"`, `source: "vscode"`, `status: {type: "idle"}`. `initialize` echoes
  the caller's `clientInfo` in `userAgent` only.
- **[M]** `lsof -U`: the TUI's fd 34 had peer `0x951e2ce1...`, which is the daemon's fd 10 (path
  `/private/tmp/codex-daemon-<uid>/<hash>`). So `lsof` shows "TUI pid X is a client of daemon Y".
  It does not show which thread X shows.
- **[M]** Terminal title (tmux `pane_title`): the default title was `Reply ok | ws` (thread name
  + project). With `[tui] terminal_title = ["thread-id", "project-name"]` it was
  `01a18c8c-7a88-73e0-8db8-733a6... | ws`. **[S]** Each title part is cut to 32 characters
  (`tui/src/chatwidget/status_surfaces.rs:963-965`), so the id is a 29-character prefix. Item key
  `thread-id` (alias `session-id`), `tui/src/bottom_pane/title_setup.rs:67-68`. A `-c
  tui.terminal_title=...` override would exclude the daemon (§1); only `config.toml` sets it
  without that.
- **[I]** Ways left for hage: argv `codex resume <id>` (only for a resumed TUI), the terminal
  title (thread name, or an id prefix if the user sets `thread-id`), and a hook that runs in the
  daemon and so cannot know the terminal. A TUI started as `codex` with no id cannot be linked to
  its thread with certainty.

## 4. Hooks under the daemon

- **[M]** All hooks (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PermissionRequest`,
  `Stop`) had `ppid` = the daemon pid, each in its own process group, stdin not a tty. Their
  environment had `CODEX_HOME` and nothing from the TUI's terminal (no `TMUX`, no test variable
  set on the TUI).
- **[M] Kill (SIGKILL) the TUI while `PermissionRequest` waits** (probe sleeps 30 s):
  - the hook stayed alive, parent still the daemon; it finished its 30 s;
  - `thread/read` gave `status: {type: "active"}` while the hook ran, then
    `{type: "active", activeFlags: ["waitingOnApproval"]}` after the silent hook;
  - no command ran (the probe file was not made);
  - `codex resume <id>` in a new terminal showed the same approval dialog ("Would you like to run
    the following command?"). Esc there declined it and interrupted the turn.
- **[M] `/quit` while `PermissionRequest` waits**: the TUI printed "Disconnected from this task.
  Any running work continues. To reconnect, run: codex resume <id>. Stop the current turn: run
  codex agents, select this task, and press x." The hook stayed alive under the daemon.
- **[S]** On a disconnect the daemon only removes the connection from the thread's subscribers
  (`request_processors/thread_processor.rs:3808-3821`, `thread_state.rs:651-675`). It does not
  interrupt the turn. It unloads the thread only when there is no subscriber **and** the thread is
  not active, after the delay (`thread_lifecycle.rs:58-65`).
- **[I]** Compare #377 (`--no-daemon`): a kill of codex left the hook alive under pid 1, and the
  turn was gone. Under the daemon the turn is not gone: the request stays open and a later client
  can answer it. A hage hook shim that checks "is my parent alive" sees the daemon, which lives
  on. It cannot detect "the terminal closed". The hook payload has `session_id` but nothing about
  the client.

## Method

Scratch `CODEX_HOME=/tmp/cxd385/home` with only `auth.json` copied from `~/.codex`, a
`config.toml` (`check_for_update_on_startup = false`, `approvals_reviewer = "user"`,
`[features] daemon_auto_start = false`, the scratch cwd trusted, `hooks.state` trusted hashes) and
a `hooks.json` with a probe on six events. The probe (`/tmp/cxd385/bin/probe.py`) logged its pid,
ppid, pgid, parent argv, tty, selected env, and for `PermissionRequest` slept N seconds. TUIs ran
in a private tmux server (`tmux -L cxd385`), cwd `/tmp/cxd385/ws`. Socket probe:
`/tmp/cxd385/bin/sock.py` (Python `websockets` `unix_connect`), read-only requests only.

- M1: feature off, no daemon, one prompt, `/quit`.
- M2: `codex app-server daemon start` (scratch home), then a TUI with the feature off, one prompt.
- M3: socket probe; `lsof -U` on the TUI and the daemon.
- M4: escalated `touch` → `PermissionRequest` (probe sleeps 30 s); SIGKILL the TUI; status by
  `thread/read`; `codex resume <id>` in a new pane; Esc.
- M4b: same, then `/quit` in the TUI.
- M5: title with `[tui] terminal_title = ["thread-id", "project-name"]`.
- M6: daemon stopped; `codex resume <id>` with the feature off; `codex queue --thread <id>`.

## Side effects of this research

- The live `~/.codex` was only read (`auth.json` copied, `config.toml` grepped). The live daemon
  and its threads were not touched.
- 6 small turns ran in `/tmp/cxd385/ws`. No file was made outside `/tmp/cxd385`.
- The scratch daemon (pid 85806) and its updater (pid 85825) were mine. The updater installed
  0.166.0 into the scratch home after 5 min. `codex app-server daemon stop` stopped the daemon but
  **not the updater** [M]; I stopped pid 85825 by its exact pid. The tmux server `cxd385` is
  closed. No process from this research runs.

## Not measured

- A TUI started with `--enable`/`--disable` of a feature that differs from the daemon's (the
  restart offer).
- `thread_unload_delay_secs` set in `config.toml`, and whether the daemon reads it at start only.
- A second client attached while the `PermissionRequest` hook still runs.

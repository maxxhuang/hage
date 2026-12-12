# Agent messages into a live codex session: no channel

> Decision for ticket [#390](https://github.com/maxxhuang/hage/issues/390), part of map
> [#374](https://github.com/maxxhuang/hage/issues/374), under the rules of
> [#360](https://github.com/maxxhuang/hage/issues/360). Date: 2026-10-31. Version: `codex-cli
> 0.164.0` (`/opt/homebrew/bin/codex`). Builds on [codex-app-server](codex-app-server.md) (#376)
> and [codex-daemon-facts](codex-daemon-facts.md) (#385).

Each fact has a tag:

- **[M]** measured here in a scratch `CODEX_HOME` (see "Method").
- **[S]** read in the codex source at tag `rust-v0.164.0` (commit `6aaac69`), paths relative to
  `codex-rs/`.

No quota, usage-limit or spend-cap error happened. All turns ran.

## Decision

Max decided on 2026-10-31 that codex's queue is in scope when no shared daemon socket
exists (#390, build #409). With `queueInTurn` on, hage uses `codex queue` for a live
session it does not drive and reports `queued in codex`. It checks for the shared daemon
socket at every send and refuses the channel when it exists. A queued turn is matched by
its own user text. Idle delivery remains unavailable because hage cannot see the draft.
The TUI hides its queue and can take up to 10 seconds to start a queued message.

## Facts

### codex's queue

- **[S]** `codex queue --thread <id> --message <text>` sends `thread/queue/add`
  (`tui/src/session_queue_commands.rs`). The method is `#[experimental("thread/queue/add")]`, as
  all `thread/queue/*` (`app-server-protocol/src/protocol/common.rs:643-670`).
- **[S]** The queue is durable: SQLite `$CODEX_HOME/queue_1.sqlite`, shared by every codex
  process of one `CODEX_HOME` (`ext/queue/src/service.rs`).
- **[S]** The process that has the thread loaded (the daemon, or a `--no-daemon` TUI) starts a
  queued item only by `start_turn_if_idle` (`ext/queue/src/service.rs`, `dispatch_if_idle`):
  in one step in codex, idle → new turn with `turn_trigger: "queue"`, busy → stays queued. A
  write from another process is found by a poll every 10 s (`watch_external_messages`).
- **[S]** Where `codex queue` goes:
  - `--no-daemon` is refused: "Queuing must discover the shared server to avoid writing through
    a separate server".
  - A daemon listens on `$CODEX_HOME/app-server-control/app-server-control.sock`: through it.
    An embedded server (from config overrides) is then refused: "cannot queue through an
    embedded app server while a local app-server daemon is running".
  - No daemon: an embedded server in the `codex queue` process writes the SQLite queue. With
    no daemon socket, `codex queue` does not start a daemon, also with `daemon_auto_start` on
    (`app_server_target_for_launch` in `tui/src/lib.rs`: no socket = `Embedded`;
    `tui/src/session_archive_commands.rs`). Test A measured this case [M].

### Measured on a `--no-daemon` TUI

| Test | Result |
|---|---|
| A. Idle, empty prompt box, no daemon | queued 02:02:48, new turn 9 s later (poll), reply "A1" [M] |
| B. During a turn (`sleep 25`), no daemon | no steer: the running turn ended alone, then the queued text started a **new** turn at once [M] |
| C. Idle, draft "my draft text here" in the box | the queued text **started a turn over the draft**; after it, the draft was still in the box, unchanged [M] |
| C2. Draft typed during a turn (`sleep 20`), then queued | as B; after both turns the draft was still in the box [M] |
| D. A scratch daemon runs, the `--no-daemon` TUI holds the thread | `codex queue` went through the daemon; the daemon did not load the thread; the TUI ran it ~6 s later [M] |

- **[M]** The TUI does not show a queued item. The human cannot see, edit or clear it in the
  pane (omp and pi show theirs; claude's is hidden too).
- **[M]** The rollout marks the queued text as typed input: a user `message` with
  `provenance: user`, and an `item_completed` `UserMessage` with a fresh `client_id`. `codex
  queue` prints only the queued id (`Queued message <id> for thread <id>.`), not the
  `client_id`, so hage could match the turn only by its text.

### Measured on a daemon thread (default TUI)

A scratch daemon ran in a second scratch `CODEX_HOME`, and a default TUI (no `--no-daemon`) used
it: the daemon held the thread's rollout open (`lsof`). `codex queue` went through the daemon.

| Test | Result |
|---|---|
| A2. Idle, draft "my daemon draft here" in the box | queued 17:27:07, new turn (`turn_trigger: "queue"`) 1 s later, reply "Q1"; the draft was still in the box, unchanged [M] |
| B2. During a turn (`sleep 25`), draft typed in the turn, then queued | no steer: the running turn ended alone at 17:28:17, then the queued text started a **new** turn in the same second; after both turns the draft was still in the box [M] |

- **[M]** The daemon holds the thread, so the queued item starts at once when the thread is
  idle, not at the next 10 s poll (test A: 9 s).
- **[M]** The result is the same as on the `--no-daemon` TUI. The path is not: hage would have
  to use the shared daemon, which #374 rules out.

### The TUI's draft

- **[S]** The draft is the `ChatComposer` state in the TUI process
  (`tui/src/bottom_pane/chat_composer.rs`). codex writes it nowhere while the TUI runs: the
  message history (`message-history/src/lib.rs`, `history.jsonl`) has only sent messages; the
  TUI prints an unsent draft to stderr only when it exits (`tui/src/startup_recovery.rs`,
  `print_unsent_draft`).
- **[S]** No hook event tells about the draft: the events are `PreToolUse`, `PermissionRequest`,
  `PostToolUse`, `SessionStart`, `UserPromptSubmit` (at submit) and others, none for the box
  (`HookEventName`, `protocol/src/protocol.rs`). The app-server protocol has no method or
  notification for the draft (`app-server-protocol/src/protocol/`).
- **[M]** The draft texts of tests C, A2 and B2 are in no file of their scratch `CODEX_HOME`
  (`grep -r` after the tests; also the SQLite files). Only the pane showed them.

## Method

Scratch `CODEX_HOME=/tmp/cx390/home` with only `auth.json` copied from `~/.codex`, a
`config.toml` (`check_for_update_on_startup = false`, `[features] daemon_auto_start = false`,
the scratch cwd trusted, `model_reasoning_effort = "low"`), cwd `/tmp/cx390/ws`. The TUI ran
as `codex --no-daemon -s workspace-write -a never` in a private tmux server (`tmux -L cx390`).
Turn order was read from the rollout (`task_started`, `task_complete`, user `message`), the
draft from `tmux capture-pane`. Test D started a scratch daemon with `codex app-server daemon
start` in the same scratch home.

Tests A2 and B2: a second scratch `CODEX_HOME=/tmp/cx374d/home` (the same `auth.json`, copied
from `/tmp/cx390/home`, and the same `config.toml` keys), cwd `/tmp/cx374d/ws`. A scratch daemon
started with `codex app-server daemon start`, then the TUI ran as `codex -s workspace-write -a
never` (no `--no-daemon`) in a private tmux server (`tmux -L cx374d`).

## Side effects

- The live `~/.codex` was only read (`auth.json` copied). The live daemon was not touched.
- 8 small turns ran in `/tmp/cx390/ws`.
- The scratch daemon (pid 42604) stopped by `codex app-server daemon stop`; its updater (pid
  42622) did not, and was stopped by its exact pid. The TUI quit by `/quit`; the tmux server
  `cx390` is closed. No process from this research runs.
- Tests A2 and B2: 4 small turns in `/tmp/cx374d/ws`. The scratch daemon (pid 18364) stopped by
  `codex app-server daemon stop`; its updater (pid 18382) did not, and was stopped by its exact
  pid. The TUI quit by `/quit`; the tmux server `cx374d` is closed. The live `~/.codex` and the
  live daemon were not touched.

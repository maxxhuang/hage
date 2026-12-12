# cursor-agent on Linux: its column in the support matrix

> Research for ticket [#865](https://github.com/maxxhuang/hage/issues/865), part of map
> [#780](https://github.com/maxxhuang/hage/issues/780). Measured on 2026-12-03 in a Linux
> container on a macOS arm64 host. Container: `ubuntu:24.04` (`linux/arm64`, kernel
> `6.8.0-64-generic`, `aarch64`), run under Docker (colima). Binary: `cursor-agent 2026.12.02-8b70b6c`,
> installed by the official installer (`curl https://cursor.com/install -fsS | bash`) as a non-root
> `<user>` account. The macOS column in [`cursor-column.md`](cursor-column.md) is
> `2026.11.22-e9042b2`. The host has `2026.12.01-2cce722` (read-only, not run).

Each fact has a tag:

- **[M]** measured in the container, with the command shown.
- **[S]** read from the installed bundle `~/.local/share/cursor-agent/versions/2026.12.02-8b70b6c/`
  (`index.js` and its chunks, minified JavaScript) or the wrapper `cursor-agent`, read 2026-12-03.
- **[D]** none. The `cursor.com/docs/cli/*` pages now answer with a 308 redirect to
  `docs.grok.com`, a page for a different product (x.ai Grok). Those pages give no Cursor fact
  about install paths, credential storage or hooks, so no [D] fact is used here.

Placeholders: `<user>` is the non-root account, `<v>` is `2026.12.02-8b70b6c`, `<slug>` is the
workspace path with each `/` as `-` (`tmp-scratch865` for `/tmp/scratch865`).

## Summary

| Row | cursor-agent 2026.12.02-8b70b6c on Linux (aarch64) |
|---|---|
| Install | Official installer as `<user>`: `~/.local/share/cursor-agent/versions/<v>/`, links `~/.local/bin/{agent,cursor-agent}` (same layout as macOS) [M] [S] |
| Wrapper | Byte-identical to the host's `2026.12.01-2cce722` wrapper; differs only in the compile-cache path (`${XDG_CACHE_HOME:-~/.cache}/cursor-compile-cache` on Linux) [M] [S] |
| Chat store | `<config root>/chats/<md5(cwd)>/<id>/`; config root is `$CURSOR_CONFIG_DIR`, else `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`, so `~/.cursor/chats` by default [S]. No chat exists: sign-in is blocked [M] |
| Transcript / data root | `$CURSOR_DATA_DIR` else `~/.cursor`; `projects/<slug>/` (`worker.sock`, `.workspace-trusted`, `agent-transcripts/`) [S]; `projects/<slug>/` created by a signed-out run [M] |
| Logs | `${TMPDIR:-/tmp}/cursor-agent-logs-<uid>/` (`/tmp/cursor-agent-logs-1001/`) [M] |
| `acp` | Present and hidden: `acp --help` exits 0 and prints its help; not listed by `--help` [M] |
| Sign-in while signed out | `status`: "Not logged in", exit **0**. `status --format json`: `isAuthenticated: false`, exit 0. `-p`: "Authentication required", exit 1 [M] |
| Sign-in storage | `AGENT_CLI_CREDENTIAL_STORE=file` or no secret store: `~/.config/cursor/auth.json` (XDG default, not `CURSOR_CONFIG_DIR`). A secret store is used only with a D-Bus session and `DISPLAY`/`WAYLAND_DISPLAY` and `secret-tool`. Container has none of these, so the file store applies [S] [M] |
| Process table | `<bin>/cursor-agent --disable-sigusr1 --use-system-ca <v>/index.js [args]`; `ps -o comm` is `MainThread`; `/proc/<pid>/exe`, `cwd` and `fd` are unreadable even for root; `lsof` cannot list the fds (`NOFD`) [M] |
| Version marker | `<v>/.running/<pid>` body `node|<starttime ticks>` (host macOS: `cursor-agent|<ps lstart>`); removed on a clean SIGTERM exit [M] [S] |
| Hooks | User: `~/.cursor/hooks.json` (from `homedir`, not XDG, same on every platform); enterprise: `/etc/cursor/hooks.json`; project: `<cwd>/.cursor/hooks.json` [S]. Firing: not measured (no session) |
| Claude plugins | `~/.claude/settings.json` (`enabledPlugins`) and `~/.claude/plugins/installed_plugins.json`, from `HOME` [S]. Loading: not measured (no session) |
| tmux / persist | tmux is not installed. `persist list` exits 1: "Persistence requires tmux". hage does not use tmux [M] |
| `hage doctor` | `cursor-login` reports "signed in" while signed out (exit code test); `match-live-sessions` is ok while Cursor sessions cannot be matched; no python3 row (see Doctor) [M] |

## 1. Version, executable, layout (concern 9)

- **[M]** `~/.local/bin/cursor-agent --version` → `2026.12.02-8b70b6c`. `cursor-agent about`: "Latest
  2026.12.02-8b70b6c (up to date)", "OS linux (arm64)", "Subscription Tier Unknown", "User Email Not logged in".
- **[M]** The installer printed `Installing Cursor CLI 2026.12.02-8b70b6c`, fetched
  `https://downloads.cursor.com/lab/2026.12.02-8b70b6c/linux/arm64/agent-cli-package.tar.gz`
  (the `lab` channel, the installer's own URL), and linked `~/.local/bin/agent` and
  `~/.local/bin/cursor-agent` to `<v>/cursor-agent`.
- **[M]** `versions/` holds one folder, `<v>/` (531 MB): `node` (123 MB), `index.js` and about 130 chunks,
  `cursorsandbox`, `rg`, `crepectl`, `cursor-askpass`, `cursor-agent-sea`, `cursor-agent-worker-sea`,
  `file_service`, `merkle-tree-napi`, `node_sqlite3`, `pty` and two tree-sitter `.node` addons, `node_modules/`.
  The store is read through `node_sqlite3.node`, so no system `sqlite3` is needed.
- **[M]** `diff` of `<v>/cursor-agent` (Linux 2026.12.02) and the host `versions/2026.12.01-2cce722/cursor-agent`:
  identical. The wrapper selects the compile cache by `OSTYPE`: `~/Library/Caches/cursor-compile-cache` on
  `darwin*`, else `${XDG_CACHE_HOME:-$HOME/.cache}/cursor-compile-cache` [S]. The container made
  `~/.cache/cursor-compile-cache/v24.22.3-arm64-964aae3f-<uid>/`.
- **[M]** Host versions (read-only listing): `2026.11.22-e9042b2`, `2026.11.30-6facbbb`,
  `2026.12.01-2cce722`. The Linux installer gave a newer build than the host's current one.
- **[S]** Updates: `cursor-agent update [--channel cursor|prod|lab]` (`--help`, measured); the hidden
  `--disable-auto-update` flag is in the bundle. An update adds `versions/<v>/` and moves the links, as on macOS.

## 2. State paths (concerns 2, 6)

Measured under `HOME=/home/<user>`, no `CURSOR_*` or `XDG_*` variable set:

- **[M]** After `--version`, `about`, `status`, `acp`, `-p` and a TUI start, the tree has
  `~/.cursor/cli-config.json`, `~/.cursor/statsig-cache.json`, `~/.cursor/agent-cli-state.json`,
  `~/.cursor/projects/<slug>/` (one per workspace, empty), and no `chats/`, `worker.sock` or `worker.log`.
- **[M]** Logs: one `session-<ISO time>-<pid>-1.log` per process and `latest.log` under
  `/tmp/cursor-agent-logs-1001/` (`cursor-agent-logs-<uid>` under `tmpdir()`).
- **[S]** Config root `WI()`: `$CURSOR_CONFIG_DIR`, else `$XDG_CONFIG_HOME/cursor`, else `~/.cursor`.
  Chats: `<config root>/chats/<md5(path.resolve(cwd))>/<id>/` (the same md5 rule as macOS). Default
  on Linux: `~/.cursor/chats`.
- **[S]** Data root: `$CURSOR_DATA_DIR`, else `~/.cursor`. Projects: `<data>/projects/<slug>/`. The worker
  socket is `<slug dir>/worker.sock`; a slug path over 83 characters falls back to a shorter folder [S].
- **[S]** Trust file: `<data>/projects/<slug>/.workspace-trusted` (written on trust, JSON with `trustedAt`).
- **[S]** Transcripts: `<data>/projects/<slug>/agent-transcripts/<id>/<id>.jsonl`; a session's terminals:
  `projects/<slug>/terminals/`. Layout as on macOS ([cursor-column §3](cursor-column.md)).
- **[M]** The `chats/<md5>/<id>/` layout and `projects/<slug>/agent-transcripts/` are **not measured**: no
  chat was created (sign-in blocked, see §4). The layout above is [S] only.
- **[S] Linux case, XDG**: with `XDG_CONFIG_HOME` set, chats move to `$XDG_CONFIG_HOME/cursor/chats`, and
  transcripts stay under `~/.cursor` (or `$CURSOR_DATA_DIR`). The two roots can split. Not run.

## 3. `acp` (concern 1, `cursor-acp`)

- **[M]** `cursor-agent acp --help` → stdout "Usage: agent acp [options]", "Start the Cursor Agent as an ACP
  (Agent Client Protocol) server", "-h, --help"; exit 0. `cursor-agent --help` does not list `acp`
  (the command list has `persist`, `login`, `logout`, `status`, `about`, `update`, `create-chat`, `ls`, `resume`, ...).
- **[M]** A JSON-RPC probe (Node, the bundle's `node`) sent `initialize` (`protocolVersion` 1): answered with
  `agentCapabilities` (`loadSession: true`) and `authMethods: [cursor_login]`, with no sign-in.
  `session/new` answered `-32000 "Authentication required"`. So a session cannot be created before sign-in.
- **[M]** `acp` does not exit when its stdin closes: a process still ran about 11 s after its pipe closed, and
  it stopped only on SIGTERM (exit 143).

## 4. Sign-in and storage (concern 4)

- **[M]** `cursor-agent status` (signed out): stdout "Not logged in", **exit 0**.
  `status --format json`: `{"status": "unauthenticated", "isAuthenticated": false, ...}`, exit 0.
- **[M]** `cursor-agent -p --trust "say hi"` (signed out): stderr "Error: Authentication required. Please
  run 'agent login' first, or set CURSOR_API_KEY environment variable.", exit 1. No chat, no worker.
- **[M]** `NO_OPEN_BROWSER=1 cursor-agent login`: printed "Waiting for browser authentication..." and a
  `https://cursor.com/loginDeepControl?challenge=...` link, then waited. Stopped by `timeout 40` (exit 124).
  Not completed. No credential file was written, and `~/.config` was not created.
- **[M]** The TUI in a pty (`script`): printed "Signing in" and the same login link. It reached no
  workspace trust dialog before sign-in.
- **[S] Store selection** (`V(domain)` in the bundle): `AGENT_CLI_CREDENTIAL_STORE=memory` → memory;
  `=file` → file; `darwin` → macOS Keychain; otherwise (Linux default) a hybrid store with a secret store
  and the file. The secret store is `linux-secret-service` (service `cursor-credentials`, account
  `cursor-user`, `secret-tool` or `gdbus`), created only when a D-Bus session address exists
  (`DBUS_SESSION_BUS_ADDRESS`, or a socket at `$XDG_RUNTIME_DIR/bus`) **and** `DISPLAY` or `WAYLAND_DISPLAY`
  is set. Without it the store is in `file` mode.
- **[S] File path**: `getAuthFilePath`: `$XDG_CONFIG_HOME/cursor/auth.json`, else `~/.config/cursor/auth.json`
  (Linux); `~/.cursor/auth.json` on macOS (the macOS sign-in is in the Keychain). `CURSOR_CONFIG_DIR` does not
  move it.
- **[M] Probe of the file path**: a fake token (not a real credential) written to `~/.config/cursor/auth.json`
  made `status` report "authenticated" (`hasAccessToken: true`, message "Logged in (unable to fetch user
  details)"), exit 0. The same file with `CURSOR_CONFIG_DIR=/tmp/...` set: still authenticated. With the file
  removed: "Not logged in". The probe file was removed.
- **[M] Container keyring prerequisites**: absent. No `DBUS_SESSION_BUS_ADDRESS`, no `XDG_RUNTIME_DIR`
  (`/run/user` missing), no `DISPLAY`/`WAYLAND_DISPLAY`, no `secret-tool`, no `gdbus`, no `dbus-daemon`.
  So a real login here would write the file store, not a keyring. A desktop session with a keyring was
  not tested (see Not measured).
- **[S] File mode**: the file is written by `writeFile` through a helper; the mode bits were not confirmed.

## 5. Process table (concern 5)

- **[M]** A live `acp` process (`ps -eo pid,ppid,stat,comm,args`): `comm` `MainThread`, state `Sl`, parent
  the shell that started it, argv:
  `/home/<user>/.local/bin/cursor-agent --disable-sigusr1 --use-system-ca /home/<user>/.local/share/cursor-agent/versions/2026.12.02-8b70b6c/index.js acp`.
  argv[0] is the link path (`exec -a "$0"`). The TUI has the same argv without the subcommand (captured in a pty,
  state `Sl+`). The real executable is `<v>/node` [S].
- **[M]** `/proc/<pid>/exe`, `/proc/<pid>/cwd` and `/proc/<pid>/fd` of that `node` process: "Permission denied" for
  the same user, and for root (the container's root has no `CAP_SYS_PTRACE`). A control `sleep` process of the same
  user: all three readable. The node process is not dumpable. The cause was not traced to the code.
- **[M]** `lsof` (`apt install lsof`, version 4.95.0) on that process: as root and as `<user>`, the `txt`, `cwd`,
  `rtd` and `fd/*` rows read "(readlink: Permission denied)", and as `<user>` the fd list is `NOFD ... opendir:
  Permission denied`. So `lsof -p` cannot show the `store.db` a Cursor process holds. A TUI with a held
  `store.db` was not measured (no chat); the same binary runs the TUI, so the result is expected, not measured.
- **[M]** No `worker-server` process in any signed-out run (`acp`, `-p`, TUI).
- **[M] Marker**: `<v>/.running/<pid>`, body `node|51361` for pid 2359, where `51361` equals field 22 of
  `/proc/<pid>/stat` (start time in clock ticks). The marker was removed when that process exited on SIGTERM.
  A TUI killed by `timeout` left its marker while the process was a zombie (PID 1 of the container does not
  reap). A zombie counts as alive until reaped.
- **[S]** The marker reader takes the image name from `readlink /proc/<pid>/exe` (basename). If that fails, the
  reader has no identity for the pid and treats the marker as live (blocking cleanup of the version). On macOS
  the body is `cursor-agent|<ps lstart>` (host file, read only).
- **[S] hage's signature**: `CursorSignature` matches on argv (the `index.js` path under `*/cursor-agent/versions/*/`,
  `worker-server` left out), not on `comm`. The argv form above matches it.

## 6. Hooks and plugins (concern 7)

- **[S] User hooks**: `~/.cursor/hooks.json`, from `os.homedir()` on every platform. `XDG_CONFIG_HOME` and
  `CURSOR_CONFIG_DIR` do not move it. Enterprise: `/etc/cursor/hooks.json` on Linux
  (`/Library/Application Support/Cursor/hooks.json` on macOS). Managed team hooks:
  `~/.cursor/managed/active-team-hooks/hooks.json`. Project: `<cwd>/.cursor/hooks.json`.
- **[S] Claude plugins**: `~/.claude/settings.json` (`enabledPlugins`) and `~/.claude/plugins/installed_plugins.json`,
  resolved from `HOME` (`os.homedir`). The same code on Linux and macOS.
- **[M]** A throwaway Claude plugin (probe skill `probe865-skill`, in the container's `~/.claude`) was made
  and enabled. No skill list could be read: `session/new` needs sign-in, and the list comes with a session.
- **Firing**: `sessionStart`, `preToolUse`, `postToolUse` and `stop` were **not** measured. No turn ran.
  The hage hook install writes to `~/.cursor/hooks.json` (as on macOS).

## 7. Differences from macOS (concern 10)

| Item | macOS (`cursor-column` §1, §12) | Linux (this run) |
|---|---|---|
| Sign-in | Keychain (`darwin`) | Secret Service only with D-Bus and a display; else `~/.config/cursor/auth.json` [S] [M] |
| `status` signed out | not recorded | exit 0, "Not logged in" [M] |
| Process `comm` | not recorded | `MainThread` [M] |
| Process `exe`, `fd` | readable (the `lsof` rows in `cursor-column` §4 work) | unreadable, even for root; `lsof` gives NOFD [M] |
| Marker body | `cursor-agent|<lstart>` [host, M] | `node|<starttime ticks>` [M] |
| Compile cache | `~/Library/Caches/cursor-compile-cache` [S] | `~/.cache/cursor-compile-cache` [M] |
| Chats root | `$CURSOR_CONFIG_DIR`, `$XDG_CONFIG_HOME/cursor`, `~/.cursor` [S] | same [S] (default `~/.cursor/chats`) |
| Persist | Cursor's tmux server (`tmux -L cursor-agent`) | needs system tmux (`CURSOR_TMUX_PATH` or `PATH`); not installed here [M] [S] |
| Trust file | `projects/<slug>/.workspace-trusted` [S] | same [S]; not reached here |
| Installer | `lab` channel | `lab` channel, `linux/arm64` URL [M] |

## 8. Doctor: what the cursor rows show on Linux

hage's doctor on Linux (run for this research; output from `/tmp/doctor-1.txt` in the container). The
run used `HAGE_HOME=/tmp/hage-test-home`, the repo's `git archive HEAD` (291bba8d), `uv 0.13.9` and
Python 3.14 from `uv sync --frozen`. `PATH` held `~/.local/bin`. `lsof` was installed; `python3`, `git` and
`tmux` were not. The doctor's exit status was 1 (other rows warn).

- **Cursor features shown as ok**: "See cursor-agent sessions", "Read full cursor-agent chats", "Reopen
  cursor-agent sessions", "Create, prompt and resume cursor-agent sessions", "Standing text from extensions
  in cursor-agent sessions hage starts", "No dead hage hook entries in cursor".
- **Cursor rows that warn**: "Standing text in cursor sessions hage did not start" (`cursor-standing-route`
  missing: no hage hook), "The hage skill in cursor" (`cursor-skill-file` missing).
- **Herdr rows**: warn (`herdr` not on PATH; `herdr-cursor-integration` missing). Not a Linux result.
- **Core**: "Match live sessions to their process" ok (lsof installed); "See live agents" ok (ps).
- **No python3 row** appears, though `cursor-standing-route` and the terminal feature need `python3`.

The check rows under the features are not printed when the feature is ok. Calling the probes directly
(`CursorAdapter._login_found`, `_acp_found`):

- `_login_found` returned `ok` "signed in" while the account was signed out, because it tests the exit code
  of `status` (exit 0 in both states). So "Create, prompt and resume cursor-agent sessions" shows ok while
  nothing can be created. This comes from the code path, not from Linux alone: the macOS signed-out exit
  code was not re-measured here.
- `_acp_found` returned `ok`.

What `hage doctor` says on Linux, as changed by #865:

1. **cursor-login**: reads `status --format json` (`isAuthenticated`), not the exit code. Done.
2. **Live matching**: check `cursor-process-files` is broken on Linux (reason: NOFD, the chat is not matched),
   and feature `cursor-live` ("See which cursor-agent sessions are running") is unavailable there. The core
   "Match live sessions to their process" stays ok for the other agents. Done.
3. **python3**: when the cursor hook is installed, the doctor names a missing `python3` (the hook shim runs with it).
   Today the row is absent while the hook is missing.
4. **Sign-in**: name the file store on Linux (`~/.config/cursor/auth.json`, or the keyring when a session bus and a
   display exist), so a user can see where the credential lives.

## Not measured

- **Sign-in completed**: `cursor-agent login` needs the browser approval. Blocked, and no credential was copied.
  So these were not measured: a chat layout (`chats/<md5>/<id>/meta.json`, `store.db`), a transcript, a turn
  (`-p` or TUI), `worker.sock` and `worker.log` in a live run, a held `store.db` fd, the trust dialog and
  `.workspace-trusted`, `sessionStart` and tool hooks firing, Claude plugin skills in `available_commands_update`,
  the ACP `session/new`, `session/load`, `session/prompt`, `session/cancel` and their replies.
- **`create-chat`**: a chat-creating command. Not run, because the ticket allows a chat only when sign-in works.
- **Keyring storage**: no secret service in the container. Not measured in a desktop session.
- **XDG chat root** (`XDG_CONFIG_HOME` set): [S] only.
- **persist**: needs tmux, not installed. Not run.
- **Herdr on Linux**, the official icon, the auto-update itself (no second version to update to).
- **[D]**: no Cursor doc fact. The `cursor.com/docs/cli/*` pages redirect to `docs.grok.com`, another product.
  The claim in `cursor-column` §12 ("Linux system keyring, else an owner-only file, [D] changelog 2026.11.19")
  was not re-checked against a changelog. The bundle code (§4) agrees with it.
- **Zombie reaping**: the container's PID 1 does not reap, so markers of zombie processes stay. A real
  host reaps them.

## Side effects of this research

- Container `cursor-linux-865` (`ubuntu:24.04`, `linux/arm64`), with curl, ca-certificates, procps (present in
  the image), lsof, the cursor-agent install, uv 0.13.9 and the repo's Python environment. Removed at the end.
- The Docker VM was started with `colima start` (none existed before) and was removed at the end.
- Host: a `git archive` of the worktree's HEAD in a fresh temp directory (deleted after the copy), and
  read-only listings of `~/.local/share/cursor-agent/versions/` and `~/.cursor/`. No host file was written,
  and the host binary was not run.

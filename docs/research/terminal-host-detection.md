# Research: detecting terminal hosts and the host of a session

Date: 2026-11-07. Issue: maxxhuang/hage #476 (map #192).

Versions: macOS 26.7.2 (Darwin 25.6.0), iTerm 3.7.6, Terminal.app 2.15, herdr 0.9.3, tmux 3.6a,
codex app-server daemon 0.167.0. The live hage daemon was running in an iTerm tab. The machine had
about 1,380 processes during the timings.

Evidence tags: **[M]** measured on this machine for this ticket, with read-only commands only;
**[R]** read in a primary source (a man page, an app's scripting dictionary, a system file, or
hage's code), named at the claim; **[I]** inferred.

## Question

How does hage know (a) which terminal hosts are installed and which are running now, cheaply
enough to run per request or per sweep, and (b) which host and pane hold a given session, for a
session hage did not start?

## Answer

1. **The agent process's own environment is the best signal, and hage can read it without the
   hook shim.** `ps -wwE -o command= -p <pid>` prints the environment of a process that the same
   user owns: 4 to 6 ms for one pid **[M]**. It works for a foreign session that started before
   hage (agents started 2026-10-29, hage daemon started 2026-11-06) **[M]**. The man page says
   that it is the environment at launch: "This does not reflect changes in the environment after
   process launch" (`man ps`, `-E`) **[R]**. The hook shim sees the same variables (it is a child
   of the agent), so it adds nothing for host detection, and it runs only when the agent asks for
   a permission **[R]** (`app/src/hage/hook_shim.py`).
2. **`TERM_PROGRAM` names the innermost host** **[M]**: `herdr` in a Herdr pane, `iTerm.app` in an
   iTerm session, `tmux` in tmux. Terminal.app sets `Apple_Terminal`: `/etc/zshrc` sources
   `/etc/zshrc_$TERM_PROGRAM`, and the file on disk is `/etc/zshrc_Apple_Terminal` **[R]**.
3. **The pane handle per host** **[M]**:
   - Herdr: `HERDR_PANE_ID` (for example `w2Z:p3`), plus `HERDR_TAB_ID` and `HERDR_WORKSPACE_ID`.
     It was equal to the `pane_id` in `herdr agent list` for each pane that was checked.
   - iTerm: `ITERM_SESSION_ID=w<window>t<tab>p<pane>:<UUID>`. The UUID is equal to the session's
     `unique ID` in iTerm's AppleScript, and that session's `tty` is equal to the agent's tty
     (`ttys002`).
   - Terminal.app: `TERM_SESSION_ID=<UUID>` **[R]** (`/etc/zshrc_Apple_Terminal`, "Resume
     Support"). Terminal's scripting dictionary gives a tab no id, only `tty` and `processes`
     (`Terminal.sdef`) **[R]**. So the join key for Terminal.app is the tty, not the UUID.
   - tmux: `TMUX_PANE` (for example `%0`).
4. **Outer-host variables leak into inner hosts. Read `TERM_PROGRAM` first** **[M]**. A Herdr pane
   keeps `TERM_SESSION_ID` and `__CFBundleIdentifier=com.googlecode.iterm2` from the iTerm tab
   where the Herdr server started (`ttys000`), but Herdr removes `ITERM_SESSION_ID`. So
   `TERM_SESSION_ID` alone does not identify the pane. If the Herdr client attaches from a
   different tab later, that inherited value is stale **[I]**.
5. **Launch-time env goes stale when a pane moves.** A `herdr pane move` across workspaces changes
   the pane id; `terminal_id` survives (comment on #192, from #203) **[R]**. The agent's
   `HERDR_PANE_ID` keeps the old value **[I]** (from point 1). A stored host handle (map premise)
   and a check against `herdr agent list` are necessary, not the env alone.
6. **codex's shared daemon: the env is a false signal** **[M]**. The daemon (parent pid 1, no tty)
   had `TERM_PROGRAM=tmux` and `TMUX_PANE=%0` from the terminal of the client that first started
   it. No tmux server was running (`tmux ls`: "no server running"). Concern 18 holds for env too:
   for a row with `noTerminal` (`Discovered.terminal == "none"`), never take the writer's env or
   tty as the session's. A `view` process (`terminalPid`) has its own env and tty, and these are
   correct for it.
7. **Sessions that hage drives have no host signal** **[M]**. Their agent processes have no tty
   and a minimal env (`HOME`, `PATH`, `SHELL`, `TERM`, `USER`, ...), with no `TERM_PROGRAM`.
   This is correct: they run in hage.
8. **The tty is the join key for AppleScript hosts.** iTerm and Terminal.app both give a `tty`
   per session or tab (`iTerm2.sdef` line 592, `Terminal.sdef` line 444) **[R]**. hage already
   reads a row's tty (`web/terminal.py: ttys`, `tty_pid`) and joins iTerm by tty in
   `raise_herdr_window` **[R]**.
9. **Herdr gives pane to pid, but not in `agent list`.** `herdr agent list` has no pid and no tty
   (fields: `agent`, `agent_session`, `agent_status`, `cwd`, `focused`, `foreground_cwd`,
   `pane_id`, `revision`, `state_change_seq`, `tab_id`, `terminal_id`, `terminal_title`,
   `workspace_id`) **[M]**. `herdr pane process-info --pane <id>` gives
   `foreground_process_group_id`, which was the claude pid (10327) **[M]**: one call per pane.
10. **The process tree identifies the host with no new call** **[M]**. The sweep already lists every
    process with its parent (`discovery.py: _ps`, `ps -eo pid=,ppid=,args=`) **[R]**. Chains seen:
    - iTerm: `claude` → `-zsh` → `/usr/bin/login` → `iTermServer-3.7.6` → `iTerm2`.
    - Herdr: `claude` → `-zsh` → `herdr` (server) → `herdr` (client, on an iTerm tty) → ... →
      `iTerm2`. The first host app on the walk is the innermost host.
    - Terminal.app: `login` is a child of `Terminal` **[I]** (Terminal.app was running with no
      window, so no chain was measured).
    - codex daemon: parent pid 1. No host.
    The walk gives the host, but not the pane. It works on Linux too.
11. **Terminal.app AppleScript needs an Automation grant** **[M]**. From this process tree,
    the iTerm script ran, and the Terminal script failed at once with "Not authorized to send
    Apple events to Terminal. (-1743)". The grant is per calling app (TCC). hage must handle
    -1743 as "permission missing" and show it in `hage doctor` (concern 2).

## Installed and running

| Host | Installed | Running |
|---|---|---|
| Herdr | `shutil.which("herdr")`: 15 µs in-process **[M]** | `herdr status server` (7 ms) or `herdr agent list` (9.5 ms; `None` from `pane_agents` when absent) **[M]** |
| iTerm | `os.path.isdir("/Applications/iTerm.app")`: 1 µs **[M]**; `mdfind kMDItemCFBundleIdentifier==com.googlecode.iterm2`: 43 ms, finds other places **[M]** | `lsappinfo find bundleid=com.googlecode.iterm2`: 7 ms, does not launch the app **[M]** |
| Terminal.app | always on macOS (`/System/Applications/Utilities/Terminal.app`) **[R]** | `lsappinfo find bundleid=com.apple.Terminal`: 7 ms **[M]** |
| tmux | `shutil.which("tmux")` **[M]** | `tmux ls`: 7 ms; exit 1 means no server **[M]** |

Do not use `osascript -e 'tell application "X"'` to test for a running app: a bare `tell`
launches it (`web/terminal.py`, comment on `RAISE_ITERM`) **[R]**. `application "X" is running`
is safe but costs 55 ms **[M]**. `pgrep -x iTerm2` did not match iTerm and costs 27 ms **[M]**.

All of these are cheap enough per request. Only `mdfind` and AppleScript are too slow for each
request; keep them for a sweep or a cache.

## Host of a session: method × host

"Foreign" means a session hage did not start, started before hage. Times are medians of 5 to 10
calls.

| Method | Herdr | iTerm | Terminal.app | Foreign, pre-hage | codex shared daemon | Cost |
|---|---|---|---|---|---|---|
| Env by `ps -E` (`TERM_PROGRAM` + host id) | yes, pane id **[M]** | yes, session UUID **[M]** | yes, `Apple_Terminal` + UUID **[R]** | yes **[M]** | no: false value **[M]** | 5 ms per pid; 47 ms for 8 pids in one call **[M]** |
| Same env from the hook shim | yes | yes | yes | only when a permission hook fires | no | 0 extra; only on an ask **[R]** |
| Process-tree walk to the host app | host only **[M]** | host only **[M]** | host only **[I]** | yes **[M]** | no host (pid 1) **[M]** | 0 extra in the sweep's `ps`; 100 ms alone **[M]** |
| tty → host AppleScript | no (Herdr ttys are not iTerm's) **[M]** | yes, session **[M]** | yes by tab `tty`, needs Automation grant **[R]** **[M]** | yes **[M]** | no tty **[M]** | iTerm 475 ms; Terminal 180 ms (denied) **[M]** |
| `herdr agent list` (session id join, today) | yes, when the agent reports its session **[R]** | no | no | yes **[M]** | no | 9.5 ms **[M]** |
| `herdr pane process-info` (pgid → pid) | yes **[M]** | no | no | yes **[M]** | no | 7 ms per pane **[M]** |
| `lsof -t /dev/ttysNNN` (who holds a tty) | — | — | — | — | — | 310 ms: too slow **[M]** |
| `ps -t ttysNNN` (processes on a tty) | yes | yes | yes | yes | no tty | 5 ms **[M]** |

## Recommendation for the seam

1. In the sweep, read the env of each live, `own` or `view` process once, when hage first sees
   its pid. The env does not change after launch, so cache it by pid and start time. Keep
   `TERM_PROGRAM`, `HERDR_PANE_ID`, `HERDR_TAB_ID`, `HERDR_WORKSPACE_ID`, `ITERM_SESSION_ID`,
   `TERM_SESSION_ID` and `TMUX_PANE` only. Never store other values: the env holds tokens.
2. Pick the host from `TERM_PROGRAM`. Confirm it with the process-tree walk, which costs nothing
   in the sweep. Skip both for a `none` row (codex shared daemon).
3. Join to a pane: Herdr by `HERDR_PANE_ID`, checked against `herdr agent list` (a moved pane
   has a new id); iTerm by the UUID of `ITERM_SESSION_ID`, else by tty; Terminal.app by tty.
4. A pane that hage opened keeps its stored handle first (#203 comment). Env and tree are for
   foreign sessions.
5. The hook shim does not need more variables for host detection.

## OS notes (concern 10)

- macOS: `ps -E` works for the user's own processes **[M]**. AppleScript is macOS only.
- Linux: `/proc/<pid>/environ` gives the same launch-time env, and `/proc/<pid>/stat` the parent
  **[I]** (from proc(5); not measured here). Herdr and tmux run on Linux; iTerm and Terminal.app
  do not.

## Not measured

- A live Terminal.app session: Terminal.app had no window, and opening one is not read-only.
- An iTerm session started before hage: the iTerm agent here (`ttys002`) started after the
  daemon. The env method does not depend on the start time (point 1).
- Herdr after a `pane move`: the stale `HERDR_PANE_ID` is inferred.

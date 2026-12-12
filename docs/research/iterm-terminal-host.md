# Research: what iTerm can do as a terminal host

Date: 2026-11-07. Issue: maxxhuang/hage #474 (map #192, "Terminal hosts: Herdr is one of many").

Versions: iTerm2 3.7.6 (`com.googlecode.iterm2`), macOS (Darwin 25.6.0). The Python API server
was on (`EnableAPIServer = 1`). iTerm shell integration was **not** installed. The Python probe
used the `iterm2` package from PyPI in a throwaway `uv run --with iterm2` environment.

Evidence tags: **[M]** measured on this machine for this ticket; **[C]** cited from the iTerm2
docs (URL at the claim); **[R]** read in hage's code; **[I]** inferred.

Method: AppleScript through `osascript` against the running iTerm. I read the properties of the
user's sessions and did not change them. All writes went to one test window (AppleScript window
id 26250) that I opened and then closed.

## Answer

| Operation | iTerm gives it? | How | Tag |
|---|---|---|---|
| **Open** (tab or window, in a folder, running a command) | Yes | `create window with default profile [command "…"]`, `create tab with default profile [command "…"]` (on a window), or `split vertically/horizontally with default profile [command "…"]` (on a session). Each returns the new object, and its `id` and `tty` are readable at once. There is no folder argument: put `cd <dir> &&` in the command, or `write text` it. | M, C |
| **Focus** (find by id or tty, bring forward) | Yes | Loop over `windows / tabs / sessions`, match `id` (or `tty`), then `activate` **before** `select` on the window, tab and session. If iTerm is in the background, `select` on a window before `activate` does not reorder the windows. | M |
| **Run in** (agent CLI in a new pane) | Yes, as Open with a command | Same as Open. With the default profile, the pane **closes when the command exits**, so a crash leaves nothing to read. Wrap the command (`sh -c '…; exec $SHELL'`) or use a profile that keeps the pane. | M |
| **Ready signal** | No | iTerm has no "agent ready" event. `is at shell prompt` and the Python `PromptMonitor` need shell integration (or a prompt trigger) and describe a shell prompt, not an agent TUI. `is processing` means only "output received recently". hage must keep its own signals (hooks, transcript, adopt). | M, C |
| **Dialog state** | Only by reading the screen | `contents` returns the visible text, so hage can see a dialog line such as `Trust this folder? [y/n]`. `jobName`, `commandLine` and `is processing` do not change while a program waits. This is screen scraping, so it is fragile. | M |
| **Send text** | Yes | `write text "…"` types the text and a newline; `write text "…" newline NO` types it with no newline. Text sent before the shell is ready waits in the pty and runs when the shell starts. | M |
| **Close** | Yes | `close` on a session ends it and kills its process with no confirmation (a `sleep` job was ended). After the last session closes, AppleScript still lists the window id with 0 tabs (a hidden window that System Events does not show). A list must skip windows with no tabs. | M |
| **List** (panes with tty and process) | Yes | Per session: `id`, `tty`, `name`, `is processing`, and `variable named "…"` for `jobName`, `jobPid`, `pid`, `commandLine`, `path` and `termid`. One `osascript` call listed 3 sessions with all fields in 0.7 s. `ps -t <tty>` gives the full process tree. | M |
| **Pane id stability** | The id is stable; the `w/t/p` part is not | `id` = `unique ID` = the UUID in `ITERM_SESSION_ID` (`w1t0p0:<UUID>`). After a move to another tab, the id and tty stayed the same. The `termid` variable later changed (`w1t0p0` to `w1t1p0`), but the `ITERM_SESSION_ID` in the environment did not. Restart: not measured. | M (move), I (restart) |
| **TCC prompts** | Depends on the app that started hage | An Apple Event to iTerm is checked against the *responsible* app of the sender. Here the chain ran up to iTerm itself (`login` under `iTermServer`), and the only TCC grant was iTerm to iTerm, so no prompt showed. A hage started from Terminal.app or another app gets one "… wants to control iTerm2" prompt for that app. The Python API has its own iTerm prompt, unless "Allow all apps to connect" is on (here it was: the `disable-automation-auth` file exists, so no prompt showed). | M, C, I |
| **Not running** | Guard it | `application "iTerm2" is running` (or `application id "com.googlecode.iterm2" is running`) reads the state and does not launch iTerm. A bare `tell application "iTerm2"` launches it. hage's `RAISE_ITERM` already guards like this. If iTerm is running with no windows, use `create window`, because `create tab` needs a window. | M, R |

**Recommended route: AppleScript, not the Python API.** AppleScript did every operation above
with `osascript`, which ships with macOS, and needs no package and no preference. The Python API
needs `pip install iterm2`, `EnableAPIServer` on, and its own auth prompt, and adds only a move
operation (`App.async_move_session`) and event streams that hage does not need. iTerm's docs mark
AppleScript as "Deprecated" [C], but it is still in 3.7.6 and works [M]. That is a risk to
track: if a future iTerm removes it, the Python API becomes the fallback.

**What hage stores**: the session UUID (`id`) as the pane handle, as #203 asks. Do not use the
tty: the tty of a closed pane went to the next pane at once (`/dev/ttys008` was used again for a
new split within seconds, and `/dev/ttys007` went to another process) [M]. Do not use the
`wNtNpN` prefix: it changes on a move [M].

## Details

### Open and Run in [M]

```applescript
tell application "iTerm2"
  set w to (create window with default profile)               -- or: create window … command "…"
  tell w to set t to (create tab with default profile command "/bin/sh -c 'sleep 4'")
  tell current session of w to set s to (split vertically with default profile command "…")
  return id of s & " " & tty of s
end tell
```

- The `command` string runs *instead of* the login shell [C:
  <https://iterm2.com/documentation-scripting.html>]. With the default profile the pane closed
  when the command exited: two 4-second commands (a split and a tab) were gone 5 s later [M].
  The docs do not say this; it is the profile's "when session ends" setting [I].
- The new session's environment has `ITERM_SESSION_ID=w1t0p0:5DAFB901-…` and the same value
  in `TERM_SESSION_ID` [M].
- One `create window` call took 0.7 s [M].
- An Open by `create window` brings iTerm forward. hage must accept that, because the user asked
  for the action.

### Focus [M]

`RAISE_ITERM` in `app/src/hage/web/terminal.py` does `select w; select t; select s; activate`
[R]. With iTerm in the background and two iTerm windows, that order returned `raised`, but
the other window stayed in front (`id of window 1` did not change) [M, measured two times].
The order `activate`, then `select window …` put the target window in front [M, measured two
times]. With only one iTerm window (today's Herdr case), the order does not matter. A host that
focuses a pane in one of many windows must activate first. A one-line fix to `RAISE_ITERM` is
possible now.

### Ready signal and dialog state [M, C]

Probe: a split running `sh -c 'sleep 2; printf "Trust this folder? [y/n] "; read a; …'`.
While it waited, the state polled at 1 Hz was the same on each poll: `is processing=false`,
`jobName=bash`, `commandLine=sh -c …`. Only `contents` showed the question. After
`write text "y" newline NO` and then `write text ""`, the screen showed `got=y` [M].

- `is at shell prompt` was `false` in every session, at a zsh prompt too, because shell
  integration was not installed. The docs say: "Only works if Shell Integration is installed; if
  not it will return false" [C: <https://iterm2.com/documentation-scripting.html>].
- `PromptMonitor` "requires shell integration or prompt-detecting triggers" [C:
  <https://iterm2.com/python-api/prompt.html>]. OSC 133 marks the prompt and command boundaries
  of a shell [C: <https://iterm2.com/documentation-escape-codes.html>]. An agent TUI does not
  send them, so none of these tell hage that an agent is ready.
- Since 3.7, `jobName` hides helper subprocesses (it names an MCP server's parent `claude`, not
  the server) [C: <https://iterm2.com/documentation-variables.html>]. A live claude pane showed
  `jobName=claude.exe` [M].
- Conclusion: iTerm gives no equivalent of `herdr agent wait` or Herdr's `agent_status`. A Run in
  on iTerm must get "ready" and "at a dialog" from hage's own sources (hooks, the transcript, the
  adapter). As a last fallback it can read `contents`. What claude and agy show at a trust dialog
  is in `docs/research/herdr-pane-spawn.md`.

### Pane identity [M, C, I]

- AppleScript `id` and `unique ID` gave the same UUID for every session [M]. The Python API's
  `session_id` is the same UUID; Python window ids (`pty-…`) are different from AppleScript
  window ids (`62`, `26250`) [M].
- Move: `App.async_move_session(src, dst, True, False)` moved a session into a new tab. After
  that, `get_session_by_id` found it with the same id and tty [M]. The `termid` variable first
  still said `w1t0p0`, and later `w1t1p0`. `$ITERM_SESSION_ID` in the shell still said
  `w1t0p0:…` [M]. AppleScript has no move command [C: scripting docs list none].
- Restart: the docs do not say if ids survive a restart [C:
  <https://iterm2.com/documentation-restoration.html>, silent]. Jobs run under a long-lived
  `iTermServer` process and are "married" back to restored sessions; Cmd-Q and a reboot end
  them [C, same page]. iTerm's saved state (`SavedState/restorable-state.sqlite`) keeps one
  `Session` node per session, and the node's identifier is the session UUID [M, read-only].
  So a restored session probably keeps its UUID [I]. I did not restart the user's iTerm. hage
  must treat a stored id that is not found as "pane gone" and fall back, as the #203 direction
  says.

### List [M]

```applescript
tell s to … (id) (tty) (is processing) (variable named "jobName") (variable named "jobPid") …
```

`variable named` must be used inside `tell s`; `variable named "jobName" of s` failed with
"Access not allowed" (-1723) [M]. A Herdr client shows as one iTerm session with
`jobName=herdr`. iTerm cannot see the panes inside Herdr [M].

### Transport and TCC [M, C, I]

- The `osascript` process chain ran up to `/usr/bin/login` under `iTermServer-3.7.6` [M]. In the
  user TCC database, the only `kTCCServiceAppleEvents` row for iTerm is `com.googlecode.iterm2`
  to `com.googlecode.iterm2`, allowed [M, read-only]. macOS charges an Apple Event to the
  responsible app of the sender. That is iTerm when hage runs in an iTerm tab, so there was no
  prompt [I]. The hage daemon starts with `start_new_session=True` [R]. That does not change the
  responsible app [I]. So: hage started from iTerm gets no prompt, and hage started from
  Terminal.app, an IDE or a LaunchAgent gets one Automation prompt for that app the first time it
  sends to iTerm [I]. If the user denies the prompt, every later send fails with error -1743
  until the user changes it in System Settings > Privacy & Security > Automation [I].
- Python API: it needs the API server on (preference key `EnableAPIServer`, here `1`) [M]. It
  needs the `iterm2` package [C: <https://iterm2.com/python-api/tutorial/running.html>]. A script
  run from the command line prompts for permission (iTerm 3.3.9+), unless it starts through
  `it2run` (which goes through osascript, so it gets the Automation prompt) [C, same page]. Here
  the probe connected with no prompt, because `~/Library/Application Support/iTerm2/disable-automation-auth`
  exists ("Allow all apps to connect") [M].

### What `hage doctor` can test for iTerm [M, R]

- **Installed**: `preflight.py` checks `/Applications/iTerm.app` and `~/Applications/iTerm.app`
  [R]. A wider check is `mdfind "kMDItemCFBundleIdentifier == 'com.googlecode.iterm2'"` [M].
  Do not use `open -Ra`: `-R` opens a Finder window.
- **Version**: `CFBundleShortVersionString` in `Info.plist` (3.7.6) [M].
- **Running**: `osascript -e 'application id "com.googlecode.iterm2" is running'` returns
  `true` or `false` and does not launch iTerm [M]. For an id that is not installed it fails
  with -1728 [M].
- **Automation allowed**: a no-op send (`tell application "iTerm2" to version`), run only when
  iTerm is running. A -1743 error means "denied" [I]. Doctor must not run this send on its own,
  because the first send can show the prompt. Run it only on a user action, or show a "not
  checked" result.
- **Shell integration**: not needed by the AppleScript route; no row.

### Not running [M, R]

`application "iTerm2" is running` returned `true` here in 0.07 s and launched nothing [M]. The
guard in `RAISE_ITERM` uses it for that reason [R]. I did not quit iTerm to test the "not
running" case, because the user's sessions run in it. For Open and Run in, hage can launch iTerm
on purpose (the user chose iTerm). Then the first window must come from `create window`.

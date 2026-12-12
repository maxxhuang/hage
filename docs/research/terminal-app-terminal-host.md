# Research: what Terminal.app can do as a terminal host

Date: 2026-11-07. Issue: maxxhuang/hage #475 (map #192). Sibling: #474 (iTerm).

Versions: Terminal 2.15, macOS 26.7.2 (25G332). Terminal.app was not running before the probe.
The probe started it, opened and closed only its own windows, and quit it at the end.

Evidence tags: **[M]** measured on this machine for this ticket; **[R]** read in Terminal's
scripting dictionary (`/System/Applications/Utilities/Terminal.app/Contents/Resources/Terminal.sdef`)
or in `/etc/zshrc_Apple_Terminal`; **[C]** cited from Apple documentation (link at the claim);
**[I]** inferred.

## Answer

| Operation | Terminal.app | Tag |
|---|---|---|
| **Open** (new place, in a folder) | `do script "cd <dir> && <cmd>"` with no target opens a **new window** and returns `tab 1 of window id N`. `open -a Terminal <dir>` opens a window in that folder with no Apple event to Terminal. | [M] |
| New **tab** in a window | Not scriptable: `make new tab` fails with -10000 "AppleEvent handler failed". Only a Cmd-T keystroke through System Events (Accessibility permission) makes a tab. | [M], [C] |
| **Focus** | Find the tab whose `tty` is the session's tty, `set selected of tab to true`, `set index of window to 1`, `activate`. The window came to the front. | [M] |
| **Run in** | `do script "<argv>"` (new window) or `do script "<argv>" in window id N`. Or, with no Automation permission: write a `.command` file and `open -a Terminal <file>.command`. | [M] |
| **Ready signal** | None. `busy` is `false` only when the shell is at its prompt. An agent CLI keeps `busy` `true` for its whole life. `processes` lists the tty's process names (`login`, `-zsh`, `sleep`). | [M] |
| **Dialog state** | None from Terminal. A shell `read` prompt gave `busy=true` and `processes` = `login -zsh`, the same as an idle TUI. Only text match on `history` (or `contents`) of the tab finds a dialog. | [M] |
| **Send text** | `do script "<text>" in tab` types the text and a Return into the tty. It reaches the foreground program: a `read` prompt got `y`; text sent during `sleep 4` ran after it. No way to send text without the Return. | [M] |
| **Close** | `close` on a tab: error -1708 "doesn't understand the close message". `close window id N` closes an idle window. With a running process it opens a sheet "Do you want to terminate running processes in this window?" (Cancel / Terminate) and returns at once. The sheet keeps its text after the process stops. | [M] |
| **List** | `windows` → `tabs` → `tty`, `busy`, `processes`, `history`, `custom title`. No tab id. | [M], [R] |
| **Pane id** | Handle: `window id` (integer) + `tty`. `TERM_SESSION_ID` (a UUID, new for each window) is in the shell's environment only. `ps -E` from outside did not show it. | [M] |
| **Pane id stability** | `window id` stayed the same for the life of the window. A dead window (shell exited, window kept) still reports its old `tty`, and macOS gives that tty to a new window: two windows reported `/dev/ttys008`. `exists window id N` returned `true` after the window closed. Across a Terminal restart with Resume, Terminal gives the restored session the same `TERM_SESSION_ID` (not measured). | [M], [R] |
| **TCC prompts** | Each client app needs Automation permission for Terminal. From this shell (responsible app iTerm2) the first `tell application "Terminal"` failed with -1743 "Not authorized to send Apple events to Terminal" in 1.1 s, with no prompt seen. A script that runs inside Terminal controls Terminal with no prompt. `open -a Terminal` needs no permission. | [M], [C] |
| **Not running** | `application "Terminal" is running` returns `false` and does not start it. A `tell application "Terminal"` command starts Terminal **hidden, with no window**, even when TCC then refuses the event. | [M], [C] |

## Details

### Open and Run in

- `do script` returns a reference of the form `tab 1 of window id 26273` **[M]**. That reference
  cannot be coerced to text (-1700) **[M]**. Read `id of` the window and `tty of` the tab to get a
  handle. The sdef gives `do script` a direct parameter (the command) and an optional `in`
  (a tab or a window), and the result type `tab` **[R]**.
- `do script "<cmd>" in window id N` runs in the window's tab **[M]**.
- The Terminal User Guide names Finder routes "Open in Terminal" and "Services > New Terminal Tab
  at Folder", and the "New windows/tabs open with" settings
  ([open windows and tabs](https://support.apple.com/guide/terminal/open-new-terminal-windows-and-tabs-trmlb20c7888/mac),
  [general settings](https://support.apple.com/guide/terminal/change-general-settings-trmlstrtup/2.15/mac/27))
  **[C]**.
- **The route with no TCC prompt**: `open -a Terminal <file>.command` ran the file in a new window
  **[M]**. That window had `TERM_PROGRAM=Apple_Terminal` and its own `TERM_SESSION_ID` and tty
  **[M]**. The file can write its own `tty` and `TERM_SESSION_ID` to a path that hage chose; that
  gives hage the handle without an Apple event **[I]**. Focus and Close still need Apple events.
- No tab-level Open: Terminal's dictionary has no `make new tab` that works (-10000) **[M]**. A tab
  needs GUI scripting through System Events, which needs Accessibility permission
  ([Mac Automation Scripting Guide: Automating the User Interface](https://developer.apple.com/library/archive/documentation/LanguagesUtilities/Conceptual/MacAutomationScriptingGuide/AutomatetheUserInterface.html))
  **[C]**. So "Open" on Terminal.app is "new window".

### Focus

- The loop over `windows` → `tabs`, matching `tty`, then `selected` + `index of window to 1` +
  `activate` put the target window at the front (front window id = target id) **[M]**.
- Match on a tab that has a non-empty `processes` list. A window whose shell exited keeps its
  old `tty`, and a later window can get the same tty **[M]**.

### Ready and dialog

- `busy`: `false` at the shell prompt, `true` during `sleep` and during a `read` prompt **[M]**.
  So `busy` tells "a program runs", not "the program is ready" or "the program waits".
- `processes`: process names on the tty, for example `login -zsh sleep` **[M]**. A shell builtin
  (`read`) does not show **[M]**.
- `history` (the whole scrollback) and `contents` (the visible screen) are readable **[R]**.
  `history` contained the prompt text **[M]**. Note: in a `tell` block, `contents of <variable>`
  is AppleScript's own `contents` operator and fails (-1700); use `history`, or a full reference
  such as `contents of tab 1 of window id N` **[M]**.
- hage's own sources (hooks, transcripts, asks) stay the source of readiness and dialogs, as for
  Herdr before the session has its id (map #192 audit) **[I]**.

### Send text

- `do script "<text>" in <tab>` writes the text and a Return to the tty **[M]**. Text sent while a
  command runs is type-ahead and runs after it **[M]**. No way to send without the Return, and no
  key codes (Esc, arrows) through Terminal's dictionary **[R]**.

### Close

- The tab class responds to no `close` command (-1708) **[M]**, **[R]**. The window class does
  **[R]**.
- `close window id N` on an idle window closed it **[M]**. On a window with `sleep 300` it opened
  the sheet "Do you want to terminate running processes in this window? / Closing this window will
  terminate the running process sleep." with Cancel and Terminate, and the command returned at
  once with no error **[M]**. `close every window saving no` failed with -128 "User canceled"
  while that sheet was open **[M]**.
- The sheet follows the profile setting "Ask before closing" (Always / Never / Only if there are
  processes other than the login shell and …)
  ([Profiles Shell settings](https://support.apple.com/guide/terminal/change-profiles-shell-settings-trmlshll/2.15/mac/27))
  **[C]**. An agent CLI is such a process, so closing its window asks the user **[I]**.
- After the shell exits, the window stayed open (profile "Silver Aerogel", no `shellExitAction`
  key) **[M]**. The "When the shell exits" setting controls this **[C]** (same link).
- `exists window id N` returned `true` after the window had closed (System Events no longer
  listed it) **[M]**. Do not use `exists` to confirm a close; list the windows again.

### List

- `windows` (with `id`, `name`, `index`, `frontmost`), `tabs` (with `tty`, `busy`, `processes`,
  `selected`, `history`, `contents`, `custom title`) **[R]**, read in the probe **[M]**.
- A tab has no `id` property **[R]**. A tab is addressed by index in its window, and that index
  changes when tabs move **[I]**.

### Pane identity

- **Handle for hage to store**: `window id` + `tty`, read from the `do script` result **[M]**.
  Window ids rose from 26270 to 26342 in this run and did not change for a live window **[M]**.
- `TERM_SESSION_ID`: "Terminal assigns each terminal session a unique identifier and communicates
  it via the TERM_SESSION_ID environment variable so that programs running in a terminal can
  save/restore application-specific state when quitting and restarting Terminal with Resume
  enabled." (`/etc/zshrc_Apple_Terminal`, line 47) **[R]**. Each window got a new UUID **[M]**.
  Terminal's dictionary has no property for it **[R]**. `ps -wwE` showed the environment of this
  agent's own shell but not of a Terminal tab's `-zsh` or `sleep` **[M]**. So hage gets it only if
  the command it runs reports it.
- Not measured: a tab move between windows (not scriptable) and a Terminal restart. The restart
  was not done because it would restore windows into the user's next Terminal session.

### TCC (Automation)

- macOS asks the user before one app controls another; the choice is in System Settings >
  Privacy & Security > Automation
  ([Allow apps to automate and control other apps](https://support.apple.com/guide/mac-help/allow-apps-to-control-your-mac-mchl108e1718/mac))
  **[C]**.
- The permission is for the **responsible app** of the process that sends the event, not for
  `osascript` **[I]**, consistent with the measurement: from this shell (process tree up to
  iTerm2) Terminal refused with -1743; from a script started inside Terminal, Terminal accepted
  every event with no prompt **[M]**. hage's daemon and `hage web` take the permission of the
  app they run under (iTerm2, Herdr's host, or launchd) **[I]**.
- **Side effect of this probe**: the -1743 came in 1.1 s and no prompt was seen. At that second the
  user TCC database got a row `com.googlecode.iterm2 → com.apple.Terminal`, `auth_value 0`
  (denied), `auth_reason 3` (user set) **[M]**. The cause of the instant deny is not known. To
  let processes under iTerm control Terminal, turn on Terminal under iTerm in System Settings >
  Privacy & Security > Automation. Until then, every `tell application "Terminal"` from an
  iTerm-hosted hage fails with -1743 and gives no new prompt **[I]**.
- `hage doctor` can test the permission without a prompt only after a first answer: a harmless
  read (`get version`) returns -1743 when denied **[M]**. It must check `is running` first, or
  the read starts Terminal **[M]**.

### Not running

- `application "Terminal" is running` → `false`, and Terminal stayed stopped **[M]**. Apple: the
  `running` property returns "without launching the application or sending it an event"
  ([AppleScript Language Guide: application class](https://developer.apple.com/library/archive/documentation/AppleScript/Conceptual/AppleScriptLangGuide/reference/ASLR_classes.html))
  **[C]**.
- A command in `tell application "Terminal"` started Terminal (no window, no `login` child) and
  then got -1743 **[M]**. AppleScript launches apps hidden when it needs to send a command (same
  link) **[C]**. A hage action that wants Terminal must accept that it starts it; a check or a
  list must guard with `is running`, as `RAISE_ITERM` in `app/src/hage/web/terminal.py` does.

## What this means for the seam

- Terminal.app gives **Open** (new window), **Focus** (by tty), **Run in** (new window, no ready
  signal) and **send text** (with Return). It does not give a new tab, a pane id from outside, a
  ready or dialog signal, or a close with no prompt while the agent runs.
- Store `window id` + `tty` when hage opens the window (map #192 premise from #203). Before Focus,
  check that the tab's `processes` is not empty, because ttys are reused.
- **Move to a terminal** on Terminal.app needs Run in with a resume argv; `do script` gives it
  **[I]**.
- Close a session's window by stopping the agent first (hage has its pid), then `close window id N`
  **[I]**.

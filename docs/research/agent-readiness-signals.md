# Research: hage's own readiness signals per agent, without Herdr

Date: 2026-11-07. Issue: maxxhuang/hage #477 (map #192, Terminal hosts).

Versions: claude 2.1.316, omp 17.4.0, agy 1.5.2, codex 0.166.0, macOS (Darwin 25.6.0).

Evidence tags: **[M]** measured on this machine for this ticket; **[M#n]** measured earlier for
ticket #n and recorded in the named doc; **[D]** vendor docs; **[R]** read in hage's or Herdr's
code; **[I]** inferred. A cell with no measurement says "not measured".

## Question

Herdr gives hage two signals that no other terminal host gives: **ready** (`herdr agent start`
blocks until the agent can take a prompt) and **waiting at a dialog** (`agent_status ==
"blocked"`). For claude, omp, agy and codex: which hook or file event fires when the CLI is up and
can take a prompt? Does it fire before or after a trust dialog in a fresh, untrusted folder? Can
hage see the dialog before the first prompt?

## Answer

| Agent | Ready signal before the first prompt | Before or after the trust dialog | Trust dialog visible to hage |
|---|---|---|---|
| claude | `~/.claude/sessions/<pid>.json` appears with `status: "idle"` (0.76 s), then the `SessionStart` hook, `source: "startup"` (0.84 s) **[M]** | **After.** At the dialog, neither came in 12–15 s **[M]**. After Down, Enter, Herdr's `SessionStart` hook reported the session **[M#185]** | **Yes, by inference.** `~/.claude/sessions/<pid>.<hash>.key` appears at 0.25 s also at the dialog, and `<pid>.json` does not **[M]**. A `.key` with no `.json` after about 2 s means "a startup dialog holds claude" **[I]** |
| omp | hage's extension sends `session_start` (`hold`) at the start, before any prompt **[M#185]** | No trust dialog in a new folder **[M#185]** (17.4.0, the same version as now) | n/a: no trust dialog |
| agy | **None.** `SessionStart` runs at the first prompt **[M#403]**; `presence/<id>.lock` comes at the first prompt **[M#185]**. The log line `CLI ready for user input` comes at startup **[M]** | The log line comes **before** the dialog (log at about 0.4 s, dialog drawn at 0.52 s) **[M]**. So it does not say "ready" | **Not at its open:** no log line, hook or file names the trust dialog **[M]**. **At its end, yes:** agy writes the folder into `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`, and the log says `loaded 5 named hooks from 6 hooks.json file(s)` again (the workspace `hooks.json` loads only after trust) **[M]** |
| codex | **None.** `SessionStart` (`source: "startup"`) and the rollout file come only at the first prompt's submit, 0.2–0.4 s after Enter **[M]** | **After**, and only at the first prompt **[M]**. A trust dialog shows only in a git repository; a plain folder has none **[M]** | **Not at its open:** no hook or session file **[M]**. **At its end, yes:** codex writes `[projects."<path>"] trust_level = "trusted"` into `$CODEX_HOME/config.toml` **[M]** |

So:

1. **Only claude and omp give a ready signal of their own before the first prompt.** For agy and
   codex, hage cannot know "ready" before a prompt from hooks or files. Herdr's `agent start`
   readiness has no replacement for them.
2. **A trust dialog is never named at its open.** claude's dialog can be inferred from its
   registry files. agy's and codex's dialogs can be inferred only from what is absent, and their
   end is a write to the agent's own trust store.
3. **hage can know before the start if a dialog will come.** Each agent keeps its trust grants in
   a file that hage can read: claude `~/.claude.json` `projects["<path>"].hasTrustDialogAccepted`
   **[D]**, agy `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json` **[M]**, codex
   `[projects."<path>"] trust_level` in `$CODEX_HOME/config.toml` **[M]**. The exact rules for
   parent folders and git roots are not measured here, except: a claude folder inherits trust
   from a trusted parent **[M#185]**; codex shows no dialog outside a git repository **[M]**.

## 1. Method

- One new folder per probe under `$TMPDIR/hage477/` (not under `/private/tmp`, which
  `~/.claude.json` trusts). No parent of it was trusted in claude's `~/.claude.json`.
- A Python pty driver (160×50) started each CLI, logged the screen with timestamps, typed keys at
  set times, and stopped only the pid that it started (SIGTERM, then SIGKILL). A second loop
  polled file globs every 0.25 s. All times are from the process start.
- Probe hooks only logged their event and stdin to a file and printed nothing.
- The agent's user config was not changed:
  - claude: the hooks came from `--settings <file>`. No probe accepted claude's dialog, as that
    writes `~/.claude.json`. The parent Claude Code session's `CLAUDE_*` variables were removed
    (with `CLAUDE_CODE_CHILD_SESSION` set, claude turns transcript saving off).
  - codex: `CODEX_HOME` was a scratch folder with a copy of `auth.json` and a `config.toml` with
    `SessionStart`, `UserPromptSubmit` and `Stop` hooks, each trusted by hage's `trust_hash`.
    Trust grants went into that scratch config.
  - agy: a scratch `HOME` with copied tokens did not sign in (agy reads its token from the
    keyring), so the real `HOME` was used, with hooks only in the probe folder's
    `.agents/hooks.json` and `--log-file` set to a scratch path. One probe accepted the dialog;
    the `trustedWorkspaces` entry was then removed (the file was restored after a check that it
    had no other change).
- No probe sent a prompt under the real `HOME`, so the live hage daemon got no hook event.
  The scratch folders and the codex home are under `/tmp/rdy477` and `$TMPDIR/hage477`.

## 2. claude (2.1.316)

| Probe | Result |
|---|---|
| Untrusted folder, 15 s, no key | The trust dialog drew at 0.32 s ("Quick safety check … ❯ No, exit / Yes, I trust this folder"). No `SessionStart`, no `UserPromptSubmit`, no `Notification` in 15 s. No `~/.claude/sessions/<pid>.json`. `~/.claude/sessions/<pid>.<hash>.key` at 0.25 s **[M]** |
| Trusted folder (`/tmp/rdy477/…`), 12 s, no key | Prompt box drawn at 0.46 s. `.key` at 0.51 s, `<pid>.json` at 0.76 s with `status: "idle"`, `SessionStart` `source: "startup"` at 0.84 s with `session_id` and `transcript_path` **[M]** |
| After the dialog | Not measured here (it writes `~/.claude.json`). In #185, `agent_session` was `null` at the dialog and appeared after Down, Enter **[M#185]**. Herdr's claude integration reports the session from a `SessionStart` hook (`~/.claude/hooks/herdr-agent-state.sh session`) **[R]**. So `SessionStart` fires after the dialog is accepted **[I]** |

Notes:

- The registry file is a ready signal with a state. Its `status` is `idle`, `busy` or `waiting`,
  and `waitingFor` names the cause (`"dialog open"` was seen on live sessions) **[M]**. The
  trust dialog is not in it, because the file does not exist until trust **[M]**.
- claude's docs say that, without trust, hooks in settings files run only where the folder's
  parent is trusted or in `-p` / the SDK **[D]**
  ([permissions, "What runs before you trust a folder"](https://code.claude.com/docs/en/permissions#what-runs-before-you-trust-a-folder)).
  They do not say when an interactive `SessionStart` runs. The measured fact: user-scope
  `SessionStart` hooks also wait for the dialog.
- `SessionStart` sources are `startup`, `resume`, `clear`, `compact`, `fork` **[D]**
  ([hooks](https://code.claude.com/docs/en/hooks)).
- hage installs no claude `SessionStart` hook today; it installs `PermissionRequest` and five
  observers (`extensions/claude/hook.py`) **[R]**. The sweep already reads `<pid>.json`
  (`recognize_process`) **[R]**.

## 3. omp (17.4.0)

No new probe: the version is the one #185 measured, and an omp probe would send `session_start`
to the live daemon through hage's extension.

- No trust dialog in a new folder **[M#185]**.
- hage's extension (`adapters/hage_extension.ts`) sends `session_start`; the daemon reads it as a
  `hold` (`extensions/omp/hook.py`) **[R]**, and adopted the row at the start, before any prompt
  **[M#185]**. `agent start` returned `interactive_ready: true` in 3.0 s **[M#185]**.
- A dialog that omp shows for a tool call is reported by the extension
  (`tool_approval_requested`) **[M#185]**; that is not a start dialog.

## 4. agy (1.5.2)

| Probe | Result |
|---|---|
| Untrusted folder, real `HOME`, 15 s, no key | Dialog drawn at 0.52 s ("Do you trust the contents of this project? > Yes, I trust this folder / No, exit"). Log: `loaded 4 named hooks from 5 hooks.json file(s)`, then `CLI ready for user input` and `CLI startup completed (took 415 ms …)`, all before the dialog drew. No log line names trust. No hook ran. `trustedWorkspaces` unchanged **[M]** |
| Same, Enter at 3 s | The prompt box drew at 3.10 s. `settings.json` changed at that time: `trustedWorkspaces` got the folder. Log at the same time: `loaded 5 named hooks from 6 hooks.json file(s)` (the probe folder's `.agents/hooks.json` loads only after trust). No hook ran in the next 11 s, as no prompt was sent **[M]** |
| Scratch `HOME` with copied token files | "You are currently not signed in" and a login menu **[M]**. The real log shows `keyringAuth: loaded token` **[M]** |

Notes:

- `SessionStart` runs once at the first prompt (stdin has `lastUserInput`), measured in `-p` and
  stream-json on 1.4.11 **[M#403]** (`adding-a-coding-agent.md`, the agy `SessionStart` note).
  In the TUI: not measured.
- hage's `agy_dialog` (`extensions/agy/dialog.py`) matches only tool-confirmation lines
  (`Surfacing tool confirmation`) **[R]**. The trust dialog writes no such line **[M]**, so it
  does not show the trust dialog.
- agy's presence lock and session id come at the first prompt **[M#185]**.

## 5. codex (0.166.0, `--no-daemon -c check_for_update_on_startup=false`)

| Probe | Result |
|---|---|
| Plain untrusted folder, 15 s, no key | No trust dialog; the prompt box drew at about 0.3 s. No hook, no rollout file. Only the shared databases (`state_5.sqlite`, `logs_2.sqlite` and others) were made, at 0.51 s **[M]** |
| Same folder, prompt typed at 4 s, Enter at 5.09 s | Rollout file at 5.33 s, `SessionStart` (`source: "startup"`, `session_id`, `transcript_path`) at 5.52 s, `UserPromptSubmit` at 5.58 s, `Stop` at 8.28 s **[M]** |
| Git repository (`git init`), 12 s, no key | Dialog at 0.69 s: "Trust this folder? … › 1. Trust and continue 2. Quit". No hook, no rollout **[M]** |
| Same, Enter at 3 s, prompt Enter at 9.03 s | The prompt box at 3.09 s. `config.toml` got `[projects."<folder>"] trust_level = "trusted"`. Rollout at 9.14 s, `SessionStart` at 9.60 s, `UserPromptSubmit` at 9.66 s **[M]** |

Notes:

- codex starts the thread lazily: no session event or file exists before the first prompt
  **[M]**. This matches Herdr's codex hook, which reports the session only after the first
  prompt (`adding-a-coding-agent.md`, "Start in a Herdr pane") **[M, 0.164.0]**.
- hage installs `PermissionRequest`, `PreToolUse`, `PostToolUse` and `Interrupt` for codex, not
  `SessionStart` (`extensions/codex/hook.py`) **[R]**.
- The "Update available" dialog is off by the flag (#385) and was not seen **[M]**.

## 6. What this means for hage without Herdr

- **Ready**: claude can use `<pid>.json` (or a `SessionStart` hook); omp has `session_start`. For
  agy and codex, hage can only put the first prompt on the argv (agy `-i`, codex positional) and
  let the agent hold it, or wait for a human prompt. Nothing tells hage "ready" before that.
- **Waiting at a dialog before the id**: for claude, a `.key` with no `.json` is a usable sign
  **[I]**. For agy and codex, hage can check the trust store before the start: if the folder is
  not trusted (codex: and is in a git repository), a dialog will come **[I]**. A write of the
  folder into that store says that the dialog ended **[M]**.
- Pane text (Herdr `pane read`, iTerm or Terminal.app screen text) stays the only way to see a
  dialog itself; this ticket did not measure a host's screen API.

## 7. Not measured

- claude: `SessionStart` timing after the dialog is accepted, measured here directly.
- agy: `SessionStart` in the TUI; any start dialog other than trust.
- codex: the exact trust rule (git root or folder; `projects` key for a subfolder).
- omp: re-measure on a newer omp than 17.4.0.
- pi: out of scope (hage starts no pi pane session).

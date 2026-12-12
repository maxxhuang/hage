# Restoring a session by id in the vendor's own CLI

> Published to `main` 2026-09-27 from branch `research/session-restore-by-id`
> (`deeb4e8`), where it was the only file. This is the research report behind
> ticket [#30](https://github.com/maxxhuang/hage/issues/30). Wiki cross-links are
> written `[[page-name]]` and have no target here.


Can a human get `claude`, `omp` or `pi` to open a *specific* session in the vendor's
**own interactive TUI**, addressed by an identifier [[hage-app]] already stores
(`agent_session_id` or `transcript_path`)? Measured on this machine **2026-09-26**
against the real binaries for ticket #30 (map #29).

Every claim is tagged: **[O]** observed by running it here · **[R]** read in source
(path given) · **[I]** inferred.

Binaries under test **[O]**: `claude 2.1.273` (`/opt/homebrew/bin/claude`),
`omp/17.4.0` (`~/.bun/bin/omp`), `pi 0.80.3` (`/opt/homebrew/bin/pi`).

---

## Headline: yes for `claude` and `omp`, including ACP-created sessions

**The crux question is answered and the answer is yes.** A session hage created over
ACP — no pty, anonymous pipes, no terminal that ever existed — opens in the vendor's
interactive TUI, by id, with its full history and a live prompt. This was measured
end to end for both `claude` and `omp`, not reasoned about.

So "dive into this session" has an honest meaning for a terminal-less session: **a new
interactive process over the same conversation**. It is not a reconnection, and the
old process is not recovered — the same distinction hage's own `resume` already makes.

`pi` is the plain "no": not because resume fails, but because hage never creates a
`pi` session at all, so an ACP-created `pi` session does not exist.

---

## The invocation per agent

| Agent | Command | Takes `agent_session_id`? | Takes `transcript_path`? |
|---|---|---|---|
| `claude` | `claude --resume <id>` | **Yes** **[O]** | **Yes**, absolute path also accepted **[O]** |
| `omp` | `omp --resume <id>` | **Yes** (full or prefix) **[O]** | **Yes** **[O]** |
| `pi` | `pi --session <id>` | **Yes** (full or partial UUID) **[O]** | **Yes** **[O]** |

**`pi --resume` is the trap.** `pi --help` lists `--resume, -r  Select a session to
resume` — it takes **no value** and only opens the picker. The by-id flag is
`--session <path|id>`. There is also `--session-id <id>` ("use exact project session
ID, creating it if missing") and `--fork <path|id>`. **[R, `pi --help`]** Anyone
carrying the `claude`/`omp` habit over to `pi` will write `pi --resume <id>` and get a
picker. **[I]**

`claude` also has `--fork-session` ("when resuming, create a new session ID instead of
reusing the original"), and `omp` advertises `sessionCapabilities: {list, fork, resume,
close}` in its ACP `initialize` reply **[O]**.

---

## The crux, measured

### `omp` — ACP-created session, opened in the TUI

Created exactly the way `OmpAdapter` does it (`app/src/hage/adapters/omp.py:245`
builds argv `("acp",)`), over `acp.spawn_agent_process`, which is anonymous pipes and
allocates no pty:

```
omp acp                       # ACP server on stdio
→ initialize → session/new    → SESSION_ID: 01a0dccb-c525-7000-9090-5748b76ceda2
→ session/prompt              → end_turn
```

The agent wrote
`~/.omp/agent/sessions/<cwd-slug>/2026-09-26T08-18-56-933Z_01a0dccb-…jsonl` **[O]**.
Then, in a pty:

```
omp --resume 01a0dccb-c525-7000-9090-5748b76ceda2
```

rendered the whole prior turn — the `Write: KNOWLEDGE.md` tool card, the assistant's
reply — and presented a live input box. Model and mode came back as the session's own
(`GPT-5.6-Terra`, `⟳ auto`), matching `openai-codex/gpt-5.6-terra` recorded in the
transcript **[O]**.

This is unsurprising once you see why: **`omp acp` is a subcommand of the same binary**
writing to the same session store. There is no adapter and no second format.

### `claude` — ACP-created session, opened in the TUI

Harder, because `claude` has no native ACP; hage spawns the external adapter. Installed
it into a throwaway prefix and created a session through it:

```
claude-code-acp               # @zed-industries/claude-code-acp@0.16.2
→ agentInfo {"name":"@zed-industries/claude-code-acp","title":"Claude Code"}
→ session/new                 → SESSION_ID: 31e8f349-1db3-480b-bc9a-ceb773c62521
```

The adapter wrote `~/.claude/projects/<cwd-slug>/31e8f349-….jsonl` — the ordinary
Claude Code transcript path and format, not an adapter-private one **[O]**. Then:

```
claude --resume 31e8f349-1db3-480b-bc9a-ceb773c62521
```

loaded it: prior user turn and assistant reply rendered, `SessionStart:resume` hook
fired, live prompt, `Context ██░░░░░░░░ 20%` **[O]**.

**The ACP adapter writes a transcript the interactive CLI loads without complaint.**
That was the open question and it is now closed.

---

## `claude-agent-acp` really is missing, and the package name is a moving target

`shutil.which("claude-agent-acp")` → **not on PATH** **[O]**. `ClaudeAdapter.probe`
(`app/src/hage/adapters/claude.py:241`) raises `OperationUnavailable` on exactly this,
so **the ACP create path for `claude` fails today before any process is spawned**
**[R + O]**. `HAGE_CLAUDE_ACP` overrides the command **[R, `claude.py:145`]**.

The name is right but the history is confusing:

- `npm view claude-agent-acp` → **404, no such unscoped package** **[O]**.
- `@zed-industries/claude-code-acp@0.16.2` installs and works, but npm prints
  *"This package has been renamed to `@agentclientprotocol/claude-agent-acp`"* **[O]**.
- `@agentclientprotocol/claude-agent-acp@0.81.2` installs and its **bin is
  `claude-agent-acp`** **[O]** — so hage's default command name matches the current
  package. It is simply not installed globally. Installing that package (or pointing
  `HAGE_CLAUDE_ACP` at a local prefix) is all the create path needs.

`omp` needs no such dependency, which is the whole of [[agent-control-surfaces]]'s
"natively-vs-adapter split" showing up as an operational difference.

---

## Replay or live continuation, and can two processes hold one session?

**It is a live continuation, not a read-only replay.** In every case the TUI rendered
the history *and* accepted input: prompt box active, context meter populated, hooks
fired with `SessionStart:resume`. **[O]**

**Two processes can hold the same session at once, and nothing stops them.**

- `claude`: two concurrent `claude --resume <same id>` — both loaded the full session,
  **no lock, no warning, no notice of the other** **[O]**.
- `omp`: two concurrent `omp --resume <same id>` — both loaded it, likewise silently
  **[O]**.

Neither vendor offers ownership. This is the same hazard [[session-terminal-reachability]]
records for Herdr panes ("a human can type into any pane the app is driving, and neither
the app nor Herdr can detect it"), except here **hage itself can be the second writer**:
nothing prevents a hage `resume` and a human's `claude --resume` from running over one
conversation simultaneously. **[I]** Any "dive in" button should assume this and say so,
or take the session out of hage's hands first.

---

## Permission mode and model on a vendor-CLI resume

The predecessor measured that a resumed `claude` re-seeds its mode from
`~/.claude/settings.json` and silently resets its model. **Only half of that
reproduces**, and the mode half is not quite what it looked like.

### Model: restored from the session. The reset does **not** reproduce. **[O]**

Three discriminating runs, all with `~/.claude/settings.json` holding
`"model": "opus[1m]"`:

| Session created as | Recorded in transcript | TUI after `claude --resume` |
|---|---|---|
| `--model haiku` (resolved to sonnet) | `claude-sonnet-5` | **Sonnet 5** |
| `--model opus` | `claude-opus-5` | **Opus 5 (1M context)** |
| via `claude-code-acp` (adapter default) | Opus 4.6 | **Opus 4.6** |

Each resume showed the *session's* model, not `settings.json`'s `opus[1m]` and not the
bare-CLI default. The third row is the strongest: `Opus 4.6` is neither the settings
value nor a CLI default — it could only have come from the session. At `claude 2.1.273`
the model survives a vendor-CLI resume. **[O]**

(Watch the environment when re-measuring: run inside a Claude Code session,
`CLAUDE_CODE_CHILD_SESSION` and friends are inherited and the first two probes were
contaminated. Every table row above was re-run with those variables stripped. **[O]**)

### Permission mode: **not** restored — but it is not settings.json either. **[O]**

A session created with `--permission-mode plan` came back as **`⏵⏵ auto mode on`**,
while `settings.json` says `permissions.defaultMode: "bypassPermissions"`. So the
resumed process honoured **neither the session's mode nor the settings default** — it
landed on the CLI's own current default. **[O]**

The operationally useful half: **the flag composes with `--resume`.**

```
claude --resume <id> --permission-mode plan     → "⏸ plan mode on"   [O]
claude --resume <id>                            → "⏵⏵ auto mode on"  [O]
```

So mode is caller-stated at resume time, exactly as hage's own adapters treat it
(`omp.py:242`: *"the gate goes on argv, so it is stated by the act of spawning"*).
**A "dive in" command must pass the mode explicitly, or the human silently gets
whatever the CLI defaults to that week.** **[I]**

`omp` restores its own mode from the session (`⟳ auto`) **[O]**; `pi` restores the
session's model and thinking level (`(openai-codex) gpt-5.5 • high`) **[O]**.

---

## Limits worth knowing before building on this

- **`claude --resume <id>` resolves from any cwd, but rebinds the working directory to
  wherever you ran it.** Run from `/tmp`, the session loads in full and the status bar
  reads `tmp +tmp` — the conversation is right, the file paths are not. **[O]**
  Launch from the session's `cwd`.
- **`omp --resume <transcript_path>` restores the session's own cwd** even when launched
  elsewhere **[O]** — the path form is the safer one for omp.
- **`pi` refuses a session that belongs to another project directory.** With the
  transcript under a non-matching slug it printed *"Session found in different project…
  Fork this session into current directory? [y/N]"* **[O]**. `cd` to the session's cwd
  or accept a fork.
- **A first run in an untrusted directory hits the trust dialog** ("Quick safety check:
  Is this a project you created or one you trust?") before anything loads **[O]**. Any
  programmatic launch into a fresh worktree must expect an interactive prompt.
- **`claude`'s own background-session family is a different mechanism.** `claude --bg`,
  `claude attach <id>`, `claude logs/stop/rm/agents` take a short background id, not the
  session UUID **[R, `claude --help`]**. `attach` genuinely re-enters a *running*
  process; `--resume` starts a new one. hage stores no such id, so `attach` is not
  reachable from what hage holds today. **[I]**

---

## `pi`: say it plainly

**An ACP-created `pi` session cannot be resumed, because it cannot exist.**

- `pi acp` is not a subcommand — the arg falls through to the top-level help **[O]**.
- `PiAdapter.static_capabilities` returns an empty `Capabilities()`
  (`app/src/hage/adapters/pi.py`), and its own docstring says version 0.80.3 *"ships
  zero ACP"* and that "hage never drives pi, so it gates nothing" **[R]**.
- Every `pi` row in `~/.hage/hage.db` is therefore `origin = foreign` by construction.
  (Today there are **zero** `pi` rows at all: 76 `claude` + 33 `omp`, all foreign,
  and **zero app-created sessions of any agent** **[O]**.)

What *does* work for `pi` is the human half: `pi --session <partial-uuid>` opened a
transplanted transcript in the TUI with the session's cwd, model, thinking level and
cost accounting restored **[O]**. So hage can still *hand a human the command* for a
foreign `pi` session — it just can never be the one that created it.

One measurement gap, stated rather than papered over: **no `pi` provider on this
machine has credit** (`openai-codex` usage limit reached, `openai` out of credits,
anthropic/bedrock unauthenticated) **[O]**, so a `pi` turn could not be driven to
completion. Session loading, model restoration and cost restoration were observed; a
live post-resume turn was not.

---

## What this unblocks

`hage` already stores everything needed. For any session row:

| Agent | Command to hand the human |
|---|---|
| `claude` | `cd <cwd> && claude --resume <agent_session_id> --permission-mode <mode>` |
| `omp` | `cd <cwd> && omp --resume <agent_session_id>` (or the `transcript_path`) |
| `pi` | `cd <cwd> && pi --session <agent_session_id>` |

No new state, no pid, no tty, no pane — consistent with the never-store-a-derivation
rule in [[session-terminal-reachability]]. The honest label on the button is
**"open a new CLI over this conversation"**, not "attach" and not "reconnect".

## See also

[[session-terminal-reachability]] · [[agent-control-surfaces]] ·
[[agent-session-file-formats]] · [[foreign-session-discovery]] · [[acp-python-sdk]]

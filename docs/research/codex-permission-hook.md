# codex's `PermissionRequest` hook, measured

> Research for ticket [#377](https://github.com/maxxhuang/hage/issues/377), part of map
> [#374](https://github.com/maxxhuang/hage/issues/374). Date: 2026-10-30. Version: `codex-cli
> 0.164.0` (`/opt/homebrew/bin/codex`). Builds on #73
> (`docs/research/codex-agy-ask-surfaces.md`, branch `research/codex-agy-ask-surfaces`, read in
> 0.154.0 source, nothing measured then because of a spend cap).

Each fact has a tag:

- **[M]** measured on 2026-10-30 with codex 0.164.0 (the probe is named, see "Method").
- **[S]** read on 2026-10-30 in the codex source at tag `rust-v0.164.0` (github.com/openai/codex,
  commit `6aaac69`), paths relative to `codex-rs/`.
- **[I]** inferred from [M] and [S].

No quota, usage-limit or spend-cap error happened. All turns ran.

## Answer in short

- The hook **decides first** [M]. An allow skips the dialog and runs the call (escalated, out of
  the sandbox, when the call asked for that). A deny skips the dialog; the model gets
  `Rejected("<message>")`. Silence, a failed hook or a timeout falls through to codex's dialog
  (`approvals_reviewer = "user"`) or to auto-review (`"auto_review"`).
- It fires **only for a call that needs approval** [M]: a sandbox escalation, an `apply_patch`
  outside the writable roots, MCP and network approvals [S]. It does not fire under `never`, nor
  in `codex exec` (exec forces `never`) [M].
- **No call id** in the payload [M]. The `PreToolUse` that comes 0.05 s before it has
  `tool_use_id`, and the same `tool_name` and `tool_input` (except an added `description` on
  `Bash`). `PostToolUse` has the same `tool_use_id`. Pair by `session_id + turn_id + tool_name +
  tool_input.command`.
- **Trust is per entry**, keyed by `<file>:<event>:<group index>:<handler index>`, with a hash
  of the entry (command, timeout, async, statusMessage, matcher) [M]. hage can compute the hash
  itself (formula reproduced on all 4 test hashes and on the live Orca entry). Put hage's entry
  in a `[hooks]` table in `config.toml`, not in `hooks.json`: then its key does not move when
  another tool edits `hooks.json` [M].
- **Turn abort** (Esc, Ctrl-C) SIGKILLs the waiting hook and fires `Interrupt` (no `Stop`, no
  `PostToolUse`) [M]. **A kill of codex** (SIGTERM or SIGKILL) leaves the hook alive under pid 1
  [M]. hage's shim parent check is needed, as for agy.
- **Subagent** calls fire it with the parent's `session_id`, the child's `turn_id`, and
  `agent_id` / `agent_type` [M].

## Method

Scratch `CODEX_HOME=/tmp/cx377/home` with only `auth.json` copied from `~/.codex`, a
`config.toml` (`approvals_reviewer = "user"`, the scratch dir trusted, the `hooks.state` keys
below) and a `hooks.json` with a probe on every event. The probe (`/tmp/cx377/bin/probe.py`)
logs its stdin, pid, pgid and ppid, traps SIGTERM/SIGINT/SIGHUP, and for `PermissionRequest`
replies per a switch file: `allow`, `deny` (with a message), `exit2`, `none`, `sleep N`.
The TUI ran under a python pty (`/tmp/cx377/bin/tui.py`: `codex --no-alt-screen --no-daemon -a
<policy> -s <sandbox> <prompt>`, cwd `/tmp/cx377/work`), with scripted keys and kills.
Trust hashes came from the app-server's `hooks/list` (`/tmp/cx377/bin/hooklist.py`). The live
`~/.codex/hooks.json` and `~/.codex/config.toml` were only read.

Probes: t1 allow, t2 deny, t3 silent + dialog Yes, t4 silent + dialog Esc, t5 timeout 5 s,
t6 Esc while the hook waits, t7 SIGKILL codex while it waits, t8 SIGTERM codex while it
waits, t9 exit 2, t10 Ctrl-C while it waits, t11 `apply_patch`, t12 `-a never`, t13
`workspace-write`, t14 subagent, t15 silent with `approvals_reviewer = "auto_review"`; e1, e2
`codex exec`.

## 1. Install: the entry and its trust

- **[M]** Hooks are on by default (`codex features list`: `hooks  stable  true`). **[S]**
  `features/src/lib.rs`: key `hooks`, legacy alias `codex_hooks`.
- **[M]** `hooks/list` gives each handler a `key`, `currentHash`, `trustStatus`
  (`untrusted` / `trusted` / `modified` / `managed`), `timeoutSec` and `source`. A new entry is
  `untrusted`; after `[hooks.state."<key>"] trusted_hash = "<currentHash>"` is in `config.toml`
  it is `trusted`.
- **[M]** Key: `<canonical source path>:<event in snake_case>:<group index>:<handler index>`.
  The path is canonical: `/tmp/...` became `/private/tmp/...`. **[S]** `hook_key()`,
  `hooks/src/lib.rs`; both indexes count from 0 (`append_matcher_groups`,
  `hooks/src/engine/discovery.rs`).
- **[M]** The hash covers the timeout: the same command with `timeout` 30, 5 and 60 gave three
  hashes. So a change of hage's timeout needs a new `trusted_hash`.
- **[S]+[M]** Hash formula (`hook_hash()` in `discovery.rs`, `version_for_toml()` in
  `config/src/fingerprint.rs`): SHA-256 of compact JSON with sorted keys of
  `{"event_name": "<snake>", "hooks": [{"type": "command", "command": <raw string>, "timeout":
  <seconds, default 600>, "async": false, ["statusMessage"]}], ["matcher"]}`, written as
  `sha256:<hex>`. **[M]** This Python reproduced the hashes of 3 scratch entries and of the
  live Orca `PermissionRequest` entry (`dd05e693…`):

  ```python
  ident = {"event_name": event, "hooks": [{"type": "command", "command": cmd,
           "timeout": timeout or 600, "async": False}]}   # + "statusMessage", "matcher" if set
  "sha256:" + hashlib.sha256(json.dumps(ident, sort_keys=True, separators=(",", ":"),
                                        ensure_ascii=False).encode()).hexdigest()
  ```

- **[S]** Untrusted or modified hooks do not run, with no warning in the engine. The TUI shows a
  "Hooks need review" screen at start, and `/hooks` can trust one at a time. `codex exec` has no
  review step. There is no `codex hooks` subcommand and no config key that turns trust off
  (`--dangerously-bypass-hook-trust` is a CLI flag only). `hooks.state` is read only from the
  user layer and from `-c` flags (`hooks/src/config_rules.rs`).
- **[M] Beside Herdr's entries.** The live `~/.codex/hooks.json` has Orca, Superset and Herdr
  entries; `PermissionRequest` group 0 is Orca's (timeout 10 s). Trust keys are positional. If
  hage appends a group to `hooks.json`, its key is `…hooks.json:permission_request:1:0`, and it
  shifts (and loses trust) when another tool removes or inserts a group before it. **[M]** A
  `[[hooks.PermissionRequest]]` table in `config.toml` loads together with `hooks.json` (copy of
  the live `hooks.json` in a scratch home): its key is
  `…/config.toml:permission_request:0:0`, unaffected by `hooks.json`. codex warns: "loading hooks
  from both …/hooks.json and …/config.toml; prefer a single representation for this layer"
  (a `hooks/list` warning; not seen as an error).
- **[I]** So `hage hook install --agent codex` can write a `[[hooks.PermissionRequest]]` table
  and one `[hooks.state."<config.toml path>:permission_request:<n>:0"]` key (n = hage's index
  among the `config.toml` groups, 0 when hage is alone) with a hash it computes, and touch
  nothing in `hooks.json`. The cost: the warning above, on this machine.

## 2. Which calls fire it

| Probe | Policy, sandbox | Call | `PermissionRequest`? |
|---|---|---|---|
| t1–t10 | `on-request`, `read-only` | `touch` in cwd: first try in the sandbox fails (`Operation not permitted`), the model retries with escalation | not on the first try; **yes** on the escalated retry [M] |
| t11 | `on-request`, `read-only` | `apply_patch` (add a file) | **yes**, at once [M] |
| t13 | `on-request`, `workspace-write` | `touch` in cwd, then in `/tmp` | no (both writable) [M] |
| t12 | `never`, `read-only` | `touch` | no; the call fails, no escalation [M] |
| e2 | `codex exec`, `on-request`, `read-only` | `touch` | no; exec runs as `never` ("Escalated permissions are unavailable") [M]. **[S]** `exec/src/lib.rs` forces `Never` unless the reviewer is auto-review |
| e1 | `approval_policy = "untrusted"` | – | refused: `approval_policy = "untrusted" is no longer supported` [M]. `-a` offers only `on-request` and `never`; **[S]** `on-failure` is an alias of `on-request` |

- **[S]** Call sites of `request_approval` (the only place the hook runs): shell / `exec_command`
  / `apply_patch` (`tools/orchestrator.rs`, first try and sandbox-denial retry), MCP tools
  (`mcp_tool_call.rs`), network approvals (`tools/network_approval.rs`), `write_stdin`
  (`unified_exec/process_manager.rs`). `request_permissions` does not use it.
- **[M]** Hooks do run in `codex exec` (`SessionStart`, `UserPromptSubmit`, `PreToolUse`,
  `PostToolUse`, `Stop` seen in e2); only `PermissionRequest` has no occasion there.

## 3. Payload

- **[M]** Keys: `session_id`, `turn_id`, `cwd`, `hook_event_name`, `permission_mode`,
  `tool_name`, `tool_input`, `model`, `transcript_path` (the rollout path). In a subagent also
  `agent_id`, `agent_type`. **No `tool_use_id`, no call id.**
- **[M]** `Bash`: `tool_input = {"command": "touch t1.txt", "description": "Allow creating t1.txt
  outside the read-only sandbox?"}` (the model's justification). `apply_patch`: `{"command":
  "*** Begin Patch\n*** Add File: …\n+hi\n*** End Patch"}`. **[S]** MCP:
  `mcp__<server>__<tool>` with the call arguments; network: `Bash` with `description:
  "network-access <target>"`.
- **[M]** `permission_mode` is `default` under `on-request`, `bypassPermissions` under `never`
  and in exec.
- **[M]** Pairing: the `PreToolUse` for the same call comes 0.05–0.1 s before, with the same
  `session_id`, `turn_id`, `tool_name`, `tool_input.command` and a `tool_use_id`
  (`exec-<uuid>`). The `PostToolUse` after the call has the same `tool_use_id`. **[S]** The
  app-server `hook/started` run id ends in `:<call_id>` (`:retry` for the retry), but a command
  hook does not get it.

## 4. Replies and what codex does

| Reply | Result |
|---|---|
| `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}` (t1) | no dialog; the escalated command ran (file made out of the read-only sandbox); `PostToolUse` 0.15 s later with `tool_response: ""`; `Stop` [M] |
| same with `"behavior":"deny","message":"…"` (t2) | no dialog; the TUI shows "Blocked by hook └ <message>"; the model gets `Rejected("<message>")` (also in the rollout as the tool output); **no `PostToolUse`**; the turn goes on to `Stop` [M] |
| exit 2, message on stderr (t9) | the same as a deny with the stderr text [M] |
| empty stdout, exit 0 (t3, t4) | codex's own dialog: "Would you like to run the following command? … 1. Yes, proceed (y) 2. Yes, and don't ask again for commands that start with `…` 3. No, and tell Codex what to do differently (esc)" [M] |
| empty stdout, `approvals_reviewer = "auto_review"` (t15) | no dialog; "Reviewing approval request", auto-review approved in 1.7 s, `PostToolUse` [M] |

- **[M]** After a silent hook: dialog **Yes** → `PostToolUse` (t3). Dialog **Esc** → the turn is
  interrupted ("Conversation interrupted"), no `PostToolUse`, no `Stop` (t4).
- **[S]** `parse_completed` (`hooks/src/events/permission_request.rs`): `hookEventName` is
  required; unknown fields are rejected; stdout that starts with `{` or `[` but does not parse,
  `updatedInput`, `updatedPermissions`, `interrupt`, `continue:false` → hook failed, no decision.
  A deny with no message uses "PermissionRequest hook denied approval". Exit 2 with empty stderr,
  any other exit code, a timeout or a spawn error → failed, no decision.
- **[S]** All matching handlers run at the same time. Any deny wins, else any allow, else no
  decision. So Orca's hook (10 s, live) cannot override a hage deny.
- **[S]** An allow counts as one "yes" (`Approved`), not "don't ask again". The hook decision is
  not written to the rollout (`HookStarted`/`HookCompleted` are not persisted,
  `rollout/src/policy.rs`).
- **[M]** While the hook runs the TUI shows "· Running hook".

## 5. Timeout, abort and kill

- **[M] Timeout** (t5, `timeout: 5`, probe sleeps 20 s): at 5 s the probe was killed with no
  catchable signal (no trap line; SIGKILL), the TUI showed "Hook failed └ hook timed out after
  5s", then the dialog. **[S]** `timeout` is in seconds, default 600, minimum 1;
  `SessionEnd` and `Interrupt` are clamped to 3 s ([M]: `hooks/list` warned "clamping … to 3s").
- **[M] Esc while the hook waits** (t6): within 0.1 s the `Interrupt` hook fired (`session_id`,
  `turn_id`, no tool fields). The waiting probe was SIGKILLed (no trap line, process gone). No
  dialog, no `PostToolUse`, no `Stop`. **Ctrl-C** (t10) did the same; a second Ctrl-C quit codex.
- **[M] SIGKILL of codex while the hook waits** (t7): the probe lived on with ppid 1 in its own
  process group, slept to its end and printed its reply into a closed pipe. **SIGTERM** (t8):
  codex died at once (exit status 15, no `SessionEnd`, no `Interrupt`); the probe lived on the
  same way. So codex does not clean up its hook when codex itself dies.
- **[M]** The probe's ppid was codex's pid (the command is one plain command; **[S]** codex runs
  it with the user's shell, `-c`, which execs it). **[I]** hage's entry must stay one simple
  command so the shim's parent is codex; a compound command would leave a shell between them, and
  the shell stays alive when codex is killed.
- **[M]** No `SessionEnd` fired on a Ctrl-C quit (t10) or on a kill (t7, t8).

## 6. "Question ended" signals

| How the ask ended | Signals hage gets |
|---|---|
| hage answers (allow) | its own reply; then `PostToolUse` with the bound `tool_use_id` if the call ran (also for a failed command: e2, t1 first try had `tool_response: "touch: …: Operation not permitted"`) [M] |
| hage answers (deny) | its own reply; no `PostToolUse`; the turn goes on [M] |
| Esc / Ctrl-C (turn abort) | shim SIGKILLed → socket EOF; `Interrupt` hook with `session_id`, `turn_id` [M] |
| hook timeout | shim SIGKILLed → EOF; then the dialog or auto-review decides; `PostToolUse` with the bound id if it ran; nothing if denied by the dialog [M] |
| codex killed | **nothing**: the shim lives on under pid 1; only hage's parent check sees it [M] |

- **[S] correction to #73**: `PostToolUse` fires when the tool handler returns Ok, which includes
  a command that exits non-zero [M]. It does not fire for a rejected or denied call.
- **[S]** `Interrupt` runs only on the root thread; a subagent's abort does not fire it.

## 7. Subagents

- **[M]** t14: the parent called `collaborationspawn_agent` (tool name in `PreToolUse`), then
  `SubagentStart` fired with `agent_id` (the child thread id) and `agent_type: "default"`. The
  child's escalated `touch` fired `PermissionRequest` with the **parent's `session_id`**, the
  **child's `turn_id`**, `agent_id` and `agent_type`. The hook's allow worked the same as at
  the root. `SubagentStop` then fired with `agent_transcript_path` (the child's rollout,
  `…-<agent_id>.jsonl`).
- **[S]** The child loads hooks from its own config by the same discovery (the same user
  `hooks.json` / `config.toml` here). `SessionStart`, `SessionEnd`, `Stop` and `Interrupt` are
  root-only.

## 8. What changes for the plan (#374)

- The surface from #73 stands: **hook (decides first)**, measured now.
- **No call id** in `PermissionRequest`: bind it to the `tool_use_id` of the latest `PreToolUse`
  with the same `session_id`, `turn_id`, `tool_name` and `tool_input.command` (hage needs a
  `PreToolUse` entry too, or it pairs by content only).
- **Trust is per entry and positional.** Install into a `[hooks]` table in `config.toml` with a
  computed hash, so Herdr's or Orca's edits to `hooks.json` do not drop hage's trust. A changed
  timeout or command needs a new hash. `hage doctor` can check `trustStatus` (or recompute the
  hash).
- **Set a `timeout`**: codex's default is 600 s; at the timeout codex kills the shim and opens
  its dialog (or auto-review). The value must be at least hage's wait, and is part of the hash.
- **The shim's parent check is needed for codex**: a killed codex leaves the hook under pid 1.
- **`Interrupt` hook** is a second "turn aborted" signal beside the shim EOF.
- **`approvals_reviewer = "auto_review"`** (the live config): after a silent hook auto-review
  decides in seconds; hage must not show **waiting on you** for it.
- `codex exec` never asks: a foreign `exec` session has no approvals to show.
- The allow runs the call out of the sandbox when the call asked for escalation. hage's allow
  carries that weight; the payload's `description` says so ("… outside the read-only sandbox?").

## 9. The reviewer of a daemon-run turn

Measured on 2026-10-30 (code review of #378) in a scratch `CODEX_HOME=/tmp/cxrev/home`
(`config.toml`: `approvals_reviewer = "user"`, a trusted `PermissionRequest` probe that reads
`transcript_path` when it fires), cwd `/tmp/cxrev/work`, one network command per turn.

- **[M]** The rollout already has the turn's `turn_context` when `PermissionRequest` fires, with
  the turn's `turn_id` and its effective `approvals_reviewer`:
  - r1, `codex --approve-for-me` (no daemon: the flag excludes it, hook ppid = the TUI):
    `auto_review`.
  - r2, a plain TUI on a scratch daemon (hook ppid = the daemon): `user`.
  - r3, a subagent on the daemon: `transcript_path` is the **child's** rollout
    (`…-<agent_id>.jsonl`). It has the copied parent `turn_context` and then the child's own,
    with the payload's `turn_id`.
  - r4, `codex app-server` over stdio, `thread/start` with `approvalsReviewer: "auto_review"`:
    the hook's parent argv is only `codex app-server` and `config.toml` says `user`, but the
    `turn_context` says `auto_review`, and codex's auto-review decided the call.
- **[I]** The hook parent's argv and `config.toml` are wrong for a turn whose client stated the
  reviewer (r4: an app-server client; on the daemon, any TUI). `-p`, `-c` (other than
  `features.*`) and `--approve-for-me` exclude the daemon ([codex-daemon-facts §1](codex-daemon-facts.md), r1), so
  those flags are on the argv of a hook parent that is a TUI.
- **For hage**: read the reviewer from the `turn_context` whose `turn_id` is the payload's (the
  file read from its end). Only when that record is not there, use the parent's argv, a `-p`
  profile file and `config.toml`. A value hage cannot read is an ask; at the Deadline codex's
  own dialog or reviewer decides.

## Not measured

- MCP tool and network approvals (read in source only).
- A `matcher` on the hage entry (**[S]**: exact `|` list or unanchored regex on `tool_name`;
  `Write`/`Edit` alias `apply_patch`).
- Dialog option 2 ("don't ask again"): it adds an exec rule, so a later same call needs no
  approval and fires no hook **[I]**.

## Safety

`~/.codex/hooks.json` and `~/.codex/config.toml` were only read. All runs used
`CODEX_HOME=/tmp/cx377/home` (and `/tmp/cx377/home2` for the `hooks/list` check, no turns),
cwd `/tmp/cx377/work`. Only codex pids started by the driver were killed; the orphaned probes
ended by themselves.

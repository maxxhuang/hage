# Research: start each agent CLI in a Herdr pane under a known session id

Date: 2026-10-12. Issue: maxxhuang/hage #185 (map #127). Feeds #186 (start a session in a Herdr
pane).

Versions: herdr 0.9.3, claude 2.1.285, omp 17.4.0, agy 1.3.3, pi 0.80.3, macOS (Darwin 25.6.0).
All hage hooks were installed (`hage hook status`: claude, agy, omp, pi), and the live hage daemon
was running.

Evidence tags: **[M]** measured on this machine for this ticket; **[O]** observed earlier and
recorded in a private note, not in the public tree (named at the claim); **[R]** read in source, `--help` or hage's code;
**[I]** inferred.

## Answer

1. **claude and pi: yes, the id is known before the start.** hage chooses a UUID and passes it:
   claude `--session-id <uuid>`, pi `--session-id <id>`. Herdr's `agent start` result echoes it
   in `agent_session.value`, and the transcript file is named for it **[M]**.
2. **omp: the id is not choosable, but the path is.** omp has no session-id flag **[R]**.
   `omp --resume=<new path>.jsonl` starts a fresh session at that path and writes the header
   (with an id that omp makes) at start, before the first prompt **[M]**. hage's omp join key is
   the transcript path (`herdr_join_field = "transcript"`), so a chosen path is enough. The id
   is in the header line 3 s after the start.
3. **agy: the id is not choosable.** `agy --conversation <new uuid>` starts with no error and
   then uses a different id at the first prompt **[M]**. The id exists only from the first
   prompt. With `-i "<prompt>"` it is in the `agent start` result (3.5 s) **[M]**.
4. **`herdr agent start … -- <argv>` passes the argv as is**, blocks until the agent is ready,
   and returns the identity in one reply **[M]**. A trust dialog makes it fail with
   `agent_not_ready` (claude in an untrusted folder, agy in any new folder) **[M]**. The agent is
   alive at that time. hage must answer the dialog in the pane and wait again.
5. **The first prompt goes on the argv**: claude positional, omp positional, agy `-i`, pi
   positional **[M]** (pi: **[R]**). After a trust dialog is accepted, claude still runs the
   positional prompt **[M]**.
6. **hage's hooks fire for an agent in a pane**: claude `PermissionRequest` gave an ask that
   `hage pending` showed with `allow_once, reject_once`; omp's extension reported its own
   Approve/Deny dialog; the omp and pi extensions adopted the row at the start, before any
   prompt **[M]**. The agy hook ran, but this machine's `askTools.agy` is `[]`, so hage asked
   nothing **[M]**.
7. **Gaps for hage**: no "spawned into a pane" origin (every probe became a `foreign` row with
   `read_only` capabilities); the mode is not recorded (`-` on every probe row); claude's trust
   dialog now defaults to "No, exit"; agy and omp ids are learned after the start, not chosen.

## 1. Method

One Herdr workspace (`w3F`, label `RESEARCH-185-pane-spawn`, `--no-focus`) and one tab per
agent, each with a new folder under the scratchpad (`…/scratchpad/hps/<agent>`). Prompts were
"Reply with the single word ok" (claude on haiku). For the claude trust dialog, one more folder
under `$TMPDIR` (`/private/var/folders/…/T/hage185-trust/claude`), because `/private/tmp` is
trusted in `~/.claude.json`. At the end every agent was stopped with its own exit command, and
the workspace was closed (`herdr workspace close w3F` → `ok`). The `$TMPDIR` folder was removed.

## 2. Per agent

### claude

| Item | Result |
|---|---|
| Set the id at start | `--session-id <uuid>` **[R]** (`claude --help`) **[M]** |
| `agent start` argv | `["claude","--session-id","7d1e5a10-…-000000000001","--permission-mode","default","--model","haiku","Reply with the single word ok"]` **[M]** |
| Readiness | returned in 6.1 s with `interactive_ready: true`, `agent_status: "done"`: with a positional prompt the start returns after the first turn **[M]** |
| `agent_session` | `{kind: "id", source: "herdr:claude", value: <the chosen uuid>}` **[M]** |
| Transcript | `~/.claude/projects/<slug>/<uuid>.jsonl`, 44 lines after the turn **[M]** |
| Trust dialog, trusted parent | none: `/private/tmp` is trusted in `~/.claude.json`, and a child folder inherits it **[M]** |
| Trust dialog, new folder | `agent_not_ready` after 3.9 s; `agent list`: `blocked`, `launch_pending: true`, `agent_session: null` **[M]** |
| Trust dialog default | **"❯ No, exit"** is selected first. `Down`, `Enter` accepts. Then `agent_session` appears, `interactive_ready: true`, and the positional prompt runs **[M]** |
| Mode at start | `--permission-mode <mode>` **[R]**. The pane footer showed "manual mode on" for `default` **[M]** |

The trust default changed: the 2026-09-16 audit recovered with `Enter` alone **[O]**
(private note "herdr control surface", section "Create"; not in the public tree). On 2.1.285, `Enter` alone selects "No, exit".

### omp

| Item | Result |
|---|---|
| Set the id at start | **no flag** **[R]** (`omp --help`: `--resume`, `--continue`, `--session-dir`, `--no-session`) |
| Set the path at start | `--resume=<path>.jsonl`: a value with `/` or `.jsonl` goes to `SessionManager.open(path)` (`src/main.ts` ~l.792) **[R]**. A missing or empty file "start[s] fresh but keep[s] the requested path and materialize[s] the header immediately" (`src/session/session-manager.ts`, `#setSessionFile`) **[R]** |
| Measured | `agent start … -- --approval-mode always-ask "--resume=…/hage-185-known-path.jsonl"`: 3.0 s, `idle`, `agent_session.value` = that path; the file existed at once (642 bytes), header `id: 01a12bfe-a3a0-…` **[M]** |
| Without `--resume` | `agent_session` (`kind: "path"`) is in the `agent start` result, but the file did not exist yet (the folder was empty) **[M]**. The id is the file name's suffix |
| Readiness | 3.0 s, `interactive_ready: true` **[M]** |
| First prompt | positional: it ran **[M]**. If the first turn stops at an approval dialog, `agent start` fails with `agent_not_ready` (10.1 s); the agent is alive and `blocked` **[M]** |
| Trust dialog | none in a new folder **[M]** |
| Mode at start | `--approval-mode always-ask\|write\|yolo` **[R]** **[M]** |
| Model | `--model haiku` failed in the TUI: "No API key found for anthropic" **[M]**; the default model worked |

Note: omp wrote `cwd: "/tmp/…"` in the header for a pane whose cwd was `/private/tmp/…`, and the
hage row took `/tmp/…` **[M]**. `docs/research/native-fork.md` already records this `/tmp` link.

### agy

| Item | Result |
|---|---|
| Set the id at start | **none**. `--conversation <id>` resumes **[R]** (`agy --help`). With a new UUID: no error, the process ran with that argv, and the first prompt made a different id (`e32b03a1-…`) **[M]** |
| Before the first prompt | `agent_session: null`; the process held only the `brain` and `presence` folders, no lock **[M]** |
| After the first prompt | `presence/<id>.lock` held; `agent_session` `{kind: "id", source: "herdr:antigravity_cli"}` **[M]** |
| First prompt | `-i "<prompt>"`: `agent start` returned in 3.5 s with the id, and the turn ran **[M]** |
| Trust dialog | in a new folder, even under `/private/tmp`: "Do you trust the contents of this project?" → `agent_not_ready` in 3.6 s. Default is "Yes, I trust this folder"; `Enter` accepts. A second start in that folder had no dialog **[M]** |
| Mode at start | `--mode accept-edits\|plan` **[R]**; footer `accept-edits` **[M]** |

### pi

| Item | Result |
|---|---|
| Set the id at start | `--session-id <id>`, "Use exact project session ID, creating it if missing" **[R]** |
| Measured | `agent start … -- --session-id 7d1e5a10-…-0000000000b1`: 3.1 s, `idle`, `interactive_ready: true`, `agent_session {kind: "path", value: …/2026-10-11T17-25-54-394Z_7d1e5a10-…-0000000000b1.jsonl}` **[M]** |
| Trust dialog | none **[M]** |
| hage row | adopted by the hage extension 4 s after the start, before any prompt **[M]** |

## 3. Which hage hooks fire, and how hage binds the row

| Agent | Hook | What it did for a pane agent |
|---|---|---|
| claude | `PermissionRequest` (+ observed `PreToolUse`, `PostToolUse`, …), `adapters/claude_hook.py` **[R]** | Bash `touch` in `default` mode: Herdr `blocked`; `hage pending` showed `execute touch probe185.txt, offers allow_once, reject_once`; Esc in the pane ended it in hage **[M]** |
| omp | the hage extension (`hage.ts`), `adapters/omp_hook.py` **[R]** | at `session_start` it holds a connection (`hold`) and the daemon adopts the row; with `always-ask`, the write dialog showed in `hage pending` as "answer it in the agent's own terminal" **[M]** |
| agy | `PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop` in `~/.gemini/config/hooks.json`, `adapters/agy_hook.py` **[R]** | a `run_command` showed agy's own dialog and nothing in `hage pending`, because `~/.hage/daemon-settings.json` has `askTools.agy: []` **[M]** |
| pi | the hage extension, `adapters/pi_hook.py` **[R]** | `hold` at `session_start`: the row exists 4 s after the start **[M]** |

How a pane's process is bound to a row today **[R]**:

- The sweep (`Daemon.sweep`, every `SWEEP_INTERVAL` = 60 s) runs `ps` and `lsof`, and each
  adapter's `recognize_process` gives the agent session id: claude from
  `~/.claude/sessions/<pid>.json`; omp from the transcript it holds open (or `--resume=<path>`);
  agy from the held `presence/<id>.lock` (or `--conversation`); pi from the extension only.
- `_adopt` calls `store.find_binding(agent_type, agent_session_id)`. **A row that already holds
  that id is reused, not adopted again** (`daemon.py`, `_adopt`). The pid goes into `live_pids`.
- A hook also binds: `_session_for_hook` finds or adopts the row, and a `hold` puts the pid into
  `held_pids` (`daemon.py`, `_hold`).
- The bridge joins a row to a pane per request on `herdr_join_field`: claude and agy on
  `agentSessionId`, omp on `transcript`, pi on none (`web/terminal.py`).

So hage can make the row first, with the agent session id that it chose, and the sweep or the
first hook binds the pane's pid to it **[I]**. All probe rows were `foreign`, with mode `-` and
`gate=unobserved` **[M]**.

## 4. Answer for hage

| Agent | Spawn into a pane with a known id now? | argv (after `herdr agent start <name> --kind <agent> --pane <id> --timeout <ms> --`) |
|---|---|---|
| claude | **yes**, id chosen | `--session-id <uuid> --permission-mode <mode> [--model <m>] ["<first prompt>"]` |
| pi | **yes**, id chosen (pi is greyed out in the spawn form) | `--session-id <uuid> ["<first prompt>"]` |
| omp | **yes for the path, the id 3 s later**: hage chooses the path; omp writes the header at start | `--approval-mode <mode> --resume=<sessions root>/<slug>/<name>.jsonl ["<first prompt>"]` |
| agy | **no, only after the first prompt**; with `-i` the id is in the `agent start` reply | `--mode <mode> -i "<first prompt>"` (no prompt → no id until the human types one) |

Gaps:

1. **Row origin.** There is no origin for "hage spawned it into a pane". `create_session` makes
   an ACP `created` row; the sweep makes a `foreign` row, and `session_capabilities("foreign")`
   is read-only (`adapters/claude.py`, `omp.py`) **[R]**. Lineage, task and the drive route need
   a new origin (or a flag) that the sweep keeps.
2. **The binding id for omp and agy is learned, not chosen.** For omp, store the chosen path and
   read the id from the header after `agent start` returns. For agy, require a first prompt
   (`-i`) or bind at the first `agent_session` report; until then the row has no id.
3. **Trust dialogs.** `agent_not_ready` is not a failure. claude needs `Down`, `Enter` (the
   default is "No, exit"); agy needs `Enter`. Herdr cannot read the dialog for hage; hage must
   read the pane (`pane read`) and match the text. Choosing for the human is a decision for
   #186.
4. **Mode.** The mode is on the argv, but the row keeps `-`. hage must write the mode it spawned
   with into the row.
5. **Ledger claim.** A session that hage spawns must be claimed (`ledger.claim`), else another
   hage home can adopt it as foreign (`_owned_elsewhere`) **[R]** **[I]**.
6. **agy gate on this machine.** `askTools.agy: []`, so no agy tool reaches hage. The gate works
   only with a non-empty list (`docs/research/agy-approvals.md`).
7. **pi pane join.** pi has `herdr_join_field = None`, but Herdr reports pi as `kind: "path"`, so
   `transcript` would join it **[M]** **[I]**.
8. **omp `/tmp` cwd.** omp writes `/tmp/…` for `/private/tmp/…`; compare cwds after
   `realpath`.

## 5. Left in place

The live hage daemon adopted the probe sessions as `foreign` rows (cwd under `…/scratchpad/hps/`
and `…/T/hage185-trust/claude`). They are not removed: removing them is a change to the daemon's
data. `hage forget` on those rows removes them.

## 6. Measured in the build (#187, 2026-10-12)

Through `hage web` against a test daemon (`HAGE_HOME=/tmp/h187`), herdr 0.9.3, claude 2.1.285:

- **`agent start` runs the kind's own executable.** The args after `--` must not start with the
  program: `-- claude --session-id …` ran `claude claude --session-id …`, and claude took
  `claude` as its prompt **[M]**. The bridge passes `argv[1:]`.
- **Herdr writes a refusal to stderr**, with exit 1 and nothing on stdout:
  `{"error":{"code":"agent_not_ready","message":"agent … is blocked during startup …"}}` **[M]**.
  The bridge reads stderr when stdout is empty; before that fix every refusal read as "herdr is
  not running".
- **A claude ACP fork resumes in a pane.** hage forked a pane session over ACP, stopped its own
  process, waited `resume_linger` (5 s), and the pane ran `claude --resume <fork id>`: the fork
  recalled the parent's reply, and the parent's file was not written **[M]**. The spawn took 9 s.
- **omp binds by agent and directory.** No id at start; the sweep found the omp process in the
  pane's folder and bound the waiting row **[M]**.
- **A first turn longer than `--timeout`** gives `{"code":"timeout","message":"timed out waiting
  for agent startup"}` while the agent works on **[M]**. Taken as a failed start, it removed the
  pane row, and the next sweep adopted the running claude as foreign, with no parent (seen on
  2026-10-12). The bridge now treats `timeout` like `agent_not_ready`, and the daemon sweeps
  before it removes a row on a failed start.
- **agy at its trust dialog**: `agent_not_ready`; Herdr's agent list shows the pane `blocked`. After
  Enter in the pane, the sweep bound the waiting row by agent and directory **[M]**.

# agy (Antigravity CLI): its column in the support matrix

> Research for ticket [#86](https://github.com/maxxhuang/hage/issues/86), part of map
> [#82](https://github.com/maxxhuang/hage/issues/82). Measured on this machine on
> 2026-10-04 against `agy 1.2.16`. The approval surface is out of scope: ticket
> [#73](https://github.com/maxxhuang/hage/issues/73) owns it.

Each fact has a tag:

- **[M]** measured here (the command is given).
- **[S]** read from source or from the binary (the file and line, or the string, is given).
- **[W]** a prior finding in a private note (agent session file formats), not in the public tree
  (agy 1.2.15). Not measured again.

hage code is cited at commit `d7d6876`.

## Summary

| Row | agy 1.2.16 |
|---|---|
| Version | `1.2.16` |
| Executable | native Go Mach-O arm64, `~/.local/bin/agy`; `argv[0]` is `agy` |
| Session location | `~/.gemini/antigravity-cli/`; key is `conversationId` (UUID) |
| Record schema | flat JSONL, `step_index` order; no `cwd` in any record |
| cwd source | `history.jsonl` `workspace` + `conversationId`, or the process cwd |
| Liveness | held FD on `presence/<id>.lock` (7 of 7 live PIDs); the transcript is never held |
| Reported title | model-generated, `/rename` can set it; not in JSONL, not in stream-json; storage not measured |
| Resume by id | `agy --conversation <id>` (works headless with `-p`) |
| Fork | `/fork` slash command only; no CLI flag |
| ACP | none |
| Other control surface | `--remote-control` daemon; `-p --input-format stream-json`; a local gRPC language server on random ports (not exercised) |
| Herdr `agent_session` | `{kind: "id", value: <conversationId>, source: "herdr:antigravity_cli"}`; no path |
| Icon | `https://antigravity.google/favicon.svg` |

## 1. Version

- **[M]** `timeout 20 agy --version` prints `1.2.16`.
- **[M]** The binary mtime is 2026-10-03 22:30. All 7 live agy processes started at
  22:30:08–22:30:10 (`ps -axo pid,ppid,lstart,command`). So they run 1.2.16 too.
- **[M]** `agy changelog` lists 1.2.15 at the top. It has no 1.2.16 entry.
- The wiki measured 1.2.15. Nothing below differs from it, except token fields (section 3).

## 2. Executable and argv shape

- **[M]** `which -a agy` gives `~/.local/bin/agy`. `file -L` gives
  `Mach-O 64-bit executable arm64`, 175,966,448 bytes. It is a native binary, not an
  interpreter script.
- **[S]** Go: the binary strings hold Go runtime messages and Go gRPC type names
  (`_LanguageServerService_ForkConversation_Handler`).
- **[M]** Live argv, from `ps`: `agy --conversation <uuid>`. So `argv[0]` is the bare
  name `agy`. `ProcessHandle.runs("agy")` matches it on the first token
  (`app/src/hage/adapters/base.py:40-55`).
- **[M]** A new interactive session has no id in argv. Only a resumed session has
  `--conversation <id>`. So argv alone does not name every live session.
- **[M]** Flags (`agy --help`): `--conversation <id>`, `-c/--continue`, `-p/--print`,
  `--output-format text|json|stream-json`, `--input-format text|stream-json`,
  `--mode accept-edits|plan`, `--sandbox`, `--dangerously-skip-permissions`,
  `--remote-control`, `--project`, `--new-project`, `--add-dir`, `--agent`, `--model`,
  `--effort`, `--log-file`, `--print-timeout`, `--json-schema`.

## 3. On-disk session location, record schema, identity

Location **[M]** (`ls`, `find`):

```
~/.gemini/antigravity-cli/
  brain/<conversationId>/.system_generated/logs/transcript.jsonl
  brain/<conversationId>/.system_generated/logs/transcript_full.jsonl
  brain/<conversationId>/.system_generated/logs/chunks/{transcript,transcript_full}/00000000.jsonl
  brain/<conversationId>/{.user_uploaded,scratch}/
  conversations/<conversationId>.db (+ -wal, -shm while a turn runs)
  presence/<conversationId>.lock          0 bytes
  history.jsonl                           global prompt log
  log/cli-<YYYYMMDD_HHMMSS>.log
```

- **[M]** 111 `brain/` dirs, 111 `conversations/*.db`, 109 `presence/*.lock`.
- **[M]** Identity is the `conversationId`, a UUID. It names the `brain/` dir, the `.db`
  and the `.lock`. agy chooses it. A new `-p` run printed it first, in the stream-json
  `init` event: `{"event":"init","conversation_id":"9b94e514-…","init":{"cwd":…}}`.

Record schema **[M]** (a Python key census of
`brain/d861945f-…/…/transcript.jsonl`, 48 records, and of the probe conversation):

- Each line is a flat object. Keys: `step_index`, `source`, `type`, `status`,
  `created_at`, plus `content`, `thinking`, `tool_calls`, `truncated_fields` when present.
- `type` was `USER_INPUT | PLANNER_RESPONSE | GENERIC`. `source` was
  `USER_EXPLICIT | MODEL`. `status` was always `DONE`. (The wiki also saw `CHECKPOINT`
  and `SYSTEM`. **[W]**)
- `step_index` is monotonic. A resumed turn continues it: the probe's second turn
  started at `step_index` 2.
- **New in 1.2.16 [M]:** `PLANNER_RESPONSE` records carry `input_tokens`,
  `output_tokens` and `cache_read_tokens`, in both `transcript.jsonl` and
  `transcript_full.jsonl`. The wiki (1.2.15) said "no tokens in transcript".
- **[M]** No record has a `cwd`. `grep -c scratch-agy` on the probe transcript, which ran
  in a dir named `scratch-agy`, gives 0. So the adapter cannot take `cwd` from the
  transcript head, as `Discovered` expects (`app/src/hage/adapters/base.py:58-63`).

Where `cwd` is **[M]**:

- `history.jsonl`: 652 lines. 520 carry `conversationId` with `workspace`. They map
  104 of 112 conversations, and all 7 live ones. Key sets:
  `{display, timestamp, workspace}`, `+conversationId`, `+type` (`slash_command`).
- `-p` runs do not write `history.jsonl`: the probe conversation is not in it. That
  explains most of the 8 unmapped conversations (inferred).
- For a live process, `lsof -a -p <pid> -d cwd` gives the cwd. It matched the Herdr
  pane cwd for PIDs 56056 and 56514.
- The SQLite `.db` may hold it. I did not read it: the tool policy denied reading the
  conversation database. The wiki lists its tables
  (`trajectory_meta`, `steps`, …; the `steps` payloads are protobuf) **[W]**.

## 4. Liveness: does a live process hold its transcript open?

**No. It holds `presence/<id>.lock`.**

Idle sessions **[M]**. For each of the 7 live PIDs:
`timeout 20 lsof -p <pid> | grep -E 'presence|conversations/|brain/|transcript|\.db'`.

| PID | conversation | lock FD | transcript held? | `.db` held? |
|---|---|---|---|---|
| 56056 | c77b27b5 | 320u | no | no |
| 56079 | 14555b2e | 320u | no | no |
| 56142 | 8e16e7f7 | 320u | no | no |
| 56207 | d861945f | 339u | no | no |
| 56514 | dfc481b5 | 316u | no | no |
| 56689 | 0d5f76aa | 324u | no | no |
| 56693 | d062e2b7 | 322u | no | no |

Each also holds its `brain/<id>/` directories open (`r`), and the shared
`conversation_summaries.db` and `history.jsonl`.

During a turn **[M]**. A probe sampled `lsof` once a second on a `-p` run
(`scratchpad/probe1.sh`, below). At t=2–3 s the process held
`presence/<id>.lock` (fd 100u) and `conversations/<id>.db`, `-wal`, `-shm`
(fd 81u, 82u, 84u). It never held `transcript.jsonl`. agy opens, appends and closes it.

Lock file existence is not liveness **[M]**. 109 lock files exist and 7 are held. The
probe's lock file stayed on disk after the process exited.

What this means for hage **[S]**:

- `discovery.sweep` runs `lsof -c bun -c node -c claude` (`app/src/hage/discovery.py:28`).
  `agy` is not in the list.
- It keeps only names that end in `.jsonl` (`discovery.py:25`, `:75`). The agy signal
  ends in `.lock`.
- It asks only for FDs 0–99 (`discovery.py:61`, `-d 0-99`). The idle agy lock FDs were
  316–339. So the lock is out of range even with `agy` added.
- So the agy adapter needs all three changed, or its own liveness check:
  `lsof -c agy` without `-d 0-99`, matched on `presence/*.lock`. Another way: the argv
  `--conversation <id>` with `kill -0`, but it misses new sessions (section 2).

## 5. Reported title

- **[S]** agy makes a title with a model. Binary strings: `You are a conversation title
  generator`, `Respond with ONLY a short conversation title (3-5 words, title-cased, no
  prefix)`, `failed to set conversation title: %w`.
- **[S]** The slash command list has `Rename the current conversation` and
  `/remote-control [on|off]`.
- **[M]** The title is not in `transcript*.jsonl`, not in `history.jsonl` (key census
  above), and not in `-p --output-format stream-json`. The events are only `init`,
  `step_update` and `result`.
- **[M]** Herdr reports no title for agy panes. `herdr pane list` keys are `agent`,
  `agent_session`, `agent_status`, `cwd`, `focused`, `foreground_cwd`, `pane_id`,
  `revision`, `scroll`, `tab_id`, `terminal_id`, `workspace_id`.
- Not measured: where the title is stored. It is likely the SQLite `.db` or
  `jetbox_summaries_proto.pb`. Neither was read (tool policy). The wiki says
  `conversation_summaries.db` has a `title` column, but the CLI does not fill it **[W]**.
- So for now, hage must make its own title from the transcript (as for `pi`).

## 6. Resume by id, and fork

- **[M]** Resume by id works headless:
  `timeout 20 agy -p '…' --conversation 9b94e514-… --mode plan --sandbox --output-format stream-json`.
  The `init` event had the same `conversation_id`. `step_index` went on from 2. The
  result had `num_turns: 2`.
- **[M]** Live interactive sessions use the same flag (`ps`: `agy --conversation <uuid>`).
- So `RESUME["agy"]` in `app/src/hage/web/terminal.py:23` can be
  `["agy", "--conversation", agentSessionId]`. It takes the id, not a path.
- **[M]** `-c/--continue` resumes the most recent conversation. It does not take an id.
- **[M]** No fork flag in `agy --help`.
- **[S]** Fork exists in the TUI only: string `Use /fork to branch the conversation from an
  earlier point.` and `cannot fork into a shared workspace`. The internal gRPC service has
  `ForkConversation`.
- Not measured: whether `/fork` gives a new `conversationId` (it needs the TUI).

## 7. ACP or another control surface

- **[M]** No ACP. `agy --help` has no ACP flag or subcommand.
- **[S]** The binary has no `agent-client-protocol` string. The only `acp` strings are
  `acpVersion` on `GoogleHomeClientInfo`, which is not ACP.
- **[M]** `agy remote-control start|status|stop` runs a background daemon.
  `status` gave `Daemon status: not running`. `--remote-control` on a session opens a
  remote connection at start-up.
- **[S]** Remote control goes out through Google relays (`[remote-control-v2] … TURN
  server`). So it is probably not a local socket hage can drive (inferred). Not exercised.
- **[M]** Headless turns: `-p --output-format stream-json` streams `step_update`
  events with `conversation_id`, `step_index`, `state` and `usage`.
  `--input-format stream-json` reads one NDJSON prompt per line from stdin and runs a turn
  for each (from `--help`; not exercised). This is a one-process-per-session control
  path, like `claude -p`, not a server.
- **[M]** Each live agy listens on two random localhost ports
  (`lsof -a -p 56056 -i -P`: 53672, 53675). The log calls it a language server:
  `Language server listening on random port at … for HTTPS (gRPC)` and `… for HTTP`
  (`log/cli-20261003_223008.log:4-5`). A plain GET gave 404 or 400. It is internal and
  undocumented. No RPC was called.
- **[S]** A string hints that more than one client can drive one session:
  `Tool confirmation at step %d was resolved by another client`. That is approval work,
  so it is for #73.
- Hooks (`~/.gemini/config/hooks.json`) exist. The event set and the approval pairing
  are #73's scope.

Conclusion: hage cannot drive an existing agy session. An agy session is **foreign and
read-only**, the same as a foreign `claude` session. hage could only start its own agy
session as a `-p --input-format stream-json` subprocess. That is a new kind of adapter
path, not ACP.

## 8. What Herdr's `agent_session.value` holds for an agy pane

- **[M]** Herdr 0.9.3, `timeout 20 herdr agent list`. All 7 agy panes have
  `{"agent":"agy","kind":"id","source":"herdr:antigravity_cli","value":"<conversationId>"}`.
  Each value equals the `--conversation` argv of the PID in that pane, and its
  `presence/<id>.lock`.
- **[S]** The value comes from Herdr's hook
  `~/.gemini/config/hooks/herdr-agent-state.sh` (integration `antigravity_cli`,
  version 3), registered under `PreInvocation` in `~/.gemini/config/hooks.json`.
  Line 45 reads `conversationId` from the hook payload. Line 64 sends
  `pane.report_agent_session`. Lines 58-60 add `agent_session_path` when the payload has
  `transcriptPath`.
- **[M]** No pane showed a path. `agent_session` had only `agent`, `kind`, `source` and
  `value`.
- **[S]** The hook is session-only. Herdr's `agent_status` for agy comes from screen
  detection (`herdr-agent-state.sh:8-9`).
- Inferred, not measured: if `PreInvocation` fires only at a prompt, a new agy pane has
  no `agent_session` until its first prompt. All 7 measured panes had one.
- So `JOIN["agy"]` in `app/src/hage/web/terminal.py:31` is `"agentSessionId"`, the
  same as `claude`.

## 9. Official icon source

- **[M]** `curl -sL --compressed https://antigravity.google/` gives HTTP 200. Its
  `<link rel="icon">` tags: `/favicon.svg` (`image/svg+xml`, `sizes="any"`),
  `/favicon.ico` (48x48), `/assets/image/antigravity-logo.png` (276x276),
  `/apple-touch-icon.png` (180x180).
- **[M]** `https://antigravity.google/favicon.svg`: HTTP 200, `image/svg+xml`,
  1,661 bytes, sha256 `de7911c3d206a3d2fe3d5b4e76e84b185c581d7a259406f64db247b5b824f02e`.
  It has no `<script>`, no `href` and no external `url(`. It has an inline `<style>`
  with a `prefers-color-scheme: dark` rule for the background circle.
- Not committed here. The build ticket puts it at
  `app/src/hage/web/static/agents/agy.svg`.
- **[S]** `fleet.js` already has agy entries: `GLYPH` `◆` and `BRAND` `#8A94A0`
  (`app/src/hage/web/static/fleet.js:14-15`).

## Probe and safety

- Every command ran under `timeout 20` (or `timeout 10`/`5`).
- Two model turns ran, both `-p --mode plan --sandbox`, in
  `scratch-agy/` under the worktree, with the prompt "Reply with the single word OK. Do
  not call any tools." The result shows no tool calls. The probe conversation is
  `9b94e514-6974-42aa-bbe7-e35fcbf26b4e`.
- No TUI was opened. No RPC was sent to the language server. The conversation SQLite
  was not read.

The `lsof` probe script, in short:

```sh
cd scratch-agy
timeout 20 agy -p 'Reply with the single word OK. Do not call any tools.' \
  --mode plan --sandbox --output-format stream-json > run1.jsonl &
P=$(pgrep -P $! | head -1)
for i in $(seq 1 18); do
  kill -0 "$P" || break
  lsof -p "$P" | grep -E 'presence/|conversations/[^ ]+\.db|transcript|\.jsonl'
  sleep 1
done
```

## Open

- Where the title is stored, and whether hage may read it.
- Whether `/fork` makes a new `conversationId`.
- Whether `-p --input-format stream-json` is good enough for hage to create agy sessions.

## 10. What the normalizer needs (added by ticket #87)

Measured on this machine on 2026-10-07 against `agy 1.2.17`, while building the adapter
([#87](https://github.com/maxxhuang/hage/issues/87)). All **[M]**.

- **Tool calls have no id.** A `PLANNER_RESPONSE` record holds `tool_calls: [{name, args}]`.
  Each result is a later `GENERIC` record. Call `i` of planner step `s` gets its result at step
  `s + 1 + i`: true for 10,188 of 10,195 calls in the 60 newest transcripts. The 7 others have
  no result record at all. The adapter uses the result's step index as the call id.
- **`GENERIC` status**: `DONE`, `ERROR`, `INVALID`, or `RUNNING`. `RUNNING` (1,877 records, all
  `run_command` or `schedule`) says "Tool is running as a background task"; the step never gets a
  second record. So the turn goes on without the tool.
- **Write order.** A `-p` run of `sleep 8` wrote the planner record (with the call) at about
  t = 3 s and the result at about t = 9 s. So a call is on disk before it runs, and an unmatched
  call means "running now".
- **Timestamp**: `created_at`, ISO with `Z`, second resolution. There is no `timestamp` key.
- **User text**: `USER_INPUT` `content` is `<USER_REQUEST>…</USER_REQUEST>`, then
  `<ADDITIONAL_METADATA>` and sometimes `<USER_SETTINGS_CHANGE>`. The user's words are inside
  `USER_REQUEST`.
- **Arguments**: each `args` value is JSON text (`"CommandLine": "\"sleep 8\""`). Every call has
  `toolAction` and `toolSummary`, short phrases the model writes. Other keys: `CommandLine`,
  `Cwd`, `AbsolutePath`, `TargetFile`, `Query`, …
- **Other record types**: `SYSTEM_MESSAGE`, `CHECKPOINT`, `ERROR_MESSAGE` (source `SYSTEM`).
- **cwd of a `-p` run**: `-p` runs write nothing to `history.jsonl` (the probe conversation
  `cbc6602c-…` has 0 lines), so no file the adapter reads has its cwd. The cwd is in
  `conversation_summaries.db`, which ticket #97 of map #95 measured; reading it is that map's work.
- **Other `.jsonl` files** beside the transcript: `transcript_full.jsonl`, `chunks/…`, and
  whatever the agent writes into `brain/<id>/scratch/`.

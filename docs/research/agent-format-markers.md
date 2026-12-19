# One cheap format marker for each undocumented agent file that hage reads

> Research for ticket [#927](https://github.com/maxxhuang/hage/issues/927), part of map
> [#154](https://github.com/maxxhuang/hage/issues/154). #154 decided: each reader of an
> undocumented agent file checks one cheap marker. On a mismatch hage reads what it can, uses a
> fallback where one exists, and `hage doctor` warns with the agent, the marker found and the
> tested one. This note names that marker for each file.

Measured on 2026-12-19 against main `ae7330b`, on these installed versions: claude 2.1.311 (and
claude-agent-acp 0.89.1, which bundles Claude Code 2.1.293), omp 18.22.2, pi 1.1.0 (pi-acp
0.0.34), agy 1.6.0 and 1.6.1, codex-cli 0.172.0, cursor-agent 2026.12.04-3564be9 and
2026.12.15-99da7c2.

Each fact has a tag:

- **[M]** measured here.
- **[S]** read from the agent's source, bundle or binary.
- **[I]** inferred. Not measured.

## Coverage

- Tested: one synthetic session for each agent, with the prompt "Reply with the word OK.". omp
  also ran one subagent and one named background process. cursor also ran one ACP session.
- Tested: the marker fields of the session files already on one machine. Only marker values, key
  names and counts were read. No conversation text was read into this note.
- Not tested: a session file in an older format (none is left on disk for omp, pi or codex,
  because these agents rewrite old files, see "What a marker can show"). A claude durable cron
  file (`claude -p` writes none). An agy `task.md` (no run wrote one). A cursor subagent or
  terminal file (history and source only). hage's behaviour on a changed marker is read from
  hage's source, not run.
- Scratch homes: codex ran in a scratch `CODEX_HOME`, omp and pi in a scratch `HOME`, and agy in a
  scratch `HOME`. claude and cursor keep their sign-in outside the config folder (claude: a
  scratch `CLAUDE_CONFIG_DIR` and a scratch `HOME` both gave "Not logged in"; cursor: the macOS
  Keychain). So claude ran in a scratch cwd with `--setting-sources project --strict-mcp-config`,
  and its transcript files were deleted after the read. cursor ran with scratch
  `CURSOR_CONFIG_DIR` and `CURSOR_DATA_DIR` and the real `HOME`.

## Markers

One row for each agent file that hage reads and the agent does not document. "Check" says if the
file needs a new marker check. The files that an agent documents are listed after the table.

| Agent | File | Marker | Tested value | Agent version | Date | Read cost | Fallback today | Check |
|---|---|---|---|---|---|---|---|---|
| claude | Transcript `~/.claude/projects/<slug>/<id>.jsonl` | `version` of the newest record that has one (the Claude Code release that wrote it) | `2.1.311` (CLI); `2.1.293` (claude-agent-acp 0.89.1) | 2.1.311; ACP 0.89.1 | 2026-12-19 | None extra: the head read of `claude_identity` and the tail read of `claude_branch` | None. A missing field gives `None`, and a view is empty with no warning | Yes: a tested range for each writer |
| claude | Subagent transcript `<id>/subagents/agent-<a>.jsonl` | `version` on record 0 | as the transcript | as above | 2026-12-19 | First line | None, as the transcript | In the transcript check |
| claude | Subagent meta `<id>/subagents/agent-<a>.meta.json` | None found. Proxy: `version` of the sibling `.jsonl` | the six keys hage reads are in every file | 2.1.293, 2.1.311 | 2026-12-19 | One line of the sibling | `{}`; fields `None`; the main transcript's "launched" text | No |
| claude | Heartbeat `~/.claude/sessions/<pid>.json` | `version` and `peerProtocol` | `2.1.311` / `2.1.293`; `1` | as above | 2026-12-19 | One field of a file hage parses | Channel: range 2.1.285 to 2.1.316 (`channel.py`), doctor `claude-channel`. Discovery: none | No: the channel check stays |
| claude | Durable crons `<cwd>/.claude/scheduled_tasks.json` | None found. Proxy: the session's `version` | not measured (no file) | 2.1.311 (source) | 2026-12-19 | n/a | `[]`; a task with no `id` is skipped | No |
| claude | Cron lock `<cwd>/.claude/scheduled_tasks.lock` | None found | keys `acquiredAt`, `pid`, `procStart`, `sessionId` | not known | 2026-12-19 | n/a | `createdBySessionId` of each task decides | No |
| claude | `~/.claude/remote-settings.json` | None found. The content is the documented settings schema | `permissions` present | not known | 2026-12-19 | n/a | `{}` | No |
| omp | Session `~/.omp/agent/sessions/<slug>/<ts>_<id>.jsonl` | `version` of the `type: session` header, line 2 (line 1 is a 256-byte title slot) | `3` | 18.22.2 | 2026-12-19 | None extra: `omp_identity` reads the first 8 lines | No header: no discovery, no warning. Any `version` is read as 3 | Yes |
| omp | Subagent `<stem>/<id>.jsonl` (and deeper) | the same header `version`, line 2 | `3` | 18.22.2 | 2026-12-19 | One 8-line head read for each file | None | In the omp check |
| omp | Daemon record `~/.omp/run/daemons/…/<name>/meta.json` | No version field. Shape: `daemon.state` is one of 7 states | `exited` seen; 7 states in source | 18.22.2 | 2026-12-19 | One small JSON, parsed already | No `daemon`: the session file's snapshot. Unknown state: done or stopped by exit code | Yes, low priority |
| omp | `bash` job log `<stem>/<n>.bash*.log` | None: hage takes only the path | n/a | 18.22.2 | 2026-12-19 | Glob | No output link | No |
| pi | Session `~/.pi/agent/sessions/<slug>/<ts>_<id>.jsonl` | `version` of the `type: session` header, line 1 | `3` | 1.1.0 | 2026-12-19 | None extra (`omp_identity`) | As omp | Yes, with omp |
| agy | Transcript `brain/<id>/.system_generated/logs/transcript.jsonl` | No version field. Shape: the first record has `step_index`, `type`, `source`, `status`, `created_at` | all five keys | 1.6.0, 1.6.1 | 2026-12-19 | First line | None. Unknown records give no update | Yes |
| agy | `conversation_summaries.db` | `PRAGMA user_version` | `3` | 1.6.0, 1.6.1 | 2026-12-19 | One pragma on the open connection | Column check (`conversation_id`, `title`, `workspace_uris`) turns titles off with one log line; doctor `agy-summaries-db` | Yes: add `user_version` to the doctor line |
| agy | `history.jsonl` | No version field. Keys `conversationId`, `workspace` | present | real home | 2026-12-19 | Read already | The live process cwd comes first; without it and without a line here, the summaries `workspace_uris` | No |
| agy | `brain/<id>/.system_generated/subagents/<child>.json` | Key `subagentDescriptor` | present in 21 of 21 | real home | 2026-12-19 | Read already | The summaries db (`children`) | No |
| agy | `brain/<id>/.system_generated/messages/*.json` | Keys `sender`, `timestamp` | 2,577 of 2,824 (the other 247 are maps keyed by id, which hage skips) | real home | 2026-12-19 | Read already | None: a job with no end stays `running` | No |
| agy | `brain/<id>/task.md` | None found (Markdown) | no file seen | 1.6.0 | 2026-12-19 | n/a | No plan | No |
| agy | Debug log `log/cli-<stamp>.log` | Line `Language server version: <v>` in the first 20 lines (the agy release, not a format) | `1.6.0`, `1.6.1` | 1.6.0, 1.6.1 | 2026-12-19 | 20 lines once for each process | None | No: the tested-with check (#925, #926) covers the version |
| agy | `presence/<id>.lock` | None: hage reads only the name | 0 bytes | 1.6.0, 1.6.1 | 2026-12-19 | Name only | `--conversation <id>` on argv | No |
| agy | `conversations/<id>.db` | `PRAGMA user_version` (hage checks only that the file exists) | `1` | 1.6.0, 1.6.1 | 2026-12-19 | Not needed | `brain/<id>` exists | No |
| agy | `admin_settings.json` (`/Library/Application Support/Antigravity/`, `/etc/antigravity/`) | None found | no file on the machine | not measured | 2026-12-19 | n/a | Policy `unknown` | No |
| codex | Rollout `sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl` | `session_meta.payload.history_mode`, first record. Quote `cli_version` in the warning | `paginated` | 0.172.0 | 2026-12-19 | First line (14 to 52 KB), 0.5 ms | None. A first record that is not `session_meta` drops the file from discovery with no warning | Yes |
| codex | `session_index.jsonl` | No version field. Keys of the last line | `id`, `thread_name`, `updated_at` | 0.172.0 | 2026-12-19 | Last line | Doctor `codex-session-index` checks only that the file exists. Titles come from the state db | Yes, in the codex check |
| codex | `state_5.sqlite` | The column check that doctor `codex-state-db` has: `threads` has `id` and `name`. Quote `_sqlx_migrations` max version | columns present; migration 64 | 0.172.0 | 2026-12-19 | One pragma, 0.4 ms | `codex-state-db` broken; titles from the index | Wording only: add the migration number and name a `state_<n>.sqlite` with another `n` |
| codex | `config.toml` hook trust (`hooks.state."<key>".trusted_hash`) | codex's own `trustStatus` for hage's entries, from app-server `hooks/list` | `trusted`; `currentHash` equals hage's `trust_hash` | 0.172.0 | 2026-12-19 | One app-server start, 0.08 s | hage compares with a hash it computes itself. If codex changes the formula, hage says `trusted` and codex skips the hook | Yes, in the codex check |
| codex | `thread-writer-locks/<id>.lock`, `app-server-control/app-server-control.sock` | None: hage reads only the path | n/a | 0.172.0 | 2026-12-19 | n/a | argv; the process list | No |
| cursor | Chat store `<config>/chats/<md5(cwd)>/<id>/store.db` | `PRAGMA user_version` | `1` | 2026.12.04, 2026.12.15 | 2026-12-19 | One pragma, 0.2 ms | The strict parse raises `StoreFormatError`; hage reads the transcript (fidelity `reduced`) and warns once; doctor `cursor-store` on the newest CLI store | Yes: name the found and tested value |
| cursor | ACP store `<hage home>/cursor/config/acp-sessions/<id>/store.db`, subagent stores | `PRAGMA user_version` | `1` | 2026.12.04 | 2026-12-19 | One pragma | As the chat store, but doctor does not examine these | Yes, in the cursor check |
| cursor | `<config>/chats/<md5(cwd)>/<id>/meta.json` | `schemaVersion` | `1` | 2026.12.04, 2026.12.15 | 2026-12-19 | Read already | A file that does not parse is skipped: no cwd, no title, no warning | Yes, in the cursor check |
| cursor | Transcript `<data>/projects/<slug>/agent-transcripts/<id>/<id>.jsonl`, and the subagent transcripts `<id>/subagents/*.jsonl` (read for the session's last activity; 15 of 15 real ones start `{message, role}`) | No version field. Shape: the first record is `{message, role}` (or `{type, status[, error]}` for `turn_ended`) | `{message, role}` | 2026.12.04, 2026.12.15 | 2026-12-19 | First line | None. It is the store's fallback | Yes, in the cursor check |
| cursor | `<data>/projects/<slug>/terminals/<shell-id>.txt` | None found (a `---` header and footer, no version) | 7 header keys | history only | 2026-12-19 | n/a | No footer: `running` | No |

Documented by the agent, so not in the table: claude `settings*.json` and hook payloads; pi
`settings.json` (`docs/settings.md`; pi also documents its session format in
`docs/session-format.md`, but hage reads it with omp's reader, so it shares omp's check); agy
`settings.json` and `~/.gemini/config/hooks.json`; codex `config.toml` keys other than the hook
trust state; cursor `~/.cursor/hooks.json`. hage does not read pi-acp's `session-map.json`
(its `version` is `1`) or codex's `history.jsonl`, `thread_history_1.sqlite` and `logs_2.sqlite`.

## What a marker can show

- **A release is not a format.** The claude `version`, the codex `cli_version` and the agy
  debug-log line name the release that wrote the file. A release often keeps the format. A check
  on one value warns at every release. claude needs a tested range, one for each writer: on one
  machine the CLI on `PATH` wrote 2.1.311 and claude-agent-acp's bundled Claude Code wrote 2.1.293
  [M].
- **A format version is better where one exists.** omp and pi write `CURRENT_SESSION_VERSION`
  (3) [S]. Version 2 (0.31.0) made the entries a tree with `id` and `parentId`. Version 3 (0.35.0)
  renamed the `hookMessage` role to `custom` [S]. Additive changes (new record types, the omp
  title slot) kept 3. So 3 shows the tree and the roles, not that every record type is known.
  codex's `history_mode` (`legacy`, `paginated`) is codex's own format switch [S]. cursor's
  `user_version` and `schemaVersion` are written by cursor-agent on each open or save [S].
- **Agents rewrite old files.** omp and pi migrate an old session when they load it and write it
  again [S]. codex 0.172.0 rewrites legacy rollouts to `paginated` at start and keeps the old
  `cli_version` and the mtime [S][M]. So an old `cli_version` does not mean an old format, and a
  file that the agent never opened again can still be old.
- **A marker does not replace a read guard.** agy kept `user_version` 3 while its summaries table
  changed from the `ALTER TABLE` form (1.2.17) to a rebuilt form (1.6.0), with the same 21
  columns [M]. cursor's `user_version` does not cover the protobuf field numbers that hage reads
  [S][I]. Keep the existing column check (agy, codex) and the strict parse (cursor). The marker
  gives the doctor line its "found" and "tested" values.
- **Not every record has the marker.** claude writes no `version` on `queue-operation`,
  `ai-title`, `last-prompt` and 12 other record types [M]. The first record with it is at index 0
  to 8 in the main transcript. A check must skip records without it.

## Notes

- [M] omp also writes `<stem>/changes.jsonl` (its commit journal, no session header) in the
  folder of the subagent files. `omp/subagents.py:transcripts` takes every `*.jsonl` below the
  stem. Today that only moves the session's "last wrote" time, which is still the session's
  activity. A header check on these files must skip it, or it warns falsely.
- [M] A cursor store can hold its `user_version` only in the WAL. Of 27 real stores (copies of
  `store.db` and `store.db-wal`), 3 gave `0` from the main file alone (`immutable=1`) and `1` with
  the WAL. hage opens stores with `mode=ro`, which reads the WAL. A marker check must open the
  file the same way, or it warns falsely on a new or busy store.
- [M] One real omp file of 413 has no session header. hage skips it with no warning. The omp
  check should count a file with no header as "no marker", not skip it.
- [M] agy 1.6.0 in `--mode plan` wrote `implementation_plan.md`, not `task.md`. No real
  conversation has a `task.md`. That is a coverage question for the agy plan reader, not a marker.
- [S] codex: the `_5` in `state_5.sqlite` is codex's file version. If codex moves to
  `state_6.sqlite`, doctor says `missing`, not "found 6, tested 5".
- [S] codex: the source at `rust-v0.164.0` has 61 state migrations, and 62 comes in 0.165.0. The
  `titles.py` docstring says "migration 62 on 0.164.0". It may describe a database that a newer
  shared daemon migrated, so it is not changed here.
- [M] codex hook trust on 0.172.0: `hooks/list` gave the same `currentHash` values that
  `test_the_trust_hash_is_codex_s_own` pins from 0.164.0.

## How to measure without side effects

A scratch home has none of the user's update settings. Two probes for this note started an
agent's auto-updater, and the updater replaced the shared binary: agy 1.6.0 to 1.6.1, and
cursor-agent 2026.12.04-3564be9 to 2026.12.15-99da7c2 [M]. Turn the updater off in every
scratch run:

- claude: `DISABLE_AUTOUPDATER=1`.
- codex: `check_for_update_on_startup = false` in the scratch `config.toml`, and
  `[features] daemon_auto_start = false` so that the shared daemon is not used.
- cursor-agent: `--disable-auto-update` (a hidden flag).
- agy: no flag was found. Run it with the real `HOME`, or expect an update.

## Follow-up

One build ticket for each agent that needs a check, as children of #154:

- **claude**: a `version` range for each writer (`cli`/`sdk-cli` and `sdk-ts`) on the newest
  transcript record, and a doctor warning. Share the range with the tested-with version (#925).
- **omp and pi**: one change in `adapters/pi_family.py`. `omp_identity` returns the header
  `version`; a value other than 3, or no header, gives a doctor warning for that agent. omp also
  checks `daemon.state` in `meta.json`.
- **agy**: `agy-summaries-db` reads `user_version` and warns when it is not 3; the transcript
  reader checks the first record's five keys.
- **codex**: a doctor check on the newest rollout's `history_mode`; the last-line keys of
  `session_index.jsonl`; `codex-hook` reads `trustStatus` from `hooks/list`; the found and tested
  migration in `codex-state-db`.
- **cursor**: `cursor-store` names `user_version` found and tested and also examines the newest
  ACP store; `chat_meta` checks `schemaVersion`; the transcript's first-record shape.

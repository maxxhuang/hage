# Agent CLI

The parts of the `hage` CLI that an agent session uses (#581). `hage whoami` names the session that
runs the command, its task and its access levels. `hage read` keeps a cursor for each agent reader
and target, so an agent gets only new output, and stops an agent's read at a 16 KiB budget with a
"more remains" line on stdout. `--json` is on `ls`, `show`, `task ls`, `task show`, `pending`,
`subagents`, `skills`, `plan`, `whoami`, `models`, `inventory` and `extensions`.

## Sub-features

- `agent-cli-whoami`: with no agent session variable, `hage whoami --json` exits 1 with `known: false` and the fix.
- `agent-cli-whoami-agent`: as a session, `hage whoami --json` gives its id, name, task and `access`.
- `agent-cli-read-1`, `agent-cli-read-2-nothing-new`, `agent-cli-read-3-only-new`: two reads by the
  same agent session get only the output that is new since its own last read.
- `agent-cli-read-budget`: `--budget` stops the read; the last stdout line says how to get the rest.
- `agent-cli-read-human-shared`: the human's read uses the shared cursor, which the agent reads did not move.
- `agent-cli-read-peek`: `hage read <s> --peek` reads and does not move the reader's own cursor.

## How to get to it (user POV)

- CLI only: `hage whoami`, `hage read <s>` and the `--json` flags, run from inside an agent session.

## Driving it with vh

Preconditions: the baseline in `README.md`.

- Make the reader: `"$VH" hage new --agent codex --cwd "$HV_ROOT/work" --name reader`, and note its
  `agentSessionId`.
- Make the target with a transcript: the fake codex rollout has no messages, so use fake agy:
  `"$VH" hage new --agent agy --cwd "$HV_ROOT/work" --name watched-agy`, then
  `"$VH" hage prompt watched-agy schedule --watch` (its `schedule` writes the transcript).
- Record `agent-cli-whoami` with no `CODEX_THREAD_ID` line in `$HV_ROOT/extra.env`.
- Act as the reader: put `CODEX_THREAD_ID=<reader agentSessionId>` in `$HV_ROOT/extra.env`. Record
  `whoami --json`, then `read watched-agy` twice (the second shows only the staleness line).
- Remove the reader's line, `"$VH" hage prompt watched-agy schedule --watch` again, put the line back,
  and record a third read: one `schedule` turn, not two.
- Record `read watched-agy --rewind --budget 300` as the reader: the status line says `bytes` or
  `journal seq`, then `TRUNCATED at the read budget`, and the last line is `[more remains: …]`. Then
  record a read with the reader's line removed.
- `--peek`: as the human, `"$VH" hage prompt watched-agy schedule --watch` once more; then as the
  reader record `read watched-agy --peek` and a plain `read watched-agy`. Both show the new
  `schedule` turn: a peek does not move the reader's cursor.

## Gotchas

- The fake codex writes a rollout on the first turn, so `hage read` on it exits 0, but the body has
  no messages. Use fake agy's `schedule` to get messages to read.
- An `echo:` prompt to fake agy writes no transcript record; only `schedule`, `cron`, `own-cron` and a
  `manage_task … TaskId "<id>"` kill do.
- Make and prompt sessions with no `CODEX_THREAD_ID` line in `extra.env`: those are the human's
  commands. Remove only that line; `extra.env` also holds the `vh up --env` values.
- Until hage finds the transcript, a read comes from the journal: the status line says
  `journal seq` and not `bytes`. hage looks for a missing transcript again at most every 5 s
  (`READ_PATH_MISS_SECONDS`), so reads after the first `schedule` turn can be journal reads. The
  budget applies to journal reads and to store reads.
- When `ps` does not answer twice, a command that needs to know its caller fails with
  `ps did not answer, so hage cannot tell who is calling: try again`. Run the command again.

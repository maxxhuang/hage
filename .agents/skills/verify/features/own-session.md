# Own session

An agent sets its own session's description or name with no session id (#583). `hage describe "…"`
and `hage name --self …` find the session whose agent runs the command: from the first agent
process above it; `HAGE_SESSION_ID` (which hage puts in the agent's process, with `HAGE_HOME`)
picks one only when that process runs more than one session. Two sessions in one folder each
change only their own row. A command means the same in a human's shell and in an agent's shell.

## Sub-features

- `own-describe`: in the agent's shell, `hage describe "<text>"` sets that session's
  description.
- `own-describe-walk`: with no `HAGE_SESSION_ID`, the parent processes find the session.
- `own-describe-inherited`: a `HAGE_SESSION_ID` of another session does not win over the
  agent process above the command.
- `own-describe-agent-var`: the agent's own session variable (`CODEX_THREAD_ID`,
  `CLAUDE_CODE_SESSION_ID`, `CURSOR_CONVERSATION_ID`, `PI_SESSION_ID`, `OPENCODE_SESSION_ID`)
  picks among a shared process's sessions. It is the only way when no known agent process is
  above the command: `HAGE_SESSION_ID` alone never names a session there.
- `own-name`: `hage name --self <name>` in the agent's shell names that session; `hage name`
  prints it.
- `own-read`: in the agent's shell, `hage describe` (no text) prints the session's own
  description (`<id> has no description` when it has none), and `hage describe --clear` takes it
  away.
- `own-ps-failed`: when `ps` does not answer twice, `hage describe` and `hage name` fail with
  `ps did not answer, so hage cannot tell who is calling: try again`, unless the agent's own
  variable names the session.
- `own-describe-none`: in a shell of no session, `hage describe` and `hage describe "<text>"`
  fail with exit 1 and write nothing.
- `describe-other`: `hage describe --session <session>` prints that session's description;
  `hage describe <session> "<text>"` sets it; `hage describe --clear <session>` takes it away.
  Only a human shell can change another session: an agent gets `hage describe changes only your
  own session`.
- `own-home`: the agent's process has `HAGE_HOME` set to the daemon's own home, beside
  `HAGE_SESSION_ID`.

## How to get to it (user POV)

- An agent runs the command through its shell tool. The fake codex's `run:<command>` turn runs
  a command as its child, as codex's shell tool does.
- The page's panel button (the filing extension) writes the same field (`session.describe`). It
  reads **describe it…** when the session has no description, else **edit description**.

## Driving it with vh

Preconditions: the baseline in `README.md`. In the commands below,
`HAGE="$PY -m hage"` (`HV_ROOT` from `eval "$("$VH" up)"`, then `PY` from `$HV_ROOT/instance.env`):
the fake codex's child may have no `hage` on `PATH`. Do not pass `--home`: the agent's
`HAGE_HOME` must take the command to this instance's daemon.

- **Two sessions, one folder.** `A=$("$VH" hage new --agent codex --cwd "$HV_ROOT/work" | tail -1)`
  and `B=…` the same.
- **Each describes itself.** `"$VH" record own-a "$VH" hage prompt "$A" "run:$HAGE describe 'left one'"`
  and the same for `$B` with `'right one'`. `prompt` prints only `stopReason`: the reply is in
  `"$VH" record own-watch-a "$VH" hage watch "$A" --no-follow`, `s_… left one` with `$A`'s own
  id. `"$VH" record own-rows "$VH" rpc session.list '{"tempCwd":"show"}'` shows each
  `description` on its own row (`hage ls` has no description column).
- **Parent walk.** `"$VH" record own-walk "$VH" hage prompt "$A" "run:env -u HAGE_SESSION_ID $HAGE describe walked"`:
  only `$A` changes.
- **Inherited variable.** `"$VH" record own-inherited "$VH" hage prompt "$A" "run:env HAGE_SESSION_ID=$B $HAGE describe inherited"`:
  only `$A` changes.
- **Name.** `"$VH" record own-name "$VH" hage prompt "$B" "run:$HAGE name --self right-one"`;
  `"$VH" hage ls --temp` shows `right-one` on `$B` only.
- **Other session.** `"$VH" record other-read "$VH" hage describe --session "$A"` prints `$A`'s
  description; `"$VH" hage describe --clear "$A"` takes it away.
- **Other session from an agent.** `"$VH" record own-deny "$VH" hage prompt "$B" "run:$HAGE describe $A hijack"`.
  `"$VH" hage watch "$B" --no-follow` shows `hage describe changes only your own session`, and the row of `$A`
  does not change.
- **No session.** `"$VH" record own-none "$VH" hage describe "x"` exits 1 with
  `hage: no hage session runs this command (no agent process of a session above it): name the session`,
  and changes no row.
- **Proof that the variables are in the agent process.** The fake codex's log
  (`$HV_ROOT/fake-codex.jsonl`) has `hageSession` (the session's own id) and `hageHome` (the
  instance's home) on each request.

## Gotchas

- `$VH hage` runs with a clean environment: it is a shell of no session, so it cannot prove
  the process walk by itself. Drive that path through the agent (`run:`). An agent variable
  can come only from `$HV_ROOT/extra.env` (see below).
- A Herdr pane gets the variables too (claude, cursor, omp, pi, agy; not codex or opencode), but `vh` never uses
  Herdr: the pane path is proven only by the unit tests (`test_terminal.py`, `test_web.py`).
- iTerm, Terminal.app and no terminal host get no variable: the parent walk finds the session.
- `own-describe-agent-var` is drivable: put `CODEX_THREAD_ID=<agentSessionId>` of a fake codex
  session in `$HV_ROOT/extra.env`, then `"$VH" hage describe <text>` prints `s_… <text>` and exits 0
  with no codex process above the command. Delete only that line after.
- `own-ps-failed` is proven only by unit tests (`test_own_session.py`); vh cannot make `ps` fail.

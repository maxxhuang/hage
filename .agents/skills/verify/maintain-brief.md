# Source reader brief

A maintenance pass of this skill gives this brief to each read-only source reader, one reader per
feature file in `.agents/skills/verify/features/`. The reader compares its feature file with the
hage source and returns the report below. The reader edits nothing and starts no `vh` instance. Run
each command from the worktree root, and write each path from there.

## The vh instance

A feature file's recipes run in a `vh` instance. Judge each recipe against these facts.
`.agents/skills/verify/scripts/vh` is their source: the `inst_env` function and the `save` calls.
Where it differs from this list, the script is correct: report a drift item with
`.agents/skills/verify/maintain-brief.md` as its doc line.

- The caller's shell has one variable: `eval "$("$VH" up)"` exports `HV_ROOT`. A recipe that
  reads any other `vh` value as a shell variable (for example `$HV_REPO` or a bare `$PORT`) reads
  an empty value: report it as drift, unless an earlier step of the recipe (or its preconditions)
  sources `$HV_ROOT/instance.env` and the value is one of the keys below.
- `vh up` saves these keys in `$HV_ROOT/instance.env`: `REPO`, `AGENTS`, `HAGE_HOME_DIR`, `PY`,
  `EVIDENCE`, `RUN_ID`, `LIVE_DAEMON_PID_AT_UP`, `DAEMON_PID`, `WEB_PID`, `PORT`, `TOKEN`.
  `vh restart-web` appends a new `WEB_PID` and `TOKEN`. A `vh` command reads them; the caller's
  shell gets them only from `source "$HV_ROOT/instance.env"`.
- An instance process (`"$VH" hage …`, the daemon, hage web) starts from `env -i`. It gets:
  - `HOME=$HV_ROOT/home`, `HAGE_HOME=$HAGE_HOME_DIR` (`$HV_ROOT/h`), `TMPDIR=$HV_ROOT/tmp`;
  - `PATH=$HV_ROOT/bin:` and then the caller's `PATH`; with fake agents, `$HV_ROOT/bin` holds
    the fake `codex` and `agy`;
  - `HAGE_INFERENCE=off`, `HAGE_NOTIFY=off`, `HV_BUILD=$REPO`;
  - `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME`, `CODEX_HOME`,
    `HAGE_CODEX_QUEUE_HOME`, `CURSOR_CONFIG_DIR`, `CURSOR_DATA_DIR`, all under `$HV_ROOT/home`;
  - `HAGE_CLAUDE_SKILLS`, `HAGE_CURSOR_SKILLS`, `HAGE_PI_SKILLS`, `HAGE_AGY_SKILLS`,
    `HAGE_OMP_SKILLS`, all under `$HV_ROOT/home`;
  - with fake agents (the default): `HAGE_CODEX`, `HAGE_AGY`, `FAKE_CODEX_HOME`,
    `FAKE_CODEX_LOG`, `FAKE_AGY_HOME`, `FAKE_AGY_LOG`;
  - each `NAME=VALUE` line of `$HV_ROOT/extra.env`: the `vh up --env` values, and the lines that a
    recipe appends (for example `CODEX_THREAD_ID`). Each `"$VH" hage` call reads the file again; a
    daemon or a web that already runs keeps its old environment.

  Besides the tail of `PATH`, it keeps from the caller only `USER`, `LOGNAME`, `SHELL`, `LANG`
  and `TERM`.
- `"$VH" record <name> <cmd…>` runs its command in the caller's environment, not in the instance.
  An instance step inside it is `"$VH" record <name> "$VH" hage …`; a bare `hage` there reaches
  the live `~/.hage`: report it as drift.

## Evidence rules

- **Drift** is a place where the feature file and the source disagree. Quote both lines verbatim
  as `grep -Hn` output (path, line number, line):

  ```
  - drift: <one line: what the doc says, what the code does>
    doc:    .agents/skills/verify/features/<file>.md:<n>:<line>
    source: app/src/hage/<file>.py:<n>:<line>
  ```

- **Missing** is a source behaviour that the feature file does not name. Paste the grep of the
  feature file with its exit status as the proof. Only `[exit 1]` (no match) proves it; a claim
  without it is not accepted.

  ```
  - missing: <term>
    source: app/src/hage/<file>.py:<n>:<line>
    doc:    $ grep -n -i -F '<term>' .agents/skills/verify/features/<file>.md; echo "[exit $?]"
            [exit 1]
  ```

- **Verify live** is a suspected product bug. A source reading proves no bug, so report it only
  as a claim for the live session to drive, with no severity:

  ```
  - verify live: <expected> vs <what the code suggests>
    source: app/src/hage/<file>.py:<n>:<line>
  ```

## Return

Return these four parts, in this order:

1. **Feature summary**: at most three lines on what the user drives.
2. **Source entry points**: `path:line` of each CLI command, RPC method or page control.
3. **Drift**: the drift, missing and verify-live items above, or `none`.
4. **Live recipe**: one `"$VH" …` sequence that drives the feature's main path in an instance and
   names the output that proves it.

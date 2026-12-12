# agy (Antigravity CLI): where it stores a conversation's title and cwd

> Research for ticket [#97](https://github.com/maxxhuang/hage/issues/97), part of map
> [#95](https://github.com/maxxhuang/hage/issues/95). It closes the "Reported title" gap in
> `docs/research/agy-column.md` section 5, and the "SQLite `.db` may hold it" note in
> section 3. Measured on this machine on 2026-10-06 against `agy 1.2.17`
> (`agy --version`). The earlier research measured 1.2.16.

Each fact has a tag:

- **[M]** measured here (the command or script is given).
- **[S]** read from source or from the binary.
- **[I]** inferred. Not measured.

All reads were on **copies**. `cp` put the files in a scratch dir in the worktree. Each copy
was opened read-only (`sqlite3.connect("file:<copy>?mode=ro&immutable=1", uri=True)`).
The originals were only `ls`-ed and `stat`-ed. User text is redacted below.

## Summary

| Question | Answer |
|---|---|
| Title: where | `conversation_summaries.db` table `conversation_summaries`, column `title` (plain text). The same string is in `annotations/<id>.pbtxt`, in `raw_summary` field 15.1, and in `jetbox_summaries_proto.pb`. |
| Title: format | SQLite TEXT. The `.pbtxt` is one line of protobuf text format: `title:"<title>"`. |
| Title: when | About 1 s after the conversation starts, so during the first turn (81 of 81 titled conversations: 0.9–3.2 s). `-p` runs get a title too. |
| Title: `/rename` | Not measured. `/rename` was never run on this machine, and a fresh probe could not run (section 6). |
| Not titled | Conversations made before 2026-08-27 (30), empty conversations (3, 0 steps), and subagent conversations (2). |
| cwd: where | `conversation_summaries.workspace_uris`, a JSON list of `file://` URIs. 113 of 113 rows have it. Also in `raw_summary` field 9.1, in the per-conversation `.db` (`trajectory_metadata_blob`), and in `cache/last_conversations.json` (cwd to newest id). |
| Per-conversation `.db` | No title. It has the cwd (protobuf). |
| Protobuf | Yes for all blobs. They decode with a 60-line raw varint decoder, no `.proto` needed. Field names are not known. |
| Stability | WAL-mode SQLite. `PRAGMA user_version` is 3 (summaries) and 1 (conversation). No migrations table. Two columns were added by `ALTER TABLE` later. |

So hage can read the title and the cwd for every agy conversation from **one SQLite table**,
with no protobuf work: `select conversation_id, title, workspace_uris from conversation_summaries`.

## 1. Files in `~/.gemini/antigravity-cli/` that hold title or cwd

**[M]** `ls -la ~/.gemini/antigravity-cli/` and `ls` of each dir:

```
conversation_summaries.db        SQLite, 180,224 bytes, no -wal/-shm on disk at copy time
jetbox_summaries_proto.pb        protobuf, 78,201 bytes
annotations/<conversationId>.pbtxt   81 files, protobuf text format
cache/last_conversations.json    JSON, cwd -> newest conversationId
cache/conversation_metadata.json JSON, 1 stale entry (2026-08-21), Title ""
conversations/<conversationId>.db    SQLite, one for each conversation (113)
implicit/*.pb                    30 files (not examined; names do not match conversation ids)
jetski_state.pbtxt               518 bytes (not related to titles)
```

- **[M]** 113 rows in `conversation_summaries`, 113 files in `conversations/`, 113 entries in
  `jetbox_summaries_proto.pb`. Each set has the same ids (script `summ.py`, below).

## 2. `conversation_summaries.db`

Schema **[M]** (`schema.py`: `sqlite_master` and `PRAGMA user_version`):

```sql
-- PRAGMA user_version = 3
CREATE TABLE `conversation_summaries` (
  `conversation_id` text, `title` text NOT NULL DEFAULT "", `preview` text NOT NULL DEFAULT "",
  `step_count` integer NOT NULL DEFAULT 0, `last_modified_time` datetime NOT NULL,
  `workspace_uris` text NOT NULL, `status` text NOT NULL DEFAULT "",
  `source` text NOT NULL DEFAULT "", `project_id` text NOT NULL DEFAULT "",
  `agent_name` text NOT NULL DEFAULT "", `parent_conversation_id` text NOT NULL DEFAULT "",
  `nesting_depth` integer NOT NULL DEFAULT 0, `battle_id` text NOT NULL DEFAULT "",
  `winning_conversation_id` text NOT NULL DEFAULT "", `not_fully_idle` numeric NOT NULL DEFAULT false,
  `killed` numeric NOT NULL DEFAULT false, `last_user_input_time` datetime NOT NULL,
  `last_user_input_step_index` integer NOT NULL DEFAULT -1, `app_data_dir` text NOT NULL DEFAULT "",
  raw_summary BLOB, group_id TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (`conversation_id`));
CREATE INDEX `idx_conversation_summaries_last_user_input_time` ON ...(`last_user_input_time`);
CREATE INDEX `idx_conversation_summaries_last_modified_time`  ON ...(`last_modified_time`);
```

Values **[M]** (`summ.py`, `cmp.py`):

- `title`: not empty in 81 of 113 rows. Example: `'Ignoring System Instructions Request'` (the
  `-p` probe `9b94e514` from the agy-column research).
- `workspace_uris`: not empty in 113 of 113. A JSON array text, for example
  `'["file:///Users/<user>/Data/hage/.claude/worktrees/agent-aa2ee56cc9e664f37/scratch-agy"]'`.
  That probe ran in `scratch-agy`. So the first URI is the cwd.
- `last_modified_time`, `last_user_input_time`: text such as
  `'2026-10-05 13:33:30.516752+00:00'` (UTC).
- `status`: `CASCADE_RUN_STATUS_IDLE` in all 113 rows (no turn ran at copy time).
- `app_data_dir`: `antigravity-cli` in all rows. `project_id`: `default-cli-project`.
- `parent_conversation_id`, `nesting_depth`, `agent_name`: a subagent row has
  `('032fc48c-…', 1, 'self')`.
- `preview`: equals `raw_summary` field 1 in 113 of 113. It is sometimes the title (32 rows)
  and sometimes the first user prompt (49 rows). Do not use it as the title.
- `raw_summary`: a protobuf blob in 113 of 113 rows (section 4).

This contradicts the local wiki note "the CLI does not fill `title`" (agy 1.2.15). In 1.2.17
the CLI fills it.

## 3. The title has four copies, and they agree

**[M]** `cmp.py` compares, for each conversation, the `title` column, `raw_summary` field 15.1,
and `annotations/<id>.pbtxt`:

| Rows | `title` | field 15.1 | `.pbtxt` |
|---|---|---|---|
| 81 | set | same as `title` | present, same as `title` |
| 32 | `""` | absent | absent |

- **[M]** Each `.pbtxt` is one line, protobuf text format, with one field only:
  `title:"Checkout Latency Investigation Report"`. A key census over 81 files found only `title`.
- **[M]** `jetbox_summaries_proto.pb` is a protobuf: 113 top-level field-1 messages. Each is a map
  entry `{1: conversationId, 2: summary}`. The `summary` bytes are byte-equal to the
  `raw_summary` column in 113 of 113 rows. So the `.pb` file is a second copy of the table.
- **[M]** `stat`: the `.db` mtime was 21:34:01 and the `.pb` mtime 21:33:31, on 2026-10-05.
  During the probe attempt, another live agy changed the `.db` mtime and not the `.pb` mtime.
  So the `.db` is the fresher of the two [I: one sample].
- **[M]** The per-conversation `.db` has no title. `convdb.py` searched every blob of two
  conversations (`9b94e514`, 5 steps; `cbcbd92d`, 231 steps) for the title string: 0 hits.

## 4. `raw_summary` protobuf (decoded without `.proto`)

**[M]** `pb.py` is a raw decoder (varint, fixed32/64, length-delimited; a length-delimited value
is shown as a sub-message when it parses, else as text). Every blob in both databases parsed
with no error. Field numbers and their meaning, from the probe `9b94e514`:

| Field | Value seen | Meaning |
|---|---|---|
| 1 | text | = `preview` column |
| 2 | `5` | = `step_count` |
| 3 | `{1: 1791109207, 2: 251552000}` | timestamp (seconds, nanos) = `last_modified_time` |
| 4 | UUID `35f59ca7-…` | = `trajectory_meta.trajectory_id` in the conversation `.db` |
| 5 | `1` | enum, likely status IDLE [I] |
| 7 | timestamp | creation time [I: it is the earliest of the three] |
| 9 | `{1: cwd URI, 2: git root URI, 3: {1: "maxxhuang/hage", 2: remote URL}, 4: "research/agy-column"}` | workspace: cwd, repo root, repo, branch |
| 10 | timestamp | = `last_user_input_time` |
| 15 | `{1: title}` | the annotations message (same as `.pbtxt`) |
| 16 | `2` | = `last_user_input_step_index` when ≥ 0 |
| 17 | `{1: <same as 9>, 2: timestamp, 3: UUID, 6: conversationId, 7: cwd URI, 18: "default-cli-project"}` | = `trajectory_metadata_blob` (below) |
| 22 | `4` | unknown |
| 23 | varint | present only on the 2 subagent rows |

- **[M]** Field set census over 113 rows: `{1,2,3,4,5,7,9,10,15,16,17,22}` in 108,
  `+23` in 2 (subagents), `{4,5,7,9,15,17,22}` in 3 (0 steps).
- So `raw_summary` field 9 gives the git root and branch too. The SQLite columns do not.

## 5. Per-conversation `conversations/<id>.db`

Schema **[M]** (`schema.py` on the copy of `9b94e514.db`; `PRAGMA user_version` = 1):

| Table | Columns | Rows (probe) |
|---|---|---|
| `trajectory_meta` | `trajectory_id` PK, `cascade_id`, `trajectory_type` int, `source` int | 1: `cascade_id` = conversationId, type 4, source 17 |
| `steps` | `idx` PK, `step_type`, `status`, `has_subtrajectory`, `metadata` blob, `error_details` blob, `permissions` blob, `task_details` blob, `render_info` blob, `step_payload` blob, `step_format` | 5 (types 14, 15, 14, 101, 15; status 3) |
| `gen_metadata` | `idx`, `data` blob, `size` | 2 |
| `executor_metadata` | `idx`, `data` blob | 2 |
| `parent_references` | `idx`, `data` blob | 0 |
| `trajectory_metadata_blob` | `id` (`"main"`), `data` blob | 1 |
| `battle_mode_infos` | `idx`, `data` blob | 0 |

- **[M]** Every blob parsed as protobuf (`convdb.py`: `pb_ok=True` for all blobs of both copies).
- **[M]** cwd is in `trajectory_metadata_blob.data`:

  ```
  1 { 1: 'file:///…/scratch-agy'   2: 'file:///…/agent-aa2ee56cc9e664f37'
      3 { 1: 'maxxhuang/hage'  2: 'https://github.com/maxxhuang/hage.git' }
      4: 'research/agy-column' }
  2 { 1: 1791109138  2: 213109000 }
  3: 'c58fa61f-…'   6: '9b94e514-…'   7: 'file:///…/scratch-agy'
  15: <352 bytes>   18: 'default-cli-project'
  ```

  It is the same message as `raw_summary` field 17.
- **[M]** The cwd string also is in `steps.step_payload`, `gen_metadata` and
  `executor_metadata` (prompt context). Do not parse those for the cwd.
- So the per-conversation `.db` is a fallback for the cwd only. It needs a protobuf walk. The
  summaries table does not.

## 6. When the title is written

**[M]** For each of the 81 titled conversations, `annotations/<id>.pbtxt` mtime minus the
creation time (`raw_summary` field 7) is 0.9–3.2 s. The median is 1.3 s (`stat` of the
originals, no read). So agy writes the title about 1 s after the conversation starts. That
is during the first turn, in parallel with the first model reply [I: the title prompt
(binary string `You are a conversation title generator`, agy-column §5) runs as a side call].

- **[M]** The mtime is close to creation in all 81 files, including conversations with up to
  5,508 steps. So agy did not rewrite the title later in any of them [I: it writes it once].
- **[M]** `-p` conversations get a title: `c5f8153d`, `d8bf44c9` (one `-p` turn, 4 steps) and
  the probe `9b94e514`.
- **[M]** Not titled: 30 conversations made 2026-08-21 to 2026-08-27, before the oldest
  `.pbtxt` (2026-08-27 13:10 UTC) [I: an older agy had no title feature]; 3 with 0 steps; and
  2 subagent conversations (`nesting_depth` 1, `agent_name` `self`).
- **Not measured: `/rename`.** `history.jsonl` logs slash commands (`type: slash_command`).
  It has `/exit` 92, `/logout` 12, `/quit` 8, `/model` 6, `/usage` 5, … and no `/rename`.
  So no renamed conversation exists to read. The fresh `-p` probe failed:
  `error: authentication failed or timed out` (agy asked for a new OAuth login), and the
  login step was not done. [I] `/rename` most likely writes the same `.pbtxt` and `title`
  column, because the annotations message has only a `title` field.
- **Not measured:** which process writes the `.db` row. Each live agy holds
  `conversation_summaries.db` open (agy-column §4), so any of them can write it [I].

## 7. How stable the format looks

- **[M]** `PRAGMA user_version`: 3 for `conversation_summaries.db`, 1 for a conversation `.db`.
  This is a schema version number.
- **[M]** No migrations table in either file (`sqlite_master` lists only the tables above).
- **[M]** In the `CREATE TABLE` text, all columns but two use backtick names and the
  `NOT NULL DEFAULT ""` form. The last two, `raw_summary BLOB` and
  `group_id TEXT NOT NULL DEFAULT ''`, do not. That is the text SQLite keeps after
  `ALTER TABLE … ADD COLUMN`. So the table changed at least once, and `user_version`
  counts that [I].
- [I] The backtick DDL looks like an ORM auto-migrate (Go, GORM style). Such a tool adds
  columns. It seldom removes or renames them. So `conversation_id`, `title` and
  `workspace_uris` are likely to stay.
- The protobuf blobs have no version field, and agy ships no `.proto`. Field numbers can
  change with no notice. hage should not depend on them when a SQLite column has the same data.

## 8. What this means for hage

- Title: read `conversation_summaries.title` by `conversation_id`. Empty string means "no
  title yet" (or an old, empty or subagent conversation). Then fall back to a title that hage
  makes from the transcript, as for `pi`.
- cwd: read `json.loads(workspace_uris)[0]`, strip `file://`. It covers every conversation,
  also `-p` runs that `history.jsonl` does not log (agy-column §3: 104 of 112).
- Open the file read-only: live agy processes hold it open (agy-column §4). **[M]** The
  file is in WAL mode: header bytes 18–19 are `02 02` (`schema.py`). So a reader must open the
  original in place with `mode=ro` (not `immutable=1`) to see rows still in the `-wal` file.
  No `-wal` existed at copy time.
- Do not parse `annotations/*.pbtxt` or `jetbox_summaries_proto.pb` unless the table is
  missing. They hold the same data in a less stable form.

## Probe and safety

- Copies only. `cp` of `conversation_summaries.db`, `jetbox_summaries_proto.pb`,
  `jetski_state.pbtxt`, `annotations/*`, `implicit/*`, `cache/*` and two
  `conversations/<id>.db` files to a scratch dir. No `-wal`/`-shm` existed for these files.
- Every SQLite open used `mode=ro&immutable=1` on the copy. Nothing under `~/.gemini` was
  changed. No agy process was signalled.
- One `timeout 60 agy -p 'Reply with the single word OK. Do not call any tools.' --mode plan
  --sandbox --output-format stream-json` ran in the scratch dir. It stopped at the OAuth login
  and made no conversation.
- The scripts (`schema.py`, `summ.py`, `cmp.py`, `pb.py`, `convdb.py`) were throw-away and are
  not committed. The core of `pb.py`:

```python
def parse(b):
    i, out = 0, []
    while i < len(b):
        key, i = varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:   v, i = varint(b, i)
        elif wt == 1: v = b[i:i+8]; i += 8
        elif wt == 2: n, i = varint(b, i); v = b[i:i+n]; i += n
        elif wt == 5: v = b[i:i+4]; i += 4
        else: raise ValueError(wt)
        out.append((f, wt, v))
    return out
```

## Open

- What `/rename` writes (needs an authenticated agy TUI, or `-p '/rename …'` if `-p`
  accepts slash commands).
- How long new rows stay only in `conversation_summaries.db-wal` before a checkpoint.
- The meaning of `raw_summary` fields 5, 22 and 23.

# Titles-only tool calls in a Toad replay (#607)

Date: 2026-11-17.

The question: does a Toad Conversation view open materially faster when hage acp-proxy sends each
tool call with its title, kind and status only, and leaves out the body (`content`, `rawInput`,
`rawOutput`, `locations` and the agent's `_meta`)?

The answer is no. A view does not open measurably faster on any history measured. Bodies are 84%
to 98% of the bytes Toad gets, but Toad's time goes to Textual widgets, CSS and layout, not to
bytes. Removing them saves 21 to 28 MiB of Toad memory on a 4 MB replay, a few milliseconds in the
proxy and daemon, and a 4 MB agent log write for each view open. #607 is not worth building for
speed.

## Method

`app/tests/bench_titles_only.py` sends each history through the real `Proxy` replay seam
(`_on_daemon`, with `_replaying` set), so Toad gets what the proxy writes, with its `_meta.hage.replay`
mark, `_raw_content` text and `_raw_objects` wrapping. The titles-only twin keeps `sessionUpdate`,
`toolCallId`, `title`, `kind` and `status`. Where the original update carries details, it keeps one
empty text item, so a closed card keeps its expand mark (`_has_details` in the Toad patch).

Before any timing, both variants must show the same view. Toad must report the same card count,
the same closed-card header, classes and expand state for each card, the same hash of the shown
text, and the same title, kind and status per call. Every history below passed on every sample.
No sample had an error or a tool-state mismatch.

Toad ran the batch build (the patch and a marked replay, as production). Nine samples per variant,
alternating full and titles-only. `shown` is wall time until the last line shows. `cpu` is Toad's
own user and system CPU until then, which machine load stretches far less than wall time. The
machine was heavily loaded (load average 18 to 95 on 12 cores, from desktop apps), so the wall
times spread widely.

Histories:

- `synthetic-heavy` and `synthetic-light`: built by the script, claude-shaped, 120 tool calls, with
  no live data. Reproducible anywhere with an installed `toad`.
- `capture`: a captured heavy hage session (243 daemon updates), sent through the proxy.
- `claude-1` to `claude-3`: the three most tool-heavy of 40 large local claude transcripts, read as
  the daemon's replay reads them (`_replay_tail`, latest compaction, `_latest_updates` to 250).

Neither private input is in the repo or in this note.

## Results

| History | Bytes to Toad, full / titles | shown s, full / titles (median, range) | cpu s, full / titles (median, range) | Toad RSS MiB, full / titles | Cards, widgets |
|---|---|---|---|---|---|
| synthetic-heavy | 3,818,265 / 86,632 | 21.3 [8.1-30.1] / 10.5 [5.0-44.6] | 3.68 [3.22-4.55] / 3.44 [2.98-4.62] | 126 / 113 | 121, 483 |
| synthetic-light | 289,825 / 86,632 | 1.67 [1.46-4.68] / 1.65 [1.21-4.53] | 1.85 [1.69-3.60] / 1.83 [1.38-3.72] | 115 / 115 | 121, 483 |
| capture | 4,076,814 / 169,482 | 1.73 [1.50-2.85] / 1.97 [1.53-2.56] | 1.96 [1.68-2.56] / 2.01 [1.73-2.63] | 146 / 119 | 120, 553 |
| claude-1 | 875,139 / 66,774 | 1.23 [1.07-1.48] / 1.26 [1.05-1.77] | 1.44 [1.24-1.67] / 1.44 [1.24-1.81] | 128 / 126 | 65, 388 |
| claude-2 | 913,064 / 143,826 | 3.65 [3.05-7.67] / 3.88 [3.27-6.94] | 3.87 [3.23-5.28] / 4.01 [3.50-5.54] | 208 / 207 | 62, 1826 |
| claude-3 | 842,880 / 103,607 | 2.08 [1.55-3.98] / 1.97 [1.52-6.76] | 2.28 [1.74-3.06] / 2.19 [1.69-3.22] | 134 / 132 | 60, 771 |

A second run at lower load (13 to 18), nine samples per variant again:

| History | shown s, full / titles | cpu s, full / titles | Toad RSS MiB, full / titles |
|---|---|---|---|
| synthetic-heavy | 1.30 [1.18-1.52] / 1.44 [1.28-4.22] | 1.48 [1.32-1.71] / 1.65 [1.48-2.38] | 135 / 114 |
| capture | 1.47 [1.33-1.75] / 1.70 [1.36-3.62] | 1.67 [1.49-1.97] / 1.77 [1.57-2.38] | 146 / 118 |

In both, titles-only had the lower CPU in 3 of 9 pairs. No history shows titles-only faster by more
than its run-to-run spread.

Proxy and daemon, median of 20 rounds each. "Proxy" is converting the replay and writing it,
flushed per message, as `serve` writes to Toad's stdin (here to `/dev/null`). "Daemon encode" is
`json.dumps` of the `session.update` notifications the daemon sends, if the daemon cut the bodies.

| History | Proxy ms, full / titles | Daemon encode, full / titles |
|---|---|---|
| synthetic-heavy | 9.2 / 2.9 | 3.81 MB, 7.3 ms / 0.08 MB, 0.6 ms |
| capture | 9.1 / 2.7 | 4.07 MB, 7.1 ms / 0.16 MB, 0.7 ms |
| claude-1 | 3.7 / 2.8 | 0.43 MB, 1.6 ms / 0.08 MB, 0.6 ms |
| claude-2 | 6.2 / 4.0 | 0.46 MB, 1.8 ms / 0.13 MB, 0.8 ms |
| claude-3 | 4.5 / 3.0 | 0.43 MB, 1.5 ms / 0.10 MB, 0.7 ms |

The synthetic-heavy row is from the second run, at lower load; the first, at load 60 to 95, gave
29.2 / 7.3 ms. The saving is about 6 ms in the proxy and 6 ms in the daemon for a 4 MB replay.

## Why bytes do not move the time

`app/tests/bench_toad_bytes.py` times what Toad 0.6.20 does per byte of each line
(`toad/acp/agent.py`): decode, `json.loads`, and the full line appended to its agent log. For the
capture, in Toad's own Python, median of 15 interleaved rounds: decode and parse take 4.0 ms full
against 0.8 ms titles-only. The log append takes 15.7 ms against 12.0 ms, mostly the per-line file
open. The total is about 7 ms of CPU, against 2 s of Toad CPU for the same view. On
synthetic-heavy (5 rounds): parse 7.7 ms against 1.3 ms, log 26.5 ms against 19.4 ms, about 13 ms
in total.

A cProfile run of the full capture agrees. All 257 `json.loads` calls took 0.02 s cumulative. The
time is in Textual message dispatch, mount and compose, CSS apply and the compositor. Those scale
with updates and widgets, and both variants have the same updates and widgets. Since #559 a closed
card builds no body, so the body costs only the parse.

The one hint of a gain, synthetic-heavy cpu 3.68 s against 3.44 s, ran at load 60 to 95, and its
ranges overlap almost fully. At lower load it reversed: 1.48 s full against 1.65 s titles-only.

## Side finding: Toad's agent log

Toad writes every line from its agent to a new log file each time it starts
(`XDG_STATE_HOME/toad/logs/`). Under hage, each view open writes the whole replay there, and nothing
removes the files. One machine had 2,322 files and 5.5 GB in `~/.hage/toad/state/toad/logs`. Toad
reads `TOAD_LOG` for one fixed path that it truncates at start, so hage can bound this by setting it
for each Toad it starts. Titles-only replays would shrink these files, but that does not fix the growth.

## If it were built anyway

Only memory would justify it: 21 to 28 MiB less peak RSS for each open view of a 4 MB replay, times
the retained views (#563). The smallest design:

- The proxy cuts each replayed `tool_call` and `tool_call_update` as the bench does, and keeps the
  full merged call by id.
- The Toad patch's lazy `build` (`_lazy_details`) sends a hage request such as
  `_hage/tool_body {toolCallId}` when a card with a placeholder opens, and builds from the reply.
- The body comes from the proxy's own copy, or from the daemon by `seq` if the proxy should not hold it.

Risks: a card that opens while its body request waits (a "Loading details…" state already exists);
a live update that replaces `content` while a body request waits; an ACP client other than Toad,
which would get empty cards; and the proxy holding the bodies anyway, which moves the memory and
does not remove it.

## Reproduce

    uv run --directory app python tests/bench_titles_only.py --samples 9 --fixtures /tmp/f \
        [--updates UPDATES.json] [--claude-transcript FILE.jsonl]
    ~/.local/share/uv/tools/batrachian-toad/bin/python -I app/tests/bench_toad_bytes.py \
        /tmp/f/synthetic-heavy-full.json /tmp/f/synthetic-heavy-titles.json

`--fixtures` keeps the Toad fixtures of each history. A fixture made from a private input holds
that private data, so keep it out of the repo.

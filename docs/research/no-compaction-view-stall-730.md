# No-compaction view stall after #653 and #654 (#730)

Date: 2026-11-26. Map: #558. Background: `docs/research/toad-load-process-separation.md`.

The question: after #653 (replay from the latest compaction) and #654 (journal read off the
loop), does a cold Toad view of a large session with no compaction still stall the daemon event
loop enough to justify a scan process pool (item 3 of that research)?

The answer, in short:

- Yes. A cold open of a 153 MB claude or a 90 MB codex transcript with no compaction holds the
  daemon's loop for about 1 to 4 s. Idle loop lag p99 is about 0.1 s.
- The stall is not in `session.watch`. It was the version check that ran on the loop in
  `daemon.ping` and `session.list`. A standalone test of the replay scan in a thread does not
  reproduce it (p99 36 ms). Fixed in 9f82cfec. See "Diagnosis and fix".
- Decision rule (#730): met on the earlier run. The final decision, after the fix, is in
  "Diagnosis and fix": no pool is built.

## Method

- Instance: the `verify` skill (`vh up`). Its own `HOME` and `HAGE_HOME`, fake codex, a fake
  claude ACP stand-in (`claude-agent-acp`, with a unique session id per session), `hage web`,
  Toad 1.1.3 and headless Google Chrome. The daemon ran from this worktree (branch
  `730-no-compaction-stall`, from `integ/558`, 5eb100ac). The live `~/.hage` daemon was not used.
- Transcripts: synthetic, with generated text only. Claude: 153.0 MB, about 119k records. Codex:
  90.0 MB, about 109k records. The generator writes no compaction record (no
  `compact_boundary`, `isCompactSummary` or `"type":"compacted"`).
- Each cold open used a new session. Its transcript was written before its first turn, so the
  journal's first turn recorded the full transcript size. Then one echo turn. Each open used a
  new browser profile and opened the Conversation tab from the fleet page. Five opens per agent,
  interleaved (10 opens).
- Loop lag: `daemon.ping` at 10 Hz on one unix-socket connection, on a fixed schedule. Each
  round trip is one sample. The window of an open runs from the click to Toad's last line plus
  2 s.
- Time to content: the browser's reply from `/api/sessions/<id>/recent` (the first content, the
  recent-text preview), and the time Toad showed the last line (the echo reply).
- Baseline: 120 s with no browser, and 120 s with the fleet page open (it polls `session.list`
  every 2 s). The daemon sweep runs every 60 s and is inside both windows.
- Load: the machine was shared with other agent sessions. The load average (1, 5 and 15 min)
  was between 7 and 36 during the run. The numbers are not isolated from that load.

## Numbers

Cold Conversation opens (ms from the click). Loop lag is `daemon.ping` round trip, in ms.

| Open | Transcript | First content | Toad last line | Ready | Lag n | p50 | p90 | p99 | max |
|---|---|---|---|---|---|---|---|---|---|
| claude 1 | 153.0 MB, 119k rec | 5046 | 6422 | 6422 | 84 | 812 | 2196 | 2491 | 2506 |
| claude 2 | 153.0 MB, 119k rec | 4778 | 5905 | 5884 | 79 | 503 | 1163 | 1446 | 1495 |
| claude 3 | 153.0 MB, 120k rec | 5049 | 6387 | 6365 | 84 | 605 | 2064 | 2740 | 2814 |
| claude 4 | 153.0 MB, 120k rec | 4430 | 5893 | 5893 | 79 | 377 | 2013 | 2481 | 2552 |
| claude 5 | 153.0 MB, 119k rec | 5042 | 13233 | 13233 | 152 | 1396 | 3882 | 4105 | 4157 |
| **claude pooled** | | | | | **478** | **818** | **2748** | **4041** | **4157** |
| codex 1 | 90.0 MB, 109k rec | 3565 | 4547 | 4567 | 66 | 250 | 820 | 989 | 1020 |
| codex 2 | 90.0 MB, 109k rec | 4232 | 5315 | 5336 | 73 | 397 | 906 | 1105 | 1170 |
| codex 3 | 90.0 MB, 109k rec | 3065 | 4317 | 4317 | 64 | 91 | 434 | 542 | 551 |
| codex 4 | 90.0 MB, 109k rec | 4861 | 6517 | 6517 | 85 | 234 | 854 | 1250 | 1327 |
| codex 5 | 90.0 MB, 109k rec | 1479 | 2577 | 2598 | 46 | 19 | 259 | 367 | 381 |
| **codex pooled** | | | | | **334** | **130** | **809** | **1123** | **1327** |

Baseline loop lag (ms), 120 s each:

| Condition | n | p50 | p90 | p99 | max | Samples over 250 ms |
|---|---|---|---|---|---|---|
| No view, no browser | 1192 | 11 | 18 | 101 | 332 | 3 |
| Fleet page open, no view | 1191 | 8 | 11 | 136 | 323 | 5 |

The baseline spikes come from the 60 s sweep. They last about 0.3 s and recur once a minute.

Rule check: the loop lag p99 during an open is 1.1 s (codex, pooled) and 4.0 s (claude, pooled).
The idle p99 is 0.10 to 0.14 s. The open p99 is 8 to 40 times higher.

## Where the stall is

- Each open shows one continuous block. After a block, the round trips fall in a straight line
  back to the idle level (for example, claude 1: about 2.4 s at +0.9 s after the click, back to
  about 10 ms at +5.7 s). A thread that yields the GIL would not do this.
- A debug run with `PYTHONASYNCIODEBUG=1` (a separate instance, 4 opens) logged slow loop
  callbacks of 0.1 to 1.0 s, all in `Daemon._dispatch`. The log does not name the RPC method.
- A standalone probe, outside the daemon, ran the claude 153 MB replay scan in a thread with a
  5 ms loop ticker. The scan took 1.1 s wall. Loop lag: p50 1.2 ms, p99 36 ms, max 40 ms. The
  scan keeps about 94k updates (the replay limit is 64 MB from the file start). The view gets the
  last 250 of them (`_latest_updates`).
- Which step takes the time was not established here. It was found later with a sampler: see
  "Diagnosis and fix".

## Decision

Superseded by "Diagnosis and fix".

- Rule result: met (build the pool). Recorded here; not built in this task.
- Before the pool ticket: time the loop steps of `_rpc_session_watch` for a no-compaction session
  (after the replay read, the prefix build, `folded`, `_latest_updates`, the send loop), with a
  function timer. If the scan is not the cost, a pool does not help. Then the fix is to move
  that step off the loop, or to cap the no-compaction replay, and to measure again.
- Not changed: the compaction path (#653, #654) and the replay limit.

## Caveats

- One machine, shared load, synthetic transcripts, fake codex, a fake claude ACP. Toad is real.
- A new session's journal recorded the full transcript size. That matches a session whose
  transcript predates the journal. A session that grew through hage has a different journal, so
  the replay differs.
- Claude 5 took 13.2 s to Toad's last line (the ping window had 152 samples). Codex 5 had no
  visible stall (p50 19 ms) and the first content came at 1.5 s. Neither is explained here.
- The Toad row check for the word "Synthetic" did not fire. Toad's visible rows show the end of
  the replay, so first content is taken from the recent-text preview.

## Reproduce

The scripts are not in the repo. They were kept outside it. The method is above. The transcript
generator writes text only, and must not write `compact_boundary`, `isCompactSummary` or
`"type":"compacted"`.

## Diagnosis and fix

Date: 2026-11-26. Fix: 9f82cfec (merged on `integ/558`). Pre-fix arm: 0dfcab16. Post-fix arm:
9f82cfec.

### Cause

The stall was not the replay. `daemon.ping` and `session.list` called
`version_check.mismatch()` and `update_check.notice()` on the loop. The check stats every file of
the package and reads the install record. The replay reader thread holds the GIL while it scans,
so each of those syscalls waits for the GIL. One call took seconds.

Sampler evidence (the in-process harness, a sampler thread over all threads, a claude 153 MB open):

- Pre-fix, main thread, 411 samples over a 3.5 s open: 288 at `version_check.py:code_changed_at`
  line 46, 19 at `installed` line 33, 16 at lines 48 and 50. In `select` (idle): 60.
- Pre-fix, a second run (576 samples): the call chain is `code_changed_at` <- `mismatch` <-
  `update_check.notice` <- `daemon.py:_rpc_daemon_ping` (99 samples).
- Post-fix, 471 samples: the main thread is idle in `select` for 145 samples. `version_check` is
  not in the top six. The work sits in the replay reader threads (`transcripts.py:read_delta`).
  The `session.watch` loop steps (`_replay_tail`, `_latest_compaction`) take 3 samples.

### Correction

The earlier text said the stall is loop-side work inside `session.watch`. That is wrong. The loop
work was the notice check in `daemon.ping` and `session.list`. After the fix, the `session.watch`
loop steps took 3 of 471 samples.

### Probe note

The 10 Hz `daemon.ping` probe ran the stat walk itself: each ping called `_rpc_daemon_ping`,
`notice` and `mismatch`. So the pre-fix probe numbers include the probe's own cost. A real client
gets the same stat walk on each `session.list` poll (every 2 s on the fleet page) and on each page
ping. The stall is real for a client, at a lower rate than the probe.

### Fix

9f82cfec computes the notices at start and every 5 s in a thread (`asyncio.to_thread`).
`daemon.ping` and `session.list` read the last snapshot. A version or update change shows up to
5 s later. The network update check is unchanged: it runs at start and once a day.

### Before and after

In-process (the same daemon handler, Toad's `session.watch` params, no browser, claude 153 MB,
`daemon.ping` at 10 Hz, 3 opens per arm):

| Arm | Opens | p50 ms | p90 ms | p99 ms | max ms | Samples per open |
|---|---|---|---|---|---|---|
| before (0dfcab16) | 3 | 160 to 369 | 328 to 830 | 346 to 924 | 346 to 924 | 46 to 54 |
| after (9f82cfec) | 3 | 0.8 to 1.2 | 10 to 69 | 170 to 193 | 170 to 193 | 36 to 39 |

Browser (an isolated instance from `vh up`, Toad 1.1.3, headless Chrome, a cold Conversation open
from the fleet page, 5 opens per agent, lag pooled over each open window to Toad's last line
plus 2 s). Lag in ms. Times are ms from the click, median of the 5 opens.

| Arm | Agent | Lag n | p50 | p90 | p99 | max | First content | Toad last line |
|---|---|---|---|---|---|---|---|---|
| before (0dfcab16) | claude 153 MB | 453 | 772 | 2472 | 3505 | 3840 | 4707 | 6120 |
| after (9f82cfec) | claude 153 MB | 582 | 72 | 709 | 1431 | 1693 | 5388 | 10910 |
| before (0dfcab16) | codex 90 MB | 308 | 156 | 929 | 1683 | 1969 | 3367 | 4203 |
| after (9f82cfec) | codex 90 MB | 714 | 294 | 2399 | 6289 | 7019 | 5099 | 8576 |

Idle baseline (no open, 120 s each, about 1190 samples per row):

| Arm | Condition | p50 | p90 | p99 | max |
|---|---|---|---|---|---|
| before | no browser | 14 | 24 | 706 | 908 |
| before | fleet page open | 11 | 15 | 33 | 91 |
| after | no browser | 1 | 19 | 65 | 105 |
| after | fleet page open | 0 | 16 | 62 | 106 |

Reading the browser table:

- Claude lag fell: p50 0.77 s to 0.07 s, p99 3.5 s to 1.4 s.
- Codex p99 rose from 1.7 s to 6.3 s. Open times did not fall for either agent: median Toad last
  line 6.1 s to 10.9 s (claude), 4.2 s to 8.6 s (codex).
- The browser arms ran on a shared machine: load average 13 to 17 (1 min) and 26 to 32 (15 min).
  No arm ran alone. This table does not show a before/after gain in the browser.
- The earlier pre-fix run (above, from 5eb100ac) gave claude 4.0 s and codex 1.1 s pooled p99,
  close to the pre-fix arm here.

### Decision

Rule (#730): build the pool only if the open-time loop lag p99 is well above the normal lag from
other work (the `session.list` poll and the sweep).

- Normal lag after the fix: p99 62 to 65 ms with the fleet page open and no view. Idle p99 in the
  in-process run is about 0.1 s.
- In-process after the fix: open p99 0.17 to 0.19 s, p50 about 1 ms. That is 2 to 3 times the
  normal lag, not well above it. A pool moves only the scan's share of this. The research measured
  19 to 26 ms in a process against 90 to 122 ms in a thread, for the scan alone.
- Browser arm after the fix: p99 1.4 s (claude) and 6.3 s (codex). That is well above normal. But
  the arm ran under shared load, shows no before/after gain, and does not reproduce in the
  in-process run that has the same daemon work. The scan is not its measured cause, so a pool
  would not remove it.

Result: the rule is not met on the in-process measurement. The browser arm meets the threshold,
but it does not point at the scan. Decision: do not build the scan pool. Before #730 closes,
rerun the browser arm alone on a quiet machine, interleaved, with 10 opens per agent. If the open
p99 stays above 1 s and the daemon loop is still the source, file a ticket for that residual.
Do not file it for the pool.

### Caveats

- One machine, shared load, synthetic transcripts, fake codex, a fake claude ACP stand-in.
- The browser arm is 5 opens per agent. Its codex result is not explained.
- The in-process arms are 3 opens each, claude only.

## Browser A/B (#732)

Date: 2026-11-27. Issue: #732. Before: 0dfcab16. After: origin/main (db3ec39d, which includes
9f82cfec). Question: does the cold Conversation preview on main time out? The #730 browser arm
saw previews at 5.0 to 5.9 s on all 10 after-fix opens. The bridge waits at most `RECENT_WAIT`
(5.0 s) and then returns 504 "the daemon did not answer in time".

### Method

- Two isolated instances, one per worktree, from the `verify` skill (`vh up`). Fake codex and agy.
  A claude-agent-acp stand-in (`fake_claude_acp.py`) in each instance's `bin/`, the same file in
  both arms.
- Synthetic transcripts from the #730 generator: text only, no compaction marker. Claude 153 MB
  (about 119k records), codex 90 MB (about 109k records). Each open is a new session, with the
  same seed in both arms.
- Order: for k = 1 to 10: claude before, claude after, codex before, codex after. One open at a
  time. 40 opens in all.
- The open is the #730 one (`open.mjs`), with the `/recent` response body captured through
  `Network.getResponseBody` and classified: `recent` (a reply with `result.recent`), `timeout`
  (the 504 body), or other.
- Loop lag: `daemon.ping` at 10 Hz over each window (click to Toad's last line, plus 2 s). Every
  per-ping file is in `/tmp/hage-732/pings-before/` and `/tmp/hage-732/pings-after/`.
- Load gate: before each open, a 1-min load above 8 waits. The budget was 30 min for the whole run.
- Not measured: the daemon time of `session.watch` (the daemon log has no per-call timing), and
  Toad's first line (the "Synthetic" row check did not fire, as in #730). Toad's last line and the
  ready time are measured.

### Load

The gate waited 1 806 s in all (the first open waited 1 565 s, the budget ended on the fourth
wait). The 1-min load before the opens was 6.5 to 20.9. 17 of 40 opens started above 8 (8 of 20
before, 9 of 20 after: about the same in both arms). The quiet machine the #730 rule asks for was
not available, so the run is under shared load, as the #730 run was.

### Results

Ten cold opens per row. Preview p50 covers all replies, the 504 included. Ping values are pooled
over each row's windows, in ms.

| Arm | Agent | Timeouts | Preview p50 ms | Toad last p50 ms | Toad last p90 ms | Ready p50 ms | Ping p50 | p90 | p99 | max |
|---|---|---|---|---|---|---|---|---|---|---|
| before | claude | 2/10 | 4544 | 5846 | 8201 | 5834 | 419.2 | 1751.0 | 2469.1 | 2773.0 |
| before | codex | 0/10 | 3564 | 4799 | 5483 | 4810 | 244.8 | 924.3 | 1495.9 | 1713.9 |
| after | claude | 1/10 | 3722 | 3758 | 4691 | 3758 | 4.1 | 351.5 | 785.4 | 1071.0 |
| after | codex | 0/10 | 3342 | 3376 | 4014 | 3376 | 2.9 | 390.1 | 844.8 | 1340.6 |

### Verdict

No regression. The after arm did not time out more than the before arm: 1 of 10 claude and 0 of
10 codex, against 2 of 10 and 0 of 10. Three timeouts in 40 opens, all claude, is not a difference
at this sample size. The #730 result of 5.0 to 5.9 s on all after-fix previews did not reproduce.
The answered after previews were 2.7 to 4.6 s in this run.

The loop lag is much lower after the fix. The pooled claude ping p99 is 785 ms after, against
2 469 ms before. Per open, the ping p99 is above 1 s in 16 of 20 before opens and 1 of 20 after
opens. Toad's last line comes earlier in the after arm (claude p50 3.8 s against 5.8 s, codex 3.4 s
against 4.8 s).

The #730 decision rule is not met. It needs the after p99 above 1 s with the daemon loop as the
source. The pooled after p99 is below 1 s for both agents.

Cause of the timeouts: not established. The three timeouts are all on claude, and two of them
(before 4 and before 7) fall in windows with a loop stall (p90 2.0 s and p50 1.4 s). The third
(after 7) came with a ping max of 1.07 s, so the loop lag does not explain it alone. No daemon
timing of `session.watch` exists to check it. No diagnosis was run, since there is no regression to
find.

### Per open

| Arm | Agent | k | Load 1-min pre-open | Preview | Preview ms | Toad last ms | Ready ms | Ping n | p50 | p90 | p99 | max |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| before | claude | 1 | 7.49 | recent | 4142 | 5738 | 5738 | 77 | 147.9 | 1234.4 | 1423.1 | 1436.9 |
| before | codex | 1 | 7.8 | recent | 3805 | 4872 | 4872 | 69 | 99.1 | 694.1 | 976.8 | 1035.7 |
| before | claude | 2 | 7.6 | recent | 4561 | 5548 | 5548 | 76 | 325.9 | 1307.7 | 1518.3 | 1539.2 |
| before | codex | 2 | 7.08 | recent | 3373 | 4417 | 4417 | 65 | 118.1 | 588.9 | 835.6 | 895.9 |
| before | claude | 3 | 6.99 | recent | 4630 | 5944 | 5921 | 80 | 314.8 | 1719.6 | 1859.2 | 1888.6 |
| before | codex | 3 | 7.31 | recent | 3535 | 4662 | 4684 | 66 | 199.1 | 684.2 | 973.0 | 1033.8 |
| before | claude | 4 | 7.09 | timeout | 5033 | 5973 | 5973 | 79 | 268.1 | 2047.9 | 2438.7 | 2491.6 |
| before | codex | 4 | 7.37 | recent | 3216 | 4414 | 4434 | 64 | 198.3 | 1088.1 | 1429.5 | 1483.8 |
| before | claude | 5 | 6.74 | recent | 4527 | 6044 | 6022 | 80 | 249.5 | 1155.6 | 1516.8 | 1523.5 |
| before | codex | 5 | 7.17 | recent | 3963 | 5444 | 5496 | 74 | 353.7 | 1210.9 | 1603.2 | 1651.7 |
| before | claude | 6 | 7.43 | recent | 4425 | 5747 | 5747 | 77 | 485.4 | 1755.7 | 1942.9 | 1958.7 |
| before | codex | 6 | 7.22 | recent | 3569 | 4726 | 4748 | 67 | 361.0 | 771.6 | 952.6 | 1011.0 |
| before | claude | 7 | 20.91 | timeout | 5542 | 12037 | 12083 | 140 | 1361.6 | 2346.0 | 2738.1 | 2773.0 |
| before | codex | 7 | 16.92 | recent | 3965 | 5831 | 5975 | 79 | 323.6 | 1127.2 | 1646.2 | 1713.9 |
| before | claude | 8 | 16.2 | recent | 4097 | 5311 | 5311 | 73 | 420.2 | 1464.8 | 1604.7 | 1663.3 |
| before | codex | 8 | 11.74 | recent | 2719 | 4146 | 4168 | 61 | 210.7 | 753.5 | 1245.5 | 1299.4 |
| before | claude | 9 | 12.9 | recent | 4093 | 5443 | 5421 | 75 | 372.1 | 1716.0 | 1948.1 | 1960.3 |
| before | codex | 9 | 11.17 | recent | 3601 | 4928 | 4950 | 69 | 351.5 | 1286.4 | 1472.4 | 1513.4 |
| before | claude | 10 | 10.39 | recent | 5072 | 7775 | 7775 | 97 | 406.0 | 892.4 | 1062.1 | 1096.2 |
| before | codex | 10 | 10.12 | recent | 3559 | 5395 | 5395 | 75 | 313.5 | 760.1 | 1176.6 | 1192.6 |
| after | claude | 1 | 8.17 | recent | 3496 | 3533 | 3533 | 55 | 1.8 | 10.2 | 222.0 | 275.1 |
| after | codex | 1 | 7.86 | recent | 3606 | 3639 | 3639 | 56 | 1.5 | 127.6 | 469.7 | 524.4 |
| after | claude | 2 | 7.43 | recent | 3483 | 3514 | 3514 | 55 | 1.8 | 34.7 | 180.7 | 234.7 |
| after | codex | 2 | 6.92 | recent | 3260 | 3292 | 3292 | 53 | 0.7 | 250.4 | 599.1 | 651.1 |
| after | claude | 3 | 6.66 | recent | 3215 | 3263 | 3240 | 52 | 1.8 | 39.5 | 188.2 | 239.1 |
| after | codex | 3 | 7.55 | recent | 3924 | 3965 | 3965 | 59 | 29.3 | 153.6 | 485.6 | 543.0 |
| after | claude | 4 | 6.94 | recent | 3794 | 3833 | 3833 | 59 | 2.3 | 95.4 | 303.3 | 361.3 |
| after | codex | 4 | 6.84 | recent | 2695 | 2731 | 2731 | 47 | 1.0 | 138.1 | 290.0 | 304.1 |
| after | claude | 5 | 6.52 | recent | 3650 | 3683 | 3683 | 57 | 76.6 | 297.9 | 469.4 | 529.6 |
| after | codex | 5 | 7.87 | recent | 3425 | 3459 | 3459 | 54 | 1.1 | 319.3 | 773.1 | 826.1 |
| after | claude | 6 | 7.45 | recent | 4583 | 4629 | 4629 | 66 | 3.7 | 398.6 | 743.1 | 783.4 |
| after | codex | 6 | 7.52 | recent | 4373 | 4451 | 4423 | 65 | 14.2 | 457.3 | 647.3 | 657.0 |
| after | claude | 7 | 17.7 | timeout | 5046 | 5245 | 5245 | 73 | 12.0 | 477.1 | 999.7 | 1071.0 |
| after | codex | 7 | 15.12 | recent | 2682 | 2716 | 2716 | 47 | 1.2 | 340.4 | 461.3 | 489.1 |
| after | claude | 8 | 13.28 | recent | 4043 | 4076 | 4076 | 61 | 4.6 | 442.0 | 769.3 | 829.3 |
| after | codex | 8 | 10.52 | recent | 3079 | 3117 | 3117 | 51 | 8.8 | 343.1 | 473.5 | 489.7 |
| after | claude | 9 | 11.38 | recent | 4339 | 4419 | 4385 | 65 | 15.7 | 466.5 | 854.5 | 910.1 |
| after | codex | 9 | 10.59 | recent | 2837 | 2886 | 2862 | 49 | 2.8 | 544.1 | 760.6 | 787.5 |
| after | claude | 10 | 10.06 | recent | 2933 | 3242 | 3218 | 53 | 148.1 | 487.9 | 651.5 | 703.5 |
| after | codex | 10 | 10.89 | recent | 3517 | 3570 | 3544 | 56 | 46.6 | 843.9 | 1285.5 | 1340.6 |

Raw data: `res-before.jsonl`, `res-after.jsonl` and the ping files, outside the repo.

### Caveats

- One machine, shared load (above 8 for 17 of 40 opens), synthetic transcripts, fake codex and
  a fake claude ACP stand-in. Toad is real.
- Not measured: daemon-side `session.watch` time, and Toad's first line.
- Ten opens per row. A 1-of-10 count is not a rate estimate.

# Fleet row events: cost before and after #733

Measured 2026-11-28 on a Mac, on an isolated in-process daemon built from the branch
(`app/tests/bench_session_list.py`, scratch `HOME` and `HAGE_HOME`, nothing of the live daemon).
2,500 claude, omp, pi and codex rows, every tenth with a recent activity time, so 250 rows fall
in the 7 d window. Each run is 5 min. Each page reads its asks every 2 s, every row at its full
read interval, and the rows each `sessions.changed` hint names. One row is described every 10 s
(a hinted change). The daemon sweeps every 60 s. A ticker that wakes every 10 ms measures how
late it wakes: that is how long a `daemon.ping` waits behind the loop.

- **Before**: the base of the branch. A full read every 60 s.
- **After**: #733. A full read every 10 min, and the sweep's world check.

```
uv run --directory app python tests/bench_session_list.py --rows 2500 --recent-every 10 \
  --hinted 300 --change-every 10 --sweep-every 60 --full-every 60|600 --tabs 1|3
uv run --directory app python tests/bench_session_list.py --rows 2500 --recent-every 10 --world-check 10
```

## Page reads, 5 min (first run)

|                              | 1 tab before | 1 tab after | 3 tabs before | 3 tabs after |
|------------------------------|-------------:|------------:|--------------:|-------------:|
| full reads (all tabs)        | 5            | 1           | 15            | 3            |
| full read p50 (ms)           | 145          | 95          | 220           | 705          |
| hint reads (all tabs)        | 29           | 29          | 87            | 90           |
| hint read p50 / p90 (ms)     | 56 / 295     | 33 / 40     | 87 / 277      | 89 / 167     |
| bytes per full read          | 385 KB       | 385 KB      | 385 KB        | 385 KB       |
| bytes per hint read          | 1.5 KB       | 1.5 KB      | 1.5 KB        | 1.5 KB       |
| **bytes per tab, 5 min**     | **1.97 MB**  | **0.43 MB** | **1.97 MB**   | **0.43 MB**  |
| daemon CPU                   | 1.9 %        | 1.2 %       | 2.7 %         | 2.5 %        |
| ping lag p50 / p90 (ms)      | 1.0 / 1.1    | 1.0 / 1.1   | 1.1 / 1.1     | 1.0 / 1.1    |
| ping lag p99 / max (ms)      | 17.3 / 507   | 2.4 / 121   | 5.9 / 1480    | 6.4 / 2165   |
| sweep p50 / max (ms)         | 629 / 830    | 460 / 482   | 456 / 507     | 580 / 708    |

Bytes per tab are the `session.list` replies (the asks reads are the same on both sides). In
5 min the after run makes the one full read at the page's start; over 10 min a tab reads about
0.385 MB per full read plus 1.5 KB per hint, against 3.85 MB before.

The 3-tab after full read p50 (705 ms) and the 3-tab lag max (1480 and 2165 ms) did not come
again in the 10-minute runs below, on either side; these 5-min runs shared the machine with
other work. Read the 10-minute runs for the 3-tab case.

## Three tabs, 10 min

Run again with the branch cache fix (a hinted read and the sweep no longer replace the cache of
git branches, so a full read does not read each branch again). One process at a time, before
(the base tree, `git archive b3228484`, with this bench) between two after runs. The bench names
the five longest ticker stalls and each sweep and read that ran during them (`stalls`), and
gives the start and time of each full read (`fullReadsAt`).

```
uv run --directory app python tests/bench_session_list.py --rows 2500 --recent-every 10 \
  --hinted 600 --change-every 10 --sweep-every 60 --full-every 60|600 --tabs 3
```

|                              | before   | after (1) | after (2) |
|------------------------------|---------:|----------:|----------:|
| full reads (all tabs)        | 30       | 3         | 3         |
| full read p50 / max (ms)     | 177 / 259 | 165 / 263 | 190 / 193 |
| hint reads (all tabs)        | 177      | 177       | 177       |
| hint read p50 / p90 (ms)     | 64 / 95  | 66 / 96   | 65 / 95   |
| **bytes per tab, 10 min**    | **3.94 MB** | **0.48 MB** | **0.48 MB** |
| daemon CPU                   | 2.1 %    | 1.8 %     | 1.7 %     |
| ping lag p50 / p99 (ms)      | 1.0 / 2.1 | 1.0 / 2.1 | 1.0 / 2.1 |
| ping lag max (ms)            | 126      | 237       | 154       |
| sweep p50 / max (ms)         | 418 / 425 | 433 / 518 | 489 / 514 |

- **Full reads.** The three tabs start together on both sides, so their first reads overlap
  (`fullReadsAt`: all three start in the first 0.1 s). Overlapped, they take 160 to 263 ms after
  and 181 to 259 ms before; the later reads before, which do not overlap, take 110 to 257 ms.
  The overlap does not slow a full read here.
- **Lag max: the sweep.** On both sides each of the five longest stalls falls inside a sweep,
  and in nine of the ten after stalls nothing else ran. Before, the stall in a sweep is 123 to
  126 ms; after, 147 to 168 ms. The 25 to 40 ms more is the world check's part on the loop: it
  lists the rows, makes the 7 d window cut and reads the pending asks; the rest runs in a thread.
- **The after (1) max of 237 ms** is the sweep at 60 s together with the three tabs' hint reads
  of one row (44, 72 and 101 ms): the bench's change every 10 s also fell at 60 s, and each tab
  read its hint while the sweep still ran. The first sweep sends no world hint (it has nothing to
  compare with).

## The sweep's added time

`--world-check 10`: ten sweeps with the world check and ten without, alternated, in one process.

|                       | p50 (ms) | max (ms) |
|-----------------------|---------:|---------:|
| sweep with the check  | 1032     | 2029     |
| sweep without         | 912      | 1772     |
| the check alone       | 107      | 453      |

The check reads 250 rows (the 7 d window and what a drawn row needs). It lists the rows and makes
the window cut on the loop; `resumable`, the liveness, the pids and the branch are read in a
thread (`asyncio.to_thread`). It adds about 0.1 s to a sweep that takes about 1 s here.

The sweep time differs between runs (0.46 s to 1 s for the same rows): the runs share the machine,
and the 3-tab runs read rows during the sweeps.

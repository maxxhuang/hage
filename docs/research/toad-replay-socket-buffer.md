# The replay's socket turns under machine load (#875)

Date: 2026-12-05.

The question: after the page socket (#839), why do some Toad Conversation views still take 10 to
60 seconds to open when the machine is busy?

The answer: the replay waits in the daemon's Unix socket. macOS gives a Unix stream socket an
8 KiB send buffer (`net.local.stream.sendspace` 8192), and hage set none. A replay of a few MB
then went from the daemon to `hage acp-proxy` in hundreds or thousands of turns. On a quiet
machine a turn costs microseconds. Under load each turn waits until both the daemon loop and the
proxy get a CPU. #875 sets a 4 MiB send buffer on each connection the daemon accepts, and the
replay keeps only the last command list.

## Live trace

`HAGE_TRACE_OPENS=1` on the owner's hage web, 133-145 opens from 2026-12-03 13:24 to
2026-12-04 23:00 (+0800). Machine load 70-220 on 12 cores for much of that time.

| step | p50 | p90 | max |
|---|---|---|---|
| whole open (click to ready) | 3.0 s | 14.6 s | 59.8 s |
| replay `send` (`writer.write` + `drain()`) | 24 ms | 4.9 s | 47.8 s |
| replay `queued` (daemon loop lag) | 7 ms | 0.9 s | 3.7 s |
| journal + transcript read | 22 ms | 0.6 s | 5.7 s |
| page request (post to reply) | 80 ms | 1.0 s | 6.4 s |
| frame load | 163 ms | 0.4 s | 1.1 s |

`send` was the largest step in 11 of the 15 slowest opens (47.8 s of the 59.8 s open). A p50
open is Toad CPU work: the spare's screen after bind, the proxy start and the paint of the
latest slice. The browser connection pool is no longer in the path.

## Why the replays were large

`available_commands_update` made most of the bytes. In the journal of the 59.8 s open, 246 of
the last 250 entries were command lists of 96 KB each (23.7 MB). Only 2 of 284 lists equalled
the one before, so a check at journal write would not remove them. Toad replaces its command
list on each update (`toad/widgets/conversation.py`, `on_acp_available_commands_update`), so
only the last list has an effect. `journal.folded()` now keeps only the last one, as it already
did for `usage_update`. Over the 24 traced sessions that still had a journal, the old lists were
32 % of the replay bytes.

## Bench

Two processes, asyncio streams as the daemon and the proxy use. Each event loop is busy 20 ms of
every 30 ms, to act like a starved process. Machine load 5.

| payload | default buffer: drain | 4 MiB `SO_SNDBUF`: drain |
|---|---|---|
| 2 MB | 4.6-6.7 s | 0 ms (wall 0.09-0.10 s) |
| 6 MB | 3.7-20.4 s | 22-32 ms (wall 0.10-0.21 s) |

With only the sender busy, the default buffer took 5-35 ms. Both sides must be starved, which
fits the live data: fast at p50, seconds under load. A 4 MiB `SO_RCVBUF` on the reader alone
changed nothing on macOS. The sender's buffer is the limit.

## Isolated A/B

Two isolated instances (`origin/main` and the branch), the same synthetic journal: 40 command
lists of about 96 KB and 170 other updates. A reader on the daemon socket ran a busy loop (20 ms
of every 30 ms) and asked the replay as the proxy does (`fold`, `limit` 250, `fromCompaction`).
Both daemons ran at background QoS (`taskpolicy -b`). Machine load 10-19.

| case | base | branch |
|---|---|---|
| replay size | 4.14 MB, 210 updates | 0.30 MB, 171 updates |
| `send` p50 / p90, 10 pairs | 122 / 176 ms | 0.1 / 0.2 ms |
| `handler` p50, 10 pairs | 225 ms | 47 ms |
| `send` p50, same 4.1 MB in both (buffer only), 5 pairs | 168 ms | 1.1 ms |

The 170 updates that are not command lists were equal in order and text, and the branch kept
only the last command list. With the same bytes, the reader's own wall time still followed the
4 MB read (p90 399 ms on the base, 299 ms on the branch). The buffer frees the daemon. The
reader's time then depends on its own CPU, and the smaller replay is what shortens it. At this
low load a daemon turn was cheap. The live gain depends on the daemon's loop lag, which was up
to 1 s per turn at load 100-200.

## Platforms

On Linux the kernel caps the asked size at `net.core.wmem_max` (default about 208 KiB), which is
still about 26 times the macOS default. The kernel holds the memory only while bytes are unread,
so an idle connection costs nothing. A client that stops reading can hold up to 4 MiB.

## Expected effect

Derived from the live records, not yet measured live: `send` p90 from 4.9 s to 0.1-0.3 s, whole
open p90 from 14.6 s to about 10 s, max from 60 s to about 25 s. p50 does not change. The
`replay.daemon.bytes` field in the open trace now gives the replay size, so a later live trace
can show the send time for each MB.

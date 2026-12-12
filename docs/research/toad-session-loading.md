# Faster Toad session views

Research date is 2026-11-13. This note covers the checked-out hage code and the installed Toad source. Recommendations are design proposals. No implementation changes are included.

Follow-up experiments on 2026-11-14 are in [Toad session loading experiments](toad-session-loading-experiments.md). They include repeated rendering and browser trials, a captured realistic replay, memory observations, and an Arena selection. Those results supersede the unmeasured loading proposals below.

## Current behavior

The browser already keeps up to three Toad views alive. The current view counts toward that limit. The browser removes parked views after ten minutes by default. The **Keep a hidden conversation** setting permits one to 240 minutes. The count of three is fixed in the code. The browser keeps each iframe under `body`, at its existing size, so a return needs no replay or resize. See [the eviction rule](../../app/src/hage/web/static/conversation.js#L67), [the cache settings](../../app/src/hage/web/static/conversation.js#L141), and [frame placement](../../app/src/hage/web/static/conversation.js#L394).

The web server keeps one textual-serve server per session. Each browser WebSocket starts a separate Toad app and ACP proxy. A second browser tab therefore adds another app and proxy, even when it shows the same session. When the socket closes, textual-serve stops that app. Hage stops the server after 30 seconds with no sockets. Increasing that server timeout alone cannot preserve the app's rendered history. See [the server lifecycle](../../app/src/hage/web/conversation.py#L1) and [the socket accounting](../../app/src/hage/web/conversation.py#L184).

Installed source confirms this distinction. `textual_serve/server.py:329` creates an `AppService` for each WebSocket. Lines 341 and 351 stop it. `textual_serve/app_service.py:94` starts its subprocess. These files are under the installed `batrachian-toad/lib/python3.14/site-packages` directory.

The proxy requests folded history, from the last compaction, with an approximate limit of 250 updates. Full history disables both the compaction cut and the limit. The daemon applies the limit after it reads the journal, reads the transcript prefix, and folds journal entries. A lower limit therefore reduces Toad work but does not eliminate daemon parsing. See [the replay request](../../app/src/hage/acp_proxy.py#L379), [the daemon replay](../../app/src/hage/daemon.py#L5055), and [the transcript reader](../../app/src/hage/daemon.py#L5134).

The 250-update limit is not a byte limit or a strict count. The daemon moves the start backward to preserve tool-call spans. One large tool output or message can still be expensive. See [the cut algorithm](../../app/src/hage/daemon.py#L329).

## Existing measurements and their limits

These are historical measurements from the local research record, not new measurements from this task. See [Toad session-view notes](../../knowledge/toad-as-session-view.md).

- A 701-update replay took 0.06 seconds for daemon delivery and 13.2 seconds in headless Toad. The last five user turns took 1.6 seconds. The last 15 took 3.7 seconds. This measurement preceded the current fold and limit.
- A later loop-session copy had 7,655 updates and 3.36 MB. Folding reduced this to 276 updates and 1.38 MB. The limit reduced it to 250 updates and 1.22 MB. The recorded daemon cost was less than 0.5 seconds.
- An early web test recorded about 90 MB for each Toad app and about 28 MB for its proxy. Current UI text instead says about 90 MB including the proxy. These statements conflict. Use fresh process-tree measurements before setting a memory budget.

Installed Toad source supports the rendering-cost explanation. `toad/widgets/conversation.py:1494` mounts each new widget and requests a prune after refresh. It does not expose a history batch operation there. The current hage patches do not add one. See [the patch file](../../app/src/hage/web/toad_patch/sitecustomize.py).

## Fresh memory estimate

An isolated headless run used installed Toad 0.6.20, Textual 8.2.7, hage's Toad patches, and a 100-column by 35-row screen. Each run used separate temporary XDG folders and a fake ACP agent. No hage daemon or real agent session was used. One sample was taken for each size. These are peak resident-memory values for the Toad process, from macOS `resource.getrusage`, not steady-state memory or complete process-tree totals.

| Synthetic history | Toad peak memory | Retained widget count |
|---|---:|---:|
| No history | 96.3 MiB | 38 |
| 50 mixed updates | 107.0 MiB | 213 |
| 250 mixed updates | 152.9 MiB | 541 |

Each pair contained a Markdown response and a completed tool card with output. The probe waited until the final response appeared in a Markdown widget, then let the app settle for one second. Each run exited successfully. The sandbox blocked the unrelated file-watcher FSEvents stream, which printed an exception. Therefore these samples support a memory estimate for a rendered conversation only. They do not validate normal file-watch behavior, web transport, input readiness, idle CPU, or cold-open latency. The machine had 12 logical CPUs and a load average near six. No timing comparison was made.

The local probe is `.audit/toad-memory-probe.py`. Run it with the installed Toad Python, a temporary directory as its second argument, and isolated `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, and `XDG_STATE_HOME`. Its first argument is the number of pairs, so 125 means 250 updates. Set `PYTHONPATH` to `app/src/hage/web/toad_patch`.

Use 200 to 300 MiB per retained view as a provisional backend planning allowance. This allowance includes assumed proxy and server overhead above the observed app peak. It is not a measured whole-view total. Browser iframe and terminal memory is additional. Large outputs can exceed this allowance.

| Retained views per browser tab | Estimated backend memory | Increase from three views |
|---|---:|---:|
| 3 | 600 to 900 MiB | Baseline |
| 5 | 1,000 to 1,500 MiB | 400 to 600 MiB |
| 8 | 1,600 to 2,400 MiB | 1,000 to 1,500 MiB |
| 10 | 2,000 to 3,000 MiB | 1,400 to 2,100 MiB |

The table assumes a different session for every retained view and one browser tab. Additional tabs can share a server but still create another app and proxy. A full process-tree and browser measurement is required before enforcing these values as a budget.

## Keep more views ready

A fixed upper count with least-recently-used eviction is the smallest useful extension. Make the count configurable. Keep the existing on-demand startup. Do not create unused views merely to fill the count. The existing browser code already selects the least recently viewed parked frame for removal.

For a user who moves between six active sessions, a limit of six avoids repeat replay after each visit. Keeping those six indefinitely also removes the ten-minute expiry miss. This improves returns to loaded sessions. It does not improve the first visit, a page reload, or recovery after a lost socket.

Count alone cannot provide a strict memory limit. Toad retains widgets, tool data, and Markdown state. Their sizes vary with the conversation. A later extension can impose a measured process-memory budget as well as a count. Such a budget must account for all browser views of each session. The current backend tracks server sockets but not which browser page owns each app.

## Reduce first-load work

1. Start with a smaller recent history window. Preserve complete messages and required tool-call state. A last-few-turns option is clearer to users than a raw update count. Add a byte or text-size target for large outputs. Keep the current full-history action available.
2. Add an explicit replay-complete signal to a Toad patch. During replay, collect the conversation state and mount blocks in a batch. Render once at the end, then use the normal live path. Textual provides [`App.batch_update`](https://textual.textualize.io/api/app/#textual.app.App.batch_update) to defer screen updates. This requires a prototype because widget mounts and Markdown parsing can still dominate after paint suppression. No speedup is measured here.
3. If daemon timing becomes material, cache the folded recent replay or index the journal tail. Key a cache by session, journal sequence, transcript identity and change state, history policy, and adapter version. Keep only bounded recent output. A serialized-event cache saves parsing but still requires Toad to create widgets.

The existing daemon `lastTurn` option is a possible small prototype. It selects the latest journal turn, but it does not replace a general last-N-turns reader. It can also return no history when the journal has no turn start. See [the cursor rule](../../app/src/hage/journal.py#L120).

Loading older history within the same Toad is more work than the current **Full history** action. That action starts Toad again. A seamless **Load older** operation needs prepend support, scroll anchoring, and tool-state reconciliation. Sending old ACP events into the current append-only flow would place them after newer messages. See [the history action](../../app/src/hage/web/static/conversation.js#L354).

## Other options

A native browser conversation view can keep parsed event data for many sessions and mount only visible rows. It removes one Python Toad app and proxy per view. It also needs hage to maintain Markdown, tool cards, permissions, commands, keyboard behavior, and replay correctness. This is the strongest long-term option if fast navigation across many sessions is a main product requirement. Its implementation cost is much larger than configurable retention.

One shared persistent Toad process per session could remove duplication across browser tabs. textual-serve does not provide that model today. It would need a terminal-state buffer, reconnect support, browser-specific dimensions, and a rule for concurrent input. This approach changes more infrastructure than the current cache and does not remove Toad's first render cost.

A static recent-message preview can give useful content before interactive Toad is ready. Treat the preview as a separate display until the Toad replay completes. This can improve perceived latency without increasing the warm-view count, but it introduces a second renderer.

## Recommended sequence

First, measure cold open, warm return, memory per process tree, and idle CPU with representative short and long histories. Count all server, app, proxy, and browser costs separately.

Then expose the retained-view count and expiry. A trial with five retained views is a reasonable starting proposal. The provisional backend allowance is 1,000 to 1,500 MiB, plus browser memory. Retain views on demand and remove the least recently used hidden view when the count or measured memory budget requires it. Protect the visible view. Do not prestart unused views. Remove time expiry only if the count and memory policy still bounds retention.

Next, reduce the default first-load history and compare complete recent turns against the current 250-update policy. Prototype batch replay only if Toad rendering remains the main delay. Consider a native browser renderer when many-session navigation justifies a larger change.

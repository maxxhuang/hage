# Toad session loading experiments

Date: 2026-11-14.

The goal is to reduce the wait when a person opens a new or unloaded session. This evaluation uses throwaway prototypes. It makes no production behavior change.

## Decision and measurement

Measure cold loading separately from a return to a retained view. Observe actual terminal history and a prompt delivered to a fake agent. Do not use iframe load as the readiness signal. Treat a preview as useful content, not proof of interactive readiness.

Compare five interleaved samples where practical. Keep profile runs separate. Record setup failures and correctness failures. Use isolated agent data and an isolated hage verification instance. No real agent sessions are used.

The source checkout includes unrelated staged changes. Relevant source hashes and the initial revision are recorded in the local experiment folder, `.audit/toad-ux/source-state.json`.

## History selection

A deterministic content check used hage's actual `journal.folded` and `_latest_updates` functions. It compared the current 250-update policy, a 50-update policy, and the last three complete turns. Every variant retained the final answer in these cases.

| Synthetic conversation | Current policy | 50 updates | Three complete turns |
|---|---|---|---|
| 20 normal turns | 200 events, 78 KB | 50 events, 20 KB | 30 events, 12 KB |
| Latest turn has 150 tools | 250 events, latest prompt absent | 50 events, latest prompt absent | 324 events, latest prompt present |
| Latest turn has three 1 MiB tool outputs | 3.22 MB | 3.16 MB | 3.16 MB |

These values are serialized JSON byte counts, rounded in decimal units. They are not latency measurements. The input generator and results are in `.audit/toad-ux/history_policy_probe.py` and `history-policy-results.json`.

Reducing the count alone cannot bound work or preserve complete context. Complete turns preserve context but can exceed the requested event count. Deferring closed tool details is a separate candidate that can preserve their bytes while avoiding initial widget construction.

## Retention policy

A deterministic simulation used the actual browser `ConversationModel.evict` function. The trace repeatedly visits each session in order, with ten seconds between visits, for five rounds.

| Repeated working set | Three retained views | Five retained views | Eight retained views |
|---|---|---|---|
| Three sessions, 15 visits | 12 hits, 3 loads | 12 hits, 3 loads | 12 hits, 3 loads |
| Five sessions, 25 visits | 0 hits, 25 loads | 20 hits, 5 loads | 20 hits, 5 loads |
| Eight sessions, 40 visits | 0 hits, 40 loads | 0 hits, 40 loads | 32 hits, 8 loads |

The count must fit the person's working set to prevent repeated eviction. Five is a trial default, not a universal optimum. A separate return after eleven minutes missed under the current ten-minute expiry and hit with expiry disabled. These are eviction-policy results, not measured browser speedups. See `.audit/toad-ux/cache-policy-probe.cjs` and `cache-policy-results.json`.

## Runtime trials

The controlled rendering trial used installed Toad 0.6.20, Textual 8.2.7, and hage's current patches and configuration. The fixture had 50 complete turns, with 250 normalized events and 350 ACP updates after the proxy's empty chunks. The smaller window retained ten complete turns. Each measured process used an isolated empty project. The directory watcher was disabled equally in every headless variant after sandbox watcher failures during setup.

The timer starts before `ToadApp` construction, after Python and Toad imports. It ends when the latest response appears in the composed terminal output. This is a headless component measurement. It excludes the daemon, Python imports, web server, browser, and iframe placement.

| Variant | Rendered tail, median | Range | Toad peak RSS, median |
|---|---:|---:|---:|
| Current replay | 2.737 s | 2.422 to 3.743 s | 157.2 MiB |
| Ten recent turns | 0.909 s | 0.879 to 1.129 s | 110.5 MiB |
| Batch repaint | 2.063 s | 2.028 to 2.102 s | 141.7 MiB |
| Deferred closed tool content | 2.115 s | 2.020 to 2.678 s | 147.1 MiB |
| Batch and deferred tool content | 1.649 s | 1.586 to 1.937 s | 136.0 MiB |

There are five successful interleaved samples per variant. The same-history combined variant reduced median render time by 40%, with no overlap between its range and the baseline range. The smaller window removes 40 of the 50 turns, so its result is not the same work. Deferred tool content alone overlaps the baseline range and has a less certain separate benefit.

Every successful sample observed the composed final response, a prompt received by the fake agent, a live reply, and the last tool's full output after expansion. There were 26 primary attempts. One baseline attempt showed the history but did not deliver an immediate Enter and is excluded from the successful timing summary. A supplemental baseline run supplies the fifth success. The initial synthetic input method assigned text directly and interacted with Toad's suggestions. It does not establish faithful keyboard readiness. The later captured-session trials below use actual key events and exact prompt comparison.

A separate baseline profile recorded 98 screen layout refresh calls. Cumulative time in `screen._refresh_layout` was 3.442 seconds in that profiled run. Stylesheet application and compositor arrangement were also prominent. These times overlap and must not be added. The evidence identifies repeated widget construction, style, layout, and paint as substantial CPU work in this fixture. The machine had twelve logical CPUs and load averages near five. Profile runs are excluded from the timing table.

The first large-output combined trial also failed an immediate Enter check after rendering the tail. Diagnostics found asynchronous focus, stale completion suggestions after direct text assignment, and a shell-mode trigger while typing a command-like prefix. The corrected instrument types a natural-language prompt through real key events and checks the exact received text. Failed setup and diagnostic runs remain in the local evidence; they are not counted as fast successes.

Raw records, the profile, a replay script, and the full headless report are in the local `.audit/toad-ux/replay/` folder. These results do not establish a 40% browser speedup.

## Captured slow-loading session

The user authorized a read-only snapshot of one slow-loading session. The snapshot is retained only in ignored local evidence. No prompt was sent to the original session. Its 5.10 MB journal contained 1,008 events. The actual fold and cut functions reduced it to 690 selected events, despite a requested limit of 250. The cut preserves long tool-call spans. Actual proxy conversion produced 689 ACP updates and 3.93 MB. The snapshot had no transcript prefix or compaction boundary. Adapter command-key metadata was checked and produced the same converted fixture.

The replay test appended two verification events to this fixed fixture. Both variants received identical bytes and event order. Tests used the same isolated headless setup described above. Five baseline and five combined runs were interleaved.

| Captured replay | Rendered tail, median | Range | Toad peak RSS, median |
|---|---:|---:|---:|
| Current behavior | 9.397 s | 8.550 to 10.931 s | 365.7 MiB |
| Deferred tool content and batch repaint | 1.972 s | 1.941 to 2.286 s | 167.3 MiB |

All ten runs passed exact typed-prompt receipt, a live reply, and full per-tool state equality. The render-time reduction was 79%, and the process peak-memory reduction was 54%, in this captured replay. These measurements exclude browser startup and transport. Their scope is Toad rendering after construction begins, not the original browser's total load time.

A second comparison interleaved five runs of deferred tool content alone with five combined runs. Deferred tool content took 2.603 seconds median, with a range of 2.444 to 2.737 seconds. The combination took 2.016 seconds median, with a range of 1.919 to 2.054 seconds. The additional batch step reduced the median by 0.587 seconds, or 23%, in that comparison. Every run checked an original tool card's complete output after expansion. One batch-only diagnostic took 9.156 seconds; one sample cannot establish a separate batch-only benefit for this fixture.

The main improvement for this case comes from not constructing the hidden contents of closed tool cards. Batching then removes additional repeated layout and paint work. The combined prototype retains the replay rather than reducing the history to obtain its result.

The correctness instrument also rejected a deliberately damaged fixture after nonempty tool content was removed. The observed failure was the expected retained-tool-data mismatch. This checks that the comparison does not merely accept an empty or skipped replay.

## Browser, cache, preview, and motion

An isolated hage verify instance used five fake-agent sessions and actual headless Chrome. Five browser trials per retention limit alternated their order. Each trial selected A, B, A, C, D, E, A. The page was already loaded, and backend servers could remain inside their 30-second idle grace. These are unloaded-view measurements, not guaranteed cold-machine measurements.

| Browser measurement | Three retained views | Five retained views |
|---|---:|---:|
| First unloaded view, visible median | 1,438 ms | 1,620 ms |
| Return after five sessions, visible median | 1,950 ms | 300 ms |
| Return after five, visible range | 1,153 to 2,368 ms | 257 to 338 ms |
| Backend process RSS, median | 807 MiB | 1,065 MiB |

The first-load ranges overlap. Retention does not demonstrate a first-load improvement. It avoids rebuilding an evicted app on the return. Both memory samples included five servers during idle grace. The measured extra 257 MiB covers two additional apps and proxies. A steady three-server comparison would add an estimated 145 MiB to the difference, for about 400 MiB total. That steady-state difference is inferred, not directly measured. RSS sums can count shared pages twice and exclude browser memory.

A recent-text preview from the existing last-turn journal endpoint appeared in 49 to 65 milliseconds at the first unloaded view, using the medians from the two groups. It showed the first actual assistant text in the latest turn. It did not establish selection of the latest final answer or input readiness.

A separate five-pair warm-switch control measured normal motion against the existing reduced-motion path. Visible content took 315.6 milliseconds median with normal motion and 88.3 milliseconds with reduced motion. The ranges were 253.3 to 357.5 milliseconds and 83.7 to 120.1 milliseconds. Terminal data was ready in about 22 to 24 milliseconds in both cases. This supports preserving an already open panel during session changes. It does not imply that all animation should be disabled.

The browser matrix initially used a repeated-token screen check as input proof. An independent fake-agent log check invalidated that test. The matrix supports visible-content, cache, and memory results only. A separate real xterm paste and Enter diagnostic subsequently passed exact agent-log receipt and the terminal-response check. That single diagnostic is not an input-latency benchmark.

The ten successful browser timing sequences also recorded 55 sends while a WebSocket was still connecting. Their effect was not isolated. They must be resolved or ruled out as instrumentation effects before a production readiness claim. The two visibility-diagnostic failures and these errors remain in the local evidence. The isolated instance was stopped, and its live-daemon identity check was unchanged.

## Selection

Two independent Arena candidates selected the same general direction. Both preserve history, use deferred closed-tool content plus batch repaint, show a bounded recent-text preview, retain a bounded working set of ready views, and preserve an open panel during switches. Both rejected non-adjacent tool consolidation because final-card equality alone does not prove unchanged chronology. Both rejected a smaller update count as the primary solution.

The independent cross-judge and final synthesis are recorded in the local `.audit/toad-ux/arena/` folder. Production integration is a separate phase. It must add cancellation-safe batch release, explicit socket and replay readiness, stale-selection protection, full tool-content coverage, and measured memory accounting. The current prototypes do not prove a strict memory bound or an integrated end-to-end browser speedup for the combined renderer.

Candidate B is the selected base. The parent and independent judge scored it at 18 of 24, against 16 for A. It has the smaller boundary and avoids unsupported numeric production limits. The synthesis takes A's generation, replay-cursor, and tool-identity checks for stale responses, and its requirement for bounded batches with guaranteed cleanup. These remain integration requirements. The executable fixture preparation also takes A's array validation and exact equality checks while retaining B's ignored-directory output guard.

The final prepared fixture was identical to the captured input, with 689 updates and unchanged ordering. A separate final batch-lazy replay passed exact actual-key input, a live reply, every retained tool state, and a complete original text tool after expansion. That verification composed the tail in 2.709 seconds under later machine load. It is an additional correctness run, not a new paired timing comparison or a latency guarantee. Relevant production source hashes did not change during the experiments. `just scan` passed.

## Recommended implementation sequence

1. Defer construction of closed tool contents while preserving their full data. This produced the largest gain in the realistic case.
2. Add a bounded, cancellation-safe replay batch and compare the integrated browser path. The scratch whole-replay batch is the fastest measured target, but its failure handling is incomplete.
3. Keep an already open panel open during session changes. Show a bounded recent-text preview while a view loads. Measure visible content separately from the ability to send input.
4. Make retained-view count configurable, with five as a trial for a five-session working set. Account for actual process memory and inactive eviction. Do not fill the cache with unused sessions or claim that a count alone bounds memory.

Preserve the current selected history in the first implementation. A smaller history window and non-adjacent tool consolidation are separate product and correctness decisions. They are not required for the measured rendering gain.

Attention. Independent review used `gpt-6-sol`. The review covered artifacts and evidence, not a full transcript audit. Browser connecting errors, input readiness across cold and evicted views, multiple tabs, sustained memory growth, additional tool-content types, and batch failure recovery remain open production checks. This phase produced experiments and a reviewed design only.

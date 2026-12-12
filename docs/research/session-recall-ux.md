# Research: recall of a session's intent on the fleet page

Date: 2026-11-14. No issue yet. Prototypes: [`session-recall-prototypes/`](session-recall-prototypes/index.html).

Evidence tags: **[R]** read in hage's code or docs (file:line); **[M]** seen on an isolated hage
instance (the `verify` skill, fake agents, inference off); **[P]** a primary source, URL given;
**[S]** a secondary source; **[I]** inferred, not measured.

## Question

Max looks at many session nodes on `hage web` at once, and he cannot quickly recall what each
session is about and what it is for. What does a node show now, and why does it fail fast recall?
What does research on glanceable displays and task resumption say? Which node designs could do
better? The prototypes let Max judge the designs by looking.

## Answer

1. **The node has a good "now" cue and a weak "for what" cue.** The Activity line ("≈ editing X")
   is a last-action cue, which is the cue type that doubled resumption success in Parnin & DeLine.
   The goal cue is the Subject: a 2–5 word noun phrase of what the session "has been about". By
   decision, it is not a goal (GLOSSARY.md:389). Its prompt tells the model to lead with "a repo,
   file, system, ticket" (`extensions/inferred/daemon.py:65`). So sibling sessions in one task
   start with the same words ("acme-api retry …", "acme-api capture …"). Scanners read the first
   two words of a line, so the distinctive words come too late. **[R][I]**
2. **The human's own words are almost absent.** The first message shows only when no Description,
   Subject or agent title exists (`fleet.js:1172`). The human's latest instruction is not on the
   row at all. Your own words are the strongest recognition cue for your own intent, and hage
   already reads the transcript that holds them. **[R][I]**
3. **Comparable tools put a goal-like line first and group by what the human must do.** Claude
   Code's agent view groups rows as Needs input / Ready for review / Working / Completed, with a
   one-line summary of what the session "says it's doing" or "the question it's asking". VS Code's
   Inbox mode groups the same way. **[P]**

**Recommendation:** direction **A, Ask card** (what you asked for, now, next or why it needs you),
built in two steps. First, ship **B, Your words**: the human's latest instruction, verbatim, needs
no model. Then add A's model-written "≈ you asked for" line, which reads only the human's turns.
Test both against the current node with the find test and the glance test below.

## 1. What a node shows now

The node is the built-in extension `session-node`. It draws the slot `session-node.node`, and
other extensions add badges, the skills rail and the subagent marks to it.

| Row | Content, in fallback order | Source | Updates | Ref |
|---|---|---|---|---|
| 0 | Agent icon; **session name** (bold, only if one was given); **session id** (mono, always whole) | row `name`, `sessionId` | on rename | `extensions/session-node/page.js:47-79` |
| line | **Description** (human) → **≈ Subject** (model, whole file) → agent's **reported title** → **first message** → folder (last 2 parts) | `x.description`, `ext.inferred.subject`, `ext.prose.title`, `ext.prose.firstMessage`, `cwd` | Subject: when the read prefix is below 75% of the file (`inferred/daemon.py:39`) | `web/static/fleet.js:1172-1174` |
| said | **waiting on you: \<ask title\>** → **≈ Activity** (model, last 12 records) → agent's **last words** in quotes, cut at 80 characters | ask store, `ext.inferred.activity`, `ext.prose.quote` | Activity: when the tail changes | `fleet.js:1181-1183`, `fleet.js:1893-1912` |
| state | `running · 3m` (+ `silent`, start mark, "pulled" reason) | `liveness`, `attention`, `lastActivityAt` | each 2 s poll | `fleet.js:407-419`, `page.js:50-53` |
| marks | Crimson plate (waits on you), solid edge (running), dashed edge (unknown or gone), status glow, violet halo (wrote since last poll), black dot (unseen result), skills rail on the right, subagent marks on the edge | settings `glow*`, `skillsTree` (default `all`), `subagentsTree` | each poll | `style.css:249-267`, `page.js:81` |
| place | Around its task's hub; the hub carries the task name. Order: waits on you, then alive, then by creation time | task, `tier()` | on tier change | `fleet.js:1939-1940` |

Not on the node: repo, git branch, ticket, the human's latest instruction, a goal or next step. The
row has no branch field (`daemon.py`, `store.py` grep). **[R]**

Real screenshots from an isolated instance with fake agents and inference off:
`session-recall-prototypes/shots/real-fleet-wide.png` and `real-nodes-zoom.png`. With inference
off, an unnamed node with no description shows its folder (`hv.XXXX/work`) as the line. This is the
fallback a new user sees before the model lines arrive. **[M]**

### Decisions that bound the design

- #33: a row says what it knows and refuses to claim completion, drift from the task, or a crash.
- #44, #46, #48: model lines are marked `≈`. The Subject is a noun phrase, because the noun-phrase
  shape cut rewording six-fold (`subject-instability.md` §1). At a recompute, the displayed string
  still changes about 82% of the time. The subject itself changes about 8–13% of the time.
- #56: Activity names a window, not a claim; no liveness tense.
- GLOSSARY.md:383-394: the Subject is **timeless** and is **not a goal**. "The app infers no goals,
  because a goal is the one inference nothing on disk evidences." Directions A and E below need a
  decision on this rule (see §5).
- GLOSSARY.md "Description": a human Description is never rewritten. The app never scores it
  against an inferred line.
- `knowledge/agent-output-is-untrusted-html.md`: agent text is untrusted. Build nodes with
  `textContent`. The prompt is a second injection surface.

## 2. Recall questions

| Question when scanning | Fields that answer it now | How well | Reading cost |
|---|---|---|---|
| What was I trying to do here? | Description (rare), else ≈ Subject | Poor. The Subject says the topic, not the aim. Siblings share their first words. A Description is the best answer, but most sessions have none. | High: read every line in full, then compare siblings |
| What is it doing now, or what did it do last? | ≈ Activity, else the last words | Good. A verb phrase with a concrete file or command | Medium: one line, but it competes with the Subject in the same small type |
| Does it need me, and why? | Crimson plate, "waiting on you: \<ask title\>", Needs you strip | Good for asks: one pre-attentive hue. The ask title is a tool call (`Bash: …`), not a reason | Low for "which", medium for "why" |
| Is there a result for me? | Black dot (unseen result) | Weak. A small dot with no text | Low to find, high to understand |
| Which repo, branch or ticket? | Hub task name; cwd only as the last fallback | Poor. No branch or ticket on the node | High: open the panel |
| Which one is this, among siblings? | Session name (only if given), id | Poor without a name. An id is not memorable | High |
| How far along is it? | Nothing on the node; Activity history in the panel | None at a glance | Open the panel |

## 3. Research findings

### Glanceability and pre-attentive features

- Glanceability is "quick intake of visual information with low cognitive effort". Abstraction and
  the choice of colour, shape and symbol are the levers. Matthews, UC Berkeley EECS-2007-56, 2007.
  https://www2.eecs.berkeley.edu/Pubs/TechRpts/2007/EECS-2007-56.html **[P]**
- Single features (hue, size, orientation, motion) pop out in under about 200–250 ms. A
  conjunction of features needs a slow serial search. Healey, "Perception in Visualization".
  https://www.csc2.ncsu.edu/faculty/healey/PP/ **[P]**; Treisman & Gelade, *Cognitive Psychology*
  12:97-136, 1980. https://www.cs.princeton.edu/courses/archive/spring08/cos598B/Readings/TreismanGelade1980.pdf **[P, abstract only]**
- Five factors guide visual search: salience, feature guidance, scene structure, search history,
  and target value. Wolfe & Horowitz, *Nature Human Behaviour* 1:0058, 2017.
  https://search.bwh.harvard.edu/new/pubs/FiveFactors_Wolfe-Horowitz_2017.pdf **[P, abstract only]**
  - For hage: crimson for "waits on you" is a good single-feature channel. Do not add a second
    hue meaning to the same plate. A position that does not move (#116, #122) supports search history.

### Scanning and words

- F-pattern: people read the start of each line. Headings and list items must "start with
  information-carrying words". Nielsen, NN/g, 2006.
  https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content-discovered/ ; Pernice, 2017.
  https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content/ **[P]**
- The first 11 characters of a link often decide whether users understand it. Nielsen, NN/g, 2009.
  https://www.nngroup.com/articles/first-2-words-a-signal-for-scanning/ **[P]**
  - For hage: "acme-api payment retry backoff" spends its first 9 characters on the repo, which
    the hub and the siblings already say.
- Layer-cake scanning: users read headings and read the body only when the heading looks relevant.
  Pernice, NN/g. https://www.nngroup.com/articles/layer-cake-pattern-scanning/ **[P]**
- Recognition is easier than recall because visible cues activate memory. NN/g.
  https://www.nngroup.com/articles/recognition-and-recall/ **[P]**
- Progressive disclosure: core information first, the rest on demand. Nielsen, NN/g, 2006.
  https://www.nngroup.com/articles/progressive-disclosure/ **[P]**
- Information scent: people choose a path by the cues they can see. Pirolli & Card, *Psychological
  Review* 106(4), 1999. https://research.google.com/pubs/archive/25938.pdf **[P, abstract only]**
- Working memory holds about 4 chunks. Cowan, *BBS* 24(1), 2001.
  https://www.cambridge.org/core/journals/behavioral-and-brain-sciences/article/magical-number-4-in-shortterm-memory-a-reconsideration-of-mental-storage-capacity/44023F1147D4A1D44BDC0AD226838496 **[P]**
  - For hage: a card with 4 slots of prose is at the limit. A group of "needs you" items larger
    than about 4 is not held at once.

### Resuming suspended work (the core of "recall the intention")

- Memory for goals: a suspended goal decays. A cue in the environment primes it back. Altmann &
  Trafton, *Cognitive Science* 26(1):39-83, 2002.
  https://dblp.uni-trier.de/rec/journals/cogsci/AltmannT02.html **[P, abstract only]**
- Resumption lag was about twice the normal gap between actions (3.8 s against 1.9 s). Cues seen
  just before the interruption helped. Altmann & Trafton, CogSci 2004.
  https://escholarship.org/uc/item/18b4r661 **[P, abstract only]**
- A warning and a moment to prepare before the interruption made resumption faster. Trafton et al.,
  IJHCS 58(5), 2003. https://interruptions.net/literature/Trafton-IJHCS03.pdf **[P, abstract only]**
- 57% of working spheres were interrupted, and a return cost reorientation. Mark, González, Harris,
  CHI 2005. https://www.interruptions.net/literature/Mark-CHI05-p321-mark.pdf **[P, abstract only]**
- Tasks that are hard to return to are long and complex. Czerwinski, Horvitz, Wilhite, CHI 2004.
  https://erichorvitz.com/taskdiary.htm **[P]**
- Visible cues of a suspended task (windows that are not covered) acted as reminders. Iqbal &
  Horvitz, CHI 2007. https://www.erichorvitz.com/CHI_2007_Iqbal_Horvitz.pdf **[S: the claim is secondhand]**
- Programmers resume by going back to the last stopping point and by restoring the goal, for
  example by reading the task assignment again. Only about 10% of sessions began to edit within 1
  minute. Parnin & Rugaber, *Software Quality Journal*, 2011.
  https://sites.cc.gatech.edu/reverse/repository/resumptionstrategies.pdf **[P, abstract only]**
- Automatic cues of recent activity doubled task success compared with notes only. Users preferred
  a time-ordered cue. Parnin & DeLine, CHI 2010.
  https://www.microsoft.com/en-us/research/publication/evaluating-cues-for-resuming-interrupted-programming-tasks/ **[P]**
  - For hage: a node needs **two** cues, a stable goal cue (the "task assignment") and a
    time-ordered last-action cue. hage has the second (Activity), and has a topic in place of
    the first.

### LLM summaries as status

- Claude Code's `/resume` row: the name you set, else an AI title, summary or first prompt, with
  age and git branch. Accepting a plan replaces the title with one based on the plan.
  https://code.claude.com/docs/en/sessions **[P]**
- Gmail summary cards update with new replies, "keeping all summaries up to date".
  https://workspaceupdates.googleblog.com/2025/05/gemini-summary-cards-gmail-app.html **[P]**
- Slack AI recaps link each summary to its source messages.
  https://slack.com/help/articles/25076892548883-Guide-to-Slack-AI **[P]**
- GitHub tells users to "Review the generated summary carefully" for a Copilot PR summary.
  https://docs.github.com/en/copilot/how-tos/use-copilot-for-common-tasks/create-a-pr-summary **[P]**
- Apple paused news notification summaries after a false summary (BBC complaint), and set AI
  summaries in italics. https://www.theregister.com/2024/12/17/apple_intelligence_bbc_complaint ;
  https://www.engadget.com/ai/apple-pauses-ai-notification-summaries-of-news-alerts-in-latest-ios-beta-195900023.html **[S]**
- No primary study of an "intent + now + next" one-line format was found. The closest evidence is
  the two Parnin papers above.
- hage's own measurement: wording churn is the main instability (82% of recomputes change the
  string), not the subject (`subject-instability.md` §1). A line that a reader uses as a memory
  anchor must change rarely. **[R]**

## 4. Prior art

| Product | First line of a row | State encoding | Goal vs latest activity | Source |
|---|---|---|---|---|
| Claude Code agent view | Session name | Groups: Pinned, Ready for review, Needs input, Working, Completed. Icon colour: animated working, yellow needs input, dim idle, green/red/grey ended | One Haiku line: what it "says it's doing", or "the question it's asking" | https://code.claude.com/docs/en/agent-view |
| Claude Code `/resume` | Name, else AI title, else summary, else first prompt | Age, branch, size | Title from first prompt, later from the accepted plan | https://code.claude.com/docs/en/sessions |
| VS Code agent sessions, Inbox | Session title | Groups: Inbox (questions, approvals, errors, failed checks, results to review), Working, Ready to merge, On hold, Done | Title only on the row | https://code.visualstudio.com/docs/agents/run/sessions/organize-sessions |
| GitHub Copilot agents panel | Task or PR title | Status per session | Detail view shows progress | https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/track-copilot-sessions |
| Cursor background agents | Agent title | Status, with a comment and todos | Todos show progress | https://cursor.com/en/changelog/1-4 |
| Linear | Issue title (human-written) | Status icon; status groups the list and names board columns | Title is the goal; activity is in the issue | https://linear.app/docs/configuring-workflows (search result; 404 at fetch) |
| Chrome tab groups | User-set group name | User-set colour | n/a | https://support.google.com/chrome/answer/2391819 |
| tmux `choose-tree` | One line per session, window or pane, with a key | none | Optional preview of the pane | https://man7.org/linux/man-pages/man1/tmux.1.html |
| Codex cloud, Devin | Not documented in their first-party docs | – | – | https://learn.chatgpt.com/docs/cloud , https://docs.devin.ai/work-with-devin/devin-session-tools |

The common pattern: **a human-written or human-derived title first**, state as a group or a single
colour, and the latest activity as a second, smaller line.

## 5. Design directions

All prototypes use the same 16 synthetic sessions in 4 tasks, hage's colours and fonts, and the
agents' own icons from `app/src/hage/extensions/*/icon.svg`.

| | Direction | Answers | Data | Has it now? | Cost | Risks |
|---|---|---|---|---|---|---|
| A | **Ask card**: fixed slots. "≈ you asked for" (large, first), "now" (Activity), "next" or "needs" (why it waits). Repo, ticket and name in a footer | What was I trying to do; what now; does it need me, and why | New: an **Ask** line, written by a model from the **human's turns only** (first message + later instructions), shape "imperative, 4–9 words, lead with the distinctive thing, not the repo". New: a "needs" reason for an ask (a model line, or the ask title made readable). "Next": the agent's own stated next step from its last words | Description, Activity: yes. Ask, next, needs: no | One more model call per session, at the Subject's cadence. Low on Sonnet (see #45 costs) | Conflicts with GLOSSARY "the app infers no goals". Defence: the line restates what the human **asked**, which is on disk; it is not the session's goal. Needs a decision. Wording churn: use the noun-phrase lessons (#48) and recompute only when a new human turn arrives |
| B | **Your words**: your latest instruction, verbatim, as the headline; "started with: \<first message\>" under it, skipped when boilerplate; the agent's last words | What was I trying to do (in my own words) | New: `ext.prose.lastAsk`, the latest human message (the `prose` extension already reads the head and the tail) | firstMessage, quote: yes. lastAsk: no | Low, no model | Short or cryptic asks ("/review 431", "also run the Python ones"). Pastes and slash commands need clean-up. Untrusted text: escape |
| C | **Anchors**: repo colour stripe, repo / branch / ticket chips, the ticket's own title as the line, ≈ Subject as the fallback | Which repo, branch, ticket; which one among siblings | New: git branch per session (cheap: read `.git/HEAD` in `cwd`); ticket ref from the branch or the first message; ticket title from `gh` (network, cache) | cwd only | Medium: a tracker call, cache, auth | Many sessions have no ticket; mixed cards look uneven. A ticket title can be stale or wrong for the session |
| D | **Triage lanes**: columns Needs you / Result to see / Running / Quiet; each card has its intent and a "because" line | Does it need me; what to do first | Lanes from `attention` and `liveness` (have). Intent from A or a Description | Lanes: yes | Medium: a new layout beside the Constellation | Loses the task grouping and the fixed position; cards move between lanes. Same as Claude Code agent view and VS Code Inbox |
| E | **Glance and peek**: one-line chips (short intent, a state bar, age); hover or focus opens the full card; hold Alt to open all | Scan many at once; detail on demand | Short intent (A's line, or a Description) | Partly | Low to medium | Hover is not a glance; it hides "now". Needs a short line that is good, or the chips are noise |
| F | **Trail**: intent line plus the last 3 steps as a dotted trail, the last step highlighted | How far along; what led to now | Activity history (built: #303, one entry per turn) | Yes | Low | Three model lines per card: more text, more churn. The trail can show a past digression as progress |

## 6. Recommendation

1. **Build B first, as a cheap test of the premise.** Add `lastAsk` to the `prose` extension and
   show it as the node's first prose line when there is no Description. It is verbatim, so it is
   stable and needs no `≈` mark and no new rule. If Max's find time drops against the current node,
   the premise holds: the human's own words are the missing goal cue.
2. **Then build A**, if B's short or cryptic asks hurt. The "≈ you asked for" line reads only the
   human's turns, so it is evidenced on disk. Record the decision on the GLOSSARY rule in an ADR:
   an Ask summary is not an inferred goal. Keep the Subject in the panel. Move repo and name to the
   footer, so the first words of each card differ between siblings.
3. Take two parts of the other directions into A: C's branch chip (cheap, local), and D's "needs:
   \<reason\>" line for a waiting card. Do not change the layout (D) unless the find test shows that
   the Constellation's position, not the card text, is the slow part.
4. **Update after the review (§9–§12):** the target node is **G** (page 7), lean, in every
   arrangement. Lanes is not a node design; add it as a third View beside the Constellation and the
   Ledger. The cheapest new signals are the branch (already on disk) and "last time you wrote"
   (already in the store).

## 7. How to evaluate

The prototype pages have both tests built in. Times stay in the browser (`localStorage`), and
`index.html` shows the medians.

- **Glance test (5 s).** Press *Glance test*. Look at the fleet for 5 seconds. The page hides it.
  Say aloud what each session is for and which ones need you. Count the correct intents out of 16.
  Do it once per view, on different days, or the second view gains from the first.
- **Find test.** Press *Find test*. The clue names a session in **other words** than the card uses
  ("balances the evaluation set across markets"). Click the session. Do 5 finds per view and compare
  the medians and wrong clicks against **Current**.
- **On real data**, after a build: the same find test on Max's live fleet, with clues written by
  Max for 5 sessions before he looks. A view wins if its median find time is at least 30% lower than
  the current node, with no more wrong clicks. **[I: the threshold is a starting point, not measured]**

## 8. Prototypes

Open: `open docs/research/session-recall-prototypes/index.html`

- `0-current.html`: baseline, a copy of today's node (with model lines on).
- `1-intent-card.html`: A, Ask card.
- `2-your-words.html`: B, Your words.
- `3-anchors.html`: C, Anchors.
- `4-lanes.html`: D, Triage lanes.
- `5-glance-peek.html`: E, Glance and peek (hover a chip, or hold Alt).
- `6-trail.html`: F, Trail.
- `7-recommended.html`: G, the recommended node (§9) with a switch for the arrangement
  (Constellation, Ledger, Lanes), a **lean** toggle (§11) and four **+ signal** toggles (§12). The
  query string sets the same state: `?arr=lanes&lean=1&plus=pr,you,plan,files`. The switch line
  shows the mean words, characters and height per node for the current state.
  A **children** switch folds or opens the child sessions (`?kids=open`); see §13.
- `index.html` has two axes: **node content** (0, A, B, C, E, F, G) and **arrangement**
  (Constellation, Ledger, Lanes). D was the first draft of Lanes.
- `build.py` writes all pages from one synthetic data set (`python3 build.py`). It reads the agent
  icons from `app/src/hage/extensions/*/icon.svg`.
- `shots/real-*.png`: the real page from an isolated instance with fake agents.

Limits of the prototypes: cards are HTML, not SVG, and the layout is a grid of task clusters, not
the radial Constellation. The text, colours, fonts, plate edges and icons copy hage. The real node
draws the skills as a rail on its right; the prototypes put them in the card, so that a grid has room.

## 9. Two axes: node content and arrangement

A visual review ranked the pages for "recall the intent at a glance among about 20 nodes":
A > F > D > C > E > B. Findings: B's latest human message is usually a follow-up, not the goal. C's
ticket title is the same for two sessions on one ticket, and without a ticket it falls back to the
old Subject. E's cut removes the words that tell siblings apart. A's cards are the tallest.

D is on a different axis. It is an **arrangement**, as the Constellation and the Ledger are, and
the other directions are **node content**. hage already has a View switch for arrangements
(`web/static/fleet.js:44`, `:846`; the Ledger registers itself at
`extensions/ledger/page.js:284`; the Artifacts list is a third View at
`extensions/artifacts/page.js:986`). So Lanes can be one more View, and the node can be chosen
apart from it.

**G (page 7)** is the node that the review supports: A's slots (≈ you asked for, NOW, NEXT or
NEEDS: reason), C's repo colour stripe, and repo · ticket · branch · name in a one-line footer.
It uses NOW and NEXT, not F's trail. To make it shorter than A: the "≈ you asked for" label is a
`≈` in front of the line, the intent wraps at 2 lines, each slot is one line with an ellipsis,
and the skills move to the footer's hover text. The prototype's Constellation copies the real
geometry in outline: task hubs around a fleet dot, plates on rings in a 300° arc that faces away
from the fleet, first free slot (`spots.js:93-128`), dotted trunks and 1.2 px tethers. The tasks
sit on a fixed 2 × 2 grid, not the real spiral packing (`spots.js:191-213`). The Ledger copies the
ledger extension: one table per task, rows waiting first, then alive.

## 10. Information matrix

Cells: **H** headline (the largest line, read first); **S** shown at body size; **s** small
(footer, mono, or a mark); **h** on hover or in a peek only; **—** not on the node. "+" is an
optional toggle on page 7. The "Lean" column applies §11.

| Item | 0 Current | A Ask | B Words | C Anchors | D Lanes | E Peek | F Trail | G full | G lean |
|---|---|---|---|---|---|---|---|---|---|
| Session name (human) | s (bold, row 0) | s | s | s | s | h | s | s | s |
| Session id | s (always) | — | — | — | — | — | — | h | h |
| Agent | S (28 px icon) | s | S | s | s | s | S | s | s, only if not the default agent |
| Description (human) | H, 1st choice | H, 1st choice | — | — | H, 1st choice | H, 1st choice | H, 1st choice | H, 1st choice | H, 1st choice |
| ≈ Subject (topic) | H, 2nd choice | — | — | H, fallback | — | — | — | — | — |
| Agent's reported title | H, 3rd choice | — | — | — | — | — | — | — | — |
| ≈ You asked for (intent) | — | H | — | — | H | H (cut) | H | H | H |
| First human message | H, last fallback | — | s ("started with") | — | — | — | — | — | — |
| Latest human message | — | — | H | — | — | h | — | — | — |
| Agent's last words | S, fallback | — | S | — | — | — | — | — | — |
| ≈ Activity (now) | S | S | — | S | S (running) | h | S (last step) | S | S |
| Step trail (Activity history) | — | — | — | — | — | — | S | — | — |
| Next step | — | S | — | — | S (unseen) | h | — | S | S, only if not running |
| Needs-you reason | — | S | — | — | S | h | — | S | S |
| Ask title (tool call) | S | — | S | S | — | h | — | — | — |
| State word | s | s | s | s | s, and the lane | colour bar | s | s | s, only if exited or unknown, never in Lanes |
| Waits on you (plate colour) | S | S | S | S | S, and the lane | S | S | S | S |
| Unseen result (dot) | s | s | s | s | s, and the lane | s | s | s | s |
| Age | s | s | s | s | s | s | s | s | s, only if ≥ 1 h or waiting |
| Task (hub, hue) | layout | layout | layout | layout | s (tag) | layout | layout | layout; hue dot in Lanes | same |
| Repo | — (cwd only as fallback) | s | — | S (chip) | s | h | s | s | s |
| Repo colour | — | — | — | S (stripe) | — | — | — | S (stripe) | S (stripe) |
| Branch | — | — | — | S (chip) | — | h | — | s | h |
| Ticket ref | — | s | — | S (chip) | — | h | — | s | s |
| Ticket title | — | — | — | H | — | — | — | — | — |
| Skill pills | s (rail) | s | s | s | — | — | s | h | h |
| Subagent marks | s | s | s | s | — | — | s | s | s |
| PR and CI state | — | — | — | — | — | — | — | + | + |
| Last time you wrote | — | — | — | — | — | — | — | + | + |
| Plan progress (3/7) | — | — | — | — | — | — | — | + | + |
| Files touched, diff stat | — | — | — | — | — | — | — | + | + |

### Source, author and stability of each item

Paths are under `app/src/hage/`. "Model" means an LLM writes the text. **[R]**

| Item | Source in hage today | Model? | Stability over a session |
|---|---|---|---|
| Session name | `store.py:286`; set by `name_session` `store.py:1776`; drawn `extensions/session-node/page.js:71` | No. `inferred/daemon.py:170` only suggests one | Changes on rename; `name_fixed` (`store.py:310`) locks it |
| Session id | `store.py:32`; drawn `page.js:72` | No | Set once |
| Agent | `store.py:33` `agent_type`; icon `page.js:70` | No | Set once |
| Description | `store.py:117`; set `store.py:1855`; 1st in `lineOf`, `web/static/fleet.js:1172` | No (human) | Changes only when the human edits it |
| ≈ Subject | `extensions/inferred/daemon.py:338` (prompt `:60`); `fleet.js:1174` | Yes | Recomputed when the transcript grows to about 1.33× what it read (`inferred/daemon.py:377`), at most every 60 s. The string changes on 82% of recomputes (§3) |
| Agent's reported title | `extensions/prose/daemon.py:62`, else `adapters/base.py:624`; `fleet.js:1175` | No (the agent's words) | Changes when the agent sends a new title |
| ≈ You asked for | **New.** Nearest: `activity_turn.request` (`store.py:136`, written `history.py:451`, prompt `inference.py:37`), a model restatement of each human turn | Yes | Proposed: recompute only on a new human turn |
| First human message | `prose/daemon.py:69-89` (skips `injected` and `follow-up` at `:73`; reads a 64 KB head) | No | Set once |
| Latest human message | **New.** Raw: `user_message_chunk` in the tail that prose reads (`prose/daemon.py:227`) | No | Each human turn |
| Agent's last words | `prose/daemon.py:47-53` (`quote`, last 256 KB) | No | Each turn; stat every 2 s (`:24`) |
| ≈ Activity | `inferred/daemon.py:340` (prompt `:47`, last 12 records); `fleet.js:1182` | Yes | Each time the transcript changes, at most every 60 s |
| Step trail | `activity_turn` (`store.py:127`), written `history.py:450-456`; shown only in the panel (`extensions/history/page.js:142-145`) | Yes | One entry per finished turn; old entries do not change |
| Next step | **New.** Nearest: the turn line (`inference.py:56`) and the last words | Yes, if built | Each turn; changes most of all slots |
| Needs-you reason | **New.** Raw: the ask's `tool_call` (`daemon.py:383`), ask table `store.py:47-61` | Yes, if a model rewrites the tool call | While the ask is open |
| Ask title | Ask table `store.py:49`; `fleet.js:1179-1180` | No | While the ask is open |
| State, waits on you, unseen | Computed at read: `_attention` `daemon.py:5234`, `_liveness` `:5243`; unseen mark set by `extensions/assistant/daemon.py:123`, in memory only (`extension_host.py:1834-1847`) | No | Each 2 s poll; liveness each 60 s sweep (`daemon.py:120`) |
| Age | `store.py:71` `lastActivityAt`, set `store.py:815`; `page.js:52` | No | Each poll |
| Task, hue | `store.py:78`, `:102`; hue = hash of task id (`web/static/task-lines.js:9-15`) | No | Task: on rename. Hue: fixed |
| Repo | **New.** Nearest: `task.roots` (`store.py:80`), `cwd` (`store.py:35`) | No | Fixed, but `cwd` can drift after `cd` (`claude/transcripts.py:131-137`) |
| Repo colour | **New.** Copy `task-lines.js:9` (hash into 8 hues) | No | Fixed per repo |
| Branch | **New.** Claude writes `gitBranch` on each record and Codex's `session_meta` has `git` (`extensions/codex/transcripts.py:53-58`), but no hage code reads either (a grep for `gitBranch` finds nothing) | No | Changes on checkout; rare |
| Ticket ref | **New.** The `#n` regex exists in `extensions/artifacts/daemon.py:591-625` | No | Fixed once found |
| Ticket title | **New.** Needs `gh issue view` (network) | No (human) | Can go stale; same for all sessions on one ticket |
| Skill pills | `extensions/claude/skills.py:25`, via `daemon.py:4165`; `extensions/skills/page.js:132` | No | Polled every 5 s while alive (`skills/page.js:4`); only grows |
| Subagent marks | `extensions/claude/subagents.py:50`, via `daemon.py:4129`; `extensions/subagents/page.js:123` | No | Polled every 5 s while alive |
| + signals | See §12 | No | See §12 |

### What the matrix shows

1. **No option shows "how far along" at a glance**, except F's trail (3 model lines) and G's
   "plan 3/7" toggle. hage reads the agent's todo calls but drops them (§12).
2. **Only B shows the human's latest words**, and the review found them to be follow-ups. No
   option puts the human's words in a position that is both stable and first. G's intent line is a
   model restatement of them.
3. **Today's headline is a topic, not an aim,** and it comes from four producers in a fallback
   chain (`fleet.js:1172-1175`), each with its own update rate. A node can change voice between
   polls. The proposed intent line has one producer and changes only on a human turn.
4. **Repo, branch and ticket have no source in hage.** The branch is the cheapest of them: it is
   already on every Claude record and in Codex's first record, and hage does not read it.
5. **"Next step" and "needs-you reason" have no producer.** A, D, E and G need them, so all four
   need a model call beyond today's Subject and Activity. Only 0, B and C work with no new model
   line.

## 11. What to remove or demote

Rule: a node item earns its place only if it helps to tell a node apart from its siblings, or if it
answers "does it need me". If the layout already says it, the node does not repeat it. Support:

- Data-ink: spend ink on data, and remove ink that repeats data. Tufte, *The Visual Display of
  Quantitative Information*, 1983. **[S: book, not fetched here]**
- Clutter makes search slower, and it grows with the number and the variety of items. Rosenholtz,
  Li, Nakano, "Measuring visual clutter", *Journal of Vision* 7(2):17, 2007.
  https://jov.arvojournals.org/article.aspx?articleid=2122001 **[S: not fetched here]**
- One pre-attentive feature per meaning pops out; a mix of features needs a slow serial search
  (Healey; Treisman & Gelade, §3). Each extra coloured or bold mark on a node is one more feature
  that competes with the crimson "waits on you".
- About 4 chunks fit in working memory (Cowan, §3). Full G has 4 prose chunks (intent, now, next,
  footer); lean G has 2–3.
- Scanners read the first 2 words and the start of each line (Nielsen, §3). So a line that starts
  with "NOW" or "running ·" spends the first words on nothing that tells siblings apart.

| Item | Today (0) | Page 7 (G) | Decision | Reason in recall terms |
|---|---|---|---|---|
| Session id | Always, row 0 | Hover | **Remove** (detail view, hover) | All ids look the same at a glance. It tells nothing apart for a human; the name does that. |
| Agent icon | 28 px, on every node | 12 px in the footer | **Only when unusual** (not the default agent) | When most nodes run one agent, the icon repeats on each node and adds clutter. The odd one out stays visible and pops out. |
| State word ("running") | "running · 3m" on every node | Footer | **Only when unusual** (exited or unknown); never in Lanes | The plate edge (solid ring, crimson, dashed) already says it pre-attentively. In Lanes the lane says it. "waiting on you" repeats the crimson plate and the NEEDS line. |
| Age | Every node | Footer | **Only when unusual** (≥ 1 h, or how long it waits) | "now" and "3m" on a running node say nothing new. A stale age ("3d") is the signal that helps you to close a session. |
| Skill pills | Rail on the right | Hover | **Remove** from the node (hover, panel) | They tell how the agent works, not what for. hage lists skills used, not the skill that runs now (`skills/page.js:4`), so "only while a skill runs" needs data that hage does not have. |
| Branch | — | Footer | **Demote** to hover | It is long, its prefix (`feat/`, `fix/`) is noise, and the ticket and the name in the same footer already tell siblings apart. Keep it in the panel and the hover. |
| NOW / NEXT labels | — | 9 px caps | **Remove**; keep NEEDS | The purple ≈ line is the "now"; an arrow is enough for "next". NEEDS stays because it marks the one line you must act on. |
| NEXT for a running node | — | Shown | **Only when unusual** (done or idle) | For a running node the next step is the agent's own plan, it changes each turn, and you have nothing to do. For a done node it is your next action. |
| ≈ Subject | Headline | — | **Demote** to the panel | It is the topic, and siblings share its first words. The intent line takes its place. |
| Agent's last words | Fallback line | — | **Demote** to the panel | It is a good "last stopping point" cue, but Activity says the same in fewer words. |
| Ask title (`Bash: …`) | "waiting on you: …" | — | **Demote** to hover and panel; show the reason | A tool call answers "what does it want to run", not "why does it need me". |
| Repo text | — | Footer | **Keep** in Lanes and Ledger; could go in the Constellation when one cluster has one repo | The stripe gives the repo as a colour, but 6 colours are hard to name. The cluster gives the task, not the repo. |
| Session name, ticket | Name in row 0 | Footer | **Keep** | They are the best "which one is this" cues that a human wrote. |
| Repo stripe, unseen dot, crimson plate, subagent marks | Plate, dot, marks | Same | **Keep** | Each is one pre-attentive feature with one meaning. |
| Task name | Hub | Hub, table, or a hue dot in Lanes | **Keep** in the layout | The layout already shows it, so the node does not repeat it. Lanes keeps only the hue dot, with the name on hover. |

**Size before and after** (mean over the 16 synthetic nodes; the page counts the text of each node,
the cut text included, and its height):

| Node | Words | Characters | Height |
|---|---|---|---|
| 0 Current | 18.9 | 117 | — |
| A Ask card | 34.6 | 187 | — |
| G full (Constellation) | 33.2 | 184 | 89 px |
| G lean (Constellation) | 23.3 | 133 | 80 px |
| G lean (Lanes) | 22.6 | 130 | 79 px |
| G full → lean (Ledger row) | 34.2 → 22.6 | 197 → 130 | 61 → 53 px |
| G lean + PR + plan | 25.6 | 142 | 91 px |
| G full + all four signals | 44.8 | 234 | 116 px |

Lean G removes about 30% of the words from full G. It is still about 20% longer than today's node,
because the intent and the "now" lines are both full sentences. Today's node is short because its
headline is a 2–5 word noun phrase. If the find test shows that lean G is not faster than today's
node, the next cut is the NOW line for a running node.

## 12. Additional information to aid recall

Signals that hage does not show today. Paths are under `app/src/hage/`. The transcript reader
already puts each tool call's name and `rawInput` into the normalized stream
(`extensions/claude/transcripts.py:104-112`, Codex `extensions/codex/transcripts.py:97-98`), and
a message-feed extractor reads each transcript once with a cursor (`feed.py`; cursor per
extractor and session, `store.py:242-252`). So most transcript signals are local reads. Ranked by
value, then by cost. **[R]** for the sources; value is **[I]**.

| # | Signal | Answers | Raw data in hage today | Fetch, cost, latency | Privacy, untrusted text | Value |
|---|---|---|---|---|---|---|
| 1 | Git branch | Where is it? Which one? | On every Claude record (`gitBranch`) and in Codex `session_meta` (`codex/transcripts.py:53-58`); not read | Local read, free. Live state: `git status -b`, about 20 ms per cwd | Low; branch names are untrusted text | High; already in G's footer |
| 2 | Last time you wrote | Which one was that? Did I forget it? | `activity_turn.source`, `started_at` (`store.py:127-141`); turns start at human messages (`turns.py:29`). Not exposed; `lastActivityAt` is the agent's activity (`daemon.py:2081`) | One SQL query, free | None | High: your own recency is a strong episodic cue, and it is never a model guess |
| 3 | Plan progress ("3/7") | How far along? | Claude `TodoWrite`, Codex `update_plan` arrive as `tool_call` with `rawInput`; no extractor keeps them. Plan mode is only an ask (`claude/hook.py:70`) | Feed extractor, local, incremental | Low if only counts are shown; the item text is agent text | High for long tasks; none when the agent keeps no list |
| 4 | Files touched | Where is it? What did it change? | `effect_of` gives `write` and `paths` (`adapters/transcripts.py:374-386`); per agent: Claude `Write`/`Edit` (`claude/transcripts.py:123-126`), Codex `apply_patch` (`codex/transcripts.py:40`), omp (`adapters/pi_family.py:58`) | Feed extractor, local | Paths only; may name private files | Medium–high |
| 5 | User-set pin, colour, emoji, note | Which one was that? | Only `description` (`daemon.py:2723-2731`) and `name` | New field via `session.field` and `hage.state` (pattern in `prose/daemon.py:241-243`); free | None; the human writes it | High for the sessions you mark; zero for the rest |
| 6 | Ticket ref | What is it for? Where? | The `#n` regex in `artifacts/daemon.py:591-625`; the branch (1); the first message | Local | Low | Medium–high; shared by sibling sessions |
| 7 | PR and CI state | Does it need me? Is it done? | None; hage makes no `gh` call | `gh pr view`, `gh pr checks`: network, 0.5–2 s each, rate limits; cache with a TTL of minutes, live and recent sessions only | Sends repo and branch to GitHub; needs gh auth | High for "done or broken", once a PR exists; most sessions have none |
| 8 | Ask and decision history | What did I decide here? | Ask table: `chosen_*`, `answers`, `feedback`, `note` (`store.py:47-61`); `asks_for_session` `store.py:1482-1486` | Free | Your own answers | Medium; belongs in the peek or the panel |
| 9 | Last test result | Does it work yet? | Bash calls are `RUN` effects; each `tool_result` has `status` and `rawOutput` (`adapters/transcripts.py:389-407`) | Local regex over test commands; fragile per framework | Low | Medium |
| 10 | Thumbnail of the last image artefact | Which one was that (UI work)? | Artifacts finds image paths; `artifact_view.py:15-21` serves them; Codex `view_image` (`codex/transcripts.py:47`). Claude image blocks are dropped (`claude/transcripts.py:84-91`) | Local file | High: a screenshot can show private screens | High for UI sessions, none for others |
| 11 | Diff stat (+84 −12) | How big is it? | None | `git diff --stat`, 10–50 ms; cache by HEAD and mtime | Low | Medium; partly covered by (4) |
| 12 | Last looked (seen-at) | Did I see its result? | Only the unseen mark (in memory, `extension_host.py:1834-1847`); `/api/focus` (`web/__init__.py:560`) does not record a time | New column; free | None | Medium; the unseen dot covers most of it |
| 13 | Dev server ports, URLs | Where do I look at it? | URL extractor (`artifacts/daemon.py:20-27`); background jobs (`claude/jobs.py:1-9`) | Local; `lsof` to check the port, 50–100 ms | Low | Medium for web work |
| 14 | First substantive message | What was it for? | `prose/daemon.py:71-89` skips injected text and system tags, but not a leading slash command; only a 64 KB head (`:27`) | Local | Untrusted text | Medium as a model input for the intent line, low on the node |
| 15 | Plan text (`ExitPlanMode`) | What is it for? | The ask's `tool_call` (`claude/hook.py:70`) | Local | Untrusted text | High as a model input for the intent line; too long for the node |
| 16 | Parent, fork relation | Where did it come from? | `parent_id`, `forked` (`store.py:163-166`); drawn as a tree (`fleet.js:1967`) | Free | None | Low beyond the tree hage has |
| 17 | Ticket title | What is it for? | None | `gh issue view`, network | Sends refs | Low on the node: C showed it is shared by siblings and can be stale |
| 18 | Tokens, context use | Is it near its limit? | Dropped: Codex `token_count` (`codex/transcripts.py:77-84`); ACP `usage_update` only for driven sessions (`journal.py:245-253`) | Normalizer change, local | None | Low for recall |

**On page 7.** The branch (1) is already in G's footer. The next four are the toggles:
**+ last time you wrote** (2), **+ plan progress** (3), **+ files touched** (4) and **+ PR / CI**
(7). PR and CI is on the list in spite of its cost, because it is the one signal that can say
"broken" or "done" without a model. With all four on, a node grows from 33 to 45 words and from 89
to 116 px. One or two at a time, on the lean node, cost 2–3 words. Max judges whether each one
helps the find test or only adds noise. The synthetic data gives a PR to 3 of 16 sessions, which is
probably close to a real fleet; "no PR" is not shown, so the PR chip is rare and stands out.

## 13. Sessions with children

### How hage models children now

- **Lineage** is between real sessions. A session that hage spawns from another has that session
  as its parent (`GLOSSARY.md:635-655`). The store keeps `session.parent_id` and `forked`
  (`app/src/hage/store.py:164-166`). A child starts as a **fork** (a copy of the history), a
  **seeded** child (a text handoff) or a **blank** child. A fork is a child, not a sibling.
- The whole tree stays in the task of its root. "An exited parent is still the parent"
  (`GLOSSARY.md:649`). No code acts when a parent exits.
- **Subagents** run inside the agent of one session. They have no process and are not children
  (`GLOSSARY.md:657-670`). Each adapter reads them from the transcript, for example
  `app/src/hage/extensions/codex/subagents.py:27-157`. Their states are running, done, failed,
  stopped and ended. "A subagent never needs a human, its session does"
  (`app/src/hage/web/static/subagent-tree.js:6-8`).
- Drawing: the Constellation draws parent-to-child edges in `drawBlock()`
  (`app/src/hage/web/static/fleet.js:2192`), with the Stack, Orbit, Branch and Tray styles. A
  start badge marks fork, seeded or blank. A folded tray shows "⑂ N spawned · waiting on you"
  (`fleet.js:2181`). The tether to the task hub is crimson when the root or a descendant waits
  (`fleet.js:2025`). The Ledger indents child rows and folds them; a folded row shows "N spawned"
  and "N waits on you" (`app/src/hage/extensions/ledger/page.js:91`, `:196-197`).

### Recall problems that children add

1. The intent of a child is narrow. "Check the refund endpoint for security holes" does not tell
   which change it is for. Only the parent knows.
2. A child that waits on you can hide in a folded tree. The parent must show it.
3. A parent that only waits for its children has little of its own to say ("waits for 3
   reviewers").
4. When the parent ends, its children can still run. The live work then hangs from a dashed,
   quiet node.
5. A fork starts with the same history as its parent. Its first message is the parent's, so a line
   from the first message cannot tell the two apart.

### Design choices in the prototype (page G)

- Open children stay with their parent, as in hage now. In the default Stack style, one root and
  all its descendants are one block that the hub layout places as one plate
  (`app/src/hage/web/static/lineage.js:108-118`, `fleet.js:1971-1972`). Each child is a full plate
  of the same width, 26 px × depth to the right, 8 px under the plate above it. A solid elbow
  goes from the left edge of the parent down to the child, crimson when the child waits on you
  (`fleet.js:2126-2129`, `:2192-2214`). A badge on the top-left corner of the child says fork,
  seeded or blank (`fleet.js:2130-2146`). Only the root has a tether to the hub. The Ledger
  indents child rows 22 px × depth under the parent and folds them with a chevron
  (`app/src/hage/extensions/ledger/page.js:86-97`, `:165-176`; `page.css:76-86`).
- Page G does the same when children are open. A child that is in a block has the start badge,
  not a "↳ child of" line, because its parent is the card above it. A child that stands alone
  (folded parent) keeps the line "↳ child of ≈ <parent's intent>" or "⑂ fork of ≈ …".
- Each parent has a **child strip**: the count, then the count by state (needs you, running,
  done), and, when folded, one chip for each child with a short label. A child that waits on you
  makes a solid crimson chip. The strip shows "⑂ N forks" as a separate count.
- **Constellation**: folded by default; the strip replaces the child cards. Open: the parent and
  its children are one block, as above. The child cards keep the full card content: intent,
  Now/Needs/Next or trail, and the rules for realistic data.
- **Ledger**: open shows indented child rows with an elbow; the state cell shows how the child
  began. Folded shows the strip on the parent row.
- **Lanes**: hage has no lanes, so this is a new rule. Open, the family stays one block: the parent
  card with its children indented under it. The block goes in the lane of its most urgent member:
  needs you, then running, then idle, then done. When that member is a child, a line over the
  block says "in this lane for its child ↓ <label>", and the child has an outline. Its Needs line
  stays red. Folded, a child that waits on you gets its own card in Needs you, with its "↳ child
  of" line.
- Folded only: a fork, or a running child of an ended parent, stands alone with a dashed tether
  (dotted for a fork), so that live work does not hide under an ended card. Its chip on the parent
  is faded. Open, a fork stays in the block of its parent, as in hage.
- Card width on page G is 345 px. The real plate is 270 × sc px, and sc is 1.14 at the default
  size, so 307 px (`fleet.js:1958-1959`). Page G is 12 % wider. The Constellation scales to fit
  the page; the Lanes scroll to the side when 4 columns do not fit.
- **Lean**: the strip shows only the counts and the chip of a child that waits on you.
- **Subagents** stay as marks on the card edge. A filled mark is a finished subagent, and a ringed
  mark is one that runs. The hover text gives the count. They never show as nodes.
- The find test has clues for two children: the coverage reviewer that waits on you, and the
  investigation that still runs after its parent ended.

## What was not verified

- Most papers were read as abstracts only (the PDFs did not load). Tags say which.
- Linear's docs page gave 404 at fetch time; the row is from a search result.
- No measurement on Max's real fleet: how many sessions have a Description, how often the first
  message is boilerplate, and how short the latest human asks are. Measure these before B is built.
- The real-page screenshots use fake agents, so they show no Subject or Activity.

## 14. Cost of "next" and plan progress

| Agent | Plan source | Record shape | Read by hage today? | Difficulty |
|---|---|---|---|---|
| codex | `update_plan` call | `plan:[{step,status}]`, a full snapshot each call | Kept as a tool call (`extensions/codex/transcripts.py:255-275`), not read | Easy |
| claude | `TodoWrite`; `TaskCreate`/`TaskUpdate` | `TodoWrite`: snapshot `todos[{content,status,activeForm}]`. `Task*`: incremental, must be replayed | Kept as a tool call (`extensions/claude/transcripts.py:110-119`), not read | Easy (`TodoWrite`), medium (`Task*`) |
| omp | `todo` tool result | `details.phases[{name,tasks[{content,status}]}]`, snapshot | No: `adapters/pi_family.py:118-131` drops `details` | Easy to medium |
| pi | None | None | None | Not available |
| agy | `brain/<id>/task.md` (planning mode only) | Markdown checklist `[ ]` / `[/]` / `[x]` | No | Medium |

"Next", in priority order, with no model: an open ask (the human acts), then an ended turn ("your
turn: read the result"), then the in-progress or first pending plan item. A model fallback is one
more key in the Activity call (`extensions/inferred/daemon.py:47`, today `{"line": …}`): about 20
output tokens, no new call, same 60 s cadence. It changes each turn, so it needs an accuracy check.

Size: about 200 lines of Python for the plan readers and one extension, about 5 lines in
`pi_family`, about 40 lines in the node page, about 150 lines of tests. With no plan (pi, and most
sessions), show no progress badge, not "0/0".

## 15. Cost of model calls

Prices: Anthropic list price from the `claude-api` skill (2026-11): Sonnet 5 (`claude-sonnet-5`,
hage's `DEFAULT_MODEL`, `inference.py:222`) $2 in and $10 out per MTok, 1-hour cache write $4;
Haiku 5.5 $0.10 in and $0.50 out. Every call goes through `ClaudeCliDriver` (`inference.py:225`,
`claude -p` on the Claude Code login). On a subscription these dollars are notional: they are a
share of the plan's usage limit, not a bill.

Facts that apply to each call (`knowledge/claude-cli-driver-costs.md`, #362, #364):

- The CLI adds about 760 to 1,100 input tokens to each payload.
- A payload above the cache minimum is billed as a cache write (1.25x to 2x). A small payload is
  billed at 1x.
- Rendered transcript text is about 3.4 bytes per token (`knowledge/whole-file-session-titles.md`).
- Model calls are on by default only in the default home (`inference_from_env`,
  `inference.py:323`). `HAGE_INFERENCE=off` stops all of them.

Volume, from a copy of the live store (2026-11-09 to 2026-11-13, mean per day) **[M]**: 144 turns,
79 human turns, 18 asks, about 23 new sessions, 41 sessions with an Activity or Subject run in the
last 24 h, and about 700 busy agent-minutes (the sum of turn durations, each cut at 1 h).

Tags: **[M]** measured, **[D]** derived from measured numbers and list price, **[E]** estimated.

### Table 1: current calls

| Field | Prompt | Input | Output tokens | Model, driver | Trigger, cadence | Calls | Cost per call | Cost per day | On by default? |
|---|---|---|---|---|---|---|---|---|---|
| ≈ Activity (node line) | `ACTIVITY_SYSTEM`, `extensions/inferred/daemon.py:47` | Last 12 records, rendered (each record cut to 400–500 chars, tool payloads dropped): about 1–3 KB, about 1,500–2,500 tokens with the CLI preamble [D] | about 25 [E] | Sonnet 5, `claude -p` | Session found, turn ended, sweep; only if the file inode or size changed; at most 1 per 60 s per session (`MIN_INTERVAL`, `:35`). Not logged | About 1 per busy minute of a session: about 700 per day [E] | $0.003–0.005 [D]; the measured Request call, with a similar input size, is $0.0034 [M] | about $2.5 [E] | Yes |
| ≈ Subject (headline, 2nd choice) | `SUBJECT_SYSTEM`, `inferred/daemon.py:60` | The whole transcript, rendered. Mean 12.9 KB at the last run (81 sessions, 7 days) [M], max 1.7 MB [M] | about 15 [E] | Sonnet 5, `claude -p` | Same triggers; recomputes only when what it read is under 75% of the rendered file now (`:39`, `:377`) | About 9 per session life, about 100 per day [D] | Mean $0.007–0.011 [D]; a 17,390-token call was $0.0437 [M] | about $0.9 ($0.7–1.1) [D] | Yes |
| Request (`activity_turn.request`) | `REQUEST_SYSTEM`, `inference.py:37` | The messages that asked for one turn (human, steering, skill, scheduled), at most 16 KB (`REQUEST_BYTES`, `:64`) | about 25 | Sonnet 5, `claude -p` | Each live scan queues the turns on the History page (3 entries, `history.py:28`); once per `request_key`; at most 1 per 60 s per session. Also when the History panel is read | 70 on 2026-11-13 [M] | $0.0034 mean (200 calls) [M] | $0.22 [M] | Yes |
| Turn line (`activity_turn.line`, the trail) | `TURN_LINE_SYSTEM`, `inference.py:49` | One finished turn, rendered, no thinking; head and tail up to 48 KB (`history.py:28`, setting `read`) | about 25 | Sonnet 5, `claude -p` | Same queue; once per `line_key` (the turn's end offset) | 79 on 2026-11-13 [M] | $0.0105 mean (200 calls) [M] | $0.90 [M] | Yes |
| Suggested session name | `NAME_SYSTEM`, `inferred/daemon.py:73` | 5 short sources, each cut to 300 chars (`SOURCE_CHARS`, `:45`): about 1,300 tokens [D] | about 10 | Sonnet 5, `claude -p` | Only on the "Suggest with a model" button or `hage name --suggest`; no cache | A few per day [E] | about $0.003 [D] | under $0.03 [E] | Yes, on demand |
| Loose end (Assistant queue) | `system_prompt`, `extensions/assistant/detect.py:256` | The turn's final text | about 100 | Haiku 5.5 (setting `looseEndModel`, first option), `claude -p` | Each turn end that the regex or Jev flags | At most 144 per day [M] | $0.00074 [D from #415: $0.37 per 500 turn ends] | about $0.11 [D] | Yes |
| Artifact note | `SYSTEM`, `extensions/artifact-notes/daemon.py:26` | The artifact, its context, 4 KB file head | about 30 | Sonnet 5, `claude -p` | An artifact that changes to kept with no description, or Describe | about 2 per day (12 in 7 days) [M] | about $0.005 [E] | about $0.01 [E] | Yes |
| Artifact full path | `MODEL_SYSTEM`, `extensions/artifacts/daemon.py:448` | File names, cwd, recent tool calls | about 50 | Sonnet 5, `claude -p` | One call per batch of names that hage cannot find on disk (setting `fileModel`, on) | Not logged [E: few] | about $0.004 [E] | under $0.05 [E] | Yes |

The trail exists today. `activity_turn.line` is computed for each finished turn on the History page
(3 entries) of each live session. On 2026-11-13, 81 of 119 turns had a line and 94 had a Request
[M]. The turns of an ended session get text only when someone reads its History panel.

### Table 2: new calls for the redesign

| Field | New call or extra key | Input | Output tokens | Model | Trigger, cadence | Calls per day | Cost per call | Cost per day | Alternative with no model |
|---|---|---|---|---|---|---|---|---|---|
| ≈ You asked for (intent) | **A.** New call: all human turns of the session, human text only | Human messages, cut to 400 chars each, at most 16 KB: 1,700–5,600 tokens [D] | about 20 | Sonnet 5 | Only on a new human turn | 79 [M volume] | $0.004–0.014 [D] | about $0.5 ($0.3–1.1) [D] | Show the latest `activity_turn.request` (already paid), or the first human message verbatim |
| | **B.** Extra key in the Request call: give the call the previous intent, ask for `{"request", "intent"}` | +about 50 input, +20 output tokens | +20 | Sonnet 5 | Same as Request | 70 [M] | +$0.0003 [D] | +$0.02 [D] | (same) |
| Needs you: reason | New call: rewrite the ask's tool call | The ask's `tool_call`, mean 1.8 KB (max 14 KB, cut to 2 KB): about 1,700 tokens [D] | about 20 | Sonnet 5 (Haiku 5.5: about 1/20 of the cost) | Once per ask | 18 [M] | $0.0035 [D] | $0.06 [D] | A template: the tool title and the gist that `render` makes now (`_gist`, `inference.py:166`), or the question text of an AskUserQuestion |
| Next | Structured first (open ask, ended turn, plan item). Model fallback **C.** extra key in the Activity call | +about 60 input, +20 output tokens | +20 | Sonnet 5 | Each Activity call | about 700 [E] | +$0.0003 [D] | +$0.2 [E] | The structured rules in §14 cover asks, ended turns and plan items |
| | Model fallback **D.** extra key in the Turn line call. G lean shows Next only when the session does not run, which is after a turn ends | +60 input, +20 output | +20 | Sonnet 5 | Each finished turn | 79 [M] | +$0.0003 [D] | +$0.03 [D] | (same) |
| Trail | None: `activity_turn.line` | — | — | — | Already per finished turn on live sessions | 0 new | $0 | $0; a backfill of an ended session costs $0.014 per turn [M: Request + line means] | — |
| Plan progress (3/7) | None: a feed extractor on `TodoWrite`, `update_plan`, omp `todo` | — | — | — | Each plan tool call | 0 | $0 | $0 | — |

### Totals

| Set | Per day | Change |
|---|---|---|
| Today (Table 1) | about $4.7 [E]: Activity $2.5, Subject $0.9, turn line $0.90, Request $0.22, other $0.2 | — |
| Redesign as written in §8–§14 (intent A, reason by model, Next as key C) | about $5.5 [E] | +$0.8 (+17%) |
| Cheapest set that still fills each G slot (intent B, reason by template, Next structured plus key D, trail and plan with no model) | about $4.75 [E] | +$0.05 (+1%) |
| Cheapest set, and the Subject call stopped (G does not show the Subject; name advice then uses the other sources) | about $3.85 [E] | −$0.85 (−18%) |

Notes:

1. Activity is the largest cost and it is not measured. hage logs only the History calls
   (`history_call`). Before a decision, log Activity and Subject calls in the same table.
2. Intent B uses the Request call, which runs only for live sessions. A new human turn makes a
   session live, so B covers each case where the intent can change.
3. A model change on any of these calls needs an accuracy check before and after, not only a
   cost check.

## 16. One source for Needs you

Three surfaces say "needs you" today. They disagree.

| Surface | Source | Where |
|---|---|---|
| Core Needs you strip | Open asks and fleet problems | `fleet.js:528` (`coreNeeds`) |
| Assistant queue | Open asks and loose ends | `assistant/queue.py:26` (kinds and `TIERS`) |
| Prototype page 7 (before) | Open asks only | `build.py` |

The problem: an agent ends its turn with a question in prose, for example "Use the v2 index or
rebuild v1?". No ask is open. The Assistant queue shows the item. The core strip and the
prototype node do not.

Recommendation:

1. The node Needs line shows the top Assistant item for the session. Rank order: ask 1,
   decision and approval 2, error 3, action 4. Offers (5) and results (6) stay in Next. They are
   not red.
2. The Needs line shows a kind tag. For an ask it keeps the template ("wants to run: ...",
   "asks: ..."). For a loose end it shows the agent's words as a short quote.
3. A session with a Needs item counts in "N sessions wait on you", gets the crimson card, moves to
   the Needs you lane, and counts in the parent's "needs you" roll-up.
4. No new model call. Loose-end detection already runs at each turn end (Haiku, about $0.11 per
   day, see §15).
5. When the Assistant is off, the Needs line falls back to open asks only.

Page 7 shows this with `real=1`. With `real` off, nothing changes.

---
extends: feature, bug-fix, opening-a-pr, babysit, shipping
when: The owner's hage features, tasks and bug fixes: the owner and the agent agree on the work first, then agents build it, prove it and prepare one pull request per spec for the owner's merge.
---

### Agree, then automate

**Spend the owner's attention at the start. Write the agreement as a contract that an agent can check. Then build, prove and prepare the landing with no questions, and come back to the owner once per batch.**

The owner merges. An agent merges only when the owner says "land it" for that pull request. Post public text (a pull request, an issue, a comment) only with the owner's approval. A standing approval that the owner gave for this spec counts.

#### Phase 1. Intake

Sort the request into one lane. Tell the owner the lane and the goal in one line. Do not wait for an answer.

- **Foggy:** the way to the goal is not clear and the work does not fit in one session. Go to phase 2 with `/wayfinder`.
- **Clear idea, open decisions:** the work fits in one session. Go to phase 2 with `/grill-with-docs`.
- **Bug:** the bug issue is a one-ticket spec on its own spec branch, and the repro from Bug fix step 1 is its done check. Go to the Bug fix steps. If the expected behaviour is not clear, go to phase 2 first.
- **Ticket already clear:** go to phase 4.

#### Phase 2. Agree

Use `/wayfinder` for foggy work (prototype tickets run the pstack Prototype playbook, research tickets run `/research`). Use `/grill-with-docs` for one-session work. New terms go into `GLOSSARY.md` and hard choices into `docs/adr/` as you go.

Before you ask the owner anything, classify the question:

- **A fact** (what the code does, what a tool supports, which variant behaves better): find it yourself in the code, the docs or a run, or settle it with the Prototype playbook. Do not ask the owner.
- **A preference** (what the owner wants): ask the owner. Ask one question per turn. Explain each option in plain words. Put the recommended option first. Use the harness's question tool (`AskUserQuestion` on Claude Code). This rule overrides a skill that asks a round of questions.

Phase 2 ends when no decision is open and the owner confirms the agreement. Before the first public post of the spec, ask the owner once to approve its public text: the spec issue and its ticket issues, a grilling issue for an escalation, its pull request, the comments on it, and the closing comments on its tickets. For `/wayfinder`, ask before it charts the map, because charting creates issues. For `/grill-with-docs`, ask in the turn after the owner confirms the agreement.

#### Phase 3. Contract

1. Run `/to-spec`. Add two sections to its template, after "Testing Decisions":
   - `## Done check`: one command, or one `verify` journey (`vh`), that fails on `main` today and passes when the spec is done. Show today's failing output.
   - `## How to prove each story`: for each user story, the test seam or the `vh` journey that proves it.
2. For a shape that is hard to undo (a stored format, a new data shape, a public contract), run `/architect` with checkpoint. The owner signs off on the sketch before code starts.
3. Run `/to-tickets` with its quiz. Each ticket gets one acceptance check that a command or a `vh` journey can run. Read the triggers in `docs/agents/cross-cutting-concerns.md` and note each matching concern and its action in the ticket.

#### Phase 4. Readiness gate

A ticket goes to the build only when all five hold:

1. The result can be observed: each acceptance criterion names output that a command or `vh` shows.
2. The test seams are agreed with the owner.
3. The done check runs and fails today. A check that already passes proves nothing.
4. No decision is open.
5. The change is easy to undo: no release, no data migration, no change to shared settings.

A fail sends the ticket back to phase 2. Name the gap. Record each gate result in the decision trail (the **show-me-your-work** skill).

#### Proof chain

Each brake can stop the work. Run them in this order.

On each ticket branch, before it merges into the spec branch:

1. The ticket owner runs only the tests that its change touches (`just test <path relative to app/>`), then `/deslop` and `/no-comments`, then `just concerns origin/main`, then proves its acceptance check with `vh`. Self-proof is not a verdict.

On the spec branch, after every ticket merges into it:

2. One full `just check`. First check the load (`uptime`, `df -h`) and wait when other sessions keep the machine busy. Run it in the background with a log. Read the FAILED lines and the real exit code, not the exit code of a wrapper. Rerun each failure alone and on the base before you call it a flake.
3. The `code-review` skill, with the merge-base of the spec branch and `origin/main` as the fixed point. Its Spec axis checks the code against the agreement.
4. `interrogate`, only when the design is contested.

On the pull request, after Opening a PR:

5. CI green on the head (the Babysit steps).
6. The independent verdict (the Shipping steps).

A finding from a brake sends its ticket back to its owner. That is one fix round. After two fix rounds on one ticket, stop work on that ticket and report it in the hand-off with the finding and its evidence. The owner chooses another round, a narrower ticket, or no ticket.

#### Escalation

Stop a ticket only for one of these:

- a step that cannot be undone,
- a decision that the spec does not cover,
- a dead end: the evidence rules out every plan.

Record the question as a `wayfinder:grilling` issue linked to the spec, and put it in the hand-off as a "Needs you" item. Pause only that ticket. The other tickets continue. Ask the owner at once only when no other work can continue.

#### Hand-off

Send one summary per batch, in the style of the **ketchup** skill. Start with one line: the spec, how many tickets are ready, how many need the owner. Then one item per ticket:

- **Ready:** what it does, its live proof, CI, and its risk in a few words.
- **Needs you:** the open question, each option explained, the recommended option first.

End with one question: does the owner merge the pull request, or does the agent land it?

#### After the merge

When the pull request reads merged, whoever merged it:

1. Watch CI on `main` for the merge commit (`gh run watch --exit-status`). Fix a red run before the next task.
2. Close each ticket with a comment that names the merge commit.
3. Copy `.verify-evidence/` out, then remove the worktrees and the branches.
4. Tell the owner to run `hage update`.

#### Upkeep

- When agents repeat a mistake, run `/correct` to turn it into a check that fails on that mistake.
- When a spec changes a feature that the `verify` skill's feature map covers, run `/maintain-verification-skill`.

#### Changes to the bundled steps

- **Before** "`how` over the affected subsystem." Run phases 1 to 4. Build only the tickets that pass the readiness gate, and only the spec's tickets.
- **Replace** "`architect` for parallel design exploration." The spec's Implementation Decisions and the signed checkpoint sketch settle the design. A design question that they do not settle and that changes what a user sees is an escalation.
- **In** "Write the throughput checkpoint as four todo items." Make a spec branch `spec/<N>-<slug>` from a fresh `origin/main`. Give each ticket one owner on its own branch from the spec branch, in its own worktree. The blocking edges from `/to-tickets` set the order. Tickets with no open blocker run in parallel.
- **In** "Delegate code-writing to a subagent using your configured feature model" The brief names the ticket, its acceptance check, the agreed test seams and the **tdd** skill at those seams. It also says: run brake 1 of the proof chain, put `timeout N` on every command, never end the turn while a background command runs, and hand back once, when the commit is made and the touched tests pass.
- **In** "Verify on the matching surface." The surface is the `verify` skill (`vh`), never the live `~/.hage` daemon. Here run only brake 1 of the proof chain. Brakes 2 to 4 run after every ticket merges into the spec branch.
- **Replace** "Rebase into small, ordered commits. Stack follow-ups." Merge each finished ticket branch into the spec branch with `git merge --no-ff`. Do not rebase a branch that you pushed or that another worktree holds.
- **In** "Reproduce it yourself on the matching surface via the driver skill (Non-negotiables)" The driver skill is `verify` (`vh`). The repro is one command or one `vh` journey that fails on the bug now, and it is the bug's done check. Form no theory before that command fails. When the expected behaviour is not clear, go to phase 2. Then check the readiness gate, and make the spec branch `spec/<N>-<slug>` from a fresh `origin/main`.
- **In** "Verify on the same surface. The original repro now passes." Run brake 1 of the proof chain here. Then merge the fix into the spec branch and run brakes 2 to 4.
- **In** "Stage the commits so the failing repro lands before the fix in git history." Use a new commit for each step, not an amend.
- **In** "Run **Opening a PR**." Open one pull request per spec, from the spec branch, after brakes 2 to 4 pass.
- **Replace** "**Reply:** what you built, what you chose and why, the throughput checkpoint, open decisions." Reply with the hand-off.
- **Replace** "**Reply:** what was broken, root cause, fix, how you verified." Reply with the hand-off. In the item, name the root cause and quote the repro's failing and passing output.
- **In** "**Worktree.** Work from a git worktree off main." Never work in the main tree, because other sessions use it. Copy `.verify-evidence/` out of a worktree before you remove it.
- **Replace** "Rebase into small, ordered commits before opening PRs." Keep the merge history of the spec branch. Do not rebase it.
- **Replace** "Amend when the fix belongs in a just-made commit." Make a new commit; do not amend. Name the issue as `(#N)`. Never write a close keyword (`fix`, `close`, `resolve` with `#N`) in a commit message or the pull request body. Tickets close after the merge, with a comment.
- **After** "`## Verification`: 1–3 bullets, each a real run path and its outcome." In Verification, add the done check's output before the change (failing) and after it (passing), trimmed to the decisive lines, as the `pr` skill asks. After the sections, add `## Agent and model` from the repository's pull request template.
- **Replace** "Prefer five narrow PRs to one large PR." Open one pull request per spec. Make the specs and tickets narrow instead.
- **Replace** "Rebase on trunk before substantial stack work." Merge `origin/main` into the spec branch when it falls behind.
- **In** "**Readiness.** Open every PR ready, never as a draft." Before you create the pull request, make sure the owner approved public text for this spec (phase 2).
- **Replace** "Opening a PR does not start a babysit. Post the URL and keep building. Finish the phase or stack first. Run a separate babysit pass only when the user asks for one after the whole stack exists. A babysit for each new PR stalls the build and spends checks on commits later waves restart." The spec's pull request carries the whole spec, so start the Babysit steps in `drive` mode when it opens.
- **Replace** "A conflict and the watcher's `behind-base` gate are the two blockers you report rather than resolve. For a conflict, say which branch needs the rebase. For `behind-base`, the base branch requires an up-to-date head, so say which branch needs its base brought in. Then stop." The coordinator owns the spec branch, so it resolves a conflict or `behind-base` itself: merge `origin/main` into the spec branch (hage merges, it does not rebase), run the touched tests, push, and send the pull request back to the Shipping verdict.
- **In** "**Resolve the forge, then verify each PR independently before it lands.**" Run this step and step 3 without landing authority, before the hand-off. The verifier runs the spec's done check and each ticket's acceptance check with `vh`. Record the verdict in the hand-off and the decision trail. Post it on the pull request only with the owner's approval.
- **In** "**Land bottom-up, one PR at a time.**" Run this step only after the owner says "land it" for this pull request. Otherwise stop at merge-ready with the verdict, and the owner merges.
- **After** "**Stop at the ceiling.**" Run "After the merge".

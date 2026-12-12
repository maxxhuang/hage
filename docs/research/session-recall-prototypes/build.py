"""Builds the throwaway session-recall prototypes: one self-contained HTML page per direction.

Run: python3 build.py   (writes the *.html files next to this script; no network, no deps)
All session content is synthetic. It copies the shapes of hage's row fields, not real text.
"""

import base64
import json
import pathlib

HERE = pathlib.Path(__file__).parent

TASKS = [
    {"id": "t1", "name": "checkout-retries", "hue": "#2E9BE0"},
    {"id": "t2", "name": "docs-site-v2", "hue": "#12A87E"},
    {"id": "t3", "name": "ranker-eval", "hue": "#D4A800"},
    {"id": "t0", "name": "Unassigned", "hue": "#8A8F98"},
]

# state: running | waiting | idle | unknown.  attention: you | unseen | None.
S = [
    dict(id="s_7c21e4a9", task="t1", agent="claude", name="retry-backoff", state="running", ago="now", started="3h",
         repo="acme-api", branch="feat/412-capture-backoff", ticket="#412", ticketTitle="Retry failed card captures with backoff",
         subject="acme-api payment retry backoff", activity="editing backoff jitter in retry_policy.py",
         quote="I'll cap the jitter at 30 s and rerun the client tests.",
         first="Implement exponential backoff for failed card captures, see #412",
         last="cap the jitter at 30 s, product says longer waits look like a hang",
         title="Exponential backoff for card captures",
         intent="Retry failed card captures with capped backoff", next="it will rerun the client tests",
         skills=["tdd", "grilling"], subagents=2,
         trail=["read retry_policy.py and #412", "wrote failing timing tests", "editing backoff jitter"],
         clue="adds jitter to the card-capture retries"),
    dict(id="s_b40e9d13", task="t1", agent="codex", state="waiting", attention="you", ago="1m", started="50m",
         repo="acme-api", branch="fix/flaky-capture-retry", ticket="#418", ticketTitle="test_capture_retry flakes on CI",
         subject="acme-api retry test flakiness", activity="rerunning test_capture_retry 50 times to catch the flake",
         quote="The flake goes away with a fresh DB. I need to reset the volume to confirm.",
         first="test_capture_retry fails about 1 in 20 on CI, find out why", last="test_capture_retry fails about 1 in 20 on CI, find out why",
         title="Flaky capture retry test", ask="Bash: docker compose down -v",
         why="wants to delete the test database volume",
         intent="Find why test_capture_retry fails 1 run in 20", next="you: allow or deny the volume reset",
         skills=["diagnosing-bugs"], subagents=0,
         trail=["reproduced the flake 3 of 60 runs", "found a shared DB row", "asks to reset the DB volume"],
         clue="hunts the flaky CI test and waits for your OK"),
    dict(id="s_19ad55f0", task="t1", agent="claude", name="pr-431-review", state="idle", attention="unseen", ago="2h", started="3h",
         repo="acme-api", branch="main", ticket="PR 431", ticketTitle="Idempotency keys for capture requests",
         subject="PR 431 idempotency key review", activity="agent reports the review is posted with 3 comments",
         quote="Posted 3 comments. The main risk: the key TTL is shorter than the retry window.",
         first="/review 431", last="/review 431", title="Review PR #431",
         intent="Review PR 431 (idempotency keys) before merge", next="read its 3 review comments",
         skills=["code-review"], subagents=3,
         trail=["read the PR 431 diff", "ran 3 review subagents", "posted 3 comments"],
         clue="reviewed the idempotency-key pull request"),
    dict(id="s_e2f08a71", task="t1", agent="omp", state="running", ago="4m", started="1d",
         repo="acme-api", branch="feat/412-retry-metrics", ticket="#412", ticketTitle="Retry failed card captures with backoff",
         subject="acme-api capture retry metrics", activity="adding a retry_attempts counter to the capture handler",
         quote="Counter added. I will label it by decline code next.",
         first="read AGENTS.md and the knowledge folder first", last="now add a Prometheus counter for each retry attempt, label by decline code",
         title="Knowledge review",
         intent="Count capture retry attempts by decline code", next="it will add the decline-code label",
         skills=[], subagents=0,
         trail=["read AGENTS.md and knowledge", "found the capture handler", "adding retry_attempts counter"],
         clue="counts retry attempts for a dashboard"),

    dict(id="s_5a9b0c44", task="t2", agent="claude", name="docs-nav", state="running", ago="now", started="2h",
         repo="web-docs", branch="feat/navtree-sidebar", ticket="#77", ticketTitle="Docs sidebar on NavTree",
         description="Move the docs sidebar to the new NavTree component",
         subject="web-docs sidebar navigation", activity="fixing a hydration warning in Sidebar.tsx",
         quote="The warning comes from the active-link check that runs on the server.",
         first="Migrate the sidebar to NavTree from the design system", last="keep the old anchors working, people bookmark them",
         title="Migrate sidebar to NavTree",
         intent="Move the docs sidebar to the new NavTree component", next="it will redirect the old anchors",
         skills=["frontend-design"], subagents=1,
         trail=["swapped Sidebar for NavTree", "kept old anchors", "fixing a hydration warning"],
         clue="moves the docs sidebar to a new component"),
    dict(id="s_c3d71e02", task="t2", agent="agy", state="waiting", attention="you", ago="6m", started="40m",
         repo="web-docs", branch="fix/search-index", ticket="#81", ticketTitle="Search on docs preview returns nothing",
         subject="web-docs search index build", activity="agent reports the index upload failed with 403",
         quote="Which index do you want: docs_v2 or docs_v2_staging?",
         first="the search on the docs preview returns nothing, fix the index build", last="the search on the docs preview returns nothing, fix the index build",
         title="Fix docs search index", ask="Question: docs_v2 or docs_v2_staging?",
         why="asks which search index to write to",
         intent="Fix the empty search on the docs preview", next="you: pick the index name",
         skills=[], subagents=0,
         trail=["found an empty index", "rebuilt the records", "upload got 403; asks which index"],
         clue="fixes docs search and asks which index to use"),
    dict(id="s_8f6e2d90", task="t2", agent="pi", state="unknown", ago="3d", started="3d",
         repo="web-docs", branch="chore/link-sweep", ticket=None, ticketTitle=None,
         subject="web-docs broken link sweep", activity="listing 41 broken links from the crawler report",
         quote="41 links fail. 30 of them are old /v1/ paths.",
         first="crawl the preview and list every broken link", last="group them by section",
         title=None,
         intent="List and group the broken links on the docs preview", next="fix or redirect the /v1/ paths",
         skills=[], subagents=0,
         trail=["crawled the preview", "found 41 broken links", "grouped them by section"],
         clue="the broken-link crawl from three days ago"),
    dict(id="s_d1f7a3b5", task="t2", agent="codex", state="idle", ago="1d", started="1d",
         repo="web-docs", branch="feat/sample-ci", ticket="#79", ticketTitle="Compile docs code samples in CI",
         subject="web-docs code sample CI", activity="agent reports 12 of 12 code samples compile",
         quote="All 12 samples compile. The CI job is in .github/workflows/samples.yml.",
         first="make every code sample in the docs compile in CI", last="also run the Python ones",
         title="Compile docs samples in CI",
         intent="Compile every docs code sample in CI", next="open a pull request",
         skills=["tdd"], subagents=0,
         trail=["listed 12 samples", "added a CI job", "agent reports 12 of 12 compile"],
         clue="makes docs code samples compile in CI"),

    dict(id="s_2b8c6f17", task="t3", agent="claude", name="ndcg-drop", state="running", ago="1m", started="5h",
         repo="ml-ranker", branch="investigate/v42-ndcg", ticket="#203", ticketTitle="NDCG@10 drop in model v42",
         subject="ml-ranker v42 NDCG regression", activity="comparing feature importances between v41 and v42",
         quote="The dwell_time feature lost most of its weight in v42.",
         first="NDCG@10 dropped 2.1 points between v41 and v42, find the cause", last="ignore the holiday week, it skews clicks",
         title="Investigate v42 NDCG drop",
         intent="Find why NDCG@10 dropped 2.1 points in v42", next="it will report the top suspect feature",
         skills=["diagnosing-bugs", "why"], subagents=3,
         trail=["reproduced the 2.1 point drop", "excluded the holiday week", "comparing feature importances"],
         clue="investigates the quality drop of model v42"),
    dict(id="s_6e0a4d38", task="t3", agent="codex", state="running", ago="6m", started="2h",
         repo="ml-ranker", branch="feat/stratified-eval", ticket="#198", ticketTitle="Stratify the eval split by market",
         subject="ml-ranker eval split", activity="adding a stratified sampler to eval/split.py",
         quote="The new split keeps each market within 1% of its share.",
         first="the eval set is 80% one market; make the split stratified by market", last="the eval set is 80% one market; make the split stratified by market",
         title="Stratified eval split",
         intent="Stratify the eval split by market", next="it will rerun the baseline eval",
         skills=["tdd"], subagents=0,
         trail=["measured market shares", "wrote the sampler test", "adding the stratified sampler"],
         clue="balances the evaluation set across markets"),
    dict(id="s_f9c2b1e6", task="t3", agent="omp", state="waiting", attention="you", ago="2m", started="4h",
         repo="ml-ranker", branch="chore/dwell-backfill", ticket="#205", ticketTitle="Backfill dwell_time for 90 days",
         subject="ml-ranker dwell_time backfill", activity="cleaning up the temporary backfill output",
         quote="The backfill is done. I want to delete the temp output now.",
         first="backfill the dwell_time feature for the last 90 days", last="backfill the dwell_time feature for the last 90 days",
         title="dwell_time backfill", ask="Bash: aws s3 rm s3://ranker-tmp/dwell --recursive",
         why="wants to delete temp files in S3",
         intent="Backfill dwell_time for the last 90 days", next="you: allow or deny the S3 delete",
         skills=[], subagents=1,
         trail=["ran 90 daily backfill jobs", "checked row counts", "asks to delete temp S3 output"],
         clue="the dwell-time backfill that wants to delete S3 files"),
    dict(id="s_0d4e8a2c", task="t3", agent="claude", state="idle", attention="unseen", ago="5h", started="6h",
         repo="ml-ranker", branch="docs/rollout-v42", ticket=None, ticketTitle=None,
         subject="ml-ranker v42 rollout note", activity="agent reports the draft is in docs/rollout-v42.md",
         quote="The draft is in docs/rollout-v42.md. It lists 3 open risks.",
         first="draft the rollout note for v42", last="add the open risks section",
         title="v42 rollout note",
         intent="Draft the v42 rollout note", next="read the draft",
         skills=[], subagents=0,
         trail=["read the v42 changelog", "drafted the note", "added 3 open risks"],
         clue="drafted the release note for model v42"),

    dict(id="s_a7b3c9d1", task="t0", agent="claude", state="running", ago="now", started="30m",
         repo="infra-terraform", branch="main", ticket=None, ticketTitle=None,
         subject="infra-terraform NAT gateway cost", activity="summing NAT gateway bytes by subnet from the cost export",
         quote="Most of the new NAT bytes come from one subnet.",
         first="why did the NAT bill double in October?", last="only the us-east-1 account",
         title="NAT gateway cost spike",
         intent="Find why the October NAT gateway bill doubled", next="it will name the subnet and its service",
         skills=["why"], subagents=0,
         trail=["loaded the cost export", "filtered to us-east-1", "summing NAT bytes by subnet"],
         clue="the cloud bill question"),
    dict(id="s_3e6f0b72", task="t0", agent="pi", state="unknown", ago="2d", started="2d",
         repo="dotfiles", branch="main", ticket=None, ticketTitle=None,
         subject="dotfiles zsh startup time", activity="agent reports startup is 120 ms after lazy nvm loading",
         quote="Startup is 120 ms now. nvm loads on first use.",
         first="my shell takes 2 seconds to start", last="my shell takes 2 seconds to start",
         title=None,
         intent="Make the shell start fast", next="nothing left; close it",
         skills=[], subagents=0,
         trail=["profiled zsh startup", "found nvm at 1.6 s", "lazy-loaded nvm"],
         clue="the slow shell startup"),
    dict(id="s_9c1d2e5f", task="t0", agent="agy", state="running", ago="2m", started="1h",
         repo="web-console", branch="chore/client-regen", ticket=None, ticketTitle=None,
         subject="acme-api OpenAPI client regen", activity="regenerating the TypeScript client from openapi.yaml",
         quote="17 type errors left in web-console after the regen.",
         first="regenerate the TS client and fix the type errors in web-console", last="regenerate the TS client and fix the type errors in web-console",
         title="Regenerate API client",
         intent="Regenerate the API client and fix web-console types", next="it will fix 17 type errors",
         skills=[], subagents=0,
         trail=["regenerated the client", "found 17 type errors", "fixing type errors"],
         clue="regenerates the API client for the web console"),
    dict(id="s_4f2a7e8b", task="t0", agent="codex", state="running", ago="3m", started="1h",
         repo="acme-api", branch="fix/webhook-replay", ticket="#420", ticketTitle="Reject replayed webhooks",
         subject="acme-api webhook signature check", activity="writing a test for an expired timestamp header",
         quote="Requests older than 5 minutes now get a 400.",
         first="webhook signatures: reject requests older than 5 minutes", last="use 300 s, and log the rejected ones",
         title="Webhook replay protection",
         intent="Reject replayed webhooks older than 5 minutes", next="it will add the rejection log",
         skills=["tdd"], subagents=0,
         trail=["read the signature check", "added the 300 s window", "testing an expired timestamp"],
         clue="protects webhooks against replay"),

    # Sessions with children. parent: the hage session that spawned this one (hage's parent_id).
    # start: fork (full history copy) | seed (a text handoff) | blank, as in hage's lineage.
    # short: the 1-3 word label on the parent's child strip. subdone: finished in-process subagents.
    dict(id="s_5e1a7c30", task="t1", agent="claude", name="pr-440", state="running", ago="2m", started="40m",
         repo="acme-api", branch="main", ticket="PR 440", ticketTitle="Partial refunds for captured payments",
         subject="PR 440 partial refund fan-out review", activity="waits for the 3 reviewer sessions to report",
         quote="Security and API reviews are in progress. The test reviewer is blocked on you.",
         first="review PR 440 with three reviewers: security, tests, API", last="review PR 440 with three reviewers: security, tests, API",
         title="Fan-out review of PR 440",
         intent="Review PR 440 (partial refunds) with three reviewer sessions", next="it will merge the 3 reviews into one comment",
         skills=["code-review"], subagents=0,
         trail=["read the PR 440 diff", "spawned 3 reviewer sessions", "waits for their reports"],
         clue="splits the refund pull request review across helpers"),
    dict(id="s_5e1a7c31", start="seed", task="t1", agent="codex", parent="s_5e1a7c30", short="security", state="running", ago="1m", started="38m",
         repo="acme-api", branch="review/440-security", ticket="PR 440", ticketTitle="Partial refunds for captured payments",
         subject="PR 440 refund endpoint security", activity="tracing which roles can call POST /refunds",
         quote="Only the billing role reaches the handler. Checking the amount bound next.",
         first="security review of PR 440: auth, amount bounds, replay", last="security review of PR 440: auth, amount bounds, replay",
         title="Security review",
         intent="Check the refund endpoint for security holes", next="it will report to its parent",
         skills=[], subagents=0,
         trail=["read the refund handler", "checked the role guard", "tracing callers of POST /refunds"]),
    dict(id="s_5e1a7c32", start="seed", task="t1", agent="claude", parent="s_5e1a7c30", short="tests", state="waiting", attention="you", ago="3m", started="38m",
         repo="acme-api", branch="review/440-tests", ticket="PR 440", ticketTitle="Partial refunds for captured payments",
         subject="PR 440 refund test coverage", activity="listing refund cases that no test covers",
         quote="Two cases have no test. I want to run the suite on staging to be sure.",
         first="test review of PR 440: what refund cases have no test?", last="test review of PR 440: what refund cases have no test?",
         title="Test review", ask="Bash: pytest tests/refunds --db=staging",
         why="wants to run the refund tests on staging",
         intent="Check that the tests cover partial refunds", next="you: allow or deny the staging run",
         skills=["tdd"], subagents=0,
         trail=["read the refund tests", "found 2 untested cases", "asks to run tests on staging"],
         clue="the coverage reviewer of the refund change"),
    dict(id="s_5e1a7c33", start="seed", task="t1", agent="omp", parent="s_5e1a7c30", short="API compat", state="idle", attention="unseen", ago="9m", started="38m",
         repo="acme-api", branch="review/440-api", ticket="PR 440", ticketTitle="Partial refunds for captured payments",
         subject="PR 440 refund API compatibility", activity="agent reports no breaking change and 1 note",
         quote="No breaking change. One note: the new amount field is optional but undocumented.",
         first="API review of PR 440: any breaking change for clients?", last="API review of PR 440: any breaking change for clients?",
         title="API review",
         intent="Check the refund API for breaking changes", next="its parent reads the report",
         skills=[], subagents=0,
         trail=["diffed the OpenAPI spec", "checked 3 client SDKs", "reported 1 note"]),

    dict(id="s_6b0d9e10", task="t0", agent="claude", name="oncall-sweep", state="idle", ago="35m", started="1h",
         repo="ops-runbooks", branch="main", ticket=None, ticketTitle=None,
         subject="on-call incident sweep", activity="agent reports 2 investigations started, then it ended",
         quote="Started one investigation for each paged incident. Done.",
         first="sweep my paged incidents and start one investigation for each", last="sweep my paged incidents and start one investigation for each",
         title="On-call sweep",
         intent="Start one investigation for each paged incident", next="read each investigation's report",
         skills=[], subagents=0,
         trail=["listed 2 paged incidents", "spawned 2 investigations", "ended"],
         clue="the pager sweep that has finished"),
    dict(id="s_6b0d9e11", start="seed", task="t0", agent="agy", parent="s_6b0d9e10", short="checkout 5xx", state="running", ago="1m", started="1h",
         repo="ops-runbooks", branch="main", ticket="INC-0042", ticketTitle="Checkout 5xx rate above 2%",
         subject="checkout 5xx alert investigation", activity="comparing the 5xx rate with the 14:05 deploy",
         quote="The 5xx rate rose 3 minutes after the 14:05 deploy.",
         first="investigate incident INC-0042: checkout 5xx above 2%", last="investigate incident INC-0042: checkout 5xx above 2%",
         title="Investigate INC-0042",
         intent="Find the cause of the checkout 5xx alert", next="it will name the cause and a fix",
         skills=["investigate"], subagents=2,
         trail=["read the alert", "pulled 5xx by pod", "comparing with the 14:05 deploy"],
         clue="the outage hunt that still runs after its launcher ended"),
    dict(id="s_6b0d9e12", start="seed", task="t0", agent="agy", parent="s_6b0d9e10", short="disk full", state="idle", attention="unseen", ago="20m", started="1h",
         repo="ops-runbooks", branch="main", ticket="INC-0043", ticketTitle="Disk above 90% on a batch host",
         subject="batch host disk alert investigation", activity="agent reports log rotation failed; disk is at 71% after cleanup",
         quote="The log rotation job failed on Monday. Disk is at 71% after cleanup.",
         first="investigate incident INC-0043: disk above 90%", last="investigate incident INC-0043: disk above 90%",
         title="Investigate INC-0043",
         intent="Find why a batch host's disk filled up", next="read its report",
         skills=["investigate"], subagents=0,
         trail=["read the alert", "found 40 GB of old logs", "cleaned up; disk at 71%"]),

    dict(id="s_2b8c6f99", task="t3", agent="claude", name="ndcg-retrain", parent="s_2b8c6f17", start="fork", state="running", ago="3m", started="40m",
         repo="ml-ranker", branch="exp/v42-dwell-restored", ticket="#203", ticketTitle="NDCG@10 drop in model v42",
         subject="ml-ranker v42 retrain with dwell_time", activity="training v42b with the old dwell_time weight",
         quote="Epoch 3 of 8. Validation NDCG@10 is already 1.4 points above v42.",
         first="NDCG@10 dropped 2.1 points between v41 and v42, find the cause", last="fork: retrain v42 with the v41 dwell_time weight and compare",
         title="Retrain v42 with dwell_time",
         intent="Retrain v42 with the old dwell_time weight", next="it will compare NDCG@10 with v41",
         skills=[], subagents=0,
         trail=["forked from the NDCG investigation", "restored the dwell_time weight", "training v42b"],
         clue="the side experiment split off from the ranking-quality hunt"),
]

# In-process subagents (not hage sessions): how many of each session's subagents have finished.
SUBDONE = {"s_6b0d9e11": 1, "s_7c21e4a9": 1, "s_19ad55f0": 3, "s_5a9b0c44": 0, "s_2b8c6f17": 1, "s_f9c2b1e6": 1}

# Page 7 "realistic data" (real=1): what hage could produce at the cheapest cost. plan: (done, total, current item)
# only where the agent writes one; reason: template from the tool call; intent: Request-call style phrase.
REAL = {
    "s_7c21e4a9": dict(intent="Add capped exponential backoff with jitter to failed card captures"),
    "s_b40e9d13": dict(intent="Find why test_capture_retry fails about one run in twenty", reason="wants to run: docker volume rm test_db"),
    "s_19ad55f0": dict(intent="Review PR 431 on idempotency keys and say if it can merge", items=[("decision", "Use the v2 index or rebuild v1?"), ("offer", "I can also add metrics.")]),
    "s_e2f08a71": dict(intent="Count capture retry attempts and label them by decline code", plan=(1, 3, "add the decline_code label to the counter")),
    "s_5a9b0c44": dict(intent="Replace the docs Sidebar with the new NavTree component", plan=(4, 6, "keep the old anchors with redirects")),
    "s_c3d71e02": dict(intent="Fix the empty search results on the docs preview site", reason="asks: which index name?"),
    "s_8f6e2d90": dict(intent="List the broken links on the docs preview and group them", items=[("decision", "Group by page or by link target?")]),
    "s_d1f7a3b5": dict(intent="Compile all docs code samples in a CI job", items=[("error", "Turn ended with an error: the CI runner token expired (401).")]),
    "s_2b8c6f17": dict(intent="Find why NDCG@10 dropped 2.1 points in the v42 ranker"),
    "s_6e0a4d38": dict(intent="Split the eval set by market with a stratified sampler", plan=(3, 4, "rerun the baseline eval on the new split")),
    "s_f9c2b1e6": dict(intent="Backfill the dwell_time feature for the last 90 days", reason="wants to run: aws s3 rm --recursive s3://ml-tmp/backfill/", plan=(4, 5, "delete the temporary backfill output")),
    "s_0d4e8a2c": dict(intent="Write the rollout note for ranker v42 with open risks", items=[("approval", "Ready to push the branch, OK?")]),
    "s_a7b3c9d1": dict(intent="Find why the October NAT gateway bill doubled"),
    "s_3e6f0b72": dict(intent="Make the zsh shell start faster"),
    "s_9c1d2e5f": dict(intent="Regenerate the API client and fix the web-console type errors", plan=(1, 3, "fix the type errors in orders.ts")),
    "s_4f2a7e8b": dict(intent="Reject webhooks with a timestamp older than five minutes"),
    "s_5e1a7c30": dict(intent="Review PR 440 on partial refunds using three reviewer sessions"),
    "s_5e1a7c31": dict(intent="Check the refund endpoint for security problems"),
    "s_5e1a7c32": dict(intent="Check that the tests cover partial refunds", reason="wants to run: pytest tests/refunds --env staging"),
    "s_5e1a7c33": dict(intent="Check the refund API for breaking changes", plan=(3, 3, ""), items=[("offer", "Also add metrics?")]),
    "s_6b0d9e10": dict(intent="Start one investigation for each paged incident"),
    "s_6b0d9e11": dict(intent="Find the cause of the checkout 5xx alert"),
    "s_6b0d9e12": dict(intent="Find why the disk on a batch host filled up"),
    "s_2b8c6f99": dict(intent="Retrain the v42 ranker with the old dwell_time weight"),
}

# Optional signals for page 7 ("+" toggles). Synthetic, keyed by session id.
# pr: (label, ci) with ci in pass | fail | run | None.  you: when you last wrote.  plan: (done, total) from
# the agent's own todo list.  files: (count, most-edited file, diff stat).
PLUS = {
    "s_7c21e4a9": dict(pr=None, you="14m", plan=(3, 5), files=(3, "retry_policy.py", "+84 −12")),
    "s_b40e9d13": dict(pr=None, you="48m", plan=(2, 4), files=(1, "conftest.py", "+6 −1")),
    "s_19ad55f0": dict(pr=("PR 431", "pass"), you="3h", plan=None, files=None),
    "s_e2f08a71": dict(pr=None, you="9m", plan=(1, 3), files=(2, "capture_handler.py", "+31 −2")),
    "s_5a9b0c44": dict(pr=("PR 88 draft", "run"), you="22m", plan=(4, 6), files=(7, "Sidebar.tsx", "+212 −140")),
    "s_c3d71e02": dict(pr=None, you="40m", plan=None, files=(2, "build-index.mjs", "+18 −4")),
    "s_8f6e2d90": dict(pr=None, you="3d", plan=None, files=None),
    "s_d1f7a3b5": dict(pr=None, you="1d", plan=(3, 3), files=(2, "samples.yml", "+58 −0")),
    "s_2b8c6f17": dict(pr=None, you="2h", plan=(2, 5), files=None),
    "s_6e0a4d38": dict(pr=None, you="2h", plan=(3, 4), files=(2, "split.py", "+47 −9")),
    "s_f9c2b1e6": dict(pr=None, you="4h", plan=(4, 5), files=(1, "backfill.py", "+12 −3")),
    "s_0d4e8a2c": dict(pr=None, you="5h", plan=None, files=(1, "rollout-v42.md", "+64 −0")),
    "s_a7b3c9d1": dict(pr=None, you="25m", plan=None, files=None),
    "s_3e6f0b72": dict(pr=None, you="2d", plan=(3, 3), files=(1, ".zshrc", "+9 −4")),
    "s_9c1d2e5f": dict(pr=None, you="1h", plan=(1, 3), files=(14, "orders.ts", "+380 −291")),
    "s_4f2a7e8b": dict(pr=("PR 434", "fail"), you="20m", plan=(2, 3), files=(2, "webhooks.py", "+40 −3")),
    "s_5e1a7c30": dict(pr=("PR 440", "pass"), you="40m", plan=(2, 4), files=None),
    "s_5e1a7c31": dict(pr=None, you="40m", plan=(1, 3), files=None),
    "s_5e1a7c32": dict(pr=None, you="40m", plan=(2, 3), files=None),
    "s_5e1a7c33": dict(pr=None, you="40m", plan=(3, 3), files=None),
    "s_6b0d9e10": dict(pr=None, you="1h", plan=(3, 3), files=None),
    "s_6b0d9e11": dict(pr=None, you="1h", plan=(2, 4), files=None),
    "s_6b0d9e12": dict(pr=None, you="1h", plan=(4, 4), files=None),
    "s_2b8c6f99": dict(pr=None, you="40m", plan=(1, 3), files=(2, "train.py", "+22 −4")),
}

AGENTS = {"claude":("#D97757", "C"), "codex": ("#1F1F1F", "X"), "omp": ("#6E56CF", "o"),
          "pi": ("#3A7D44", "π"), "agy": ("#4285F4", "A")}

EXT = HERE.parents[2] / "app/src/hage/extensions"
ICONS = {a: "data:image/svg+xml;base64," + base64.b64encode((EXT / a / "icon.svg").read_bytes()).decode() for a in AGENTS}

BOILERPLATE = ["read agents.md", "read the knowledge"]

VARIANTS = [
    ("0-current", "Current", "Baseline. Today's node: name and id, then the Description, else the ≈ Subject, else the agent's title, else the first message. Then the ask, else the ≈ Activity, else the agent's last words. Then the state and the age."),
    ("1-intent-card", "A. Ask card", "Fixed slots: what you asked for (large, first), what it does now, what comes next or why it needs you. Repo, branch and ticket move to a quiet footer."),
    ("2-your-words", "B. Your words", "No model. Your own last instruction, verbatim, is the headline. The first message is under it (skipped when it is boilerplate). Then the agent's last words."),
    ("3-anchors", "C. Anchors", "Identity first: a repo colour stripe, repo / branch / ticket chips, and the ticket's own title as the line. The ≈ Subject is the fallback."),
    ("4-lanes", "D. Triage lanes", "Change the layout, not the card: columns by what you must do (Needs you, Result to see, Running, Quiet). Each card says its intent and why it is in its lane."),
    ("5-glance-peek", "E. Glance and peek", "Dense one-line chips: a short intent, a state colour bar, the age. Hover or focus opens a full card. Hold Alt to open all."),
    ("6-trail", "F. Trail", "Each card shows its last 3 steps as a trail, from what it started on to what it does now, under the intent line."),
    ("7-recommended", "G. Recommended", "A's ask card, made compact, with C's repo colour stripe. The footer holds repo · ticket · branch · name. The switch changes only the arrangement: node content and arrangement are two independent axes. The + toggles add optional signals, so that you can see if each one helps or is noise."),
]
ARRANGEMENTS = [("constellation", "Constellation"), ("ledger", "Ledger"), ("lanes", "Lanes")]

CSS = r"""
:root{--sf:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",system-ui,sans-serif;
--mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,monospace;--paper:#F5F5F7;--card:#FFFFFF;--ink:#1D1D1F;
--ink-soft:#6E6E73;--ink-faint:#8E8E93;--rule:rgba(60,60,67,.20);--rule-soft:rgba(60,60,67,.11);--signal:#B5123A;
--signal-wash:rgba(181,18,58,.09);--tint:#007AFF;--ok:#248A3D;--subject-ink:#1F5FA8;--act-ink:#5E35C9;
--shadow-soft:rgba(0,0,0,.08);--lime:#6FA80F;--unseen:#1D1D1F}
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--paper);color:var(--ink);font:400 13px/1.45 var(--sf);-webkit-font-smoothing:antialiased}
.top{display:flex;align-items:baseline;gap:14px;padding:14px 22px 6px}
.top h1{font:700 22px/1 var(--sf);margin:0;letter-spacing:-.02em}
.top .sub{color:var(--ink-soft)}
.top nav{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
.top nav a{font-size:12px;color:var(--tint);text-decoration:none;padding:2px 7px;border-radius:6px}
.top nav a.on{background:rgba(0,122,255,.11);font-weight:600}
.about{margin:0 22px 8px;color:var(--ink-soft);max-width:900px}
.bar{display:flex;gap:8px;align-items:center;margin:0 22px 10px}
.bar button{font:500 12px var(--sf);border:0;border-radius:7px;padding:5px 10px;background:rgba(120,120,128,.14);cursor:pointer}
.bar .find{font-weight:600;color:var(--tint)}
.bar .msg{color:var(--ink-soft)}
.waits{margin:0 22px 12px;padding:8px 12px;border-radius:12px;background:var(--signal-wash);color:var(--signal);font-weight:600}
.field{position:relative;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:26px 30px;padding:6px 22px 40px}
.field svg.tethers{position:absolute;inset:0;pointer-events:none;overflow:visible}
.cluster{position:relative;min-width:0}
.card{min-width:0}
.hub{display:flex;flex-direction:column;align-items:center;margin-bottom:22px}
.hub b{font-weight:600;font-size:13.5px}
.hub i{display:block;width:16px;height:16px;border-radius:50%;margin:3px 0;background:var(--card);border:2px solid var(--hue)}
.hub small{font-family:var(--mono);color:var(--ink-soft);font-size:11px}
.cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px 18px;align-items:start}
.card{position:relative;background:var(--card);border:.75px solid var(--rule);border-radius:10px;padding:8px 10px 8px 46px;
 filter:drop-shadow(0 1px 2px var(--shadow-soft));cursor:pointer;min-height:58px}
.card.running{border:1px solid var(--ink-faint);box-shadow:0 0 0 3px color-mix(in srgb,var(--lime) 22%,transparent)}
.card.unknown,.card.idle{border-style:dashed}
.card.waiting{background:color-mix(in srgb,var(--signal) 9%,var(--card));border:1.5px solid var(--signal)}
.card.hit{outline:3px solid var(--ok)}.card.miss{outline:3px solid var(--signal)}
.ag{position:absolute;left:9px;top:9px;width:28px;height:28px}
.agm{width:14px;height:14px;flex:none;vertical-align:-2px}
.unseen{position:absolute;right:8px;top:8px;width:8px;height:8px;border-radius:50%;background:var(--unseen)}
.row0{display:flex;gap:6px;align-items:baseline;min-width:0}
.nm{font-weight:600;font-size:11.5px;white-space:nowrap}
.sid{font-family:var(--mono);font-size:9.5px;color:var(--ink-soft)}
.l1{font-size:11.5px;font-weight:500}
.l1.inf{font-weight:600;color:var(--subject-ink)}
.lq{font-size:11.5px;color:var(--ink-soft);font-style:italic}
.lq.inf{font-style:normal;color:var(--act-ink)}
.l2{font-size:11.5px;color:var(--ink-soft)}
.waiting .l2,.waiting .ask{color:var(--signal);font-weight:600}
.rail{display:flex;flex-wrap:wrap;gap:3px;margin-top:4px}
.rail span{font-size:9.5px;background:#EEE8FB;color:var(--act-ink);border-radius:8px;padding:0 6px;white-space:nowrap}
.subs{position:absolute;right:10px;bottom:-5px;display:flex;gap:3px}.subs i{width:10px;height:10px;border-radius:50%;background:var(--card);border:1px solid var(--ink-faint)}
.subs i.done{background:var(--ink-faint)}.subs i.live{border-color:var(--ok);box-shadow:0 0 0 1.5px color-mix(in srgb,var(--lime) 35%,transparent)}
.kin{font-size:11px;line-height:1.3;color:var(--ink-soft);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin-bottom:2px}
.kin span{color:var(--ink);font-weight:500}.kin em{font-style:normal;color:var(--ink-faint)}
.strip{display:flex;flex-wrap:wrap;gap:3px 6px;align-items:center;margin-top:4px;padding-top:4px;border-top:.5px dashed var(--rule);font-size:11px;color:var(--ink-soft)}
.strip b{font-weight:600;color:var(--ink)}
.strip .kn{display:inline-flex;align-items:center;gap:3px;white-space:nowrap}
.strip .kn i{width:7px;height:7px;border-radius:50%;background:var(--ink-faint)}
.strip .kn.run i{background:var(--ok)}.strip .kn.you{color:var(--signal);font-weight:600}.strip .kn.you i{background:var(--signal)}
.strip .kn.done i{background:transparent;border:1px dashed var(--ink-faint)}
.strip .kcs{display:flex;flex-wrap:wrap;gap:3px;width:100%}
.strip .kc{font-size:10.5px;border-radius:9px;padding:0 7px;border:1px solid var(--rule);background:var(--card);white-space:nowrap;cursor:pointer}
.strip .kc.run{border-color:var(--ok);color:var(--ok)}.strip .kc.you{background:var(--signal);border-color:var(--signal);color:#fff;font-weight:600}
.strip .kc.done{border-style:dashed;color:var(--ink-soft)}.strip .kc.out{opacity:.55}
.strip .kc.hit{outline:2px solid var(--ok)}.strip .kc.miss{outline:2px solid var(--signal)}
.strip .kt{font:600 12px/1.2 var(--sf);border:0;border-radius:4px;padding:0 6px;background:rgba(120,120,128,.14);cursor:pointer;color:var(--ink)}
.mono{font-family:var(--mono)}
.cover{position:fixed;inset:0;background:var(--paper);display:none;align-items:center;justify-content:center;flex-direction:column;gap:12px;font-size:16px;z-index:9}
.cover.on{display:flex}.cover button{font:600 13px var(--sf);padding:6px 14px;border-radius:8px;border:0;background:var(--tint);color:#fff}
.legend{margin:0 22px 30px;color:var(--ink-soft);font-size:12px}
"""

JS_COMMON = r"""
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const ag = (s) => `<img class="ag" src="${ICONS[s.agent]}" alt="${esc(s.agent)}" title="${esc(s.agent)}">`;
const agm = (s) => `<img class="agm" src="${ICONS[s.agent]}" alt="${esc(s.agent)}" title="${esc(s.agent)}">`;
const stateWord = (s) => ({running:"running", waiting:"waiting on you", idle:"exited", unknown:"unknown"})[s.state];
const boiler = (t) => BOILER.some((b) => (t || "").toLowerCase().startsWith(b));
const cut = (t, n) => (!t || t.length <= n ? t : t.slice(0, n - 1).replace(/\s+\S*$/, "") + "…");
const rail = (s) => s.skills.length ? `<div class="rail">${s.skills.map((k) => `<span>${esc(k)}</span>`).join("")}</div>` : "";
const subs = (s) => {
  if (!s.subagents) return "";
  const d = s.subdone || 0, run = ["running", "waiting"].includes(s.state);
  const t = `${s.subagents} subagents inside this session: ${d} done, ${s.subagents - d} ${run ? "running" : "ended"}`;
  return `<div class="subs" title="${t}">${'<i class="done"></i>'.repeat(d)}${`<i class="${run ? "live" : ""}"></i>`.repeat(s.subagents - d)}</div>`;
};
// Lineage (hage's parent_id). A fork is a child that copied the parent's history; it is shown as its own node.
// A live child of an ended parent is also shown as its own node, so that the running work does not hide.
let KIDS_OPEN = true, LEAN_KIDS = false;
const OPEN = new Set();
const byId = (id) => SESSIONS.find((s) => s.id === id);
const ended = (s) => s.state === "idle" || s.state === "unknown";
const live = (s) => s.state === "running" || s.state === "waiting";
const childrenOf = (s) => SESSIONS.filter((k) => k.parent === s.id);
const kidsOf = (s) => childrenOf(s).filter((k) => k.start !== "fork");
const promoted = (k) => k.parent && (k.start === "fork" || (ended(byId(k.parent)) && live(k)));
const isOpen = (p) => KIDS_OPEN || OPEN.has(p.id);
const shown = (s) => !s.parent || promoted(s) || isOpen(byId(s.parent));
const waits = (s) => typeof NEEDS === "function" ? NEEDS(s) : s.state === "waiting";
const kidWaits = (s) => childrenOf(s).some((k) => waits(k) || kidWaits(k));
function kinLine(s) {
  if (!s.parent) return "";
  const p = byId(s.parent), pi = esc(cut(p.description || p.intent, 70));
  return s.start === "fork"
    ? `<div class="kin" title="forked from ${esc(p.id)}: it has the parent's history up to the fork">⑂ fork of <span>≈ ${pi}</span></div>`
    : `<div class="kin" title="spawned by ${esc(p.id)}">↳ child of <span>≈ ${pi}</span>${ended(p) ? " <em>(parent ended)</em>" : ""}</div>`;
}
const KSTATE = (k) => waits(k) ? "you" : k.state === "running" ? "run" : "done";
function strip(s, toggle = false) {
  const ks = kidsOf(s), fs = childrenOf(s).filter((k) => k.start === "fork");
  if (!ks.length && !fs.length) return "";
  const n = (st) => ks.filter((k) => KSTATE(k) === st).length;
  const counts = [["you", "needs you"], ["run", "running"], ["done", "done"]].filter(([k]) => n(k))
    .map(([k, w]) => `<span class="kn ${k}"><i></i>${n(k)} ${w}</span>`).join("");
  const open = isOpen(s);
  const chips = open ? "" : ks.filter((k) => !LEAN_KIDS || waits(k)).map((k) =>
    `<span class="kc ${KSTATE(k)}${promoted(k) ? " out" : ""}" data-id="${k.id}" title="${esc(k.intent)}">${esc(k.short || cut(k.intent, 18))}</span>`).join("");
  const btn = toggle && ks.length ? `<button class="kt" data-kids="${s.id}" title="${open ? "fold" : "show"} the child sessions">${open ? "▾" : "▸"}</button>` : "";
  const head = ks.length ? `${btn}<b>${ks.length} ${ks.length > 1 ? "children" : "child"}</b>${counts}` : "";
  const fork = fs.length ? `<span class="kn fk">⑂ ${fs.length} fork${fs.length > 1 ? "s" : ""}</span>` : "";
  return `<div class="strip${kidWaits(s) ? " sig" : ""}">${head}${fork}${chips ? `<span class="kcs">${chips}</span>` : ""}</div>`;
}
// Parents first, each followed by its children (depth first), for list-like views.
function treeOrder(rows) {
  const ids = new Set(rows.map((s) => s.id)), out = [];
  const walk = (s, d) => { out.push([s, d]); rows.filter((k) => k.parent === s.id).forEach((k) => walk(k, d + 1)); };
  rows.filter((s) => !s.parent || !ids.has(s.parent)).forEach((s) => walk(s, 0));
  return out;
}
const cls = (s) => `card ${s.state}${waits(s) && s.state !== "waiting" ? " waiting" : ""}`;
const unseen = (s) => s.attention === "unseen" ? '<span class="unseen" title="unseen result"></span>' : "";
const taskOf = (s) => TASKS.find((t) => t.id === s.task);

function clusters(card) {
  return TASKS.map((t) => {
    const rows = SESSIONS.filter((s) => s.task === t.id);
    return `<section class="cluster" style="--hue:${t.hue}"><div class="hub"><b>${esc(t.name)}</b><i></i><small>${rows.length} sessions</small></div>
      <div class="cards">${treeOrder(rows).map(([s]) => `<div class="${cls(s)}${s.parent ? " kid" : ""}" data-id="${s.id}" tabindex="0">${kinLine(s)}${card(s)}${strip(s)}</div>`).join("")}</div></section>`;
  }).join("");
}

function tethers(root) {
  const svg = root.querySelector("svg.tethers"); if (!svg) return;
  const box = root.getBoundingClientRect();
  let out = "";
  root.querySelectorAll(".cluster").forEach((c) => {
    const hub = c.querySelector(".hub small").getBoundingClientRect(), hue = getComputedStyle(c).getPropertyValue("--hue");
    const hx = hub.left + hub.width / 2 - box.left, hy = hub.bottom + 2 - box.top;
    c.querySelectorAll(".card").forEach((k) => {
      const r = k.getBoundingClientRect(), x = r.left + r.width / 2 - box.left, y = r.top - box.top;
      const sig = k.classList.contains("waiting");
      out += `<path d="M${hx} ${hy} C${hx} ${(hy + y) / 2} ${x} ${(hy + y) / 2} ${x} ${y}" fill="none" stroke="${sig ? "#B5123A" : hue}" stroke-opacity="${sig ? 1 : .38}" stroke-width="${sig ? 2 : 1.2}"/>`;
    });
  });
  svg.innerHTML = out;
}

function waitsStrip() {
  const n = SESSIONS.filter(waits).length;
  return n ? `<div class="waits">${n} sessions wait on you</div>` : "";
}

// The find test: a clue, a timer, a click. Times stay in localStorage, per variant.
let target = null, t0 = 0, misses = 0;
function startFind() {
  const done = JSON.parse(localStorage.getItem("recall:" + VARIANT) || "[]").map((r) => r.id);
  const all = SESSIONS.filter((s) => s.clue), pool = all.filter((s) => !done.includes(s.id));
  target = (pool.length ? pool : all)[Math.floor(Math.random() * (pool.length || all.length))];
  t0 = performance.now(); misses = 0;
  document.querySelector(".bar .msg").innerHTML = `Find the session that <b>${esc(target.clue)}</b>. Click it.`;
}
function clicked(id, el) {
  if (!target) return;
  if (id !== target.id) { misses++; el.classList.add("miss"); setTimeout(() => el.classList.remove("miss"), 500); return; }
  const ms = Math.round(performance.now() - t0);
  const all = JSON.parse(localStorage.getItem("recall:" + VARIANT) || "[]");
  all.push({id, ms, misses}); localStorage.setItem("recall:" + VARIANT, JSON.stringify(all));
  el.classList.add("hit"); setTimeout(() => el.classList.remove("hit"), 600);
  const med = all.map((r) => r.ms).sort((a, b) => a - b)[Math.floor(all.length / 2)];
  document.querySelector(".bar .msg").textContent = `${(ms / 1000).toFixed(1)} s, ${misses} wrong clicks. This view: ${all.length} finds, median ${(med / 1000).toFixed(1)} s.`;
  target = null;
}
function glance() {
  const c = document.querySelector(".cover"); c.classList.remove("on");
  document.querySelector(".bar .msg").textContent = "Look for 5 seconds…";
  setTimeout(() => { c.classList.add("on"); }, 5000);
}
function boot(render) {
  const root = document.getElementById("field");
  root.innerHTML = render();
  const draw = () => tethers(root);
  requestAnimationFrame(draw); addEventListener("resize", draw);
  root.addEventListener("click", (e) => { if (e.target.closest("[data-kids]")) return; const k = e.target.closest("[data-id]"); if (k) clicked(k.dataset.id, k); });
  document.querySelector(".find").onclick = startFind;
  document.querySelector(".glance").onclick = glance;
  document.querySelector(".reset").onclick = () => { localStorage.removeItem("recall:" + VARIANT); document.querySelector(".bar .msg").textContent = "Times cleared for this view."; };
  document.querySelector(".cover button").onclick = () => document.querySelector(".cover").classList.remove("on");
}
"""

# One render function per variant. Each returns the HTML of the field, and may add CSS.
VARIANT_JS = {}
VARIANT_CSS = {}

VARIANT_JS["0-current"] = r"""
function line(s) {
  if (s.description) return `<div class="l1">${esc(s.description)}</div>`;
  if (s.subject) return `<div class="l1 inf">≈ ${esc(s.subject)}</div>`;
  return `<div class="l1">${esc(s.title || s.first)}</div>`;
}
function said(s) {
  if (s.state === "waiting") return `<div class="lq ask">waiting on you: ${esc(s.ask)}</div>`;
  if (s.activity) return `<div class="lq inf">≈ ${esc(s.activity)}</div>`;
  return `<div class="lq">“${esc(cut(s.quote, 80))}”</div>`;
}
const card = (s) => `${ag(s)}${unseen(s)}<div class="row0">${s.name ? `<span class="nm">${esc(s.name)}</span>` : ""}<span class="sid">${s.id}</span></div>
  ${line(s)}${said(s)}<div class="l2">${stateWord(s)} · ${s.ago}</div>${rail(s)}${subs(s)}`;
const render = () => `<svg class="tethers"></svg>${clusters(card)}`;
"""

VARIANT_CSS["1-intent-card"] = r"""
.card{padding:9px 11px 8px 12px}
.intent{font:650 14px/1.28 var(--sf);letter-spacing:-.01em}
.intent .src{font:500 9.5px var(--sf);color:var(--ink-faint);text-transform:uppercase;letter-spacing:.04em;display:block;margin-bottom:1px}
.slot{display:grid;grid-template-columns:38px 1fr;gap:6px;font-size:11.5px;margin-top:3px}
.slot b{font-weight:500;color:var(--ink-faint);font-size:10px;text-transform:uppercase;letter-spacing:.04em;padding-top:1.5px}
.slot.now span{color:var(--act-ink)}
.slot.why span{color:var(--signal);font-weight:600}
.foot{display:flex;flex-wrap:wrap;gap:4px 6px;align-items:center;margin-top:6px;font-size:10.5px;color:var(--ink-soft);border-top:.5px solid var(--rule-soft);padding-top:5px}
.foot .agm{width:14px;height:14px;flex:none}
.foot .mono{font-size:10px}
.foot .st{margin-left:auto;font-weight:600;white-space:nowrap}
.waiting .foot .st{color:var(--signal)}
.running .foot .st{color:var(--ok)}
"""
VARIANT_JS["1-intent-card"] = r"""
function card(s) {
  const head = s.description ? `<div class="intent"><span class="src">your description</span>${esc(s.description)}</div>`
    : `<div class="intent"><span class="src">≈ you asked for</span>${esc(s.intent)}</div>`;
  const third = s.state === "waiting" ? `<div class="slot why"><b>needs</b><span>${esc(s.why)}</span></div>`
    : `<div class="slot"><b>next</b><span>${esc(s.next)}</span></div>`;
  const where = [s.repo, s.ticket].filter(Boolean).map(esc).join(" · ");
  return `${unseen(s)}${head}<div class="slot now"><b>now</b><span>≈ ${esc(s.activity)}</span></div>${third}
    <div class="foot">${agm(s)}<span class="mono">${where}</span>${s.name ? `<span class="mono">· ${esc(s.name)}</span>` : ""}<span class="st">${stateWord(s)} · ${s.ago}</span></div>${rail(s)}${subs(s)}`;
}
const render = () => `<svg class="tethers"></svg>${clusters(card)}`;
"""

VARIANT_CSS["2-your-words"] = r"""
.card{padding:9px 11px 8px 46px}
.you{font:600 13.5px/1.3 var(--sf);letter-spacing:-.01em}
.you::before{content:"you: ";font-weight:500;color:var(--ink-faint);font-size:11px}
.from{font-size:11px;color:var(--ink-soft);margin-top:2px}
.from b{font-weight:500;color:var(--ink-faint)}
.it{font-size:11.5px;color:var(--ink-soft);font-style:italic;margin-top:4px;border-left:2px solid var(--rule);padding-left:6px}
.waiting .it{color:var(--signal);font-style:normal;font-weight:600;border-color:var(--signal)}
.l2{margin-top:3px}
"""
VARIANT_JS["2-your-words"] = r"""
function card(s) {
  const firstShown = s.first !== s.last && !boiler(s.first);
  const it = s.state === "waiting" ? `asks: ${esc(s.ask)}` : `“${esc(cut(s.quote, 90))}”`;
  return `${ag(s)}${unseen(s)}<div class="you">“${esc(cut(s.last, 110))}”</div>
    ${firstShown ? `<div class="from"><b>started with:</b> ${esc(cut(s.first, 80))}</div>` : ""}
    <div class="it">${it}</div><div class="l2">${s.name ? `<b>${esc(s.name)}</b> · ` : ""}${stateWord(s)} · ${s.ago}</div>${rail(s)}${subs(s)}`;
}
const render = () => `<svg class="tethers"></svg>${clusters(card)}`;
"""

VARIANT_CSS["3-anchors"] = r"""
.card{padding:8px 10px 8px 16px;overflow:visible}
.stripe{position:absolute;left:0;top:0;bottom:0;width:6px;border-radius:10px 0 0 10px}
.chips{display:flex;gap:4px;flex-wrap:wrap;margin-bottom:4px}
.chip{font:600 10.5px var(--mono);padding:1px 6px;border-radius:5px;background:rgba(120,120,128,.12);white-space:nowrap}
.chip.repo{color:#fff}
.chip.tk{background:rgba(0,122,255,.11);color:var(--tint)}
.tt{font:600 13px/1.3 var(--sf)}
.tt.inf{color:var(--subject-ink)}
.lq{margin-top:2px}
.meta{display:flex;align-items:center;gap:5px;margin-top:3px}
.meta .agm{width:13px;height:13px;}
"""
VARIANT_JS["3-anchors"] = r"""
const REPO = {"acme-api":"#2F6FDE","web-docs":"#0E9F6E","ml-ranker":"#B7791F","infra-terraform":"#7C3AED","dotfiles":"#6B7280","web-console":"#DB2777","ops-runbooks":"#0F766E"};
function card(s) {
  const c = REPO[s.repo] || "#888";
  const branch = s.branch === "main" ? "main" : s.branch.replace(/^[a-z]+\//, "");
  const title = s.ticketTitle ? `<div class="tt">${esc(s.ticketTitle)}</div>` : `<div class="tt inf">≈ ${esc(s.subject)}</div>`;
  const said = s.state === "waiting" ? `<div class="lq ask">waiting on you: ${esc(s.ask)}</div>` : `<div class="lq inf">≈ ${esc(s.activity)}</div>`;
  return `<span class="stripe" style="background:${c}"></span>${unseen(s)}
    <div class="chips"><span class="chip repo" style="background:${c}">${esc(s.repo)}</span>${s.ticket ? `<span class="chip tk">${esc(s.ticket)}</span>` : ""}<span class="chip">⑂ ${esc(cut(branch, 26))}</span></div>
    ${title}${said}<div class="meta l2">${agm(s)}${s.name ? `<b>${esc(s.name)}</b> · ` : ""}${stateWord(s)} · ${s.ago}</div>${rail(s)}${subs(s)}`;
}
const render = () => `<svg class="tethers"></svg>${clusters(card)}`;
"""

VARIANT_CSS["4-lanes"] = r"""
.field{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
.lane h2{font:700 13px var(--sf);margin:0 0 4px;display:flex;gap:6px;align-items:baseline}
.lane h2 small{font:500 11px var(--mono);color:var(--ink-soft)}
.lane p{margin:0 0 10px;font-size:11.5px;color:var(--ink-soft)}
.lane.you h2{color:var(--signal)}
.lane .card{margin-bottom:10px;padding:8px 10px 8px 12px}
.tag{display:inline-flex;align-items:center;gap:4px;font-size:10.5px;color:var(--ink-soft)}
.tag i{width:8px;height:8px;border-radius:50%;background:var(--hue)}
.intent{font:600 13px/1.3 var(--sf);margin:2px 0}
.because{font-size:11.5px}
.waiting .because{color:var(--signal);font-weight:600}
.idle .because,.unknown .because{color:var(--ink-soft)}
.running .because{color:var(--act-ink)}
.l2{display:flex;gap:6px;align-items:center}
.l2 .agm{width:13px;height:13px;}
.rail{display:none}
"""
VARIANT_JS["4-lanes"] = r"""
const LANES = [
  ["you", "Needs you", "An ask is open. Answer it.", (s) => s.state === "waiting"],
  ["seen", "Result to see", "It ended with something new for you.", (s) => s.attention === "unseen"],
  ["run", "Running", "Working. Nothing to do.", (s) => s.state === "running"],
  ["quiet", "Quiet", "Ended or not seen running.", (s) => s.state !== "waiting" && s.attention !== "unseen" && s.state !== "running"],
];
function card(s) {
  const t = taskOf(s);
  const because = s.state === "waiting" ? esc(s.why) : s.attention === "unseen" ? "result: " + esc(s.next)
    : s.state === "running" ? "≈ " + esc(s.activity) : "last: " + esc(s.activity);
  return `<div class="${cls(s)}" data-id="${s.id}" tabindex="0" style="--hue:${t.hue}">${unseen(s)}
    <span class="tag"><i></i>${esc(t.name)} · ${esc(s.repo)}</span>
    ${kinLine(s)}<div class="intent">${esc(s.description || s.intent)}</div><div class="because">${because}</div>
    <div class="l2">${agm(s)}${s.name ? `<b>${esc(s.name)}</b> · ` : ""}${stateWord(s)} · ${s.ago}</div>${strip(s)}</div>`;
}
const render = () => LANES.map(([k, name, says, test]) => {
  const rows = SESSIONS.filter(test);
  return `<section class="lane ${k}"><h2>${name}<small>${rows.length}</small></h2><p>${says}</p>${rows.map(card).join("")}</section>`;
}).join("");
"""

VARIANT_CSS["5-glance-peek"] = r"""
.cards{grid-template-columns:1fr;gap:6px}
.field{grid-template-columns:repeat(4,minmax(0,1fr));gap:20px}
.card{min-height:0;padding:5px 8px 5px 14px;display:flex;gap:8px;align-items:center}
.card .bar{position:absolute;left:0;top:0;bottom:0;width:5px;border-radius:10px 0 0 10px;background:var(--ink-faint);margin:0}
.card.running .bar{background:var(--lime)}.card.waiting .bar{background:var(--signal)}.card.idle .bar,.card.unknown .bar{background:transparent;border-right:1px dashed var(--ink-faint)}
.card .short{font:600 12.5px/1.25 var(--sf);flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.waiting .short{color:var(--signal)}
.card .age{font:500 10.5px var(--mono);color:var(--ink-soft)}

.card .unseen{position:static;flex:none}
.peek{display:none;position:absolute;left:-4px;top:-4px;z-index:5;width:310px;background:var(--card);border-radius:12px;padding:10px 12px;
 box-shadow:0 8px 28px rgba(0,0,0,.18),0 0 0 .5px var(--rule)}
.card:hover .peek,.card:focus .peek,body.all .peek{display:block}
body.all .peek{position:static;width:auto;box-shadow:none;padding:4px 0 0}
body.all .card{flex-wrap:wrap}
.peek h3{margin:0 0 4px;font:650 13.5px/1.3 var(--sf)}
.peek dl{display:grid;grid-template-columns:44px 1fr;gap:2px 6px;margin:0;font-size:11.5px}
.peek dt{color:var(--ink-faint);font-size:10px;text-transform:uppercase;padding-top:1.5px}
.peek dd{margin:0}
.rail,.subs{display:none}
.card>.kin,.card>.strip{display:none}
.card.kid{margin-left:16px}.card.kid .short::before{content:"↳ ";color:var(--ink-faint)}
.peek .kin{display:block;margin-bottom:3px}.peek .strip{margin-top:6px}
"""
VARIANT_JS["5-glance-peek"] = r"""
function card(s) {
  const short = s.description ? s.description : s.intent;
  return `<span class="bar"></span>${agm(s)}<span class="short">${esc(short)}</span>${unseen(s)}<span class="age">${s.ago}</span>
    <div class="peek">${kinLine(s)}<h3>${esc(short)}</h3><dl>
      ${s.state === "waiting" ? `<dt>needs</dt><dd style="color:var(--signal);font-weight:600">${esc(s.why)}: <span class="mono">${esc(s.ask)}</span></dd>` : ""}
      <dt>now</dt><dd style="color:var(--act-ink)">≈ ${esc(s.activity)}</dd>
      <dt>next</dt><dd>${esc(s.next)}</dd>
      <dt>where</dt><dd class="mono">${esc(s.repo)} · ${esc(s.branch)}${s.ticket ? " · " + esc(s.ticket) : ""}</dd>
      <dt>you said</dt><dd>“${esc(cut(s.last, 90))}”</dd>
      <dt>state</dt><dd>${stateWord(s)} · ${s.ago}${s.name ? " · " + esc(s.name) : ""} · ${esc(s.agent)}</dd></dl>${strip(s)}</div>`;
}
const render = () => `<svg class="tethers"></svg>${clusters(card)}`;
addEventListener("keydown", (e) => { if (e.key === "Alt") document.body.classList.add("all"); });
addEventListener("keyup", (e) => { if (e.key === "Alt") document.body.classList.remove("all"); });
"""

VARIANT_CSS["6-trail"] = r"""
.card{padding:9px 11px 8px 46px}
.intent{font:650 13.5px/1.28 var(--sf)}
.trail{list-style:none;margin:5px 0 3px;padding:0 0 0 2px;position:relative}
.trail li{position:relative;padding-left:14px;font-size:11px;color:var(--ink-soft);line-height:1.45}
.trail li::before{content:"";position:absolute;left:0;top:5px;width:6px;height:6px;border-radius:50%;border:1px solid var(--ink-faint);background:var(--card)}
.trail li:not(:last-child)::after{content:"";position:absolute;left:3px;top:12px;bottom:-4px;border-left:1px solid var(--rule)}
.trail li:last-child{color:var(--act-ink);font-weight:500}
.trail li:last-child::before{background:var(--act-ink);border-color:var(--act-ink)}
.waiting .trail li:last-child{color:var(--signal);font-weight:600}
.waiting .trail li:last-child::before{background:var(--signal);border-color:var(--signal)}
"""
VARIANT_JS["6-trail"] = r"""
function card(s) {
  return `${ag(s)}${unseen(s)}<div class="intent">${esc(s.description || s.intent)}</div>
    <ol class="trail">${s.trail.map((t) => `<li>${esc(t)}</li>`).join("")}</ol>
    <div class="l2">${s.name ? `<b>${esc(s.name)}</b> · ` : ""}<span class="mono">${esc(s.repo)}</span> · ${stateWord(s)} · ${s.ago}</div>${rail(s)}${subs(s)}`;
}
const render = () => `<svg class="tethers"></svg>${clusters(card)}`;
"""

VARIANT_CSS["7-recommended"] = r"""
.card{padding:6px 9px 5px 10px;min-height:0}
/* the real plate and its glows: style.css rect.plate / .plate-obs / .plate-unk / .plate-sig, rect.bloom, rect.bloom-turn,
   g.halo; session-node page.js (halo 8 px out, unseen dot); ext-host.js drawSlot (bloom pad 5, blur 8) */
@property --halo-a{syntax:"<angle>";inherits:false;initial-value:0deg}
@property --turn-a{syntax:"<angle>";inherits:false;initial-value:0deg}
.card,.card.running,.card.waiting,.card.idle,.card.unknown{border:1.5px solid transparent;background:transparent;box-shadow:none;filter:none;isolation:isolate;overflow:visible}
.card>.pl{position:absolute;inset:-1.5px;z-index:-1;border-radius:10px;background:var(--card);border:.75px solid var(--rule);box-shadow:0 1px 2px var(--shadow-soft);pointer-events:none}
.card.running>.pl{border-color:var(--ink-faint)}
.card.unknown>.pl{border-style:dashed}
.card.waiting>.pl{background:color-mix(in srgb,var(--signal) 9%,var(--card));border:1.5px solid var(--signal)}
.card:not(.waiting):hover>.pl{border-color:var(--ink-soft)}
.card>.bloom,.card>.turn,.card>.halo{position:absolute;pointer-events:none;z-index:-2}
.card>.bloom,.card>.turn{inset:-6.5px;border-radius:15px;filter:blur(8px)}
.card>.bloom{background:var(--glow-c);--bloom-low:.18;--bloom-peak:.9;opacity:calc(var(--bloom-peak) * .75)}
@keyframes glow-breath{from{opacity:var(--bloom-low)}to{opacity:var(--bloom-peak)}}
@media (prefers-reduced-motion:no-preference){.card>.bloom:not(.held){animation:glow-breath 2s cubic-bezier(.37,0,.63,1) var(--glow-phase,0s) infinite alternate}}
@keyframes glow-turn{to{--turn-a:360deg}}
.card>.turn{display:none;background:conic-gradient(from var(--turn-a),var(--glow-c) 0 22%,transparent 22%);opacity:.9}
@media (prefers-reduced-motion:no-preference){.card>.turn{display:block;animation:glow-turn 4s linear var(--glow-phase,0s) infinite}}
@keyframes halo-spin{to{--halo-a:360deg}}
@keyframes halo-out{to{opacity:0}}
.card>.halo{inset:-9.5px;padding:2px;border-radius:18px;
  background:conic-gradient(from var(--halo-a),color-mix(in srgb,var(--halo-c,#AF52DE) 35%,transparent) 0 55%,var(--halo-c,#AF52DE) 75%,color-mix(in srgb,var(--halo-c,#AF52DE) 35%,transparent) 95%);
  mask:linear-gradient(black 0 0) content-box exclude,linear-gradient(black 0 0);
  animation:halo-spin 1.6s linear infinite,halo-out .6s ease-in 4.4s forwards}
.card>.unseen{right:6.4px;top:6.4px;box-shadow:0 0 0 .75px var(--card)}
.intent{font:650 13px/1.25 var(--sf);letter-spacing:-.01em;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.intent .ax{font-weight:500;color:var(--ink-faint);margin-right:2px}
.slot{display:flex;gap:6px;font:400 13px/1.3 var(--sf);margin-top:2px;white-space:nowrap;overflow:hidden}
.slot{align-items:baseline}
.slot b{flex:none;min-width:44px;box-sizing:border-box;text-align:center;font:600 13px/1.3 var(--sf);border-radius:5px;padding:0 4px;color:var(--tint);background:rgba(0,122,255,.10)}
.slot.now b{color:var(--act-ink);background:#EEE8FB}
.slot.why b{color:#fff;background:var(--signal)}
.slot b.ar{min-width:0;background:none;color:var(--ink-faint);padding:0}
.slot.why span{font-weight:600}
em.kt{font:600 9.5px var(--sf);font-style:normal;text-transform:uppercase;letter-spacing:.04em;border:1px solid var(--signal);border-radius:4px;padding:0 4px;margin-right:5px;color:var(--signal);background:var(--card);white-space:nowrap}
.slot.why span{white-space:normal;overflow:visible;text-overflow:clip}
em.kt.k-error{background:#6b1420;border-color:#6b1420;color:#fff}
.slot span{overflow:hidden;text-overflow:ellipsis}
.slot.now span{color:var(--act-ink)}
.slot.why span{color:var(--signal);font-weight:600}
.tr{list-style:none;margin:3px 0 1px;padding:0}
.tr li{position:relative;padding-left:14px;font:400 13px/1.3 var(--sf);color:var(--ink-soft);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tr li::before{content:"";position:absolute;left:0;top:5px;width:6px;height:6px;box-sizing:border-box;border-radius:50%;border:1px solid var(--ink-faint);background:var(--card)}
.tr li:not(:last-child)::after{content:"";position:absolute;left:3px;top:11px;bottom:-5px;border-left:1px solid var(--rule)}
.tr li.cur{color:var(--act-ink);font-weight:500}
.tr li.cur::before{background:var(--act-ink);border-color:var(--act-ink)}
.tr li.nx{font-style:italic;color:var(--ink-soft);opacity:.85}
.tr li.nx::before{background:none;border:1px dashed var(--ink-faint)}
.tr li.nx::after{border-left:0}
.tr li.pre-nx::after{border-left:1px dotted var(--ink-faint)}
.tr li.nx i{font:600 10px var(--sf);text-transform:uppercase;letter-spacing:.04em;color:var(--tint);margin-right:5px;font-style:normal}
.tr li.ask{color:var(--signal);font-weight:600}
.tr li.ask::before{background:var(--signal);border-color:var(--signal)}
.foot{display:flex;gap:5px;align-items:center;margin-top:3px;font:500 10px var(--mono);color:var(--ink-soft);white-space:nowrap;overflow:hidden}
.foot .agm{width:12px;height:12px}
.foot .where{overflow:hidden;text-overflow:ellipsis;min-width:0}
.foot .st{margin-left:auto;flex:none;font:600 10px var(--sf)}
.waiting .foot .st{color:var(--signal)}.running .foot .st{color:var(--ok)}
.slot.nxs span{min-width:0;flex:0 1 auto}.slot.nxs span.guess{color:var(--ink-faint);font-style:italic}
.slot em.src{flex:none;font:500 9px var(--mono);font-style:normal;color:var(--ink-faint);border:.5px solid var(--rule);border-radius:4px;padding:0 4px;margin-left:5px;align-self:center}
.tr li.nx span.guess{color:var(--ink-faint)}
.tr li.nx em.src{font:500 9px var(--mono);font-style:normal;color:var(--ink-faint);border:.5px solid var(--rule);border-radius:4px;padding:0 4px;margin-left:5px}
.switch .rlegend{flex-basis:100%;font-size:11.5px;color:var(--ink-soft);margin-top:2px}.switch .rlegend:empty{display:none}
.plus{display:flex;flex-wrap:wrap;gap:3px 4px;margin-top:3px}
.plus span{font:500 9.5px var(--mono);border-radius:5px;padding:0 5px;background:rgba(120,120,128,.11);color:var(--ink-soft);white-space:nowrap}
.plus .pass{background:rgba(36,138,61,.12);color:var(--ok)}.plus .fail{background:var(--signal-wash);color:var(--signal)}
.plus .run{background:rgba(0,122,255,.10);color:var(--tint)}
.plus .meter{display:inline-block;width:28px;height:4px;border-radius:2px;background:var(--rule);vertical-align:1px;margin-left:3px;overflow:hidden}
.plus .meter i{display:block;height:100%;background:var(--act-ink)}
.switch{display:flex;gap:4px;align-items:center;margin:0 22px 6px;flex-wrap:wrap}
.switch .lbl{font-size:11.5px;color:var(--ink-soft);margin-right:2px}
.switch button{font:500 12px var(--sf);border:0;border-radius:7px;padding:4px 10px;background:rgba(120,120,128,.12);cursor:pointer;color:var(--ink)}
.switch button.on{background:var(--ink);color:#fff}
.switch label{font-size:12px;display:flex;gap:4px;align-items:center;padding:3px 8px;border-radius:7px;background:rgba(120,120,128,.08);cursor:pointer}
.switch .gap{width:18px}
/* lanes */
.field.lanes{grid-template-columns:repeat(4,minmax(270px,1fr));gap:14px;overflow-x:auto}
.lane h2{font:700 13px var(--sf);margin:0 0 2px;display:flex;gap:6px;align-items:baseline}
.lane h2 small{font:500 11px var(--mono);color:var(--ink-soft)}
.lane p{margin:0 0 8px;font-size:11px;color:var(--ink-soft)}
.lane.you h2{color:var(--signal)}
.lane .card{margin-bottom:14px}
.card .subs{bottom:auto;top:-5px;right:24px}
.tgrp{margin:0 0 16px;padding:8px 10px 4px;background:rgba(120,120,128,.07);border:1px solid rgba(120,120,128,.22);border-radius:12px}
.tgrp h3,.hubx small,.sect summary small{display:flex;gap:5px;align-items:center}
.tgrp h3{font:650 13px var(--sf);margin:0 -10px 10px;padding:0 10px 7px;color:var(--ink);border-bottom:1px solid rgba(120,120,128,.22)}
.tgrp h3 small{font:400 11px var(--mono);color:var(--ink-soft)}
i.rd{flex:none;display:inline-block;width:7px;height:7px;border-radius:50%}
/* constellation */
.field.constellation{display:block;margin:0 22px 30px;padding:0;background:var(--card);border-radius:14px;outline:.5px solid var(--rule);overflow:hidden}
.sky{position:relative;transform-origin:0 0}
.sky svg.links{position:absolute;left:0;top:0;pointer-events:none}
.sky .card{position:absolute}
.fleet,.hubx{position:absolute;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}
.fleet{width:80px;height:52px}.hubx{width:140px;height:60px}
.fleet b{font:600 12px var(--sf);color:var(--ink-soft)}.fleet i{width:14px;height:14px;border-radius:50%;background:var(--ink);margin:2px 0}
.fleet small{font-size:10px;color:var(--tint)}
.hubx b{font:600 13.5px var(--sf);white-space:nowrap}.hubx i{width:22px;height:22px;border-radius:50%;background:var(--hue);border:3px solid var(--card);box-shadow:0 0 0 .5px var(--rule);margin:2px 0}
.hubx small{font:400 11px var(--mono);color:var(--ink-soft);white-space:nowrap}.hubx small i.rd{width:7px;height:7px;margin:0;border:0;box-shadow:none}
/* ledger */
.field.ledger{display:block;padding:0 22px 30px}
.sect{margin-top:18px}.sect summary{display:flex;gap:8px;align-items:baseline;cursor:pointer;list-style:none}
.sect summary>i{width:9px;height:9px;border-radius:50%;background:var(--hue);align-self:center}
.sect h2{font:600 15px var(--sf);margin:0}.sect summary small{font-size:12px;color:var(--ink-soft)}
table.led{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:6px;background:var(--card);border-radius:10px}
.led th{font:500 11px var(--sf);color:var(--ink-faint);text-align:left;padding:6px 10px 4px 0;border-bottom:1px solid var(--rule-soft)}
.led td{padding:6px 10px 6px 0;border-bottom:.5px solid var(--rule-soft);vertical-align:top}
.led td:first-child,.led th:first-child{padding-left:10px}
.led tr.row{cursor:pointer}.led tr.waiting .st{color:var(--signal);font-weight:600}
.led td.nd{position:relative;width:58%;padding:9px 14px 9px 12px}
.led td.nd .card{cursor:inherit}
.led td.wh,.led td.sn{font-size:10.5px;color:var(--ink-soft)}.led td.age{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink-soft);white-space:nowrap}
.led td.ic{width:22px;white-space:nowrap}
.led tr.hit td{background:rgba(36,138,61,.15)}
.led tr.kid td.nd{padding-left:calc(12px + 22px * var(--d))}
.led tr.kid td.nd::before{content:"";position:absolute;left:calc(22px * var(--d) - 16px);top:0;height:16px;width:9px;border-left:1.5px solid var(--ink-soft);border-bottom:1.5px solid var(--ink-soft)}
.lane .card.kid .kin{color:var(--ink-soft)}
.kin+.intent{margin-top:0}.led tr.miss td{background:var(--signal-wash)}
/* a family: the parent and its children in one block, indented, as hage's Stack lineage */
.fam{position:relative;display:flex;flex-direction:column;gap:14px;--ind:26px}
.fam>.card{margin-left:calc(var(--d) * var(--ind))}
.fam svg.elb{position:absolute;left:0;top:0;width:1px;height:1px;overflow:visible;pointer-events:none;z-index:0}
.fam>.card{z-index:1}
.sky .fam{position:absolute}.sky .fam>.card{position:relative;width:var(--pw)}.sky{--pw:345px}
.lane .fam{margin-bottom:14px;--ind:16px;gap:14px}.lane .fam>.card{margin-bottom:0}
.card .sb{position:absolute;left:-8px;top:-8px;width:16px;height:16px;box-sizing:border-box;border-radius:50%;background:var(--card);border:1.2px solid var(--ink-soft);color:var(--ink-soft);font:700 10px/14px var(--sf);text-align:center;z-index:2}
.card.waiting .sb{border-color:var(--signal);color:var(--signal)}
.led .sfl{font:500 10px var(--sf);border:.5px solid var(--rule);border-radius:4px;padding:0 4px;margin-left:4px;color:var(--ink-soft);white-space:nowrap}
.fam .famwhy{font:600 10.5px var(--sf);color:var(--ink-soft);margin:0 0 -3px 2px}
.fam .famwhy.you{color:var(--signal)}.fam .famwhy.run{color:var(--ok)}
.fam>.card.urg{outline:2px solid var(--ink-soft);outline-offset:11px}
.fam>.card.urg.waiting{outline-color:var(--signal)}.fam>.card.urg.running{outline-color:var(--ok)}
"""

VARIANT_JS["7-recommended"] = r"""
const REPO = {"acme-api":"#2F6FDE","web-docs":"#0E9F6E","ml-ranker":"#B7791F","infra-terraform":"#7C3AED","dotfiles":"#6B7280","web-console":"#DB2777","ops-runbooks":"#0F766E"};
const PLUS_KEYS = [["pr", "PR / CI"], ["you", "last time you wrote"], ["plan", "plan progress"], ["files", "files touched"]];
const q = new URLSearchParams(location.search);
let ARR = ["constellation", "ledger", "lanes"].includes(q.get("arr")) ? q.get("arr") : "constellation";
let ON = new Set((q.get("plus") || "").split(",").filter((k) => PLUS_KEYS.some(([p]) => p === k)));
let LEAN = q.get("lean") === "1";
let TRAIL = q.get("trail") === "1";
let REAL = q.get("real") === "1";
KIDS_OPEN = q.get("kids") === "open";
VARIANT = "7-recommended:" + ARR + (LEAN ? ":lean" : "");

function plusChips(s) {
  const p = s.plus || {}, out = [];
  if (ON.has("pr") && p.pr) out.push(p.pr ? `<span class="${p.pr[1] || ""}">${esc(p.pr[0])} · CI ${({pass:"✓", fail:"✗", run:"…"})[p.pr[1]] || "–"}</span>` : "");
  if (ON.has("you")) out.push(`<span>you wrote ${esc(p.you)} ago</span>`);
  const plan = REAL ? ((s.real || {}).plan || null) : p.plan;
  if (ON.has("plan") && plan) out.push(`<span>plan ${plan[0]}/${plan[1]}<span class="meter"><i style="width:${Math.round(100 * plan[0] / plan[1])}%"></i></span></span>`);
  if (ON.has("files") && p.files) out.push(`<span>${p.files[0]} file${p.files[0] > 1 ? "s" : ""} · ${esc(p.files[1])} · ${esc(p.files[2])}</span>`);
  return out.length ? `<div class="plus">${out.join("")}</div>` : "";
}
// Lean rules (see "What to remove or demote" in the research note).
const DEFAULT_AGENT = "claude";
const stale = (s) => /[hd]$/.test(s.ago);
const branchOf = (s) => s.branch === "main" ? "main" : s.branch.replace(/^[a-z]+\//, "");
const showIcon = (s) => !LEAN || s.agent !== DEFAULT_AGENT;
function stateBit(s) {
  if (!LEAN) return `${stateWord(s)} · ${s.ago}`;
  const word = ARR !== "lanes" && (s.state === "idle" || s.state === "unknown") ? stateWord(s) : "";
  const age = stale(s) || s.state === "waiting" ? s.ago : "";
  return [word, age].filter(Boolean).join(" · ");
}
function where(s, withRepo = true) {
  const parts = [withRepo && s.repo, s.ticket, !LEAN && "⑂ " + branchOf(s), s.name];
  return parts.filter(Boolean).map(esc).join(" · ");
}
function nextOf(s) {
  if (!REAL) return {src: "", text: s.next};
  const r = s.real || {};
  if (s.state === "waiting") return null;
  const offer = (r.items || []).find(([k]) => k === "offer");
  if (offer) return {src: "offer", text: offer[1]};
  if (s.state === "idle") return {src: "turn end", text: "your turn: read the result"};
  if (r.plan && r.plan[0] < r.plan[1] && r.plan[2]) return {src: "plan", text: r.plan[2]};
  return {src: "model", text: s.next};
}
const srcTag = (n) => n.src && n.src !== "model" ? `<em class="src">${n.src}</em>` : "";
const nxText = (n) => n.src === "model" ? `<span class="guess">≈ ${esc(n.text)}</span>` : `<span>${esc(n.text)}</span>${srcTag(n)}`;
const TIER = {ask: 1, decision: 2, approval: 2, error: 3, interrupted: 3, action: 4, offer: 5, result: 6};
function needsOf(s) {
  if (!REAL) return s.state === "waiting" ? {kind: "ask", text: s.why} : null;
  if (s.state === "waiting") return {kind: "ask", text: whyOf(s)};
  const red = ((s.real || {}).items || []).filter(([k]) => TIER[k] <= 4).sort((a, b) => TIER[a[0]] - TIER[b[0]])[0];
  return red ? {kind: red[0], text: `“${cut(red[1], 60)}”`} : null;
}
const NEEDS = (s) => !!needsOf(s);
const needTag = (n) => `<em class="kt k-${n.kind}">${n.kind}</em>`;
const whyOf = (s) => REAL && s.real && s.real.reason ? s.real.reason : s.why;
function head(s) {
  if (REAL && !s.description && s.real && s.real.intent) return `<div class="intent" title="≈ you asked for (a model's imperative phrase, from your latest message and the previous intent)"><span class="ax">≈</span>${esc(s.real.intent)}</div>`;
  return s.description ? `<div class="intent" title="your description">${esc(s.description)}</div>`
    : `<div class="intent" title="≈ you asked for (a model's line, from your messages only)"><span class="ax">≈</span>${esc(s.intent)}</div>`;
}
function trailRows(s) {
  const nd = needsOf(s), waiting = !!nd;
  const past = (s.state === "waiting" ? s.trail.slice(0, -1) : s.trail).slice(LEAN ? -1 : -3);
  const li = (c, h) => `<li class="${c}">${h}</li>`;
  const last = waiting ? null : past.length - 1;
  const rows = past.map((t, i) => li((i === last ? "cur" : "") + (i === last ? " pre-nx" : ""), esc(t)));
  if (waiting) {
    if (rows.length) rows[rows.length - 1] = rows[rows.length - 1].replace('class="', 'class="pre-nx ');
    rows.push(li("ask", REAL ? needTag(nd) + esc(nd.text) : "you: " + esc(s.why)));
  } else {
    const n = nextOf(s);
    if (!(LEAN && REAL && s.state === "running" && n.src === "model")) rows.push(li("nx", REAL ? `<i>next</i>${nxText(n)}` : `<i>next</i>${esc(s.next)}`));
  }
  return `<ul class="tr">${rows.join("")}</ul>`;
}
function slots(s) {
  if (TRAIL && s.trail && s.trail.length) return trailRows(s);
  const now = `<div class="slot now">${LEAN ? "" : "<b>Now</b>"}<span>≈ ${esc(s.activity)}</span></div>`;
  const nd = needsOf(s);
  if (nd) return now + `<div class="slot why"><b>Needs</b><span>${REAL ? needTag(nd) : "you: "}${esc(nd.text)}</span></div>`;
  if (!REAL) {
    if (LEAN && s.state === "running") return now;
    return now + `<div class="slot">${LEAN ? '<b class="ar">→</b>' : "<b>Next</b>"}<span>${esc(s.next)}</span></div>`;
  }
  const n = nextOf(s);
  if (LEAN && s.state === "running" && n.src === "model") return now;
  return now + `<div class="slot nxs${n.src === "model" ? " model" : ""}">${LEAN ? '<b class="ar">→</b>' : "<b>Next</b>"}${nxText(n)}</div>`;
}
const tip = (s) => `${s.agent} · ${s.repo} · ${s.branch} · ${s.id} · skills: ${s.skills.join(", ") || "none"}`;
// A child whose parent is open sits in the parent's block (hage's Stack lineage), not as a node of its own.
const inFam = (s) => !!s.parent && !!byId(s.parent) && isOpen(byId(s.parent)) && shown(byId(s.parent));
function famOf(s) {
  const out = [], walk = (x, d) => { out.push([x, d]); if (isOpen(x)) childrenOf(x).forEach((k) => walk(k, d + 1)); };
  walk(s, 0); return out;
}
const START = {fork: ["⑂", "a fork: it began with its parent's conversation"], seed: ["≡", "seeded: its first prompt carried its parent's context as text"], blank: ["○", "blank: it began with no conversation"]};
const startMark = (s) => { const [g, t] = START[s.start] || START.blank; return `<span class="sb" title="${t}">${g}</span>`; };
const kinOrMark = (s) => inFam(s) ? startMark(s) : kinLine(s);
// needs you > running > idle > done: the order of the lanes.
const RANK = (s) => waits(s) ? 0 : s.state === "running" ? 1 : s.state === "unknown" ? 2 : 3;
function famBlock(u, o = {}) {
  const m = famOf(u), rank = Math.min(...m.map(([x]) => RANK(x))), urg = m.find(([x]) => RANK(x) === rank)[0];
  const mark = o.mark && m.length > 1 && urg !== u;
  const why = mark ? `<div class="famwhy ${["you", "run", "idle", "done"][rank]}">in this lane for its child ↓ ${esc(urg.short || cut(urg.intent, 24))}</div>` : "";
  return `<div class="fam" data-fam="${u.id}" style="--hue:${taskOf(u).hue}"><svg class="elb"></svg>${why}${m.map(([x, d]) =>
    wrap(x, ` style="--d:${d}"`, mark && x === urg ? " urg" : "")).join("")}</div>`;
}
// The elbow from a parent's left edge down to each child, as fleet.js drawBlock: solid, crimson when the child waits on you.
function famLines(root) {
  root.querySelectorAll(".fam").forEach((f) => {
    let out = "", sig = "";
    f.querySelectorAll(":scope>.card").forEach((k) => {
      const s = byId(k.dataset.id); if (!s.parent) return;
      const p = f.querySelector(`:scope>.card[data-id="${s.parent}"]`); if (!p) return;
      const x = p.offsetLeft + (k.offsetLeft - p.offsetLeft) / 2, y0 = p.offsetTop + p.offsetHeight, y1 = k.offsetTop + Math.min(18, k.offsetHeight / 2);
      const d = `<path d="M${x} ${y0} V${y1} H${k.offsetLeft}" fill="none" stroke-linecap="round" stroke-linejoin="round" `;
      if (waits(s)) sig += d + `stroke="#B5123A" stroke-width="2"/>`;
      else out += d + `stroke="var(--hue,#6E6E73)" stroke-opacity=".8" stroke-width="1.5"/>`;
    });
    f.querySelector("svg.elb").innerHTML = out + sig;
  });
}
// The status glow, as status-glow.js: an ask has none (its plate is crimson); a turn first, then a loose end.
const GLOW_HUE = {running: "#6FA80F", decision: "#2E9BE0", error: "#DC5A14", action: "#855BCD", offer: "#D4A800"};
function glowOf(s) {
  if (waits(s)) return null;
  if (s.state === "running") return {state: "running"};
  if (!REAL) return null;
  const k = ((s.real || {}).items || []).map(([x]) => x), has = (...a) => a.some((x) => k.includes(x));
  const state = has("decision", "approval") ? "decision" : has("error", "interrupted") ? "error" : has("action") ? "action" : has("offer") ? "offer" : null;
  return state && {state, steady: s.attention !== "unseen"};
}
// The plate, its bloom (a turn turns round it), and the halo: a write since the last poll ("now") shimmers 5 s.
function plate(s) {
  const g = glowOf(s), c = g ? `--glow-c:${GLOW_HUE[g.state]};--halo-c:${GLOW_HUE[g.state]};--glow-phase:${-((Date.now() / 1000) % 4)}s` : "";
  const bloom = !g ? "" : g.state === "running" ? `<span class="bloom held" style="${c}"></span><span class="turn" style="${c}"></span>`
    : `<span class="bloom${g.steady ? " held" : ""}" style="${c}"></span>`;
  return `${bloom}${s.ago === "now" ? `<span class="halo" style="${c}"></span>` : ""}<span class="pl"></span>`;
}
function card(s) {
  const st = stateBit(s);
  return `${plate(s)}${unseen(s)}${kinOrMark(s)}${head(s)}${slots(s)}${plusChips(s)}${strip(s, true)}
    <div class="foot" title="${esc(tip(s))}">${showIcon(s) ? agm(s) : ""}<span class="where">${where(s)}</span>${st ? `<span class="st">${st}</span>` : ""}</div>${subs(s)}`;
}
const ageS = (s) => { const m = /^(\d+)([smhd])$/.exec(s.ago); return m ? +m[1] * {s: 1, m: 60, h: 3600, d: 86400}[m[2]] : 0; };
const unassigned = (t) => t.id === "t0";
function taskRepo(t) {
  if (unassigned(t)) return null;
  const n = {}; SESSIONS.filter((s) => s.task === t.id).forEach((s) => { n[s.repo] = (n[s.repo] || 0) + 1; });
  return Object.keys(n).sort((a, b) => n[b] - n[a])[0] || null;
}
const repoDot = (r) => r ? `<i class="rd" style="background:${REPO[r] || "#888"}" title="${esc(r)}"></i>` : "";
const wrap = (s, extra = "", more = "") => `<div class="${cls(s)}${s.parent ? " kid" : ""}${more}" data-id="${s.id}" tabindex="0"${extra}>${card(s)}</div>`;

// Constellation: hubs around a fleet dot; plates on rings around each hub (a 300° arc that faces away from
// the fleet), the first free slot wins, as in spots.js. Scaled to fit the page width.
const PW = 345;  // real hage: 270 * sc = 307 px at the default size; this is +12 %
function constellation(root) {
  const order = (a, b) => Math.min(...famOf(a).map(([x]) => RANK(x))) - Math.min(...famOf(b).map(([x]) => RANK(x)));
  // One unit per root, and per child that stands alone (a fork or a live child of an ended parent, when its parent is folded).
  const units = SESSIONS.filter((s) => shown(s) && !inFam(s)).sort(order), isUnit = new Set(units.map((u) => u.id));
  root.innerHTML = `<div class="sky"><svg class="links"></svg><div class="fleet"><b>fleet</b><i></i><small>+ new session</small></div>${TASKS.map((t) =>
    `<div class="hubx" data-t="${t.id}" style="--hue:${t.hue}"><b>${esc(t.name)}</b><i></i><small>${repoDot(taskRepo(t))}${taskRepo(t) ? esc(taskRepo(t)) + " · " : ""}${SESSIONS.filter((s) => s.task === t.id).length} sessions</small></div>`).join("")}${
    units.map((u) => famBlock(u)).join("")}</div>`;
  const sky = root.querySelector(".sky"), boxes = [], pos = {}, famRoot = {};
  units.forEach((u) => famOf(u).forEach(([x]) => { famRoot[x.id] = u.id; }));
  const famEl = (id) => sky.querySelector(`[data-fam="${id}"]`);
  const cardBox = (id) => { const b = pos[famRoot[id]], el = famEl(famRoot[id]).querySelector(`[data-id="${id}"]`);
    return {x: b.x + el.offsetLeft, y: b.y + el.offsetTop, w: el.offsetWidth, h: el.offsetHeight}; };
  const free = (b) => boxes.every((o) => b.x + b.w + 24 < o.x || o.x + o.w + 24 < b.x || b.y + b.h + 24 < o.y || o.y + o.h + 24 < b.y);
  boxes.push({x: -40, y: -26, w: 80, h: 52});
  const HUB = [[-1, -1], [1, -1], [-1, 1], [1, 1]];
  // First free slot on rings around (cx, cy), in an arc of `arc` radians centred on `dir`. A whole family is one block.
  const place = (s, cx, cy, dir, R0, dR, arc) => {
    const el = famEl(s.id), w = el.offsetWidth, h = el.offsetHeight;
    for (let k = 0; k < 14; k++) {
      const R = R0 + dR * k, n = Math.max(12, Math.ceil((arc * R) / 60));
      const slots = [...Array(n).keys()].map((j) => (j % 2 ? 1 : -1) * Math.ceil(j / 2) * (arc / n));
      const hit = slots.find((d) => { const a = dir + d; const b = {x: cx + R * Math.cos(a) - w / 2, y: cy + R * Math.sin(a) - h / 2, w, h}; return free(b) && (pos[s.id] = b); });
      if (hit !== undefined) break;
    }
    boxes.push(pos[s.id]);
  };
  // A child that stands alone goes on a small ring round its parent's card, on the side away from the hub.
  const loners = (u, hx, hy) => famOf(u).forEach(([x]) => SESSIONS.filter((k) => k.parent === x.id && isUnit.has(k.id)).forEach((k) => {
    const b = cardBox(x.id), cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    place(k, cx, cy, Math.atan2(cy - hy, cx - hx), Math.max(b.w, b.h) / 2 + 70, 60, 3.6); loners(k, hx, hy);
  }));
  TASKS.forEach((t, i) => {
    const [ux, uy] = HUB[i % 4], hx = ux * 330, hy = uy * 250, dir = Math.atan2(hy, hx);
    pos[t.id] = {x: hx, y: hy}; boxes.push({x: hx - 70, y: hy - 30, w: 140, h: 60});
    const roots = units.filter((s) => s.task === t.id && !s.parent);
    roots.forEach((s) => place(s, hx, hy, dir, 150, 70, 5.24));
    roots.forEach((s) => loners(s, hx, hy));
  });
  const xs = boxes.flatMap((b) => [b.x, b.x + b.w]), ys = boxes.flatMap((b) => [b.y, b.y + b.h]);
  const x0 = Math.min(...xs) - 20, y0 = Math.min(...ys) - 20, W = Math.max(...xs) + 20 - x0, H = Math.max(...ys) + 20 - y0;
  const k = Math.min(1, root.clientWidth / W);
  sky.style.cssText = `width:${W}px;height:${H}px;transform:scale(${k})`; root.style.height = H * k + 20 + "px";
  const at = (el, x, y) => { el.style.left = x - x0 + "px"; el.style.top = y - y0 + "px"; };
  at(sky.querySelector(".fleet"), -40, -26);
  let svg = "";
  TASKS.forEach((t) => {
    const p = pos[t.id]; at(sky.querySelector(`[data-t="${t.id}"]`), p.x - 70, p.y - 30);
    svg += `<path d="M${-x0} ${-y0} Q${(p.x * .5 - p.y * .08) - x0} ${(p.y * .5 + p.x * .08) - y0} ${p.x - x0} ${p.y - y0}" stroke="${t.hue}" stroke-opacity=".5" stroke-width="3.2" stroke-dasharray="0 7" stroke-linecap="round" fill="none"/>`;
  });
  units.forEach((s) => {
    const b = pos[s.id]; at(famEl(s.id), b.x, b.y);
    const r = cardBox(s.id), cx = r.x + r.w / 2, cy = r.y + r.h / 2, sig = famOf(s).some(([x]) => waits(x)) || kidWaits(s);
    if (s.parent) {
      const pb = cardBox(s.parent), px = pb.x + pb.w / 2, py = pb.y + pb.h / 2;
      svg = `<path d="M${px - x0} ${py - y0} L${cx - x0} ${cy - y0}" fill="none" stroke="${sig ? "#B5123A" : "#6E6E73"}" stroke-opacity="${sig ? 1 : .6}" stroke-width="${sig ? 2 : 1.3}" stroke-dasharray="${s.start === "fork" ? "2 4" : "6 4"}" stroke-linecap="round"/>` + svg;
      return;
    }
    const h = pos[s.task], mx = (h.x + cx) / 2 - (cy - h.y) * .16, my = (h.y + cy) / 2 + (cx - h.x) * .16;
    svg = `<path d="M${h.x - x0} ${h.y - y0} Q${mx - x0} ${my - y0} ${cx - x0} ${cy - y0}" fill="none" stroke="${sig ? "#B5123A" : taskOf(s).hue}" stroke-opacity="${sig ? 1 : .38}" stroke-width="${sig ? 2 : 1.2}"/>` + svg;
  });
  const v = sky.querySelector("svg.links"); v.setAttribute("width", W); v.setAttribute("height", H); v.innerHTML = svg;
}

// Ledger: one table per task, as extensions/ledger: rows waiting, then alive, then by recent activity.
function ledger() {
  const order = (a, b) => ((waits(a) ? 0 : a.state === "running" ? 1 : 2) - (waits(b) ? 0 : b.state === "running" ? 1 : 2));
  const heads = LEAN ? ["", "node", "where", "last wrote"] : ["session", "agent", "node", "state", "last wrote", "where"];
  return TASKS.map((t) => {
    const all = SESSIONS.filter((s) => s.task === t.id).sort(order), rows = treeOrder(all).filter(([s]) => shown(s));
    return `<details open class="sect" style="--hue:${t.hue}"><summary><i></i><h2>${esc(t.name)}</h2><small>${repoDot(taskRepo(t))}${taskRepo(t) ? esc(taskRepo(t)) + " · " : ""}${all.length} sessions</small></summary>
      <table class="led"><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr>${rows.map(([s, d]) => {
        const node = `<div class="${cls(s)}">${plate(s)}${unseen(s)}${inFam(s) ? "" : kinLine(s)}${head(s)}${slots(s)}${plusChips(s)}${strip(s, true)}</div>`;
        const sf = inFam(s) ? `<span class="sfl" title="${(START[s.start] || START.blank)[1]}">${(START[s.start] || START.blank)[0]} ${s.start || "blank"}</span>` : "";
        const cells = LEAN
          ? [showIcon(s) ? agm(s) : "", node, `<span class="mono" title="${esc(tip(s))}">${where(s)}</span>${sf}`, stale(s) || waits(s) ? s.ago : ""]
          : [`<span class="mono">${esc(s.name || s.id.slice(2, 10))}</span>`, `${agm(s)} <span class="mono">${esc(s.agent)}</span>`, node, `<span class="st">${stateWord(s)}</span>${sf}`, s.ago, `<span class="mono">${where(s)}</span>`];
        return `<tr class="row ${s.state}${waits(s) && s.state !== "waiting" ? " waiting" : ""}${d ? " kid" : ""}" style="--d:${d}" data-id="${s.id}" tabindex="0">${cells.map((c, i) => `<td class="${(LEAN ? ["ic", "nd", "wh", "age"] : ["sn", "ic", "nd", "st", "age", "wh"])[i]}">${c}</td>`).join("")}</tr>`;
      }).join("")}</table></details>`;
  }).join("");
}

function stats() {
  const els = [...document.querySelectorAll("#field [data-id]:not(.kc)")];
  const text = els.map((e) => (e.innerText || "").replace(/\s+/g, " ").trim());
  const w = text.reduce((n, t) => n + t.split(" ").filter(Boolean).length, 0) / els.length;
  const c = text.reduce((n, t) => n + t.length, 0) / els.length;
  const h = els.reduce((n, e) => n + e.getBoundingClientRect().height, 0) / els.length;
  document.body.dataset.stats = `${w.toFixed(1)} words, ${Math.round(c)} characters, ${Math.round(h)} px tall per node`;
  document.querySelector(".switch .stat").textContent = "Mean per node: " + document.body.dataset.stats;
}

function draw() {
  const root = document.getElementById("field");
  LEAN_KIDS = LEAN;
  root.className = "field " + ARR; root.style.height = "";
  if (ARR === "constellation") constellation(root);
  else root.innerHTML = ARR === "ledger" ? ledger() : lanes();
  famLines(root);
  stats();
  document.querySelector(".switch .rlegend").textContent = REAL ? "Realistic: plan only where the agent writes one · next = ask / turn end / plan item, ≈ only when a model guess · reason from a template · Needs = Assistant queue: ask, decision, approval, error, action · offers and results are next" : "";
  document.querySelectorAll(".switch [data-arr]").forEach((b) => b.classList.toggle("on", b.dataset.arr === ARR));
  document.querySelectorAll(".switch [data-k]").forEach((b) => b.classList.toggle("on", (b.dataset.k === "open") === KIDS_OPEN));
  const p = new URLSearchParams(); p.set("arr", ARR); if (LEAN) p.set("lean", "1"); if (TRAIL) p.set("trail", "1"); if (KIDS_OPEN) p.set("kids", "open"); if (REAL) p.set("real", "1"); if (ON.size) p.set("plus", [...ON].join(","));
  history.replaceState(null, "", "?" + p);
  VARIANT = "7-recommended:" + ARR + (LEAN ? ":lean" : "");
}
function controls() {
  const sw = document.querySelector(".switch");
  sw.innerHTML = `<span class="lbl">Arrangement</span>${ARRS.map(([k, l]) => `<button data-arr="${k}">${l}</button>`).join("")}<span class="gap"></span>
    <span class="lbl">children</span><button data-k="fold">collapsed</button><button data-k="open">expanded</button><span class="gap"></span>
    <label><input type="checkbox" data-lean ${LEAN ? "checked" : ""}> lean</label>
    <label><input type="checkbox" data-trail ${TRAIL ? "checked" : ""}> trail</label>
    <label><input type="checkbox" data-real ${REAL ? "checked" : ""}> realistic data</label>
    ${PLUS_KEYS.map(([k, l]) => `<label><input type="checkbox" data-plus="${k}" ${ON.has(k) ? "checked" : ""}> + ${l}</label>`).join("")}<span class="gap"></span><span class="lbl stat"></span><div class="rlegend"></div>`;
  sw.addEventListener("click", (e) => {
    const b = e.target.closest("[data-arr]"); if (b) { ARR = b.dataset.arr; draw(); }
    const k = e.target.closest("[data-k]"); if (k) { KIDS_OPEN = k.dataset.k === "open"; OPEN.clear(); draw(); }
  });
  document.getElementById("field").addEventListener("click", (e) => {
    const b = e.target.closest("[data-kids]"); if (!b) return;
    const id = b.dataset.kids; if (KIDS_OPEN) { KIDS_OPEN = false; SESSIONS.forEach((s) => s.id !== id && kidsOf(s).length && OPEN.add(s.id)); }
    else OPEN.has(id) ? OPEN.delete(id) : OPEN.add(id);
    draw();
  });
  sw.addEventListener("change", (e) => {
    const t = e.target; if (t.dataset.lean !== undefined) LEAN = t.checked;
    if (t.dataset.trail !== undefined) TRAIL = t.checked;
    if (t.dataset.real !== undefined) REAL = t.checked;
    if (t.dataset.plus) t.checked ? ON.add(t.dataset.plus) : ON.delete(t.dataset.plus);
    draw();
  });
}
const render = () => "";

const LANES = [
  ["you", "Needs you", "An ask is open. Answer it.", waits],
  ["run", "Running", "Working. Nothing to do.", (s) => s.state === "running" && !waits(s)],
  ["idle", "Idle", "Not seen running; may still be open.", (s) => s.state === "unknown" && !waits(s)],
  ["done", "Done", "Ended. A dot marks a result you have not seen.", (s) => s.state === "idle" && !waits(s)],
];
// An open family stays one block, in the lane of its most urgent member. Folded, a child that needs you gets its own card.
function lanes() {
  const units = SESSIONS.filter((s) => (shown(s) || waits(s)) && !inFam(s));
  const laneOf = (u) => Math.min(...famOf(u).map(([x]) => RANK(x)));
  const urgency = (u) => Math.min(...famOf(u).map(([x]) => RANK(x) * 1e7 + ageS(x)));
  return LANES.map(([k, name, says], i) => {
    const rows = units.filter((u) => laneOf(u) === i).sort((a, b) => (b.attention === "unseen") - (a.attention === "unseen") || urgency(a) - urgency(b));
    // Inside a lane, one group per task: the most urgent, then most recent member first; Unassigned last.
    const groups = TASKS.map((t) => [t, rows.filter((u) => u.task === t.id)]).filter(([, us]) => us.length)
      .sort(([ta, a], [tb, b]) => unassigned(ta) - unassigned(tb) || Math.min(...a.map(urgency)) - Math.min(...b.map(urgency)));
    return `<section class="lane ${k}"><h2>${name}<small>${rows.length}</small></h2><p>${k === "you" && typeof REAL !== "undefined" && REAL ? "Ask, decision, approval, error or action. Answer it." : says}</p>${groups.map(([t, us]) =>
      `<div class="tgrp" data-t="${t.id}"><h3>${repoDot(taskRepo(t))}${esc(t.name)}${taskRepo(t) ? `<small>· ${esc(taskRepo(t))}</small>` : ""}</h3>${us.map((u) => famBlock(u, {mark: true})).join("")}</div>`).join("")}</section>`;
  }).join("");
}
"""
DEFAULT_LEGEND = "Crimson: waits on you. Solid edge with a green ring: running. Dashed edge: ended or unknown. Black dot: unseen result. ≈ marks a model's line. Purple pills: skills used (the real node draws them as a rail on its right). Small circles on a card's lower edge: subagents."
LEGEND = {"7-recommended": "The plates and glows are hage's own: crimson plate, no glow: waits on you. Grey edge, a held green bloom with a light that turns round it: running. Plain edge: ended. Dashed edge: unknown. Black dot: unseen result. Realistic data: a gold bloom is an offer (it breathes until you see the result, then holds still). A violet shimmer: it wrote since the last poll (5 s). Tasks group the cards (hubs, ledger sections, groups in each lane); the small dot by a task's name is its repo's colour. ≈ marks a model's line. Small circles on a card's top edge: subagents (filled: done; ringed: running). Children expanded: they stay with their parent, as in hage today: one block, each child indented under its parent and joined by a solid elbow (crimson when the child waits on you); the badge on a child's top-left corner says how it began (⑂ fork, ≡ seeded, ○ blank). In Lanes the block goes in the lane of its most urgent member (needs you, then running, idle, done); an outline and an \"in this lane for\" line mark that member when it is a child. Children collapsed: the strip under a parent counts its children, a crimson chip is a child that waits on you, and a fork or a live child of an ended parent stands alone on a dashed tether (dotted: fork). Hover the footer for agent, branch, id and skills."}
SWITCH = {"7-recommended": '<div class="switch"></div>'}
AFTER = {"7-recommended": "controls(); draw(); addEventListener('resize', () => ARR === 'constellation' && draw());"}


def nav(current):
    links = ['<a href="index.html">index</a>'] + [
        f'<a href="{v}.html"{" class=on" if v == current else ""}>{label}</a>' for v, label, _ in VARIANTS]
    return "<nav>" + "".join(links) + "</nav>"


def page(vid, label, about):
    data = (f"let VARIANT={json.dumps(vid)};\nconst TASKS={json.dumps(TASKS)};\n"
            f"const SESSIONS={json.dumps([{**{'attention': None, 'name': None, 'description': None}, 'parent': None, 'start': None, 'subdone': SUBDONE.get(s['id'], 0), **s, 'plus': PLUS.get(s['id'], {}), 'real': REAL.get(s['id'], {})} for s in S], ensure_ascii=False)};\n"
            f"const ARRS={json.dumps(ARRANGEMENTS)};\n"
            f"const ICONS={json.dumps(ICONS)};\n"
            f"const AGENTS={json.dumps(AGENTS, ensure_ascii=False)};\nconst BOILER={json.dumps(BOILERPLATE)};\n")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>hage recall prototype: {label}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>{CSS}{VARIANT_CSS.get(vid, "")}</style></head>
<body>
<div class="top"><h1>hage</h1><span class="sub">{label} · {len(S)} sessions · synthetic data</span>{nav(vid)}</div>
<p class="about">{about}</p>
<div class="bar"><button class="find">Find test</button><button class="glance">Glance test (5 s)</button><button class="reset">Clear times</button><span class="msg">Find test: read the clue, click the session. Glance test: look 5 s, then name what each session is for.</span></div>
{SWITCH.get(vid, "")}<div id="waits"></div>
<div class="field" id="field"></div>
<p class="legend">{LEGEND.get(vid, DEFAULT_LEGEND)}</p>
<div class="cover"><div>Hidden. Name each session's intent, then say which ones need you.</div><button>Show again</button></div>
<script>{data}{JS_COMMON}{VARIANT_JS[vid]}
document.getElementById("waits").innerHTML = waitsStrip();
boot(render);{AFTER.get(vid, "")}</script>
</body></html>
"""


INDEX = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>hage session recall prototypes</title>
<style>{css}
main{{max-width:960px;margin:0 auto;padding:10px 22px 40px}}
h2{{margin:26px 0 2px}}h2+p{{margin:0 0 6px;color:var(--ink-soft)}}
.v{{display:block;background:var(--card);border-radius:12px;padding:12px 16px;margin:10px 0;text-decoration:none;color:var(--ink);border:.75px solid var(--rule)}}
.v b{{font-size:15px}}.v p{{margin:4px 0 0;color:var(--ink-soft)}}.v:hover{{border-color:var(--tint)}}
.v.rec{{border:2px solid var(--ok)}}.v .pick{{font:600 11px var(--sf);color:#fff;background:var(--ok);border-radius:6px;padding:1px 7px;margin-left:8px;vertical-align:2px}}
.v>a{{color:var(--ink);text-decoration:none}}.v>a:hover{{color:var(--tint)}}
.v .go{{display:flex;gap:10px;margin-top:6px;font-size:12px}}.v .go a{{color:var(--tint)}}
table{{border-collapse:collapse;margin-top:8px}}td,th{{padding:3px 12px;text-align:left;border-bottom:.5px solid var(--rule)}}
</style></head><body><main>
<h1>Session recall: throwaway prototypes</h1>
<p>Each page shows the same {n} synthetic sessions in 4 tasks, {k} of them child sessions. The research note is <code>docs/research/session-recall-ux.md</code>.</p>
<p>There are <b>two independent axes</b>. <b>Node content</b> is what one node says. <b>Arrangement</b> is where the nodes go. Any node content can go in any arrangement. Page G has a switch that shows the same node in all three arrangements.</p>
<p><b>How to judge:</b> open a page, press <i>Glance test</i>, look for 5 seconds, then say aloud what each session is for and which ones need you. Then press <i>Find test</i> 5 times. Each find gives a clue in other words than the card uses; click the session. Times stay in this browser. Their medians show below.</p>
<h2>Axis 1: node content</h2><p>Pages 0–6 put the nodes in task clusters (a grid stand-in for the Constellation), except D.</p>
{content}
<h2>Axis 2: arrangement</h2><p>hage has Constellation and Ledger. Lanes is the proposed third arrangement.</p>
{arrangement}
<h2>Find-test results in this browser</h2><table id="res"><tr><th>view</th><th>finds</th><th>median s</th><th>wrong clicks</th></tr></table>
</main><script>
const V = {variants};
const res = document.getElementById("res");
for (const [id, label] of V) {{
  const all = JSON.parse(localStorage.getItem("recall:" + id) || "[]");
  if (!all.length) continue;
  const ms = all.map((r) => r.ms).sort((a, b) => a - b), med = ms[Math.floor(ms.length / 2)];
  const tr = document.createElement("tr");
  for (const v of [label, all.length, (med / 1000).toFixed(1), all.reduce((n, r) => n + r.misses, 0)]) {{
    const td = document.createElement("td"); td.textContent = v; tr.append(td);
  }}
  res.append(tr);
}}
</script></body></html>
"""

ARR_ABOUT = {
    "constellation": "Today's default. Task hubs around a fleet dot; nodes on rings around their hub. Position is stable and drag-able; the task gives the cluster.",
    "ledger": "Today's second view (the ledger extension). One table per task; rows sorted waiting, then alive, then recent. Dense; reads as a list.",
    "lanes": "Proposed third view. Columns by what you must do: Needs you, Running, Idle, Done. The lane gives the state, so the node need not say it. Inside each lane the cards group by task. It loses the fixed position.",
}


def main():
    for vid, label, about in VARIANTS:
        (HERE / f"{vid}.html").write_text(page(vid, label, about))
    content = ""
    for v, label, about in VARIANTS:
        if v == "4-lanes":
            continue
        rec = v == "7-recommended"
        go = "".join(f'<a href="{v}.html?arr={k}">{l}</a>' for k, l in ARRANGEMENTS) if rec else ""
        content += (f'<div class="v{" rec" if rec else ""}"><a href="{v}.html"><b>{label}</b></a>'
                    f'{"<span class=pick>recommended</span>" if rec else ""}<p>{about}</p>'
                    f'{f"<div class=go>Open in: {go}</div>" if go else ""}</div>')
    arrangement = ""
    for k, l in ARRANGEMENTS:
        links = f'<a href="7-recommended.html?arr={k}">G in {l}</a>'
        if k == "lanes":
            links += '<a href="4-lanes.html">D. Triage lanes (first draft, 4 lanes with "Result to see")</a>'
        arrangement += f'<div class="v"><b>{l}</b><p>{ARR_ABOUT[k]}</p><div class="go">{links}</div></div>'
    keys = [[v, l] for v, l, _ in VARIANTS if v != "7-recommended"]
    keys += [[f"7-recommended:{k}{s}", f"G · {l}{' · lean' if s else ''}"] for k, l in ARRANGEMENTS for s in ("", ":lean")]
    (HERE / "index.html").write_text(INDEX.format(n=len(S), k=sum(1 for s in S if s.get("parent")), css=CSS, content=content, arrangement=arrangement, variants=json.dumps(keys)))
    print("wrote", len(VARIANTS) + 1, "pages")


if __name__ == "__main__":
    main()

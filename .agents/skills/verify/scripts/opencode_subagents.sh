#!/usr/bin/env bash
# The #1088 done check: does hage read an OpenCode session's subagents, background jobs and the
# parent's activity while a subagent works, from OpenCode's store, with a real OpenCode in an
# isolated vh instance and a scripted local model? See ../features/opencode.md.
#
# usage: opencode_subagents.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. Waits: HV_OC_WAIT (s, default 40) for every condition. Exit 0 only on "DONE CHECK:
#   PASS"; 1 on a failed check; 2 when the walk could not be set up, when H3 or H5 could not judge
#   ("DONE CHECK: INCONCLUSIVE"), or when a process of the instance is left over at the end.
#
# One foreign turn, `opencode run --standalone --auto "SUB: delegate"` (a private server, no
# service, so no port of the user's) with the instance HOME and XDG folders (env -i). The scripted
# model (opencode_fakemodel.py) makes the parent start a subagent and a background shell; the child
# starts a 20 s background shell, loads the probe skill, runs three 6 s shells and starts a nested subagent. While the run goes
# the script samples the store and hage; after it ends hage reads the rest. The script stops only
# the pids it recorded (with the descendants it saw) and reports any other process of the instance
# as left over.
set -uo pipefail

usage() { sed -n '/^# usage:/,/^#$/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'; exit 2; }
OC="${OPENCODE_BIN:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --opencode) OC="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "unknown argument $1" >&2; usage ;;
  esac
done
[[ -n "$OC" ]] || OC=$(command -v opencode || echo "$HOME/.opencode/bin/opencode")
[[ -x "$OC" ]] || { echo "SETUP: no opencode binary at $OC" >&2; exit 2; }
OC=$(cd "$(dirname "$OC")" && pwd -P)/$(basename "$OC")
WAIT="${HV_OC_WAIT:-40}"

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"
FAKEMODEL="$HERE/opencode_fakemodel.py"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode-subagents"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HV_ROOT/home"
PROJ="$HV_ROOT/work/opencode-subagents"
DB="$OCH/.local/share/opencode/opencode.db"
mkdir -p "$OCH/.config/opencode" "$OCH/.local/share" "$OCH/.local/state" "$OCH/.cache" "$PROJ/.agents/skills/probe-skill" "$HV_ROOT/tmp"
cat > "$PROJ/.agents/skills/probe-skill/SKILL.md" <<'MD'
---
name: probe-skill
description: A probe skill for the hage reader walk. The scripted child loads it.
---

# probe-skill

Say that the probe skill is loaded.
MD
OC_ENV=(env -i PATH="$(dirname "$OC"):/usr/bin:/bin:/usr/sbin:/sbin" HOME="$OCH"
  XDG_CONFIG_HOME="$OCH/.config" XDG_DATA_HOME="$OCH/.local/share"
  XDG_STATE_HOME="$OCH/.local/state" XDG_CACHE_HOME="$OCH/.cache"
  OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_CLAUDE_CODE=1 TMPDIR="$HV_ROOT/tmp" LANG=en_US.UTF-8 TERM=dumb)
FAKEMODEL_PID="" RUN_PID=""
FAILS=0 PASSES=0 LEFT_OVER=0

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
alive() { kill -0 "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }
sql() { sqlite3 -readonly "$DB" "$1" 2>/dev/null; }
now_ms() { python3 -c 'import time; print(int(time.time() * 1000))'; }

wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

RECORDED=()
record_tree() {
  local p
  for p in $(descendants "$1") "$1"; do RECORDED+=("$p|$(started "$p")"); done
}
stop_recorded() {
  local entry p
  for entry in ${RECORDED[@]+"${RECORDED[@]}"}; do
    p=${entry%%|*}
    alive "$p" && [[ "$(started "$p")" == "${entry#*|}" ]] && kill "-$1" "$p" 2>/dev/null
  done
  return 0
}
instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "XDG_DATA_HOME=$OCH/.local/share " | grep -v grep | awk '{print $1}'
}

cleanup() {
  local rc=$? p
  trap - EXIT
  say "cleanup"
  [[ -n "$RUN_PID" ]] && record_tree "$RUN_PID"
  stop_recorded TERM
  sleep 1
  stop_recorded KILL
  for p in $(instance_processes); do
    [[ "$p" == "$DAEMON_PID" || "$p" == "$WEB_PID" || "$p" == "$$" ]] && continue
    say "left over, not signalled: $(ps -ww -o pid=,ppid=,command= -p "$p")"
    LEFT_OVER=1
  done
  cp "$OCH/.config/opencode/opencode.json" "$OUT/" 2>/dev/null
  grep -iv 'password' "$OCH/.local/share/opencode/log/opencode.log" > "$OUT/opencode.log" 2>/dev/null
  cp "$HV_ROOT"/oc-*.out "$HV_ROOT/oc-fakemodel.jsonl" "$HV_ROOT/oc-fakemodel.jsonl.schemas.json" "$OUT/" 2>/dev/null
  if (( LEFT_OVER )); then
    say "SETUP FAIL: a process of this instance is left over; stop it by hand (the instance $HV_ROOT stays)"
    rc=2
  else
    "$VH" down
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

pass() { echo "PASS $1 $2"; PASSES=$((PASSES + 1)); }
fail() { echo "FAIL $1 $2"; FAILS=$((FAILS + 1)); }
verdict() { if [[ "$2" == 1 ]]; then pass "$1" "$3"; else fail "$1" "$3"; fi; }

say "walk: HEAD $(git -C "$HERE" rev-parse HEAD); worktree diff sha256 $(git -C "$HERE" diff --no-ext-diff --no-textconv --binary HEAD | shasum -a 256 | cut -c1-16); $(git -C "$HERE" ls-files --others --exclude-standard | wc -l | tr -d ' ') untracked file(s)"
say "opencode: $OC ($("$OC" --version 2>&1)); tested with v2.6.6"
say "instance: $HV_ROOT; evidence: $EVIDENCE"
"$VH" doctor > "$OUT/vh-doctor.txt" 2>&1 || setup_fail "vh doctor; see $OUT/vh-doctor.txt"
ln -s "$OC" "$HV_ROOT/bin/opencode"

python3 "$FAKEMODEL" "$HV_ROOT/oc-fakemodel.jsonl" > "$HV_ROOT/oc-fakemodel.port" 2> "$HV_ROOT/oc-fakemodel.out" &
FAKEMODEL_PID=$!
record_tree "$FAKEMODEL_PID"
wait_for "[[ -s '$HV_ROOT/oc-fakemodel.port' ]]" 10 || setup_fail "the scripted model did not start"
MODEL_PORT=$(head -1 "$HV_ROOT/oc-fakemodel.port")
cat > "$OCH/.config/opencode/opencode.json" <<JSON
{
  "\$schema": "https://opencode.ai/config.json",
  "model": "hvfake/scripted",
  "autoupdate": false,
  "provider": {
    "hvfake": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "HV Fake",
      "options": {"baseURL": "http://127.0.0.1:$MODEL_PORT/v1", "apiKey": "hv-not-a-secret"},
      "models": {"scripted": {"name": "Scripted"}}
    }
  }
}
JSON
say "scripted model: pid $FAKEMODEL_PID, port $MODEL_PORT"

# --- The foreign turn, started in the background -------------------------------------------------
(cd "$PROJ" && "${OC_ENV[@]}" timeout 120 "$OC" run --standalone --auto "SUB: delegate" > "$OUT/run.out" 2>&1 < /dev/null) &
RUN_PID=$!
record_tree "$RUN_PID"
SID=""
find_sid() {
  SID=$(sql "select session_id from session_message where type = 'user' and json_extract(data, '\$.text') like 'SUB:%' limit 1")
  [[ -n "$SID" ]]
}
wait_for find_sid "$WAIT" || setup_fail "the run wrote no session; see $OUT/run.out"
say "parent session $SID"

# Samples while the run goes: the job rows, the parent's own newest write, the newest write below
# it, and then hage's lastActivityAt for the parent, so hage could have seen each write the sample
# names. The own write is read again after lastActivityAt and left empty when it moved, so a parent
# write never counts as a silent sample. One line per sample in samples.tsv:
#   ms  own_write  below_write  lastActivityAt(s)
newest_own() {
  sql "select max(m) from (select time_updated m from session_v2 where id = '$1' union all select time_idle from session_v2 where id = '$1' union all select max(time_updated) from session_message where session_id = '$1' union all select max(time_updated) from session_part where session_id = '$1')"
}
# Counted as hage's ACTIVITY counts a write (store.py): a row's time_updated or time_idle, or a
# message's time_created; a part's own update is not one.
newest_below() {
  sql "with recursive d(id) as (select id from session_v2 where parent_id = '$1' union all select s.id from session_v2 s join d on s.parent_id = d.id) select max(x) from (select time_updated x from session_v2 where id in d union all select time_idle from session_v2 where id in d union all select time_created from session_message where session_id in d)"
}
la_of() {
  python3 - "$OUT/live-ls.json" "$SID" <<'PY'
import json, sys
try:
    rows = [r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("agentSessionId") == sys.argv[2]]
except Exception:
    rows = []
r = rows[0] if rows else {}
print(r.get("sessionId", ""), r.get("lastActivityAt", ""))
PY
}
child_busy() {
  [[ "$(sql "select count(*) from session_v2 where parent_id = '$SID' and time_busy is not null and time_busy > coalesce(time_idle, -1)")" -ge 1 ]]
}
parent_idle() {
  [[ "$(sql "select count(*) from session_v2 where id = '$SID' and not (time_busy is not null and time_busy > coalesce(time_idle, -1))")" -ge 1 ]]
}
window() { child_busy && parent_idle; }
# The H5 check on the mid-run files: the row live, the child `running`, and each shell job whose
# store row stood before and after hage's reads `running`.
mid_eval() {
  python3 - "$MID_ROW" "$OUT/mid-run-subagents.txt" "$OUT/mid-run-jobs.json" "$CHILD_ID" "$MID_STANDING" <<'PY'
import json, sys
row, subs_file, jobs_file, child, standing = sys.argv[1:6]
row = json.loads(row) if row else {}
standing = standing.split()
try:
    subs = json.loads(open(subs_file).read().split("--json\n", 1)[1]).get("subagents") or []
except Exception:
    subs = []
state = next((s.get("state") for s in subs if s.get("id") == child), None)
try:
    raw = json.loads(open(jobs_file).read().split("--json\n", 1)[1])
    jobs = {j.get("id"): j.get("state") for j in (raw.get("result") or raw).get("backgroundJobs") or []}
except Exception:
    jobs = {}
seen = {j: jobs.get(j) for j in standing}
ok = row.get("live") is True and state == "running" and bool(standing) and all(v == "running" for v in seen.values())
print(int(ok), f"row {json.dumps(row)}; child subagent state {state}; standing shell jobs {json.dumps(seen)}")
PY
}
# The shell job rows of the parent's tree whose background shell call already names them (OpenCode
# writes the row before the call's shellID, and hage lists a job from its call: `shell_calls`).
standing_shells() {
  sql "with recursive t(id) as (select '$SID' union all select s.id from session_v2 s join t on s.parent_id = t.id) select j.id from job j where j.kind = 'shell' and j.session_id in t and exists (select 1 from session_part p where p.session_id = j.session_id and p.type = 'tool' and json_extract(p.data, '\$.name') = 'shell' and json_type(p.data, '\$.state.input.background') = 'true' and json_extract(p.data, '\$.state.metadata.shellID') = j.id) order by j.id" | tr '\n' ' '
}
# One H5 sample: hage's row, subagents and jobs, kept only when the window (the child's row busy,
# the parent's own row idle) stood before and after the reads. A sample in which no shell job row
# stood both before and after the reads cannot judge the jobs, so it is only counted.
mid_run_sample() {
  local live before after standing
  before=$(standing_shells)
  "$VH" hage ls --all --temp --json > "$OUT/mid-run-ls.json.tmp" 2>/dev/null
  live=$(python3 - "$OUT/mid-run-ls.json.tmp" "$HID" <<'PY'
import json, sys
try:
    rows = [r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("sessionId") == sys.argv[2]]
except Exception:
    rows = []
r = rows[0] if rows else {}
print(json.dumps({k: r.get(k) for k in ("live", "liveness", "lastActivityAt")}))
PY
)
  { echo "at $(now_ms) ms, child busy; row: $live"; echo "-- hage subagents $HID --json"; "$VH" hage subagents "$HID" --json; } > "$OUT/mid-run-subagents.tmp" 2>&1
  { echo "at $(now_ms) ms, child busy; row: $live"; echo "-- hage jobs $HID"; "$VH" hage jobs "$HID"; } > "$OUT/mid-run-jobs.tmp" 2>&1
  { echo "at $(now_ms) ms, shell job rows before the reads: $before"; echo "-- rpc session.backgroundJobs --json"; "$VH" rpc session.backgroundJobs "{\"sessionId\": \"$HID\"}"; } > "$OUT/mid-run-jobs.json.tmp" 2>&1
  after=$(standing_shells)
  window || return 0
  MID_SAMPLES=$((MID_SAMPLES + 1))
  standing=$(comm -12 <(tr ' ' '\n' <<< "$before" | sort) <(tr ' ' '\n' <<< "$after" | sort) | grep . | tr '\n' ' ')
  cp "$OUT/mid-run-subagents.tmp" "$OUT/mid-run-$MID_SAMPLES-subagents.txt"
  cp "$OUT/mid-run-jobs.tmp" "$OUT/mid-run-$MID_SAMPLES-jobs.txt"
  cp "$OUT/mid-run-jobs.json.tmp" "$OUT/mid-run-$MID_SAMPLES-jobs.json"
  cp "$OUT/mid-run-ls.json.tmp" "$OUT/mid-run-$MID_SAMPLES-ls.json"
  if [[ -z "$standing" ]]; then
    MID_NO_JOB=$((MID_NO_JOB + 1))
    say "mid-run sample $MID_SAMPLES taken in the window, no shell job row stood through it (before: ${before:-none}; after: ${after:-none})"
    return 0
  fi
  mv "$OUT/mid-run-subagents.tmp" "$OUT/mid-run-subagents.txt"
  mv "$OUT/mid-run-jobs.tmp" "$OUT/mid-run-jobs.txt"
  mv "$OUT/mid-run-jobs.json.tmp" "$OUT/mid-run-jobs.json"
  mv "$OUT/mid-run-ls.json.tmp" "$OUT/mid-run-ls.json"
  MID_ROW="$live"
  MID_STANDING="$standing"
  MID_JUDGED=$((MID_JUDGED + 1))
  CHILD_ID=$(sql "select id from session_v2 where parent_id = '$SID' limit 1")
  local check
  check=$(mid_eval)
  if [[ "$check" == 1* ]]; then MID_DONE=1; else MID_FAILS=$((MID_FAILS + 1)); MID_FAILED+="${MID_FAILED:+ | }sample $MID_SAMPLES: ${check#* }"; fi
  say "mid-run sample $MID_SAMPLES taken in the window (row: $live; passes: $MID_DONE)"
}
: > "$OUT/samples.tsv"
: > "$OUT/jobs-polled.txt"
HID="" MID_DONE=0 MID_ROW="" MID_SAMPLES=0 MID_JUDGED=0 MID_NO_JOB=0 MID_STANDING="" CHILD_ID="" WINDOW_SWEEPS=0 ADOPTED_AT="" MID_FAILS=0 MID_FAILED=""
n=0
while alive "$RUN_PID"; do
  n=$((n + 1))
  { echo "== $(now_ms)"; sql "select kind, id, session_id, coalesce(child_session_id, ''), coalesce(title, ''), status from job order by time_created"; } >> "$OUT/jobs-polled.txt"
  window && IN_WINDOW=1 || IN_WINDOW=0
  own=$(newest_own "$SID")
  below=$(newest_below "$SID")
  "$VH" hage discover > "$OUT/live-discover-$n.txt" 2>&1
  "$VH" hage ls --all --temp --json > "$OUT/live-ls.json" 2>/dev/null
  read -r sid la <<< "$(la_of)"
  [[ "$(newest_own "$SID")" == "$own" ]] || own=""
  [[ -n "$sid" && -z "$HID" ]] && { HID="$sid"; ADOPTED_AT=$n; say "adopted $SID as $HID during the run (sweep $n)"; }
  [[ -n "$HID" && "$IN_WINDOW" == 1 ]] && WINDOW_SWEEPS=$((WINDOW_SWEEPS + 1))
  [[ -n "$HID" && "$MID_DONE" == 0 && "$IN_WINDOW" == 1 ]] && mid_run_sample
  printf '%s\t%s\t%s\t%s\n' "$(now_ms)" "$own" "$below" "${la:-}" >> "$OUT/samples.tsv"
done
wait "$RUN_PID"; RUN_RC=$?
RUN_PID=""
say "run client exited $RUN_RC after $n sample(s)"

# --- Store facts, after the run -----------------------------------------------------------------
CHILD=$(sql "select id from session_v2 where parent_id = '$SID' limit 1")
GRAND=$(sql "select id from session_v2 where parent_id = '$CHILD' limit 1")
sql "select id, parent_id, agent, title, time_created, time_updated, time_busy, time_idle from session_v2 order by time_created" > "$OUT/store-sessions.txt"
sql "select session_id, id, type, seq, time_created, data from session_message where type = 'synthetic' order by time_created" > "$OUT/store-synthetic.txt"
sql "select session_id, json_extract(data, '\$.name'), data from session_part where type = 'tool' and json_extract(data, '\$.name') in ('subagent', 'shell') order by time_created" > "$OUT/store-tools.txt"
child_row=$(sql "select parent_id || '|' || agent || '|' || title from session_v2 where id = '$CHILD'")
grand_row=$(sql "select parent_id || '|' || agent || '|' || title from session_v2 where id = '$GRAND'")
verdict S1 "$([[ -n "$CHILD" && "$child_row" == "$SID|general|child task" && "$grand_row" == "$CHILD|general|grandchild task" ]] && echo 1)" \
  "store: child $CHILD has parent_id|agent|title \"$child_row\"; grandchild ${GRAND:-(none)} has \"$grand_row\" (expect parent|general|child task, child|general|grandchild task)"

polled=$(awk -F'\t' -v s="$SID" -v c="$CHILD" '
  $1 == "subagent" && $3 == s && $4 == c {a = 1}
  $1 == "shell" && $3 == s && $5 ~ /parent-bg/ {b = 1}
  $1 == "shell" && $3 == c && $5 ~ /child-bg/ {d = 1}
  END {print a + 0, b + 0, d + 0}' <(grep -v '^==' "$OUT/jobs-polled.txt" | tr '|' '\t'))
verdict S2 "$([[ "$polled" == "1 1 1" ]] && echo 1)" \
  "store: job rows polled while the run went (subagent of the parent, parent shell, child shell): \"$polled\" (expect 1 1 1); $(grep -vc '^==' "$OUT/jobs-polled.txt") row(s) in $n polls; table after the run: $(sql 'select count(*) from job') row(s)"

syn_sub=$(sql "select count(*) from session_message where session_id = '$SID' and type = 'synthetic' and json_extract(data, '\$.text') like '%kind=\"subagent\" sessionID=\"$CHILD\" state=\"completed\"%'")
syn_run=$(sql "select count(*) from session_message where session_id = '$SID' and type = 'synthetic' and json_extract(data, '\$.text') like '%kind=\"subagent\" sessionID=\"$CHILD\" state=\"running\"%'")
syn_sh=$(sql "select json_extract(data, '\$.text') from session_message where session_id = '$SID' and type = 'synthetic' and json_extract(data, '\$.metadata.source') = 'shell' limit 1" | tr '\n' ' ')
verdict S3 "$([[ "$syn_sub" -ge 1 && "$syn_run" -ge 1 && "$syn_sh" == *'state="completed"'*'parent-bg'* ]] && echo 1)" \
  "store: synthetic messages of the parent: subagent state=completed $syn_sub, state=running $syn_run; shell result \"$syn_sh\" (expect completed >=1, running >=1, a completed shell result with parent-bg)"

# --- hage: adopt (if the run left it) and read ---------------------------------------------------
if [[ -z "$HID" ]]; then
  end=$((SECONDS + WAIT)); k=0
  while [[ -z "$HID" ]] && (( SECONDS < end )); do
    k=$((k + 1))
    "$VH" hage discover > "$OUT/after-discover-$k.txt" 2>&1
    "$VH" hage ls --all --temp --json > "$OUT/live-ls.json" 2>/dev/null
    read -r HID _ <<< "$(la_of)"
    [[ -z "$HID" ]] && sleep 1
  done
  say "adopted $SID as ${HID:-(no row)} after the run"
fi
[[ -n "$HID" ]] || fail H0 "hage ls has no row for $SID after $WAIT s"
"$VH" hage discover > "$OUT/final-discover.txt" 2>&1
"$VH" hage ls --all --temp --json > "$OUT/final-ls.json" 2>/dev/null

"$VH" hage subagents "$HID" > "$OUT/subagents.txt" 2> "$OUT/subagents.err"
"$VH" hage subagents "$HID" --json > "$OUT/subagents.json" 2>> "$OUT/subagents.err"
sub_check=$(python3 - "$OUT/subagents.json" "$CHILD" "$GRAND" <<'PY'
import json, sys
try:
    subs = json.load(open(sys.argv[1])).get("subagents") or []
except Exception as e:
    print("0 unreadable: " + open(sys.argv[1]).read().strip().replace("\n", " ")[:200] + " " + open(sys.argv[1][:-5] + ".err").read().strip()[:200]); sys.exit()
by = {s.get("id"): s for s in subs}
c, g = by.get(sys.argv[2]), by.get(sys.argv[3])
ok = bool(c and g and c.get("type") == "general" and c.get("description") == "child task"
          and c.get("state") == "done" and g.get("parentId") == sys.argv[2] and g.get("type") == "general"
          and g.get("description") == "grandchild task" and g.get("state") == "done")
brief = lambda s: None if not s else {k: s.get(k) for k in ("type", "description", "state", "background", "parentId")}
print(int(ok), json.dumps({"child": brief(c), "grandchild": brief(g), "count": len(subs)}))
PY
)
verdict H1 "$([[ "$sub_check" == 1* ]] && echo 1)" "hage subagents $HID --json: ${sub_check#* } (expect child general/\"child task\"/done and grandchild general/\"grandchild task\"/done under it); text: $(tr '\n' '|' < "$OUT/subagents.txt")"

"$VH" hage jobs "$HID" > "$OUT/jobs.txt" 2> "$OUT/jobs.err"
"$VH" rpc session.backgroundJobs "{\"sessionId\": \"$HID\"}" > "$OUT/jobs.json" 2>> "$OUT/jobs.err"
job_check=$(python3 - "$OUT/jobs.txt" "$OUT/jobs.json" <<'PY'
import json, sys
lines = open(sys.argv[1]).read().splitlines()
parent = [l for l in lines if ("parent background" in l or "echo parent-bg" in l) and "in subagent" not in l]
child = [l for l in lines if ("child background" in l or "echo child-bg" in l) and "in subagent child task" in l]
text_ok = bool(parent and child and parent[0].startswith("done") and child[0].startswith("done"))
try:
    raw = open(sys.argv[2]).read()
    jobs = (json.loads(raw).get("result") or json.loads(raw)).get("backgroundJobs") or []
except Exception:
    jobs = None
if jobs is None:
    out_ok, out = False, "rpc: " + raw.strip().replace("\n", " ")[:160]
else:
    outs = {j.get("command"): (j.get("output") or "") for j in jobs}
    out_ok = "parent-bg" in outs.get("sleep 30; echo parent-bg", "") and "child-bg" in outs.get("sleep 20; echo child-bg", "")
    out = "output " + json.dumps({k: v.strip() for k, v in outs.items()})
print(int(text_ok and out_ok), json.dumps({"parent": parent[:1], "child": child[:1], "lines": len(lines)}), out)
PY
)
verdict H2 "$([[ "$job_check" == 1* ]] && echo 1)" "hage jobs $HID and session.backgroundJobs: ${job_check#* } (expect the parent's shell job done with its output, and the child's shell job done, in subagent child task)"

# H3: a pair of samples i < j where the parent's own newest write is the same, the newest write
# below it moved on, and hage's lastActivityAt moved on too. With no such pair it fails only when
# at least H3_MIN samples share one own write and a later one names a write below newer than the
# first one's lastActivityAt; else (a loaded host takes few samples) it is inconclusive.
H3_MIN=3
act=$(python3 - "$OUT/samples.tsv" "$H3_MIN" <<'PY'
import sys
rows = []
for line in open(sys.argv[1]):
    f = line.rstrip("\n").split("\t")
    if len(f) == 4 and f[1] and f[2] and f[3]:
        rows.append((int(f[0]), int(f[1]), int(f[2]), float(f[3])))
best = None
for i, a in enumerate(rows):
    for b in rows[i + 1:]:
        if a[1] == b[1] and b[2] > a[2] and b[3] > a[3]:
            best = (a, b)
            break
    if best:
        break
silent = {}
for r in rows:
    silent.setdefault(r[1], []).append(r)
# 1 ms: lastActivityAt is seconds as a float.
judging = [g for g in silent.values() if len(g) >= int(sys.argv[2]) and any(r[2] > g[0][3] * 1000 + 1 for r in g[1:])]
if best:
    a, b = best
    print(f"1 parent own write {a[1]} unchanged in both samples; newest write below it {a[2]} -> {b[2]}; lastActivityAt {a[3]} -> {b[3]}")
else:
    print(f"{0 if judging else 2} {len(rows)} sample(s); no pair with the parent silent and the child writing and lastActivityAt moving; "
          f"largest group with one own write: {max((len(g) for g in silent.values()), default=0)} sample(s) (judged from {sys.argv[2]}) "
          f"(own write {sorted(silent)[:3]}; below {sorted({r[2] for r in rows})[:4]}; lastActivityAt {sorted({r[3] for r in rows})[:4]})")
PY
)
INCONCLUSIVE=0
if [[ "$act" == 2* ]]; then
  echo "INCONCLUSIVE H3 hage ls lastActivityAt of $HID: ${act#* }; rerun on a less loaded host (samples: $OUT/samples.tsv)"
  INCONCLUSIVE=$((INCONCLUSIVE + 1))
else
  verdict H3 "$([[ "$act" == 1* ]] && echo 1)" "hage ls lastActivityAt of $HID while the parent's own rows stand still: ${act#* } (samples: $OUT/samples.tsv)"
fi

# H4: a skill that the child used shows in `hage skills` with that subagent.
"$VH" hage skills "$HID" > "$OUT/skills.txt" 2> "$OUT/skills.err"
"$VH" hage skills "$HID" --json > "$OUT/skills.json" 2>> "$OUT/skills.err"
skill_check=$(python3 - "$OUT/skills.json" "$CHILD" <<'PY'
import json, sys
try:
    rows = json.load(open(sys.argv[1])).get("skills") or []
except Exception:
    print("0 unreadable"); sys.exit()
mine = [r for r in rows if r.get("name") == "probe-skill" and r.get("subagentId") == sys.argv[2]]
print(int(bool(mine)), json.dumps([{k: r.get(k) for k in ("name", "subagentId", "subagentLabel")} for r in rows]))
PY
)
verdict H4 "$([[ "$skill_check" == 1* ]] && echo 1)" "hage skills $HID --json: ${skill_check#* } (expect probe-skill with subagentId = the child $CHILD); text: $(tr '\n' '|' < "$OUT/skills.txt")"

# H5 (#1100, #1136): judged on the last sample taken while the child worked, the parent's own turn
# had ended and a shell job row stood before and after hage's reads. Earlier failing samples are
# only listed. No such sample is inconclusive, not a failure of hage.
if (( MID_SAMPLES > 0 && MID_JUDGED == 0 )); then
  echo "INCONCLUSIVE H5 no shell job row stood through any of $MID_SAMPLES sample(s) taken in the window; rerun on a less loaded host"
  INCONCLUSIVE=$((INCONCLUSIVE + 1))
elif (( MID_SAMPLES == 0 )); then
  if [[ -z "$ADOPTED_AT" ]]; then
    why="hage did not adopt the session during the run"
  elif (( WINDOW_SWEEPS == 0 )); then
    why="no sweep after the adoption (sweep $ADOPTED_AT) fell in the window"
  else
    why="the window closed during the reads of each of $WINDOW_SWEEPS sweep(s) in it"
  fi
  echo "INCONCLUSIVE H5 no sample was taken while the child worked and the parent's own turn had ended: $why ($n sweeps); rerun on a less loaded host"
  INCONCLUSIVE=$((INCONCLUSIVE + 1))
else
  mid_check=$(mid_eval)
  failed="none"
  (( MID_FAILS )) && failed="$MID_FAILS ($MID_FAILED)"
  verdict H5 "$([[ "$mid_check" == 1* ]] && echo 1)" "in the window (child busy, parent's own row idle), last of $MID_JUDGED judged sample(s) ($MID_NO_JOB more with no standing shell job row): ${mid_check#* } (expect live true, the child running, each standing shell job running; files: mid-run-subagents.txt, mid-run-jobs.json, mid-run-<n>-*); failing samples: $failed"
fi

echo "TALLY: $PASSES passed, $FAILS failed, $INCONCLUSIVE inconclusive"
if (( FAILS == 0 && INCONCLUSIVE )); then
  echo "DONE CHECK: INCONCLUSIVE"
  exit 2
fi
if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1

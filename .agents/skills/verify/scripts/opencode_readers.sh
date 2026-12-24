#!/usr/bin/env bash
# The #1087 done check: does hage read an OpenCode session's plan, skill uses and reported model
# from OpenCode's store, with a real OpenCode in an isolated vh instance and a scripted local
# model? See ../features/opencode.md.
#
# usage: opencode_readers.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. Waits: HV_OC_WAIT (s, default 40) for every condition. Exit 0 only on "DONE CHECK:
#   PASS"; 1 on a failed check; 2 when the walk could not be set up, or when a process of the
#   instance is left over at the end.
#
# The OpenCode processes get the instance HOME and XDG folders (env -i), so the store is the one
# the vh daemon reads. Each turn is one `opencode run --standalone --auto` (a private server, no
# service, so no port of the user's). The model is opencode_fakemodel.py. The script stops only the
# pids it recorded (with the descendants it saw) and reports any other process of the instance as
# left over.
set -uo pipefail

usage() { sed -n '5,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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
OUT="$EVIDENCE/opencode-readers"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HV_ROOT/home"
PROJ="$HV_ROOT/work/opencode-readers"
DB="$OCH/.local/share/opencode/opencode.db"
mkdir -p "$OCH/.config/opencode" "$OCH/.local/share" "$OCH/.local/state" "$OCH/.cache" "$PROJ/.agents/skills/probe-skill" "$HV_ROOT/tmp"
cat > "$PROJ/.agents/skills/probe-skill/SKILL.md" <<'MD'
---
name: probe-skill
description: A probe skill for the hage reader walk. Load it when the prompt says PLAN.
---

# probe-skill

Say that the probe skill is loaded.
MD
# OpenCode walks the skill folders up to `/`; the project is under the instance, and the Claude
# Code reads are off, so no folder of the real home is read.
OC_ENV=(env -i PATH="$(dirname "$OC"):/usr/bin:/bin:/usr/sbin:/sbin" HOME="$OCH"
  XDG_CONFIG_HOME="$OCH/.config" XDG_DATA_HOME="$OCH/.local/share"
  XDG_STATE_HOME="$OCH/.local/state" XDG_CACHE_HOME="$OCH/.cache"
  OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_CLAUDE_CODE=1 TMPDIR="$HV_ROOT/tmp" LANG=en_US.UTF-8 TERM=dumb)
# The instance's own hage CLI, for the two read-only verbs below. `vh hage` refuses a name or id of
# a session whose origin is not `created`, and these sessions are foreign by design (the walk runs
# them in the instance HOME). The call gets the vh instance environment (inst_env of vh), nothing else.
hage_ro() {
  case "$1" in plan|skills) ;; *) echo "hage_ro: only plan and skills" >&2; return 2 ;; esac
  env -i PATH="$HV_ROOT/bin:$PATH" USER="$USER" LOGNAME="${LOGNAME:-$USER}" SHELL="${SHELL:-/bin/zsh}" \
    TMPDIR="$HV_ROOT/tmp" LANG="${LANG:-en_US.UTF-8}" TERM="${TERM:-xterm-256color}" \
    HOME="$HV_ROOT/home" HAGE_HOME="$HAGE_HOME_DIR" HAGE_INFERENCE=off HAGE_NOTIFY=off HV_BUILD="$REPO" \
    timeout 60 "$PY" -m hage "$@"
}
FAKEMODEL_PID="" RUN_PID=""
FAILS=0 LEFT_OVER=0

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }
sql() { sqlite3 -readonly "$DB" "$1" 2>/dev/null; }

wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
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
  cp "$HV_ROOT"/oc-*.out "$HV_ROOT/oc-fakemodel.jsonl" "$OUT/" 2>/dev/null
  "$VH" down
  (( LEFT_OVER )) && { say "SETUP FAIL: a process of this instance is left over; stop it by hand"; rc=2; }
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

pass() { echo "PASS $1 $2"; }
fail() { echo "FAIL $1 $2"; FAILS=$((FAILS + 1)); }
verdict() { if [[ "$2" == 1 ]]; then pass "$1" "$3"; else fail "$1" "$3"; fi; }

# One `opencode run --standalone --auto "<prompt>"` in the project; waits for its end.
# Sets SID (the session whose first user text starts with the prompt's first word) and RUN_RC.
run_turn() {
  local id="$1" prompt="$2" head="${2%% *}"
  (cd "$PROJ" && "${OC_ENV[@]}" timeout 120 "$OC" run --standalone --auto "$prompt" > "$OUT/$id-run.out" 2>&1 < /dev/null) &
  RUN_PID=$!
  record_tree "$RUN_PID"
  wait "$RUN_PID"; RUN_RC=$?
  RUN_PID=""
  say "$id: run client exited $RUN_RC"
  SID=$(sql "select session_id from session_message where type = 'user' and json_extract(data, '\$.text') like '${head}%' order by time_created desc limit 1")
}

# Sweeps until the hage row whose native id is $1 exists; prints its sessionId and saves the row.
adopt() {
  local native="$1" step="$2" n=0 end=$((SECONDS + WAIT))
  HID=""
  while :; do
    n=$((n + 1))
    "$VH" hage discover > "$OUT/$step-discover-$n.txt" 2>&1
    "$VH" hage ls --all --temp --json > "$OUT/$step-ls.json" 2>/dev/null
    HID=$(python3 - "$OUT/$step-ls.json" "$native" <<'PY'
import json, sys
rows = [r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("agentSessionId") == sys.argv[2]]
print(rows[0]["sessionId"] if rows else "")
PY
    )
    [[ -n "$HID" ]] && break
    (( SECONDS >= end )) && break
    sleep 1
  done
  say "$step: $native adopted as ${HID:-(no row)} after $n sweep(s); origin: $(python3 -c 'import json,sys; r=[r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("agentSessionId")==sys.argv[2]]; print(r[0].get("origin") if r else None)' "$OUT/$step-ls.json" "$native")"
}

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
  "experimental": {"todo": true},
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

# --- A: a foreign session whose model plans, loads a skill and ends ------------------------------
run_turn A "PLAN: make a plan, load the probe skill, then answer"
[[ -n "$SID" ]] || setup_fail "turn A wrote no session; see $OUT/A-run.out"
say "A: session $SID; offered tools: $(grep -m1 todowrite "$HV_ROOT/oc-fakemodel.jsonl" | python3 -c 'import json,sys; print(json.loads(sys.stdin.read() or "{}").get("offered"))')"

todo=$(sql "select json_extract(data, '\$.state.input') from session_part where session_id = '$SID' and json_extract(data, '\$.name') = 'todowrite' order by time_created desc limit 1")
skill=$(sql "select json_extract(data, '\$.state.input.id') from session_part where session_id = '$SID' and json_extract(data, '\$.name') = 'skill' limit 1")
amodel=$(sql "select json_extract(data, '\$.model.providerID') || '/' || json_extract(data, '\$.model.id') || ' variant=' || coalesce(json_extract(data, '\$.model.variant'), 'null') from session_message where session_id = '$SID' and type = 'assistant' order by seq desc limit 1")
sql "select type, count(*) from session_message where session_id = '$SID' group by type" > "$OUT/A-store-message-types.txt"
sql "select json_extract(data, '\$.name'), json_extract(data, '\$.state.status') from session_part where session_id = '$SID' and type = 'tool'" > "$OUT/A-store-tools.txt"
nt=$(python3 -c 'import json,sys; print(len(json.loads(sys.argv[1])["todos"]))' "${todo:-{\}}" 2>/dev/null || echo 0)
inprog=$(python3 -c 'import json,sys; print([t["content"] for t in json.loads(sys.argv[1])["todos"] if t["status"]=="in_progress"][0])' "${todo:-{\}}" 2>/dev/null || echo "")
verdict S1 "$([[ "$nt" == 2 && -n "$inprog" ]] && echo 1)" "store: the todowrite part of $SID has $nt todos, in_progress \"$inprog\" (input $todo)"
verdict S2 "$([[ "$skill" == probe-skill ]] && echo 1)" "store: the skill part of $SID has input id \"$skill\""
verdict S3 "$([[ "$amodel" == "hvfake/scripted variant=null" ]] && echo 1)" "store: the newest assistant message of $SID has model \"$amodel\""

adopt "$SID" A
if [[ -z "$HID" ]]; then
  fail H0 "hage ls has no row for $SID after $WAIT s"
fi
hage_ro plan "$HID" > "$OUT/A-plan.txt" 2>&1; hage_ro plan "$HID" --json > "$OUT/A-plan.json" 2>&1
hage_ro skills "$HID" > "$OUT/A-skills.txt" 2>&1; hage_ro skills "$HID" --json > "$OUT/A-skills.json" 2>&1
python3 - "$OUT/A-ls.json" "$SID" > "$OUT/A-reported.txt" <<'PY'
import json, sys
rows = [r for r in json.load(open(sys.argv[1]))["sessions"] if r.get("agentSessionId") == sys.argv[2]]
print(json.dumps((rows[0] if rows else {}).get("reported")))
PY
plan_line=$(head -1 "$OUT/A-plan.txt")
verdict H1 "$([[ "$plan_line" == 0/2*"now: load probe skill"* ]] && echo 1)" "hage plan $HID prints \"$plan_line\" (expect 0/2 with now: load probe skill)"
skills_text=$(tr '\n' '|' < "$OUT/A-skills.txt")
verdict H2 "$(grep -q 'probe-skill' "$OUT/A-skills.txt" && echo 1)" "hage skills $HID prints \"$skills_text\" (expect probe-skill)"
reported=$(cat "$OUT/A-reported.txt")
verdict H3 "$(python3 -c 'import json,sys; r=json.loads(sys.argv[1]); print(1 if r and r.get("model")=="hvfake/scripted" else "")' "$reported" 2>/dev/null)" "hage ls --json reported of $HID is $reported (expect model hvfake/scripted)"

# --- B: the person's own use of the skill, as `opencode run "/probe-skill"` -----------------------
run_turn B "/probe-skill"
say "B: session ${SID:-(none)}; run exit $RUN_RC"
if [[ -n "$SID" ]]; then
  sql "select type, count(*) from session_message where session_id = '$SID' group by type" > "$OUT/B-store-message-types.txt"
  sql "select id, type, seq, data from session_message where session_id = '$SID' and type not in ('assistant', 'idle')" > "$OUT/B-store-messages.txt"
  sql "select json_extract(data, '\$.name'), json_extract(data, '\$.state.status') from session_part where session_id = '$SID' and type = 'tool'" > "$OUT/B-store-tools.txt"
fi
say "B: message types: $(tr '\n' ' ' < "$OUT/B-store-message-types.txt" 2>/dev/null); tool parts: $(tr '\n' ' ' < "$OUT/B-store-tools.txt" 2>/dev/null)"

if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1

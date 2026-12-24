#!/usr/bin/env bash
# The #1014 done check: does hage's OpenCode plugin give a session that hage did not start its
# live state, its approval and its standing text, with a real OpenCode in an isolated vh instance
# and a scripted local model? See ../features/opencode.md.
#
# usage: opencode_plugin.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Run it from a hage worktree; it starts its own `vh up` and ends with
#   `vh down`. Waits: HV_OC_WAIT (s, default 40) for every condition. Exit 0 only on
#   "DONE CHECK: PASS"; 1 on a failed check (a tally is printed; every check runs, but a failed
#   install stops the walk after I1); 2 when the walk could not be set up, or when a process of
#   the instance is left over at the end: then the instance folder, its daemon and its web stay,
#   and the log names each left-over pid.
#
# OpenCode gets the instance's HOME and XDG folders: it loads the plugin that `hage hook install`
# writes and writes the store that the vh daemon reads.
set -uo pipefail

usage() { sed -n '6,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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
PY=$(command -v python3) || { echo "SETUP: no python3" >&2; exit 2; }

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"
FAKEMODEL="$HERE/opencode_fakemodel.py"
ACP_CLIENT="$HERE/opencode_acp_client.py"
STANDING="hage runs and tracks the coding-agent sessions on this machine"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode-plugin"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HV_ROOT/home"
WORK="$HV_ROOT/work/opencode-plugin"
PLUGINS="$OCH/.config/opencode/plugins"
MODEL_LOG="$HV_ROOT/oc-fakemodel.jsonl"
ACP1_DIR="$HV_ROOT/acp1" ACP2_DIR="$HV_ROOT/acp2" ACP3_DIR="$HV_ROOT/acp3"
mkdir -p "$OCH/.config/opencode" "$OCH/.local/share" "$OCH/.local/state" "$OCH/.cache" "$WORK" "$PLUGINS"
OC_ENV=(env -i PATH="$(dirname "$OC"):/usr/bin:/bin:/usr/sbin:/sbin" HOME="$OCH"
  XDG_CONFIG_HOME="$OCH/.config" XDG_DATA_HOME="$OCH/.local/share"
  XDG_STATE_HOME="$OCH/.local/state" XDG_CACHE_HOME="$OCH/.cache"
  OPENCODE_DISABLE_AUTOUPDATE=1 TMPDIR="$HV_ROOT/tmp" LANG=en_US.UTF-8 TERM=dumb)
FAKEMODEL_PID="" ACP1="" ACP2="" ACP3=""
FAILS=0 PASSED=0 LEFT_OVER=0
PLUGIN_ROW="See OpenCode sessions hage did not start live, answer their asks and give them standing text"

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
alive() { kill -0 "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }
pass() { echo "PASS $1 $2"; PASSED=$((PASSED + 1)); }
fail() { echo "FAIL $1 $2"; FAILS=$((FAILS + 1)); }
verdict() { if eval "$3"; then pass "$1" "$2"; else fail "$1" "$2"; return 1; fi; }

wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
RECORDED=()
# Start times are kept so a reused pid is never signalled.
record_tree() {
  local p
  for p in $(descendants "$1") "$1"; do RECORDED+=("$p|$(started "$p")"); done
}
recorded_alive() {
  local entry p
  for entry in ${RECORDED[@]+"${RECORDED[@]}"}; do
    p=${entry%%|*}
    alive "$p" && [[ "$(started "$p")" == "${entry#*|}" ]] && echo "$p"
  done
  return 0
}
stop_recorded() {
  local p
  for p in $(recorded_alive); do kill "-$1" "$p" 2>/dev/null; done
  return 0
}

instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "XDG_DATA_HOME=$OCH/.local/share " | grep -v grep | awk '{print $1}'
}

cleanup() {
  local rc=$? p
  # A subshell that dies on an error (an unbound variable under `set -u`) runs this trap too.
  [[ "$(exec sh -c 'echo $PPID')" == "$$" ]] || return 0
  trap - EXIT
  say "cleanup"
  [[ -n "$ACP1" ]] && record_tree "$ACP1"
  [[ -n "$ACP2" ]] && record_tree "$ACP2"
  [[ -n "$ACP3" ]] && record_tree "$ACP3"
  stop_recorded TERM
  wait_for '[[ -z "$(recorded_alive)" ]]' 5 > /dev/null
  stop_recorded KILL
  wait_for '[[ -z "$(recorded_alive)" ]]' 5 > /dev/null
  for p in $(recorded_alive); do
    say "left over after TERM and KILL: $(ps -ww -o pid=,ppid=,command= -p "$p")"
    LEFT_OVER=1
  done
  for p in $(instance_processes); do
    [[ "$p" == "$DAEMON_PID" || "$p" == "$WEB_PID" || "$p" == "$$" ]] && continue
    say "left over, not signalled: $(ps -ww -o pid=,ppid=,command= -p "$p")"
    LEFT_OVER=1
  done
  cp "$OCH/.config/opencode/opencode.json" "$OUT/" 2>/dev/null
  for p in "$PLUGINS"/*.ts; do [[ -f "$p" ]] && cp "$p" "$OUT/"; done
  grep -iv 'password' "$OCH/.local/share/opencode/log/opencode.log" > "$OUT/opencode.log" 2>/dev/null
  cp "$HV_ROOT"/oc-fakemodel.out "$MODEL_LOG" "$OUT/" 2>/dev/null
  cp -R "$HV_ROOT/acp1" "$HV_ROOT/acp2" "$HV_ROOT/acp3" "$OUT/" 2>/dev/null
  if (( LEFT_OVER )); then
    say "SETUP FAIL: a process of this instance is left over. Kept: $HV_ROOT, its daemon (pid $DAEMON_PID) and its web (pid $WEB_PID)."
    say "Read each left-over process, stop it by its exact pid, then run: HV_ROOT=$HV_ROOT $VH down"
    rc=2
  else
    "$VH" down
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

pending_json() { "$VH" hage pending --json 2>/dev/null; }
pending_count() { pending_json | "$PY" -c 'import json,sys; print(len(json.load(sys.stdin)["asks"]))'; }
first_ask() { pending_json | "$PY" -c 'import json,sys; a=json.load(sys.stdin)["asks"]; print(a[0]["askId"] if a else "")'; }
row_field() {
  "$VH" hage ls --all --temp --json 2>/dev/null | "$PY" -c '
import json, sys
rows = [r for r in json.load(sys.stdin)["sessions"] if r.get("agentSessionId") == sys.argv[1]]
print(rows[0].get(sys.argv[2]) if rows else "(no row)")' "${1:-}" "${2:-}"
}
ask_state() { "$VH" hage show "${1:-}" 2>&1 | grep -q "^ask .*(${2:-})"; }
# A refused `hage show` prints no ask line: that is no end.
ask_ended() {
  local out
  out=$("$VH" hage show "${1:-}" 2>&1)
  grep -q "^ask " <<< "$out" && ! grep -q "^ask .*(pending)" <<< "$out"
}
# The turn or process end says "ended by: nobody".
ask_ended_by() { "$VH" hage show "${1:-}" 2>&1 | grep -q "^ended by: ${2:-} "; }
adopted_count() { grep -c "from a permission hook" "$HAGE_HOME_DIR/daemon.log" 2>/dev/null || true; }
is_live() { [[ "$(row_field "${1:-}" live)" == True ]]; }
is_not_live() { local v; v=$(row_field "${1:-}" live); [[ "$v" == False ]]; }
acp_step() { grep -Eq "\"step\": \"${2:-}\"" "${1:-}/acp.jsonl" 2>/dev/null; }
acp_step_n() { grep -Eq "\"step\": \"${2:-}\", \"n\": ${3:-}[,}]" "${1:-}/acp.jsonl" 2>/dev/null; }
acp_session() { "$PY" -c '
import json, sys
for line in open(sys.argv[1] + "/acp.jsonl"):
    d = json.loads(line)
    if d["step"] == "ready":
        print(d["session"])' "${1:-}" 2>/dev/null; }
acp_form_line() { grep -E '"step": "form", "n": 1[,}]' "$ACP3_DIR/acp.jsonl" 2>/dev/null | head -1 | cut -c1-200; }
ask_is_observe_only() { "$PY" -c '
import json, sys
a = json.load(open(sys.argv[1]))["asks"]
sys.exit(0 if len(a) == 1 and a[0]["name"] == "question" and a[0]["kind"] == "other" and a[0]["kinds"] == [] and not a[0]["canHandBack"] else 1)' "${1:-}"; }
doctor_row() {
  "$VH" hage doctor 2>&1 | tee "$1" | awk -v title="$PLUGIN_ROW" '
    index($0, title) { show = 1; print; next }
    show && /^        / { print; next }
    { show = 0 }'
}

say "opencode: $OC ($("$OC" --version 2>&1)); tested with v2.6.6"
say "instance: $HV_ROOT; evidence: $EVIDENCE"
"$VH" doctor > "$OUT/vh-doctor.txt" 2>&1 || setup_fail "vh doctor; see $OUT/vh-doctor.txt"
# The daemon finds the same binary on its PATH.
ln -s "$OC" "$HV_ROOT/bin/opencode"

"$PY" "$FAKEMODEL" "$MODEL_LOG" "$STANDING" > "$HV_ROOT/oc-fakemodel.port" 2> "$HV_ROOT/oc-fakemodel.out" &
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
  },
  "permissions": [{"action": "shell", "resource": "echo hvask*", "effect": "ask"}]
}
JSON
say "scripted model: pid $FAKEMODEL_PID, port $MODEL_PORT"

printf '// another plugin\n' > "$PLUGINS/herdr-opencode.ts"
SIBLING_SUM=$(shasum "$PLUGINS/herdr-opencode.ts" | awk '{print $1}')
if ! "$VH" hage hook install --agent opencode > "$OUT/install.txt" 2>&1; then
  fail I1 "hage hook install --agent opencode failed: $(head -2 "$OUT/install.txt" | tr '\n' ' ')"
  echo "TALLY: $PASSED passed, $FAILS failed; the walk needs the install, so it stops here"
  echo "DONE CHECK: FAIL ($FAILS)"
  exit 1
fi
say "install: $(tr '\n' ' ' < "$OUT/install.txt")"
for f in "$PLUGINS"/*; do [[ -e "$f" ]] && basename "$f"; done > "$OUT/plugins-folder.txt"
HAGE_FILES=$(grep -c '^hage.*\.ts$' "$OUT/plugins-folder.txt")
verdict I1 "the install wrote one hage plugin file next to the sibling: $(paste -sd' ' "$OUT/plugins-folder.txt")" \
  '[[ "$HAGE_FILES" == 1 && "$(wc -l < "$OUT/plugins-folder.txt" | tr -d " ")" == 2 && "$(shasum "$PLUGINS/herdr-opencode.ts" | awk "{print \$1}")" == "$SIBLING_SUM" ]]'

doctor_row "$OUT/doctor-ok.txt" > "$OUT/doctor-ok-row.txt"
verdict D1 "hage doctor reads the plugin ok: $(head -1 "$OUT/doctor-ok-row.txt")" \
  'head -1 "$OUT/doctor-ok-row.txt" | grep -q "^ *ok "'

mkdir -p "$ACP1_DIR" "$ACP2_DIR" "$ACP3_DIR"
(cd "$WORK" && "${OC_ENV[@]}" OC="$OC" HV_PROMPT_WAIT=120 HV_ANSWER_AFTER_CANCEL=1 HV_HOLD=60 \
  "$PY" "$ACP_CLIENT" "$ACP1_DIR" "$WORK" hvfake/scripted "RUN:echo hvask1" "RUN:echo hvask2") \
  > "$HV_ROOT/acp1.out" 2>&1 < /dev/null &
ACP1=$!
verdict A0 "OpenCode raised its first dialog at the ACP client, before hage did anything" \
  'wait_for "acp_step_n $ACP1_DIR ask 1" "$WAIT"'
record_tree "$ACP1"
SID=$(acp_session "$ACP1_DIR")
say "foreign session: ${SID:-(none)} (acp client pid $ACP1)"
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$ACP1" '$1==a || $2==a'; } > "$OUT/acp1-processes.txt"

ASK_AT=$SECONDS
wait_for '[[ "$(pending_count)" == 1 ]]' "$WAIT"; PENDING_SEEN=$?
SEEN_AFTER=$((SECONDS - ASK_AT))
ASK1=$(first_ask)
"$VH" hage pending > "$OUT/A-pending.txt" 2>&1
verdict A1 "hage pending shows the ask of the foreign session (${ASK1:-none}) ${SEEN_AFTER}s after the ACP client got it: $(head -3 "$OUT/A-pending.txt" | tr '\n' ' ')" \
  '(( PENDING_SEEN == 0 )) && [[ -n "$ASK1" ]]'
verdict A2 "hage ls shows the foreign session live during its turn (pid $(row_field "$SID" pid))" 'is_live "$SID"'
"$VH" hage ls --all --temp > "$OUT/A-ls.txt" 2>&1

echo once > "$ACP1_DIR/answer.1"
verdict B1 "the answer at the ACP dialog ended the ask in hage" '[[ -n "$ASK1" ]] && wait_for "ask_ended $ASK1" "$WAIT"'
"$VH" hage show "$ASK1" > "$OUT/B-show.txt" 2>&1
say "B: $(tr '\n' ' ' < "$OUT/B-show.txt" | cut -c1-400)"
verdict B2 "hage shows the ask ended at OpenCode's dialog, answered by no one in hage" \
  'grep -q "ended by: dialog" "$OUT/B-show.txt" && grep -q "result: ran" "$OUT/B-show.txt"'

verdict C0 "OpenCode raised its second dialog at the ACP client" 'wait_for "acp_step_n $ACP1_DIR ask 2" "$WAIT"'
wait_for '[[ "$(pending_count)" == 1 ]]' "$WAIT"; PENDING_SEEN=$?
ASK2=$(first_ask)
verdict C1 "hage pending shows the second ask (${ASK2:-none})" '(( PENDING_SEEN == 0 )) && [[ -n "$ASK2" && "$ASK2" != "$ASK1" ]]'
if [[ -n "$ASK2" ]]; then
  "$VH" hage allow "$ASK2" > "$OUT/C-allow.txt" 2>&1
else
  echo "no ask to allow" > "$OUT/C-allow.txt"
fi
say "allow: $(tr '\n' ' ' < "$OUT/C-allow.txt")"
verdict C2 "hage allowed the ask of the foreign session: $(head -1 "$OUT/C-allow.txt")" \
  'grep -q "allow_once" "$OUT/C-allow.txt"'
verdict C3 "the ACP client got \$/cancel_request for its dialog after hage allowed the ask" \
  'wait_for "acp_step_n $ACP1_DIR cancel 2" "$WAIT"'
verdict C4 "the shell call ran: the scripted model saw the output of the second call" \
  'wait_for "grep -q \"done: .*hvask2\" \"$MODEL_LOG\"" "$WAIT"'
verdict C5 "hage shows the ask answered in hage, and nothing is pending" \
  '[[ -n "$ASK2" ]] && wait_for "ask_state $ASK2 answered" "$WAIT" && [[ "$(pending_count)" == 0 ]]'
"$VH" hage show "$ASK2" > "$OUT/C-show.txt" 2>&1
echo once > "$ACP1_DIR/answer.2"
wait_for "acp_step_n $ACP1_DIR answered 2" "$WAIT"; LATE_SENT=$?

verdict L1 "with its process still running, the foreign session is not live after its turns" \
  'wait_for "acp_step $ACP1_DIR holding" 90 && wait_for "is_not_live $SID" "$WAIT"'
"$VH" hage ls --all --temp > "$OUT/L-ls.txt" 2>&1
touch "$ACP1_DIR/release"
verdict L2 "the ACP client ended cleanly after the late answer" \
  'wait_for "acp_step $ACP1_DIR exit" 30 && grep -q "\"step\": \"exit\", \"code\": 0" "$ACP1_DIR/acp.jsonl"'
# OpenCode reads its input in order, so by its clean exit it has taken the late answer.
verdict C6 "a late answer at the withdrawn ACP dialog changes nothing in hage or in OpenCode (judged after OpenCode exited)" \
  '(( LATE_SENT == 0 )) && ask_state "$ASK2" answered && [[ "$(pending_count)" == 0 ]] && ! grep -q "\"step\": \"notification\"" "$ACP1_DIR/acp.jsonl"'

# The Question walk: a foreign session whose client declares form elicitation. OpenCode then sends
# each question as `elicitation/create`; hage only observes it (no options) and the ask ends at
# OpenCode's dialog.
(cd "$WORK" && "${OC_ENV[@]}" OC="$OC" HV_ELICIT=1 HV_PROMPT_WAIT=120 HV_HOLD=30 \
  "$PY" "$ACP_CLIENT" "$ACP3_DIR" "$WORK" hvfake/scripted "ASK:" "ASK:") \
  > "$HV_ROOT/acp3.out" 2>&1 < /dev/null &
ACP3=$!
wait_for "acp_step_n $ACP3_DIR form 1" "$WAIT"; FORM_SEEN=$?
FORM_RAW=$(acp_form_line)
verdict Q0 "OpenCode sent the first Question to the ACP client as elicitation/create (${FORM_RAW:-none}; the raw line is in acp3/raw.jsonl)" \
  '(( FORM_SEEN == 0 )) && grep -q "elicitation/create" "$ACP3_DIR/raw.jsonl"'
record_tree "$ACP3"
SID3=$(acp_session "$ACP3_DIR")
say "question session: ${SID3:-(none)} (acp client pid $ACP3)"
wait_for '[[ "$(pending_count)" == 1 ]]' "$WAIT"; PENDING_SEEN=$?
QASK1=$(first_ask)
"$VH" hage pending > "$OUT/Q-pending.txt" 2>&1
pending_json > "$OUT/Q-pending.json"
"$VH" hage show "$QASK1" > "$OUT/Q-show-pending.txt" 2>&1
verdict Q1 "hage pending shows one Question ask (${QASK1:-none}), kind other, observe only (no options, not handed back; $(head -2 "$OUT/Q-pending.txt" | tr '\n' ' ' | tr -s ' ')) and hage show has the question text and no hage answer" \
  '(( PENDING_SEEN == 0 )) && [[ -n "$QASK1" ]] && ask_is_observe_only "$OUT/Q-pending.json" && grep -q "Which color do you prefer, red or blue?" "$OUT/Q-show-pending.txt" && grep -q "(pending)" "$OUT/Q-show-pending.txt" && grep -q "hage only observes this ask" "$OUT/Q-show-pending.txt" && ! grep -q "hage allow" "$OUT/Q-show-pending.txt"'
echo "accept=Blue" > "$ACP3_DIR/form.1"
verdict Q2 "the answer at OpenCode's dialog ended the ask in hage, ended by: dialog" '[[ -n "$QASK1" ]] && wait_for "ask_ended_by $QASK1 dialog" "$WAIT"'
"$VH" hage show "$QASK1" > "$OUT/Q-show-answered.txt" 2>&1
say "Q2: $(tr '\n' ' ' < "$OUT/Q-show-answered.txt" | cut -c1-400)"
verdict Q3 "the ask ended as ended-elsewhere, ended by: dialog, result: ran, at the end of its tool call ($(grep '^ended-elsewhere:' "$OUT/Q-show-answered.txt"))" \
  'grep -q "ended-elsewhere: OpenCode.s tool call finished" "$OUT/Q-show-answered.txt" && grep -q "ended by: dialog" "$OUT/Q-show-answered.txt" && grep -q "result: ran" "$OUT/Q-show-answered.txt"'
wait_for "grep -q \"done: .*Blue\" \"$MODEL_LOG\"" "$WAIT"; MODEL_SAW=$?
verdict Q4 "the scripted model saw the answer: $(grep -o 'done: User has answered[^}]*' "$MODEL_LOG" | head -1 | cut -c1-160)" '(( MODEL_SAW == 0 ))'

verdict Q5 "OpenCode sent the second Question to the ACP client" 'wait_for "acp_step_n $ACP3_DIR form 2" "$WAIT"'
wait_for '[[ "$(pending_count)" == 1 ]]' "$WAIT"; PENDING_SEEN=$?
QASK2=$(first_ask)
verdict Q6 "hage pending shows the second Question ask (${QASK2:-none})" \
  '(( PENDING_SEEN == 0 )) && [[ -n "$QASK2" && "$QASK2" != "$QASK1" ]]'
echo "decline" > "$ACP3_DIR/form.2"
verdict Q7 "the decline at OpenCode's dialog ended the ask in hage, ended by: dialog" '[[ -n "$QASK2" ]] && wait_for "ask_ended_by $QASK2 dialog" "$WAIT"'
"$VH" hage show "$QASK2" > "$OUT/Q-show-declined.txt" 2>&1
say "Q7: $(tr '\n' ' ' < "$OUT/Q-show-declined.txt" | cut -c1-400)"
verdict Q8 "the declined ask ended as ended-elsewhere, ended by: dialog, result: not-run, by form.cancelled ($(grep '^ended-elsewhere:' "$OUT/Q-show-declined.txt"))" \
  'grep -q "ended-elsewhere: cancelled at OpenCode.s own dialog" "$OUT/Q-show-declined.txt" && grep -q "ended by: dialog" "$OUT/Q-show-declined.txt" && grep -q "result: not-run" "$OUT/Q-show-declined.txt"'
touch "$ACP3_DIR/release"
wait_for "acp_step $ACP3_DIR exit" 60 > /dev/null

verdict S1 "the scripted model got hage's standing text in its system text" \
  'grep -q "\"seen\": \[\"$STANDING\"\]" "$MODEL_LOG"'
MARK=$(wc -l < "$MODEL_LOG" | tr -d ' ')

ADOPTED_BEFORE=$(adopted_count)
(cd "$WORK" && "${OC_ENV[@]}" HAGE_STARTED=1 OC="$OC" HV_PROMPT_WAIT=120 \
  "$PY" "$ACP_CLIENT" "$ACP2_DIR" "$WORK" hvfake/scripted "RUN:echo hvask3") \
  > "$HV_ROOT/acp2.out" 2>&1 < /dev/null &
ACP2=$!
verdict H0 "with HAGE_STARTED OpenCode raised its dialog at the ACP client" 'wait_for "acp_step_n $ACP2_DIR ask 1" "$WAIT"'; ASKED_H=$?
record_tree "$ACP2"
SID2=$(acp_session "$ACP2_DIR")
# No event marks "nothing came" from a HAGE_STARTED server: wait 3 s plus twice A1's delay (at most 10 s counted).
ABSENCE_WAIT=$((3 + 2 * (SEEN_AFTER > 10 ? 10 : SEEN_AFTER)))
sleep "$ABSENCE_WAIT"
verdict H1 "with HAGE_STARTED the ACP client got the ask and hage pending shows none" '(( ASKED_H == 0 )) && [[ "$(pending_count)" == 0 ]]'
verdict H2 "with HAGE_STARTED the plugin adopted no session in hage (adoptions $ADOPTED_BEFORE before, $(adopted_count) after)" \
  '(( ASKED_H == 0 )) && [[ "$(adopted_count)" == "$ADOPTED_BEFORE" ]]'
echo once > "$ACP2_DIR/answer.1"
wait_for "acp_step $ACP2_DIR exit" 90; EXITED_H=$?
verdict H3 "with HAGE_STARTED the model got no standing text" \
  '(( EXITED_H == 0 )) && ! tail -n +"$((MARK + 1))" "$MODEL_LOG" | grep -q "$STANDING"'

PLUGIN_FILE=""
for f in "$PLUGINS"/hage*.ts; do [[ -f "$f" ]] && { PLUGIN_FILE=$f; break; }; done
[[ -n "$PLUGIN_FILE" ]] && printf '\n// edited by the done check\n' >> "$PLUGIN_FILE"
doctor_row "$OUT/doctor-old.txt" > "$OUT/doctor-old-row.txt"
verdict O1 "after an edit the opencode-plugin row of hage doctor reads too old: $(grep -o 'opencode-plugin: too old' "$OUT/doctor-old-row.txt" | head -1)" \
  '[[ -n "$PLUGIN_FILE" ]] && sed -n 1p "$OUT/doctor-old-row.txt" | grep -Eq "^ *(warn|FAIL) " && grep -q "opencode-plugin: too old" "$OUT/doctor-old-row.txt"'

echo "TALLY: $PASSED passed, $FAILS failed"
if (( FAILS > 0 )); then
  echo "DONE CHECK: FAIL ($FAILS)"
  exit 1
fi
echo "DONE CHECK: PASS"
exit 0

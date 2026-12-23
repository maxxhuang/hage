#!/usr/bin/env bash
# The #1012 done check: Claude Code sessions that OpenCode's `claude-agent` provider drives
# (`CLAUDE_CODE_ENTRYPOINT=opencode`) are not hage claude sessions, and hage's claude hook stays
# quiet in them. A real `claude` runs in an isolated vh instance. See ../features/opencode.md.
#
# usage: claude_agent_sessions.sh [--claude PATH]
#   PATH (or $CLAUDE_BIN) is the claude binary; default: `claude` on PATH. Run it from a hage
#   worktree; it starts its own `vh up` and ends with `vh down`. Waits: HV_CA_WAIT (s, default 40).
#   Exit 0 only on "DONE CHECK: PASS"; 1 on a failed check; 2 when the walk could not be set up,
#   or when a process of the instance is left over at the end.
#
# `claude` runs with the instance HOME, never signs in and makes no model call. It always gets
# CLAUDE_CODE_ENTRYPOINT explicitly. The script stops only the pids it recorded.
set -uo pipefail

usage() { sed -n '5,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
CL="${CLAUDE_BIN:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --claude) CL="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "unknown argument $1" >&2; usage ;;
  esac
done
[[ -n "$CL" ]] || CL=$(command -v claude || true)
[[ -n "$CL" && -x "$CL" ]] || { echo "SETUP: no claude binary" >&2; exit 2; }
CL=$(cd "$(dirname "$CL")" && pwd -P)/$(basename "$CL")
WAIT="${HV_CA_WAIT:-40}"

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"

up_out=$("$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/claude-agent"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

CH="$HV_ROOT/home"
WORK="$HV_ROOT/work/claude-agent"
PROJECTS="$CH/.claude/projects"
BEATS="$CH/.claude/sessions"
mkdir -p "$WORK"
CL_PATH="$(dirname "$CL"):/usr/bin:/bin:/usr/sbin:/sbin"
FAILS=0 LEFT_OVER=0
RECORDED=()

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; FAILS=$((FAILS + 1)); }

wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

# OpenCode's argv for its provider child (opencode-column.md section 13), with the model fixed.
opencode_argv() {
  printf '%s\n' --output-format stream-json --verbose --input-format stream-json \
    --thinking=adaptive --thinking-display=summarized --model=haiku '--allowedTools=mcp__opencode__*' \
    --tools= --setting-sources= --strict-mcp-config --permission-mode=dontAsk \
    --include-partial-messages "--session-id=$1" --settings '{"disableAllHooks":true}'
}
# Fills the array named $1 with opencode_argv "$2" (bash 3.2 has no mapfile).
read_argv() {
  local line
  eval "$1=()"
  while IFS= read -r line; do eval "$1+=(\"\$line\")"; done < <(opencode_argv "$2")
}
claude_env() { env -i PATH="$CL_PATH" HOME="$CH" CLAUDE_CODE_ENTRYPOINT="$1" TERM=dumb LANG=en_US.UTF-8 "${@:2}"; }

# The transcript that holds the marker text, else empty.
transcript_with() { grep -rlF --include='*.jsonl' "$1" "$PROJECTS" 2>/dev/null | head -1; }

# Sweeps, then writes the `hage ls` rows to $OUT/ls-<n>.json. Sets UNATTRIBUTED (claude processes
# hage cannot name; the machine's own claude processes count too, so only a change is read).
SWEEPS=0
sweep() {
  SWEEPS=$((SWEEPS + 1))
  "$VH" hage discover > "$OUT/discover-$SWEEPS.txt" 2>&1
  "$VH" hage ls --all --temp --json > "$OUT/ls-$SWEEPS.json" 2>/dev/null
  UNATTRIBUTED=$(sed -n 's/^ *\([0-9][0-9]*\) live claude process(es) could not be matched.*/\1/p' "$OUT/discover-$SWEEPS.txt" | head -1)
  UNATTRIBUTED=${UNATTRIBUTED:-0}
}
# The row of the claude session $1 in the last sweep: "live", "listed" (a row, not live) or "none".
row_of() {
  python3 - "$OUT/ls-$SWEEPS.json" "$1" <<'PY'
import json, sys
rows = [r for r in json.load(open(sys.argv[1]))["sessions"]
        if r.get("agentSessionId") == sys.argv[2] and r.get("agent") == "claude"]
print("none" if not rows else "live" if rows[0].get("live") else "listed")
PY
}

record_pid() { RECORDED+=("$1|$(started "$1")"); }
stop_recorded() {
  local entry p
  for entry in ${RECORDED[@]+"${RECORDED[@]}"}; do
    p=${entry%%|*}
    alive "$p" && [[ "$(started "$p")" == "${entry#*|}" ]] && kill "-$1" "$p" 2>/dev/null
  done
  return 0
}
instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "HOME=$CH " | grep -v grep | awk '{print $1}'
}

cleanup() {
  local rc=$? p
  trap - EXIT
  say "cleanup"
  stop_recorded TERM
  sleep 1
  stop_recorded KILL
  for p in $(instance_processes); do
    [[ "$p" == "$DAEMON_PID" || "$p" == "$WEB_PID" || "$p" == "$$" ]] && continue
    say "left over, not signalled: $(ps -ww -o pid=,ppid=,command= -p "$p")"
    LEFT_OVER=1
  done
  cp "$CH/.claude/settings.json" "$OUT/vh-home-settings.json" 2>/dev/null
  "$VH" down
  (( LEFT_OVER )) && { say "SETUP FAIL: a process of this instance is left over; stop it by hand"; rc=2; }
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

say "claude: $CL ($("$CL" --version 2>&1)); tested with 2.1.311"
say "instance: $HV_ROOT; evidence: $EVIDENCE"
"$VH" doctor > "$OUT/vh-doctor.txt" 2>&1 || setup_fail "vh doctor; see $OUT/vh-doctor.txt"

"$VH" hage hook install --agent claude > "$OUT/hook-install.txt" 2>&1 || setup_fail "hook install; see $OUT/hook-install.txt"
grep -q 'hage-permission-request' "$CH/.claude/settings.json" || setup_fail "hage's claude hook is not in the instance's user settings"
say "hage's claude hook is installed in $CH/.claude/settings.json"

# --- A: the reader ---------------------------------------------------------------------------
MARK_OC="hv-ca-opencode-$$-$RANDOM"
MARK_CTL="hv-ca-control-$$-$RANDOM"
SID_RUN=$(python3 -c 'import uuid; print(uuid.uuid4())')
read_argv OC_ARGV "$SID_RUN"
printf '{"type":"user","message":{"role":"user","content":"%s"}}\n' "$MARK_OC" \
  | (cd "$WORK" && claude_env opencode timeout 60 "$CL" "${OC_ARGV[@]}") > "$OUT/A-opencode.out" 2>&1
say "A: OpenCode-argv run exited $?"
(cd "$WORK" && claude_env cli timeout 60 "$CL" -p "$MARK_CTL" --output-format json < /dev/null) > "$OUT/A-control.out" 2>&1
say "A: control run exited $?"
T_OC=$(transcript_with "$MARK_OC")
T_CTL=$(transcript_with "$MARK_CTL")
[[ -n "$T_OC" && -n "$T_CTL" ]] || setup_fail "a claude run wrote no transcript (opencode: '$T_OC', control: '$T_CTL')"
ID_OC=$(basename "$T_OC" .jsonl)
ID_CTL=$(basename "$T_CTL" .jsonl)
ENTRY_OC=$(grep -o '"entrypoint":"[a-z-]*"' "$T_OC" | sort -u | paste -sd, -)
ENTRY_CTL=$(grep -o '"entrypoint":"[a-z-]*"' "$T_CTL" | sort -u | paste -sd, -)
say "A: transcripts: opencode $ID_OC ($ENTRY_OC), control $ID_CTL ($ENTRY_CTL)"
# `claude -p` writes its own entrypoint (sdk-cli) over CLAUDE_CODE_ENTRYPOINT=cli.
[[ "$ENTRY_OC" == '"entrypoint":"opencode"' && -n "$ENTRY_CTL" && "$ENTRY_CTL" != *opencode* ]] \
  || setup_fail "the transcripts do not carry the entrypoints expected: $ENTRY_OC / $ENTRY_CTL"

n=0
until sweep; [[ "$(row_of "$ID_CTL")" != none ]] || (( n >= 20 )); do n=$((n + 1)); sleep 1; done
sweep
STATE_CTL=$(row_of "$ID_CTL")
STATE_OC=$(row_of "$ID_OC")
if [[ "$STATE_CTL" != none ]]; then
  pass "A1 reader: the control transcript $ID_CTL is a claude row ($STATE_CTL)"
else
  fail "A1 reader: the control transcript $ID_CTL is not a claude row after $SWEEPS sweeps"
fi
if [[ "$STATE_OC" == none ]]; then
  pass "A2 reader: the OpenCode transcript $ID_OC (entrypoint opencode) is no claude row"
else
  fail "A2 reader: the OpenCode transcript $ID_OC (entrypoint opencode) is a claude row ($STATE_OC)"
fi

# --- C: the hook -----------------------------------------------------------------------------
# hage's answer to SessionStart is its standing text: claude records it as a hook_additional_context
# attachment. The control run has it; the OpenCode-argv run (--setting-sources=) has none.
STANDING="hage message send"
if grep -q '"hook_additional_context"' "$T_CTL" && grep -qF "$STANDING" "$T_CTL"; then
  pass "C1 hook: the control run's transcript holds hage's SessionStart answer (hook_additional_context with the standing text)"
else
  fail "C1 hook: the control run's transcript has no hook_additional_context with hage's standing text"
fi
if ! grep -q '"hook_additional_context"' "$T_OC" && ! grep -qF "$STANDING" "$T_OC"; then
  pass "C2 hook: the OpenCode-argv run's transcript holds no answer from hage's hook"
else
  fail "C2 hook: the OpenCode-argv run's transcript holds an answer from hage's hook"
fi

# --- B: the process scan -----------------------------------------------------------------------
sweep
BASE=$UNATTRIBUTED
say "B: baseline before the live processes: $BASE live claude process(es) hage cannot name (the machine's own)"
SID_B_OC=$(python3 -c 'import uuid; print(uuid.uuid4())')
SID_B_CTL=$(python3 -c 'import uuid; print(uuid.uuid4())')
mkfifo "$HV_ROOT/stdin-oc" "$HV_ROOT/stdin-ctl" || setup_fail "mkfifo"
read_argv OC_ARGV "$SID_B_OC"
read_argv CTL_ARGV "$SID_B_CTL"
# The fifo is opened read-write, so the process waits on its input and never reads an end of file.
(cd "$WORK" && exec env -i PATH="$CL_PATH" HOME="$CH" CLAUDE_CODE_ENTRYPOINT=opencode TERM=dumb \
  "$CL" "${OC_ARGV[@]}" <> "$HV_ROOT/stdin-oc" > "$OUT/B-opencode.out" 2>&1) &
PID_OC=$!
record_pid "$PID_OC"
(cd "$WORK" && exec env -i PATH="$CL_PATH" HOME="$CH" CLAUDE_CODE_ENTRYPOINT=cli TERM=dumb \
  "$CL" "${CTL_ARGV[@]}" <> "$HV_ROOT/stdin-ctl" > "$OUT/B-control.out" 2>&1) &
PID_CTL=$!
record_pid "$PID_CTL"
wait_for "[[ -f '$BEATS/$PID_OC.json' && -f '$BEATS/$PID_CTL.json' ]]" "$WAIT" || setup_fail "a live claude wrote no heartbeat file"
argv_of "$PID_OC" | grep -qF -- "--session-id=$SID_B_OC" || setup_fail "pid $PID_OC is not the OpenCode-argv claude: $(argv_of "$PID_OC")"
argv_of "$PID_CTL" | grep -qF -- "--session-id=$SID_B_CTL" || setup_fail "pid $PID_CTL is not the control claude: $(argv_of "$PID_CTL")"
BEAT_OC=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["sessionId"], d["entrypoint"])' "$BEATS/$PID_OC.json")
BEAT_CTL=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["sessionId"], d["entrypoint"])' "$BEATS/$PID_CTL.json")
say "B: heartbeats: opencode pid $PID_OC: $BEAT_OC; control pid $PID_CTL: $BEAT_CTL"
# A stream-json `claude` records its entrypoint as sdk-cli, whatever CLAUDE_CODE_ENTRYPOINT=cli says.
[[ "$BEAT_OC" == "$SID_B_OC opencode" && "$BEAT_CTL" == "$SID_B_CTL "* && "$BEAT_CTL" != *opencode ]] \
  || setup_fail "the heartbeats do not carry the session ids and entrypoints expected"

n=0
until sweep; [[ "$(row_of "$SID_B_CTL")" == live ]] || (( n >= 20 )); do n=$((n + 1)); sleep 1; done
sweep
{ ps -ww -A -o pid=,ppid=,command= | awk -v a="$PID_OC" -v b="$PID_CTL" '$1==a || $1==b'; } > "$OUT/B-processes.txt"
if [[ "$(row_of "$SID_B_CTL")" == live ]]; then
  pass "B1 process scan: the live control claude (pid $PID_CTL, CLAUDE_CODE_ENTRYPOINT=cli) is a live claude session"
else
  fail "B1 process scan: the live control claude (pid $PID_CTL, CLAUDE_CODE_ENTRYPOINT=cli) is not a live claude session ($(row_of "$SID_B_CTL"))"
fi
STATE_B_OC=$(row_of "$SID_B_OC")
if [[ "$STATE_B_OC" == none ]]; then
  pass "B2 process scan: the live OpenCode-argv claude (pid $PID_OC, CLAUDE_CODE_ENTRYPOINT=opencode) is no claude session"
else
  fail "B2 process scan: the live OpenCode-argv claude (pid $PID_OC, CLAUDE_CODE_ENTRYPOINT=opencode) is a claude session ($STATE_B_OC)"
fi
if (( UNATTRIBUTED == BASE )); then
  pass "B3 process scan: $UNATTRIBUTED live claude process(es) hage cannot name, the baseline $BASE (none added by either process)"
else
  fail "B3 process scan: $UNATTRIBUTED live claude process(es) hage cannot name, the baseline was $BASE"
fi

for p in "$PID_OC" "$PID_CTL"; do
  kill -TERM "$p" 2>/dev/null
  wait_for "! alive $p" 10 && say "B: pid $p ended" || fail "B: pid $p is still alive after TERM"
done
wait 2>/dev/null

if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1

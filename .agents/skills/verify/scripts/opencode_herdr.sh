#!/usr/bin/env bash
# The #1021 done check: hage starts a new OpenCode session in a Herdr pane, with a real OpenCode, a
# scripted local model and a private Herdr server of the instance. See ../features/opencode.md.
#
# usage: opencode_herdr.sh [--opencode PATH]
#   PATH (or $OPENCODE_BIN) is the opencode binary; default: `opencode` on PATH, else
#   ~/.opencode/bin/opencode. Needs `herdr` on PATH. Run it from a hage worktree; it starts its own
#   `vh up` and ends with `vh down`. HV_OC_WAIT (s, default 60) is the wait for each condition.
#   Exit 0 only on "DONE CHECK: PASS"; 1 on a failed check; 2 when the walk could not be set up, or
#   when a process of the instance is left over at the end.
#
# The Herdr server is a named session (`herdr --session hv1021-<pid> server`) started under `env -i`
# with the instance HOME and XDG folders, so its socket is under the instance HOME, the daemon and
# hage web reach it through `vh up --env HERDR_SESSION=<name>`, and each pane's OpenCode uses the
# instance's store. The user's Herdr session and socket are never used. The scratch OpenCode service
# port is set first, so a default-mode pane never joins or replaces the user's service. The script
# stops only the pids it recorded (with the descendants it saw), and reports any other process of
# the instance as left over.
set -uo pipefail

usage() { sed -n '5,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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
HERDR=$(command -v herdr) || { echo "SETUP: no herdr on PATH" >&2; exit 2; }
WAIT="${HV_OC_WAIT:-60}"

HERE=$(cd "$(dirname "$0")" && pwd -P)
cd "$HERE" || exit 2
VH="$HERE/vh"
FAKEMODEL="$HERE/opencode_fakemodel.py"

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

HS="hv1021-$$"
up_out=$("$VH" up --env "HERDR_SESSION=$HS") || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode-herdr"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

OCH="$HV_ROOT/home"
WORK="$HV_ROOT/work/oc-pane"
DB="$OCH/.local/share/opencode/opencode.db"
OCBIN="$HV_ROOT/ocbin"
SOCK="$OCH/.config/herdr/sessions/$HS/herdr.sock"
# Herdr also finds its socket under XDG_CONFIG_HOME: D2 names the socket, so only the plugin warns.
D2_LINES=("XDG_CONFIG_HOME=$HV_ROOT/other-config" "HERDR_SOCKET_PATH=$SOCK")
mkdir -p "$OCH/.config/opencode" "$OCH/.local/share" "$OCH/.local/state" "$OCH/.cache" "$WORK" \
  "$OCBIN" "$HV_ROOT/other-config"
# The pane's zsh reads these, not the user's.
touch "$OCH/.zshenv" "$OCH/.zshrc"
BASE_PATH="$OCBIN:/usr/bin:/bin:/usr/sbin:/sbin"
XDG=(HOME="$OCH" XDG_CONFIG_HOME="$OCH/.config" XDG_DATA_HOME="$OCH/.local/share"
  XDG_STATE_HOME="$OCH/.local/state" XDG_CACHE_HOME="$OCH/.cache")
OC_ENV=(env -i PATH="$BASE_PATH" "${XDG[@]}" OPENCODE_DISABLE_AUTOUPDATE=1 TMPDIR="$HV_ROOT/tmp"
  LANG=en_US.UTF-8 TERM=dumb)
# The server's environment is every pane's environment.
SRV_ENV=(env -i PATH="$(dirname "$HERDR"):$BASE_PATH" "${XDG[@]}" OPENCODE_DISABLE_AUTOUPDATE=1
  TMPDIR="$HV_ROOT/tmp" LANG=en_US.UTF-8 SHELL=/bin/zsh TERM=xterm-256color)
HR_ENV=("${SRV_ENV[@]}" HERDR_SESSION="$HS")
FAKEMODEL_PID="" HERDR_PID="" SERVICE_SET="" SERVICE_PID=""
FAILS=0 LEFT_OVER=0

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
oc() { local t="$1"; shift; (cd "$WORK" && "${OC_ENV[@]}" timeout "$t" "$OC" "$@"); }
hr() { local t="$1"; shift; "${HR_ENV[@]}" timeout "$t" "$HERDR" "$@"; }
alive() { kill -0 "$1" 2>/dev/null; }
argv_of() { ps -ww -o command= -p "$1" 2>/dev/null; }
env_of() { ps eww -ww -o command= -p "$1" 2>/dev/null; }
children() { ps -A -o pid=,ppid= | awk -v p="$1" '$2 == p {print $1}'; }
descendants() { local c; for c in $(children "$1"); do descendants "$c"; echo "$c"; done; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; FAILS=$((FAILS + 1)); }
verdict() { local id="$1" ok="$2"; shift 2; if [[ "$ok" == 1 ]]; then pass "$id $*"; else fail "$id $*"; fi; }

wait_for() {
  local cond="$1" limit="$2" end=$((SECONDS + $2))
  while ! eval "$cond"; do
    (( SECONDS >= end )) && { say "timeout after ${limit}s: $cond"; return 1; }
    sleep 0.5
  done
}

# The mtimes of the user's OpenCode service registration and Herdr sessions folder (stat only).
user_mtimes() {
  local f
  for f in "$HOME/.local/state/opencode/service.json" "$HOME/.config/herdr/sessions" "$HOME/.config/opencode"; do
    printf '%s=%s ' "${f/#$HOME/~}" "$(stat -f %m "$f" 2>/dev/null || echo none)"
  done
}

started() { ps -ww -o lstart= -p "$1" 2>/dev/null; }
RECORDED=()
# Start times are kept so a reused pid is never signalled.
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
# Processes with the instance's OpenCode data home. `ps eww` hides the environment of Apple
# binaries (the pane's zsh), so those are covered by the herdr server's recorded tree.
instance_processes() {
  ps eww -ww -A -o pid=,command= | grep -F "XDG_DATA_HOME=$OCH/.local/share " | grep -v grep | awk '{print $1}'
}

drop_d2_line() {
  local f="$HV_ROOT/extra.env"
  [[ -f "$f" ]] || return 0
  grep -vxF -e "${D2_LINES[0]}" -e "${D2_LINES[1]}" "$f" > "$f.new"; mv "$f.new" "$f"
}

# JSON field by a dotted path from a file ("" when absent); `result.` is the rpc envelope.
jget() {
  python3 - "$1" "$2" <<'PY'
import json, sys
try:
    v = json.load(open(sys.argv[1]))
except Exception:
    print(""); sys.exit()
for k in sys.argv[2].split("."):
    if isinstance(v, dict) and k in v:
        v = v[k]
    elif isinstance(v, list) and k.isdigit() and int(k) < len(v):
        v = v[int(k)]
    else:
        print(""); sys.exit()
print(json.dumps(v) if isinstance(v, (dict, list, bool)) or v is None else v)
PY
}

# The value of the first `agent_session` in a JSON file (herdr pane get).
pane_session() {
  python3 - "$1" <<'PY'
import json, sys
def walk(v):
    if isinstance(v, dict):
        s = v.get("agent_session")
        if isinstance(s, dict) and s.get("value"):
            return s["value"]
        for x in v.values():
            r = walk(x)
            if r: return r
    if isinstance(v, list):
        for x in v:
            r = walk(x)
            if r: return r
    return ""
try:
    print(walk(json.load(open(sys.argv[1]))))
except Exception:
    print("")
PY
}

# The session.list row of hage session $2 from file $1, as `agentSessionId runsIn mode`.
hage_row() {
  python3 - "$1" "$2" <<'PY'
import json, sys
try:
    rows = json.load(open(sys.argv[1]))["result"]["sessions"]
except Exception:
    rows = []
r = next((r for r in rows if r.get("sessionId") == sys.argv[2]), None)
print("(no row)" if r is None else f"{r.get('agentSessionId')} {r.get('runsIn')} {r.get('mode')}")
PY
}

has_row() { [[ -n "$(sqlite3 -readonly "$DB" "select id from session_v2 where id = '$1'" 2>/dev/null)" ]]; }
store_ids() { sqlite3 -readonly "$DB" "select id from session_v2 order by id" 2>/dev/null || true; }
row_count() { python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["result"]["sessions"]))' "$1" 2>/dev/null || echo "?"; }
pane_count() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(len(d.get("panes", d) if isinstance(d, dict) else d))' "$1" 2>/dev/null || echo "?"; }

# The pid of the pane TUI for OpenCode session $1: a process whose argv names `-s <id>` and whose
# HOME is the instance's.
tui_pid() {
  local p
  for p in $(ps -A -o pid=,command= | awk -v id="$1" 'index($0, "-s " id) && $2 ~ /opencode$/ {print $1}'); do
    env_of "$p" | grep -qF "HOME=$OCH " && { echo "$p"; return; }
  done
}

# The block of one doctor row: the row line and its indented check lines.
doctor_block() {
  python3 - "$1" "$2" <<'PY'
import sys
lines, words, out = open(sys.argv[1]).read().splitlines(), sys.argv[2], []
for i, line in enumerate(lines):
    if words in line and not line.startswith("        "):
        out.append(line)
        for nxt in lines[i + 1:]:
            if not nxt.startswith("        "):
                break
            out.append(nxt)
        break
print("\n".join(out) or "(no row)")
PY
}

cleanup() {
  local rc=$? p
  trap - EXIT
  say "cleanup"
  drop_d2_line
  if [[ -n "$HERDR_PID" ]]; then
    hr 10 agent list > "$OUT/herdr-agents-end.json" 2>&1
    record_tree "$HERDR_PID"
    hr 20 server stop > "$OUT/herdr-server-stop.txt" 2>&1
    wait_for "! alive $HERDR_PID" 15 || say "the herdr server $HERDR_PID did not stop; TERM by recorded pid"
  fi
  if [[ -n "$SERVICE_SET" ]]; then
    [[ -z "$SERVICE_PID" ]] && SERVICE_PID=$(lsof -t "$DB" 2>/dev/null | while read -r p; do argv_of "$p" | grep -q 'serve --service' && echo "$p"; done | head -1)
    [[ -n "$SERVICE_PID" ]] && record_tree "$SERVICE_PID"
    oc 30 service stop > "$OUT/service-stop.txt" 2>&1
    [[ -n "$SERVICE_PID" ]] && { wait_for "! alive $SERVICE_PID" 10 || say "the service $SERVICE_PID did not stop"; }
  fi
  stop_recorded TERM
  sleep 1
  stop_recorded KILL
  for p in $(instance_processes); do
    [[ "$p" == "$DAEMON_PID" || "$p" == "$WEB_PID" || "$p" == "$$" ]] && continue
    say "left over, not signalled: $(ps -ww -o pid=,ppid=,command= -p "$p")"
    LEFT_OVER=1
  done
  [[ -S "$SOCK" ]] && alive "$(lsof -t "$SOCK" 2>/dev/null | head -1)" 2>/dev/null && { say "left over: a process holds $SOCK"; LEFT_OVER=1; }
  cp "$OCH/.config/opencode/opencode.json" "$OUT/" 2>/dev/null
  grep -iv 'password' "$OCH/.local/share/opencode/log/opencode.log" > "$OUT/opencode.log" 2>/dev/null
  cp "$HV_ROOT/herdr-server.out" "$HV_ROOT/oc-fakemodel.jsonl" "$HV_ROOT/oc-fakemodel.out" "$OUT/" 2>/dev/null
  say "user files at end: $(user_mtimes)"
  "$VH" down
  (( LEFT_OVER )) && { say "SETUP FAIL: a process of this instance is left over; stop it by hand"; rc=2; }
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

say "opencode: $OC ($("$OC" --version 2>&1)); herdr: $HERDR ($("$HERDR" --version 2>&1)); tested with v2.6.6 and 0.9.3"
say "instance: $HV_ROOT; Herdr session: $HS; evidence: $EVIDENCE"
say "user files at start: $(user_mtimes)"
"$VH" doctor > "$OUT/vh-doctor.txt" 2>&1 || setup_fail "vh doctor; see $OUT/vh-doctor.txt"
ln -s "$OC" "$OCBIN/opencode"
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

# The scratch service port, before any default-mode TUI runs.
SERVICE_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
[[ "$SERVICE_PORT" != 49374 ]] || setup_fail "the free port is OpenCode's default port"
SERVICE_SET=1
oc 30 service set port "$SERVICE_PORT" > "$OUT/service-set.txt" 2>&1 || setup_fail "service set port; see $OUT/service-set.txt"
[[ "$(oc 30 service get port 2>/dev/null | tr -d '[:space:]')" == "$SERVICE_PORT" ]] || setup_fail "service get port is not $SERVICE_PORT"
say "scratch service port: $SERVICE_PORT"

# The private Herdr server, under the instance HOME.
(cd "$WORK" && exec "${SRV_ENV[@]}" "$HERDR" --session "$HS" server) > "$HV_ROOT/herdr-server.out" 2>&1 < /dev/null &
HERDR_PID=$!
wait_for "[[ -S '$SOCK' ]]" 20 || setup_fail "the herdr server made no socket at $SOCK"
holder=$(lsof -t "$SOCK" 2>/dev/null | head -1)
[[ -n "$holder" && "$holder" != "$HERDR_PID" ]] && { say "socket holder $holder is not $HERDR_PID; using it"; HERDR_PID=$holder; }
record_tree "$HERDR_PID"
hr 10 status > "$OUT/herdr-status.txt" 2>&1
grep -qF "$SOCK" "$OUT/herdr-status.txt" || setup_fail "herdr status does not name $SOCK"
say "herdr server: $(ps -ww -o pid=,command= -p "$HERDR_PID")"

# --- D1, D2: the doctor row ---------------------------------------------------------------------
ROW="Focus in Herdr finds an OpenCode pane after hage web restarts, or one hage did not open"
"$VH" hage doctor > "$OUT/D1-doctor-before.txt" 2>&1
B=$(doctor_block "$OUT/D1-doctor-before.txt" "$ROW")
ok=0
[[ "$B" == *"warn  $ROW"* && "$B" == *"herdr-opencode-integration: missing"* && "$B" == *"herdr integration install opencode"* ]] && ok=1
verdict D1a "$ok" "before the install: $(echo "$B" | tr -s ' ' | paste -sd '|' -)"

"${SRV_ENV[@]}" timeout 30 "$HERDR" integration install opencode > "$OUT/integration-install.txt" 2>&1 \
  || setup_fail "herdr integration install opencode; see $OUT/integration-install.txt"
"${SRV_ENV[@]}" timeout 10 "$HERDR" integration status > "$OUT/integration-status.txt" 2>&1
say "integration: $(grep '^opencode:' "$OUT/integration-status.txt")"
"$VH" hage doctor > "$OUT/D1-doctor-after.txt" 2>&1
B=$(doctor_block "$OUT/D1-doctor-after.txt" "$ROW")
ok=0
[[ "$B" == "  ok    $ROW"* && "$B" != *"herdr-opencode-integration"* ]] && ok=1
verdict D1b "$ok" "after the install: $(echo "$B" | tr -s ' ' | paste -sd '|' -)"

# hage doctor is checked in the CLI process, so the CLI's environment is the one it reads.
printf '%s\n' "${D2_LINES[@]}" >> "$HV_ROOT/extra.env"
"$VH" hage doctor > "$OUT/D2-doctor-xdg.txt" 2>&1
drop_d2_line
B=$(doctor_block "$OUT/D2-doctor-xdg.txt" "$ROW")
ok=0
[[ "$B" == *"warn  $ROW"* && "$B" == *"herdr-opencode-integration: unknown (warn: XDG_CONFIG_HOME is $HV_ROOT/other-config"* \
  && "$B" != *"        herdr: "* ]] && ok=1
verdict D2 "$ok" "XDG_CONFIG_HOME elsewhere: $(echo "$B" | tr -s ' ' | paste -sd '|' -)"

# --- P1: what the page is offered -------------------------------------------------------------
"$VH" rpc agent.list '{}' > "$OUT/P1-agent-list.json" 2>&1
P1=$(python3 - "$OUT/P1-agent-list.json" <<'PY'
import json, sys
a = next((a for a in json.load(open(sys.argv[1]))["result"]["agents"] if a["agent"] == "opencode"), {})
print(a.get("pane"), a.get("moveToHerdr"), a.get("paneReason"))
PY
)
ok=0; [[ "$P1" == "True False"* ]] && ok=1
verdict P1 "$ok" "agent.list opencode: pane moveToHerdr paneReason = $P1"

# --- P2, P3: a new session in a pane ----------------------------------------------------------
# Runs one session.new through hage web, then checks the pane, the process, the model, the store,
# Herdr and the hage row. $1: check id; $2: mode ("" for none); $3: the prompt; $4: want --auto.
pane_walk() {
  local id="$1" mode="$2" prompt="$3" auto="$4" params before
  before=$(store_ids)
  params=$(python3 -c 'import json,sys; p={"agent":"opencode","runsIn":"pane","cwd":sys.argv[1],"prompt":sys.argv[2]}
if sys.argv[3]: p["mode"]=sys.argv[3]
print(json.dumps(p))' "$WORK" "$prompt" "$mode")
  say "$id: session.new $params"
  "$VH" rpc session.new "$params" > "$OUT/$id-new.json" 2>&1
  local sid oid pane argv env want_mode ok
  sid=$(jget "$OUT/$id-new.json" result.sessionId)
  oid=$(jget "$OUT/$id-new.json" result.agentSessionId)
  pane=$(jget "$OUT/$id-new.json" result.paneId)
  argv=$(jget "$OUT/$id-new.json" result.pane.argv)
  env=$(jget "$OUT/$id-new.json" result.pane.env)
  want_mode=default; [[ "$auto" == 1 ]] && want_mode=auto
  local want_argv="[\"opencode\", \"-s\", \"$oid\"]"
  [[ "$auto" == 1 ]] && want_argv="[\"opencode\", \"--auto\", \"-s\", \"$oid\"]"
  ok=0
  [[ -n "$sid" && "$oid" =~ ^ses_[0-9a-f]{12}[0-9A-Za-z]{14}$ && "$argv" == "$want_argv" && -z "$env" \
    && "$(jget "$OUT/$id-new.json" result.pane.prompt)" == "$prompt" \
    && "$(jget "$OUT/$id-new.json" result.mode)" == "$want_mode" && -n "$pane" ]] && ok=1
  verdict "${id}a" "$ok" "reply: session $sid, agentSessionId $oid, pane $pane, argv $argv, pane.env '${env}', mode $(jget "$OUT/$id-new.json" result.mode), prompt kept for the bridge"
  [[ -n "$oid" && -n "$pane" ]] || { fail "${id}: no session or pane to follow; see $OUT/$id-new.json"; return; }

  local pid=""
  wait_for 'pid=$(tui_pid "$oid"); [[ -n "$pid" ]]' "$WAIT"
  if [[ -n "$pid" ]]; then
    record_tree "$pid"
    local cmd words
    cmd=$(argv_of "$pid")
    words=$(echo "$cmd" | awk '{$1=""; print substr($0, 2)}')
    local want_words="-s $oid"; [[ "$auto" == 1 ]] && want_words="--auto -s $oid"
    ok=0; [[ "$words" == "$want_words" ]] && ok=1
    verdict "${id}b" "$ok" "pane process $pid argv: $cmd (no -p$([[ $auto == 1 ]] || echo ', no --auto'))"
    # Variable names only: an environment value is never written or printed.
    env_of "$pid" | tr ' ' '\n' | grep -E '^(HAGE_|HERDR_|XDG_DATA_HOME=|HOME=)' | sed 's/=.*//' > "$OUT/$id-tui-env.txt"
    local hits ctl
    hits=$(env_of "$pid" | tr ' ' '\n' | grep -cE '^(HAGE_STARTED|HAGE_SESSION_ID|HAGE_HOME)=')
    ctl=$(env_of "$pid" | tr ' ' '\n' | grep -c '^HERDR_PANE_ID=')
    ok=0; [[ "$hits" == 0 && "$ctl" -ge 1 ]] && ok=1
    verdict "E1-$id" "$ok" "pane process $pid environment: $hits of HAGE_STARTED, HAGE_SESSION_ID, HAGE_HOME; control HERDR_PANE_ID seen $ctl time(s) (ps eww shows this process's environment)"
  else
    fail "${id}b no process with argv '-s $oid' and the instance HOME in ${WAIT}s"
    fail "E1-$id no pane process to read"
  fi

  ok=0
  wait_for 'grep -qF "$prompt" "$HV_ROOT/oc-fakemodel.jsonl" 2>/dev/null' "$WAIT" && ok=1
  verdict "${id}c" "$ok" "the scripted model got the typed prompt '$prompt' ($(grep -cF "$prompt" "$HV_ROOT/oc-fakemodel.jsonl" 2>/dev/null) request(s))"

  ok=0
  wait_for 'has_row "$oid"' "$WAIT"
  local added
  added=$(comm -13 <(echo "$before" | sed '/^$/d') <(store_ids) | paste -sd ' ' -)
  [[ "$added" == "$oid" ]] && ok=1
  sqlite3 -readonly -header "$DB" "select id, parent_id, directory, time_created from session_v2 where id = '$oid'" > "$OUT/$id-store-row.txt" 2>&1
  verdict "${id}d" "$ok" "instance store: new session_v2 rows [$added], chosen id $oid"

  ok=0
  local seen=""
  wait_for 'hr 10 pane get "$pane" > "$OUT/$id-pane-get.json" 2>&1; seen=$(pane_session "$OUT/$id-pane-get.json"); [[ "$seen" == "$oid" ]]' "$WAIT" && ok=1
  verdict "${id}e" "$ok" "herdr pane get $pane: agent_session.value = '$seen'"

  ok=0
  local row=""
  wait_for '"$VH" rpc session.list "{\"tempCwd\":\"show\"}" > "$OUT/$id-session-list.json" 2>&1; row=$(hage_row "$OUT/$id-session-list.json" "$sid"); [[ "$row" == "$oid pane $want_mode" ]]' "$WAIT" && ok=1
  verdict "${id}f" "$ok" "hage row $sid: agentSessionId runsIn mode = $row"
  hr 10 pane read "$pane" > "$OUT/$id-pane-screen.txt" 2>&1
  [[ -z "$SERVICE_PID" ]] && SERVICE_PID=$(lsof -t "$DB" 2>/dev/null | while read -r p; do argv_of "$p" | grep -q 'serve --service' && echo "$p"; done | head -1)
  [[ -n "$SERVICE_PID" ]] && record_tree "$SERVICE_PID"
}

pane_walk P2 "" "hv1021 pane default prompt" 0
pane_walk P3 auto "hv1021 pane auto prompt" 1
if [[ -n "$SERVICE_PID" ]]; then
  say "service: $(ps -ww -o pid=,ppid=,command= -p "$SERVICE_PID")"
  grep -q -- "--port $SERVICE_PORT\|$SERVICE_PORT" <(lsof -nP -a -p "$SERVICE_PID" -iTCP -sTCP:LISTEN 2>/dev/null) \
    && say "service listens on the scratch port $SERVICE_PORT" || say "service: no listen on $SERVICE_PORT seen"
  hits=$(env_of "$SERVICE_PID" | tr ' ' '\n' | grep -cE '^(HAGE_STARTED|HAGE_SESSION_ID|HAGE_HOME)=')
  ok=0; [[ "$hits" == 0 ]] && ok=1
  verdict E1-service "$ok" "shared service $SERVICE_PID environment: $hits of HAGE_STARTED, HAGE_SESSION_ID, HAGE_HOME"
else
  fail "E1-service no serve --service process holds $DB"
fi

# --- P4: refused before any pane opens ---------------------------------------------------------
refused() {
  local id="$1" params="$2" words="$3" rows0 rows1 panes0 panes1 ids0 ids1 ok=0
  "$VH" rpc session.list '{"tempCwd":"show"}' > "$OUT/$id-list-before.json" 2>&1
  hr 10 pane list > "$OUT/$id-panes-before.json" 2>&1
  ids0=$(store_ids)
  "$VH" rpc session.new "$params" > "$OUT/$id-new.json" 2>&1
  sleep 2
  "$VH" rpc session.list '{"tempCwd":"show"}' > "$OUT/$id-list-after.json" 2>&1
  hr 10 pane list > "$OUT/$id-panes-after.json" 2>&1
  ids1=$(store_ids)
  rows0=$(row_count "$OUT/$id-list-before.json"); rows1=$(row_count "$OUT/$id-list-after.json")
  panes0=$(pane_count "$OUT/$id-panes-before.json"); panes1=$(pane_count "$OUT/$id-panes-after.json")
  grep -qF "$words" "$OUT/$id-new.json" && [[ -z "$(jget "$OUT/$id-new.json" result.sessionId)" \
    && "$rows0" == "$rows1" && "$rows0" != "?" && "$panes0" == "$panes1" && "$panes0" != "?" && "$ids0" == "$ids1" ]] && ok=1
  verdict "$id" "$ok" "refused: $(tr -d '\n' < "$OUT/$id-new.json" | cut -c1-200); hage rows $rows0 -> $rows1; herdr panes $panes0 -> $panes1; store rows unchanged: $([[ "$ids0" == "$ids1" ]] && echo yes || echo no)"
}
refused P4a "{\"agent\":\"opencode\",\"runsIn\":\"pane\",\"cwd\":\"$WORK\",\"mode\":\"plan\",\"prompt\":\"hv1021 plan\"}" "no plan mode"
refused P4b "{\"agent\":\"opencode\",\"runsIn\":\"pane\",\"cwd\":\"$WORK\",\"config\":{\"model\":\"hvfake/scripted\"},\"prompt\":\"hv1021 model\"}" "takes no model or effort"

hr 10 agent list > "$OUT/herdr-agents.json" 2>&1
if (( FAILS == 0 )); then
  echo "DONE CHECK: PASS"
  exit 0
fi
echo "DONE CHECK: FAIL ($FAILS)"
exit 1

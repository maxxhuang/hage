#!/usr/bin/env bash
# The #1067 done check: an OpenCode session keeps one lastActivityAt across sweeps and reads.
# See ../features/opencode.md, "One activity value (#1067)".
#
# usage: opencode_activity.sh
#   Run it from a hage worktree; it starts its own `vh up` and ends with `vh down`. No opencode
#   binary and no model: it writes a synthetic store. Exit 0 only on "DONE CHECK: PASS"; 1 when a
#   step reads another lastActivityAt; 2 when the walk could not be set up or made no read.
#
# The store is the one the instance daemon reads ($HOME/.local/share/opencode/opencode.db, no
# XDG_DATA_HOME). It holds one top-level session in a turn: a user message at T, an assistant
# message at T+1000, a `running` tool part at T+2000, no idle message, time_busy set, time_idle null
# and time_updated = T. The listing activity is then (T+1000)/1000 s. A read takes a non-peek
# `session.read`: hage web makes none (its Conversation view watches), and `vh hage read` refuses
# this row (its origin is not `created`). The script tries both and says which read ran.
set -uo pipefail

[[ $# -eq 0 ]] || { sed -n '5,8p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

HERE=$(cd "$(dirname "$0")" && pwd -P)
REPO=$(cd "$HERE/../../../.." && pwd -P)
VH="$HERE/vh"
SCHEMA="$REPO/app/tests/fixtures/opencode/home/.local/share/opencode/opencode.sql"
MARKER=$(sed -n 's/^TESTED_MARKER = "\(.*\)"$/\1/p' "$REPO/app/src/hage/extensions/opencode/store.py")
[[ -f "$SCHEMA" && -n "$MARKER" ]] || { echo "SETUP: no fixture schema or TESTED_MARKER" >&2; exit 2; }

avail_kb=$(df -k "$HOME" | awk 'NR==2 {print $4}')
(( avail_kb >= 2 * 1024 * 1024 )) || { echo "SETUP: less than 2 GiB free under $HOME" >&2; exit 2; }

up_out=$(timeout 600 "$VH" up) || { echo "SETUP: vh up failed" >&2; exit 2; }
eval "$up_out"
# shellcheck disable=SC1091
source "$HV_ROOT/instance.env"
OUT="$EVIDENCE/opencode-activity"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/journey.txt") 2>&1

DB="$HV_ROOT/home/.local/share/opencode/opencode.db"
SID="ses_hv1067$(LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 20)"
# A folder outside the temp folders, so the row is not hidden as a temp-cwd session.
CWD="/work/hv1067"
T=$(( $(date +%s) * 1000 - 180000 ))
WANT_MS=$(( T + 1000 ))
FAILS=0 READS=0 HAGE_SID=""

say() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
setup_fail() { say "SETUP FAIL: $*"; exit 2; }
# shellcheck disable=SC2329  # run by the EXIT trap
cleanup() {
  local rc=$?
  trap - EXIT
  say "cleanup"
  cp "$DB" "$OUT/opencode.db" 2>/dev/null
  timeout 120 "$VH" down
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# build: the schema, the migration marker, a project and the session in its turn.
# complete: the tool part ends in place (time_updated T+60000); no new message, no session write.
store() {
  python3 -I - "$1" "$DB" "$SCHEMA" "$MARKER" "$SID" "$T" "$CWD" <<'PY'
import json, sqlite3, sys
mode, db, schema, marker, sid, t, cwd = sys.argv[1:]
t = int(t)
con = sqlite3.connect(db, isolation_level=None)
call = {"id": "toolu_hv1067", "name": "shell"}
if mode == "build":
    con.executescript(open(schema).read().split("INSERT INTO migration")[0])
    con.execute("insert into migration values (?, ?)", (marker, t))
    con.execute("insert into project (id, worktree, time_created, time_updated, sandboxes)"
                " values ('0000000000000000000000000000000000001067', ?, ?, ?, '[]')", (cwd, t, t))
    con.execute("insert into session_v2 (id, project_id, parent_id, slug, directory, title, version,"
                " time_created, time_updated, time_busy, time_idle)"
                " values (?, '0000000000000000000000000000000000001067', null, 'hv1067', ?,"
                " 'hv1067 activity', '2.6.6', ?, ?, ?, null)", (sid, cwd, t, t, t))
    for n, (kind, data, at) in enumerate([
        ("user", {"text": "RUN:sleep 600", "files": []}, t),
        ("assistant", {"content": []}, t + 1000),
    ]):
        con.execute("insert into session_message values (?, ?, ?, ?, ?, ?, ?)",
                    (f"{sid}-m{n}", sid, kind, n + 1, at, at, json.dumps({"time": {"created": at}, **data})))
    data = {**call, "executed": False,
            "state": {"status": "running", "input": {"command": "sleep 600"}, "metadata": {}}}
    con.execute("insert into session_part values (?, ?, 0, 'tool', ?, ?, ?, ?)",
                (f"{sid}-m1", sid, call["id"], t + 2000, t + 2000, json.dumps({"type": "tool", **data})))
else:
    data = {**call, "executed": True,
            "state": {"status": "completed", "input": {"command": "sleep 600"},
                      "content": [{"type": "text", "text": "done"}],
                      "time": {"created": t + 2000, "completed": t + 60000}}}
    con.execute("update session_part set data = ?, time_updated = ? where message_id = ? and ordinal = 0",
                (json.dumps({"type": "tool", **data}), t + 60000, f"{sid}-m1"))
print(json.dumps({
    "session": con.execute("select time_updated, time_busy, time_idle from session_v2 where id = ?", (sid,)).fetchone(),
    "messages": con.execute("select type, time_created, time_updated from session_message where session_id = ? order by seq", (sid,)).fetchall(),
    "parts": con.execute("select type, time_updated, json_extract(data, '$.state.status') from session_part where session_id = ?", (sid,)).fetchall(),
}))
PY
}

# The row of SID in `hage ls --all --json`: "<hage id> <lastActivityAt> <lastActivityAt in ms>".
row_of() {
  timeout 60 "$VH" hage ls --all --json > "$OUT/$1-ls.json" 2>&1
  python3 -I - "$OUT/$1-ls.json" "$SID" <<'PY'
import json, sys
try:
    rows = json.load(open(sys.argv[1]))["sessions"]
except (ValueError, KeyError):
    rows = []
row = next((r for r in rows if r.get("agentSessionId") == sys.argv[2]), None)
if row is None:
    print("- (no row) -")
else:
    at = row.get("lastActivityAt")
    print(row["sessionId"], at, round(at * 1000) if at is not None else "-")
PY
}

judge() {
  local step="$1" what="$2" fields
  read -r -a fields <<< "$(row_of "$step")"
  [[ -z "$HAGE_SID" && "${fields[0]}" == s_* ]] && HAGE_SID="${fields[0]}"
  if [[ "${fields[2]}" == "$WANT_MS" ]]; then
    echo "PASS $step $what: lastActivityAt ${fields[1]} (expected $((WANT_MS / 1000)).$(printf %03d $((WANT_MS % 1000))))"
  else
    echo "FAIL $step $what: lastActivityAt ${fields[1]} (expected $((WANT_MS / 1000)).$(printf %03d $((WANT_MS % 1000))))"
    FAILS=$((FAILS + 1))
  fi
}

sweep() { timeout 120 "$VH" hage discover > "$OUT/$1-discover.txt" 2>&1; say "$1 discover: $(paste -sd ';' - < "$OUT/$1-discover.txt")"; }

# A read of the session: the page's Conversation view, then the CLI's non-peek `hage read`.
open_and_read() {
  local step="$1" rc try
  # Chrome can miss page_steps' 20 s start limit on a loaded machine: one more try.
  for try in 1 2; do
    timeout 180 node "$HERE/page_steps.mjs" "$PORT" "$HV_ROOT/chrome-$step" "$OUT" "$step-page" \
      "nav:/" "press:#root g.leafg[data-key=\"$HAGE_SID\"] rect.plate" "shot:picked" \
      "click:button|Conversation" "wait:8000" "shot:conversation" \
      "read:conversation:(document.body.innerText.match(/hage does not drive[^\n]*/) || [null])[0]" \
      > "$OUT/$step-page.txt" 2>&1
    rc=$?
    grep -q 'no devtools url' "$OUT/$step-page.txt" || break
    say "$step page: Chrome did not start (try $try)"
  done
  say "$step page (exit $rc): $(paste -sd ';' - < "$OUT/$step-page.txt")"
  timeout 60 "$VH" hage read "$HAGE_SID" > "$OUT/$step-read.txt" 2>&1
  rc=$?
  if (( rc == 0 )); then
    READS=$((READS + 1))
    say "$step hage read ran (exit 0): $(wc -l < "$OUT/$step-read.txt" | tr -d ' ') lines"
  else
    say "$step hage read did not run (exit $rc): $(paste -sd ';' - < "$OUT/$step-read.txt")"
  fi
}

say "instance: $HV_ROOT; evidence: $EVIDENCE"
timeout 60 "$VH" doctor > "$OUT/vh-doctor.txt" 2>&1 || setup_fail "vh doctor; see $OUT/vh-doctor.txt"
mkdir -p "$(dirname "$DB")"
built=$(store build) || setup_fail "the store: $built"
say "store built: $built"
say "session $SID; T=$T; expected lastActivityAt $WANT_MS ms (the assistant message)"

sweep S1
judge S1 "after a sweep"
[[ -n "$HAGE_SID" ]] || setup_fail "no row for $SID after a sweep; see $OUT/S1-ls.json"

open_and_read S2
judge S2 "after a read with the tool part running"

built=$(store complete) || setup_fail "the store: $built"
say "store after the tool ends: $built"
open_and_read S3
judge S3 "after the tool part ends in place and a read"

sweep S4
judge S4 "after a sweep"
sweep S5
judge S5 "after a second sweep"

# The daemon log names each read it served, if it logs them.
grep -n -e "session.read" -e "$HAGE_SID" "$HV_ROOT/h/daemon.log" > "$OUT/daemon-log-lines.txt" 2>/dev/null
say "daemon log lines that name session.read or $HAGE_SID: $(wc -l < "$OUT/daemon-log-lines.txt" | tr -d ' ')"

if (( FAILS > 0 )); then
  echo "DONE CHECK: FAIL ($FAILS)"
  exit 1
fi
if (( READS == 0 )); then
  echo "DONE CHECK: NO VERDICT: no non-peek read of the session ran, so the read path was not tested"
  exit 2
fi
echo "DONE CHECK: PASS"
exit 0

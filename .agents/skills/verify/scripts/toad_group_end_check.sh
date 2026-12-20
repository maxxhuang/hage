#!/bin/bash
# Usage: HV_ROOT=<instance from vh up> toad_group_end_check.sh <session id> <view|webstop|sweep>
# Opens the session's Conversation view, then makes a server's group outlive its leader: the
# server's `toad` app does not act on SIGTERM (SIGSTOP) and the leader is gone before its app
# (SIGKILL to the leader only). Then it ends the server one way, and fails when any process of the
# server's group (or the app's own children) is still alive.
#   view:    the page ends the view (POST /api/conversation/end); hage web stops the server.
#   webstop: SIGTERM to the hage web pid; hage web stops its servers on the way out.
#   sweep:   SIGKILL to the hage web pid, then vh restart-web; the start sweep ends the servers.
# Ends with hage web running (restart-web for webstop and sweep). Kills its own survivors by pid.
# Output goes to $EVIDENCE/toad-group-end-<end>-<time>/.
set -u
SID=$1; HOW=$2
case "$HOW" in view|webstop|sweep) ;; *) echo "unknown end $HOW"; exit 2 ;; esac
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(git -C "$HERE" rev-parse --show-toplevel)
VH=$HERE/vh
. "$HV_ROOT/instance.env"
OUT="$EVIDENCE/toad-group-end-$HOW-$(date -u +%H%M%S)"; mkdir -p "$OUT"
hold="$HV_ROOT/hold-group-end-$$"; rm -f "$hold"
timeout 600 node "$HERE/toad_group_end_open.mjs" "$PORT" "$TOKEN" "$SID" "$HV_ROOT/chrome-group-end-$$" "$hold" \
  "$([ "$HOW" = view ] && echo 1 || echo 0)" > "$OUT/view.out" 2>&1 &
drv=$!
timeout 200 bash -c "until grep -q shown '$OUT/view.out'; do kill -0 $drv || exit 1; sleep 1; done" || { echo "view did not open"; cat "$OUT/view.out"; exit 2; }
ps -A -ww -o pid=,ppid=,pgid=,stat=,command= > "$OUT/ps-table-before.txt"
group_leader_and_app_of_an_acp_proxy() { awk -v w="$WEB_PID" '
  {pid[NR]=$1; pp[$1]=$2; pg[$1]=$3; cmd[$1]=substr($0, index($0,$5))}
  END{for(i in pid){p=pid[i]; if(cmd[p] ~ /acp-proxy/){a=pp[p]; s=pp[a]; if(pp[s]==w && pg[s]==s && cmd[a] ~ /^toad *$/) print s, a}}}' "$1" | head -1; }
read -r SERVER APP < <(group_leader_and_app_of_an_acp_proxy "$OUT/ps-table-before.txt")
[ -n "${SERVER:-}" ] || { echo "no bound server found under web $WEB_PID"; touch "$hold"; exit 2; }
awk -v g="$SERVER" '$3==g {print $1}' "$OUT/ps-table-before.txt" > "$OUT/group-pids.txt"
awk -v a="$APP" '$2==a {print $1}' "$OUT/ps-table-before.txt" >> "$OUT/group-pids.txt"
sort -un -o "$OUT/group-pids.txt" "$OUT/group-pids.txt"
show() { while read -r p; do l=$(ps -ww -o pid=,ppid=,pgid=,stat=,command= -p "$p") || { echo "$p gone"; continue; }
  echo "$(cut -c1-110 <<<"$l") cwd=$(timeout 20 lsof -a -p "$p" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')"; done < "$OUT/group-pids.txt"; }
echo "server $SERVER, app $APP, web $WEB_PID, end: $HOW"
show | tee "$OUT/before.txt"
kill -STOP "$APP"
kill -KILL "$SERVER"
sleep 2
case "$HOW" in
  view) touch "$hold"; wait "$drv" ;;
  webstop) kill -TERM "$WEB_PID"; timeout 60 bash -c "while kill -0 $WEB_PID 2>/dev/null; do sleep 0.5; done"
           (cd "$REPO" && timeout 300 "$VH" restart-web >/dev/null 2>&1) ;;
  sweep) kill -KILL "$WEB_PID"; timeout 30 bash -c "while kill -0 $WEB_PID 2>/dev/null; do sleep 0.5; done"
         (cd "$REPO" && timeout 300 "$VH" restart-web >/dev/null 2>&1) ;;
esac
timeout 60 bash -c "while kill -0 $SERVER 2>/dev/null; do sleep 0.5; done"
sleep 5
touch "$hold"; wait "$drv" 2>/dev/null
echo "after the end (server $SERVER $(kill -0 "$SERVER" 2>/dev/null && echo alive || echo gone)):"
show | tee "$OUT/after.txt"
SURV=$(grep -v " gone$" "$OUT/after.txt" | awk '{print $1}')
if [ -n "$SURV" ]; then
  echo "FAIL: $(wc -w <<<"$SURV" | tr -d ' ') process(es) of server $SERVER's group outlived it: $(echo $SURV)"
  for p in $SURV; do kill -KILL "$p" 2>/dev/null; done
  echo "(killed by exact pid: $(echo $SURV))"
  exit 1
fi
echo "PASS: no process of server $SERVER's group outlived it"

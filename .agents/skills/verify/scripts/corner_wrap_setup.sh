#!/bin/bash
# Sessions for corner_wrap_shots.mjs (#1220). The instance is started with the fixture extension:
#   eval "$("$VH" up --ext "$(git rev-parse --show-toplevel)/.agents/skills/verify/scripts/corner_wrap_ext")"
# then, with VH and HV_ROOT exported: bash corner_wrap_setup.sh
# Each folder holds a `.git/HEAD`: the fake codex writes the rollout's `session_meta`, which the subagent reader needs, only there.
# Codex sessions a20, a65, a110 and asmall get 20, 65, 110 and 3 subagents (bottom-left beads); w65 gets 65 top-left marks and a loose
# end (a clear bead at the top right); b45 gets 45 bottom-left marks and, like a65 and asmall, a badge strip.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HV_ROOT/work"
make() {
  mkdir -p "$HV_ROOT/work/$1/.git"
  echo "ref: refs/heads/main" > "$HV_ROOT/work/$1/.git/HEAD"
  "$VH" hage new --agent codex --cwd "$HV_ROOT/work/$1" --name "$1" | tail -1
  "$VH" hage prompt "$1" "$2" >/dev/null
}
for n in a20 a65 a110 asmall b45; do make "$n" "echo:hi"; done
make w65 "echo:done. Want me to push it and open a PR?"
sleep 6
states() { python3 -c "
n=$1; cyc=['running','done','done','stopped','done','running','done']
print(','.join(cyc[i%len(cyc)] for i in range(n)))"; }
for pair in a20:20 a65:65 a110:110 asmall:3; do
  name="${pair%%:*}"; n="${pair##*:}"
  agent="$("$VH" rpc session.list '{"tempCwd":"show"}' | python3 -c "import json,sys; print(next(s['agentSessionId'] for s in json.load(sys.stdin)['result']['sessions'] if s.get('name')=='$name'))")"
  rollout="$(ls "$HV_ROOT"/home/.codex/sessions/*/*/*/rollout-*-"$agent".jsonl | head -1)"
  python3 "$here/codex_subagents.py" "$rollout" "$agent" "$(states "$n")"
done
echo "ready: $("$VH" rpc session.list '{"tempCwd":"show"}' | python3 -c "import json,sys; print(sorted(s.get('name') or '' for s in json.load(sys.stdin)['result']['sessions']))")"

#!/bin/sh
set -e
. "$HV_ROOT/instance.env"
CHECK='(() => { const p = document.querySelector(".ext-ledger tr.ctxrow .ctx.ctx-inline"); if (!p) return {error: "no panel"};
  const sec = p.closest("details.sect"), x = p.querySelector("button[aria-label=close]");
  const R = (e) => { const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.right)]; };
  const s = R(sec), pr = R(p), xr = R(x), xb = x.getBoundingClientRect();
  const hit = document.elementFromPoint(xb.left + xb.width / 2, xb.top + xb.height / 2);
  const closeHit = !!hit && (hit === x || x.contains(hit));
  return {win: innerWidth, rail: Math.round(document.querySelector(".ai-rail")?.getBoundingClientRect().width || 0),
    section: s, scrollLeft: sec.scrollLeft, panel: pr, close: xr, closeHit,
    pass: pr[0] >= s[0] && pr[1] <= s[1] && xr[0] >= s[0] && xr[1] <= s[1] && closeHit}; })()'
node "$(dirname "$0")/page_steps.mjs" "$PORT" "$HV_ROOT/chrome-ledger-fit" "$EVIDENCE" ledger-fit \
  size:1100x900 "nav:/?view=ledger.ledger" "click:.ext-ledger tbody tr|codex" wait:2500 \
  "read:w1100:$CHECK" shot:w1100 \
  size:1400x900 wait:1500 "read:w1400:$CHECK" shot:w1400 \
  size:1440x900 wait:1500 "read:w1440:$CHECK" shot:w1440
node -e 'const r = require(process.argv[1]); const bad = Object.entries(r).filter(([, v]) => !v || !v.pass);
  console.log(bad.length ? "FAIL " + bad.map(([k]) => k).join(" ") : "PASS"); process.exit(bad.length ? 1 : 0);' "$EVIDENCE/ledger-fit.json"

// Lanes family lines against the session plates: <port> <chrome profile dir> <out dir> [prefix].
// In each layout and Card details it measures every parent and child pair, and every forgotten
// parent's run of blocks, against `rect.plate` inside the card, not the card box: the lines must
// join the plates as the Constellation's Stack does. Prints one JSON; exits 1 on any miss or when
// it found no pair to measure. Writes a zoomed shot of the first junction of each combination.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix = "lines"] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1600,1100", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || "page error");
  return r.result?.result?.value;
};

// Runs in the page. A line is a border of a ::before or ::after box; its place is the border's middle.
const MEASURE = String.raw`(() => {
  const SC = 12.5 / 11, TOL = 1;
  const R = (el) => el.getBoundingClientRect();
  const px = (v) => parseFloat(v) || 0;
  const name = (card) => card.querySelector(".line-text, .nm")?.textContent?.trim() || card.dataset.session;
  const plateOf = (card) => {
    const p = card.querySelector(":scope > svg.view-node rect.plate");
    const r = R(p || card);
    return {left: r.left, top: r.top, bottom: r.bottom, mid: r.top + r.height / 2, plate: Boolean(p)};
  };
  function linesIn(root) {
    const out = [];
    for (const el of [root, ...root.querySelectorAll("*")]) {
      for (const pseudo of ["::before", "::after"]) {
        const s = getComputedStyle(el, pseudo);
        if (s.content === "none" || s.display === "none" || s.position !== "absolute") continue;
        let cb = el;
        while (cb && getComputedStyle(cb).position === "static") cb = cb.parentElement;
        const c = R(cb), cs = getComputedStyle(cb);
        const padL = c.left + px(cs.borderLeftWidth), padT = c.top + px(cs.borderTopWidth);
        const padB = c.bottom - px(cs.borderBottomWidth);
        const left = padL + px(s.left), top = padT + px(s.top);
        const height = s.height.endsWith("px") ? px(s.height) : padB - px(s.bottom) - top;
        const width = s.width.endsWith("px") ? px(s.width) : 0;
        const dashed = s.borderLeftStyle === "dashed" || s.borderBottomStyle === "dashed";
        const bl = s.borderLeftStyle === "none" ? 0 : px(s.borderLeftWidth), bb = s.borderBottomStyle === "none" ? 0 : px(s.borderBottomWidth);
        if (bl) out.push({v: true, x: left + bl / 2, y1: top, y2: top + height, dashed, el, pseudo});
        if (bb) out.push({v: false, y: top + height - bb / 2, x1: left, x2: left + width, dashed, el, pseudo});
      }
    }
    return out;
  }
  const near = (a, b) => Math.abs(a - b) <= TOL;
  const r1 = (v) => Math.round(v * 10) / 10;
  // The union of the vertical lines at x covers [from, to], with no gap wider than TOL.
  function cover(lines, x, from, to) {
    const segs = lines.filter((l) => l.v && near(l.x, x)).map((l) => [l.y1, l.y2]).sort((a, b) => a[0] - b[0]);
    const gaps = [];
    let at = from;
    for (const [a, b] of segs) { if (b < from) continue; if (a > at + TOL) gaps.push([r1(at - from), r1(a - from)]); at = Math.max(at, b); if (at >= to) break; }
    if (at < to - TOL) gaps.push([r1(at - from), r1(to - from)]);
    return {top: segs.length ? r1(Math.min(...segs.map((s) => s[0])) - from) : null, gaps};
  }
  // The elbow into a plate: the horizontal line whose right end is nearest to the plate's left edge
  // among those at the height of the card.
  function elbowInto(lines, card, plate) {
    const c = R(card);
    const hs = lines.filter((l) => !l.v && l.y >= c.top - TOL && l.y <= c.bottom + TOL);
    hs.sort((a, b) => Math.abs(a.x2 - plate.left) - Math.abs(b.x2 - plate.left));
    return hs[0] || null;
  }
  const pairs = [], ghosts = [], misses = [];
  const miss = (what, where) => misses.push({what, ...where});
  for (const fam of document.querySelectorAll(".ext-lanes .fam")) {
    const lines = linesIn(fam).filter((l) => !l.dashed);
    for (const pb of fam.querySelectorAll(".lbranch")) {
      const pc = pb.querySelector(":scope > .lcard");
      const kids = [...pb.children].filter((c) => c.matches(".lbranch")).map((b) => b.querySelector(":scope > .lcard"));
      if (!pc || !kids.length) continue;
      const up = plateOf(pc), railX = up.left + 13 * SC;
      const at = {parent: name(pc)};
      const elbows = [];
      for (const kc of kids) {
        const p = plateOf(kc), e = elbowInto(lines, kc, p), where = {...at, kid: name(kc)};
        const row = {...where, plate: p.plate};
        if (!e) { miss("no elbow into the child's card", where); pairs.push(row); continue; }
        const v = lines.find((l) => l.v && l.el === e.el && l.pseudo === e.pseudo);
        Object.assign(row, {railX: [r1(v ? v.x : e.x1), r1(railX)], elbowEnd: [r1(e.x2), r1(p.left)], elbowY: [r1(e.y), r1(p.mid)]});
        if (!near(row.railX[0], railX)) miss("the elbow leaves the rail away from parent plate left + 13*sc", {...where, got: row.railX[0], want: row.railX[1]});
        if (!near(e.x2, p.left)) miss("the elbow ends off the child plate's left edge", {...where, got: row.elbowEnd[0], want: row.elbowEnd[1]});
        if (!near(e.y, p.mid)) miss("the elbow is off the child plate's middle", {...where, got: row.elbowY[0], want: row.elbowY[1]});
        elbows.push({y: e.y, x: row.railX[0]});
        pairs.push(row);
      }
      if (!elbows.length) continue;
      // Along the rail the elbows leave, so a rail off its x still reports its own gaps.
      const last = Math.max(...elbows.map((e) => e.y)), run = cover(lines, elbows[0].x, up.bottom, last);
      const rail = {...at, x: elbows[0].x, to: r1(last - up.bottom), top: run.top, gaps: run.gaps};
      if (run.top === null || !near(run.top, 0)) miss("the rail does not start at the parent plate's bottom edge", {...at, got: run.top, want: 0});
      if (run.gaps.length) miss("the rail has a gap before the last child's elbow", {...at, gaps: run.gaps});
      pairs.push({rail});
    }
  }
  for (const runEl of document.querySelectorAll(".ext-lanes .lghostrun")) {
    const ghost = runEl.querySelector(":scope > .lghost"), g = R(ghost), railX = g.left + 13 * SC;
    const lines = linesIn(runEl).filter((l) => l.dashed);
    const at = {ghost: ghost.querySelector(".nm")?.textContent?.trim()};
    const elbows = [];
    for (const fam of runEl.querySelectorAll(":scope > .fam")) {
      const rc = fam.querySelector(":scope > .lbranch > .lcard"), p = plateOf(rc), e = elbowInto(lines, rc, p), where = {...at, root: name(rc)};
      if (!e) { miss("no dashed elbow into the root's card", where); continue; }
      const row = {...where, elbowEnd: [r1(e.x2), r1(p.left)], elbowY: [r1(e.y), r1(p.mid)], startX: [r1(e.x1), r1(railX)]};
      if (!near(e.x2, p.left)) miss("the ghost's elbow ends off the root plate's left edge", {...where, got: row.elbowEnd[0], want: row.elbowEnd[1]});
      if (!near(e.y, p.mid)) miss("the ghost's elbow is off the root plate's middle", {...where, got: row.elbowY[0], want: row.elbowY[1]});
      elbows.push(e);
      ghosts.push(row);
    }
    if (!elbows.length) continue;
    const x = lines.filter((l) => l.v).sort((a, b) => Math.abs(a.x - elbows[0].x1) - Math.abs(b.x - elbows[0].x1))[0]?.x ?? railX;
    const last = Math.max(...elbows.map((e) => e.y)), run = cover(lines, x, g.bottom, last);
    const vs = lines.filter((l) => l.v && near(l.x, x)).map((l) => [l.y1, l.y2]).sort((a, b) => a[0] - b[0]);
    const overlaps = vs.slice(1).map((s, i) => r1(vs[i][1] - s[0])).filter((o) => o > TOL);
    ghosts.push({rail: {...at, x: r1(x), to: r1(last - g.bottom), top: run.top, gaps: run.gaps, overlaps}});
    if (run.top === null || !near(run.top, 0)) miss("the ghost's rail does not start at the ghost's bottom edge", {...at, got: run.top, want: 0});
    if (run.gaps.length) miss("the ghost's rail has a gap before the last root's elbow", {...at, gaps: run.gaps});
    if (overlaps.length) miss("dashed rail pieces overlap (their dashes merge)", {...at, overlaps});
  }
  const first = document.querySelector(".ext-lanes .lbranch > .lbranch > .lcard");
  let shot = null;
  if (first) {
    first.scrollIntoView({block: "center", inline: "center"});
    const up = plateOf(first.parentElement.parentElement.querySelector(":scope > .lcard")), p = plateOf(first);
    shot = {x: up.left - 30, y: up.bottom - 30, width: p.left - up.left + 90, height: p.mid - up.bottom + 60};
  }
  return {pairs, ghosts, misses, shot};
})()`;

const combos = [["columns", "full"], ["columns", "plain"], ["swimlanes", "full"], ["matrix", "full"]];
const report = {combos: {}, misses: 0, measured: 0};
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1100, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(3000);
  for (const [layout, details] of combos) {
    await evalJs(`(() => { localStorage.setItem('hage.tempDirs', 'show'); localStorage.setItem('hage.lanes.layout', '${layout}');
      localStorage.setItem('hage.lanes.details', '${details}'); localStorage.removeItem('hage.lanes.families'); return true; })()`);
    await send("Page.reload");
    await sleep(7000);
    const got = await evalJs(MEASURE);
    await sleep(400);
    const at = await evalJs(MEASURE);
    const key = `${layout}-${details}`;
    if (at.shot) {
      const s = await send("Page.captureScreenshot", {format: "png", clip: {...at.shot, scale: 4}});
      if (s.result?.data) writeFileSync(`${outDir}/${prefix}-${key}-junction.png`, Buffer.from(s.result.data, "base64"));
    }
    report.combos[key] = {pairs: got.pairs, ghosts: got.ghosts, misses: got.misses};
    report.misses += got.misses.length;
    report.measured += got.pairs.filter((p) => p.kid).length + got.ghosts.filter((g) => g.root).length;
  }
} finally {
  ws.close();
  chrome.kill();
}
report.ok = report.misses === 0 && report.measured > 0;
console.log(JSON.stringify(report, null, 1));
process.exit(report.ok ? 0 : 1);

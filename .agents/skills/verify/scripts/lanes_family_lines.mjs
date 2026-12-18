// Lanes family lines against the session plates: <port> <chrome profile dir> <out dir> [prefix].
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

const MEASURE = String.raw`(() => {
  const SC = 12.5 / 11, TOL = 1;
  const R = (el) => el.getBoundingClientRect();
  const px = (v) => parseFloat(v) || 0;
  const near = (a, b) => Math.abs(a - b) <= TOL;
  const r1 = (v) => Math.round(v * 10) / 10;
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
        const radius = px(s.borderBottomLeftRadius);
        const bl = s.borderLeftStyle === "none" ? 0 : px(s.borderLeftWidth), bb = s.borderBottomStyle === "none" ? 0 : px(s.borderBottomWidth);
        if (bl) out.push({v: true, x: left + bl / 2, y1: top, y2: top + height, dashed, el, pseudo});
        if (bb) out.push({v: false, y: top + height - bb / 2, x1: left, x2: left + width, w: bb, radius, dashed, el, pseudo});
      }
    }
    return out;
  }
  function railRun(lines, x, from, to) {
    const segs = lines.filter((l) => l.v && near(l.x, x)).map((l) => [l.y1, l.y2]).sort((a, b) => a[0] - b[0]);
    const gaps = [];
    let at = from;
    for (const [a, b] of segs) { if (b < from) continue; if (a > at + TOL) gaps.push([r1(at - from), r1(a - from)]); at = Math.max(at, b); if (at >= to) break; }
    if (at < to - TOL) gaps.push([r1(at - from), r1(to - from)]);
    const overlaps = segs.slice(1).map((s, i) => r1(segs[i][1] - s[0])).filter((o) => o > TOL);
    return {top: segs.length ? r1(Math.min(...segs.map((s) => s[0])) - from) : null, gaps, overlaps};
  }
  function elbowInto(lines, card, plate) {
    const c = R(card);
    const hs = lines.filter((l) => !l.v && l.y >= c.top - TOL && l.y <= c.bottom + TOL);
    hs.sort((a, b) => Math.abs(a.x2 - plate.left) - Math.abs(b.x2 - plate.left));
    return hs[0] || null;
  }
  const pairs = [], ghosts = [], misses = [];
  const counts = {elbows: 0, laterColoured: 0, ghostRoots: 0};
  const miss = (what, where) => misses.push({what, ...where});
  for (const fam of document.querySelectorAll(".ext-lanes .fam")) {
    const famLines = linesIn(fam).filter((l) => !l.dashed);
    for (const pb of fam.querySelectorAll(".lbranch")) {
      const pc = pb.querySelector(":scope > .lcard");
      const kbs = [...pb.children].filter((c) => c.matches(".lbranch"));
      if (!pc || !kbs.length) continue;
      const lines = famLines.filter((l) => l.el.closest(".lbranch")?.parentElement === pb);
      const up = plateOf(pc), railX = up.left + 13 * SC;
      const at = {parent: name(pc)};
      const elbows = [];
      kbs.forEach((kb, i) => {
        const kc = kb.querySelector(":scope > .lcard");
        const p = plateOf(kc), e = elbowInto(lines, kc, p), where = {...at, kid: name(kc)};
        const row = {...where, plate: p.plate, first: i === 0};
        pairs.push(row);
        if (!e) { miss("no elbow into the child's card", where); return; }
        const v = lines.find((l) => l.v && l.el === e.el && l.pseudo === e.pseudo);
        const startWant = i === 0 ? up.bottom : R(kbs[i - 1]).bottom;
        Object.assign(row, {width: e.w, radius: e.radius, railX: [r1(v ? v.x : e.x1), r1(railX)], elbowEnd: [r1(e.x2), r1(p.left)],
          elbowY: [r1(e.y), r1(p.mid)], start: [v ? r1(v.y1) : null, r1(startWant)]});
        counts.elbows++;
        if (i > 0 && e.w >= 2) counts.laterColoured++;
        if (!near(row.railX[0], railX)) miss("the elbow leaves the rail away from parent plate left + 13*sc", {...where, got: row.railX[0], want: row.railX[1]});
        if (!near(e.x2, p.left)) miss("the elbow ends off the child plate's left edge", {...where, got: row.elbowEnd[0], want: row.elbowEnd[1]});
        if (!near(e.y, p.mid)) miss("the elbow is off the child plate's middle", {...where, got: row.elbowY[0], want: row.elbowY[1]});
        if (e.radius !== 0) miss("the elbow's corner is rounded", {...where, got: e.radius, want: 0});
        if (!v || !near(v.y1, startWant)) miss(i === 0 ? "the first child's elbow does not start at the parent plate's bottom edge"
          : "a later child's elbow does not start at the bottom of the sibling block above it", {...where, got: row.start[0], want: row.start[1]});
        elbows.push(e.y);
      });
      if (!elbows.length) continue;
      const last = Math.max(...elbows), run = railRun(lines, railX, up.bottom, last);
      pairs.push({rail: {...at, x: r1(railX), under: r1(R(pc).bottom - up.bottom), to: r1(last - up.bottom), top: run.top, gaps: run.gaps}});
      if (run.top === null || !near(run.top, 0)) miss("the rail does not start at the parent plate's bottom edge", {...at, got: run.top, want: 0});
      if (run.gaps.length) miss("the rail has a gap before the last child's elbow", {...at, gaps: run.gaps});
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
      const row = {...where, radius: e.radius, elbowEnd: [r1(e.x2), r1(p.left)], elbowY: [r1(e.y), r1(p.mid)], startX: [r1(e.x1 + e.w / 2), r1(railX)]};
      counts.ghostRoots++;
      if (!near(e.x2, p.left)) miss("the ghost's elbow ends off the root plate's left edge", {...where, got: row.elbowEnd[0], want: row.elbowEnd[1]});
      if (!near(e.y, p.mid)) miss("the ghost's elbow is off the root plate's middle", {...where, got: row.elbowY[0], want: row.elbowY[1]});
      if (!near(row.startX[0], railX)) miss("the ghost's elbow leaves the rail away from ghost left + 13*sc", {...where, got: row.startX[0], want: row.startX[1]});
      if (e.radius !== 0) miss("the ghost's elbow corner is rounded", {...where, got: e.radius, want: 0});
      elbows.push(e.y);
      ghosts.push(row);
    }
    if (!elbows.length) continue;
    const last = Math.max(...elbows), run = railRun(lines, railX, g.bottom, last);
    ghosts.push({rail: {...at, x: r1(railX), to: r1(last - g.bottom), top: run.top, gaps: run.gaps, overlaps: run.overlaps}});
    if (run.top === null || !near(run.top, 0)) miss("the ghost's rail does not start at the ghost's bottom edge", {...at, got: run.top, want: 0});
    if (run.gaps.length) miss("the ghost's rail has a gap before the last root's elbow", {...at, gaps: run.gaps});
    if (run.overlaps.length) miss("dashed rail pieces overlap (their dashes merge)", {...at, overlaps: run.overlaps});
  }
  if (!counts.elbows) miss("no family elbow measured", {});
  if (!counts.laterColoured) miss("no 2 px elbow of a later child measured", {});
  if (!counts.ghostRoots) miss("no ghost run measured", {});
  return {counts, pairs, ghosts, misses};
})()`;

const shotClip = (shot) => String.raw`(() => {
  const R = (el) => el.getBoundingClientRect();
  const plate = (card) => R(card.querySelector(":scope > svg.view-node rect.plate") || card);
  const kids = [...document.querySelectorAll(".ext-lanes .lbranch > .lbranch > .lcard")].filter((c) => !c.closest(".lghostrun"));
  const parentPlate = (kid) => plate(kid.parentElement.parentElement.querySelector(":scope > .lcard"));
  let kid = null, up = null, top = null;
  if (${JSON.stringify(shot)} === "ghost") {
    kid = document.querySelector(".ext-lanes .lghostrun > .fam > .lbranch > .lcard");
    if (kid) { up = R(kid.closest(".lghostrun").querySelector(":scope > .lghost")); top = up.bottom; }
  } else if (${JSON.stringify(shot)} === "later") {
    kid = kids.find((c) => c.parentElement.previousElementSibling?.matches(".lbranch") && getComputedStyle(c, "::before").borderBottomWidth === "2px");
    if (kid) { up = parentPlate(kid); top = R(kid.parentElement.previousElementSibling).bottom; }
  } else {
    kid = kids[0];
    if (kid) { up = parentPlate(kid); top = up.bottom; }
  }
  if (!kid) return null;
  kid.scrollIntoView({block: "center", inline: "center"});
  const p = plate(kid);
  return {x: up.left - 30 + scrollX, y: top - 30 + scrollY, width: p.left - up.left + 90, height: p.top + p.height / 2 - top + 60};
})()`;

const combos = ["columns", "swimlanes", "matrix"].flatMap((layout) => [[layout, "full"], [layout, "plain"]]);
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
    const key = `${layout}-${details}`;
    for (const shot of ["junction", "later", "ghost"]) {
      if (!(await evalJs(shotClip(shot)))) continue;
      await sleep(400);
      const clip = await evalJs(shotClip(shot));
      const s = await send("Page.captureScreenshot", {format: "png", clip: {...clip, scale: 4}});
      if (s.result?.data) writeFileSync(`${outDir}/${prefix}-${key}-${shot}.png`, Buffer.from(s.result.data, "base64"));
    }
    report.combos[key] = got;
    report.misses += got.misses.length;
    report.measured += got.counts.elbows + got.counts.ghostRoots;
  }
} finally {
  ws.close();
  chrome.kill();
}
report.ok = report.misses === 0;
console.log(JSON.stringify(report, null, 1));
process.exit(report.ok ? 0 : 1);

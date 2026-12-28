// An open corner row over the page (#1220): <port> <chrome profile dir> <out dir> <prefix>. Env: VIEW (constellation, lanes or
// ledger), LANES (columns, swimlanes or matrix, with VIEW=lanes), LAYOUT (glass, panes or focus), THEME (light or dark), SIZE
// ("1500,1000"). The instance is the one `corner_wrap_setup.sh` makes (VH and HV_ROOT exported): codex sessions a20, a65, a110 and asmall
// with subagent beads (the corner is bottom-left), w65 (65 top-left marks and a loose end, so a clear bead sits top-right) and
// b45 (45 bottom-left marks and a badge strip). With real mouse input, per target: the collapsed row, the pointer on it (the row opens in
// the layer `.xrows` over the page), the row's bounds against the clipping container and the viewport, the count of seats that are not
// the top element at their own centre (`hiddenSeats`, must be 0), and a shot cropped to the whole open row plus a margin. Then: a press on the
// pin seat (the row stays), a scroll of the nearest scroller and a window resize with the row pinned (the row follows its node), a press
// on a mark and the pointer moving into the panel (the row closes), a press on the top-left row where the clear bead sits (it pins, it does
// not clear), the collapsed beads against the badge strip, and in the Ledger the last row of a section. Writes <prefix>-report.json.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
const [W, H] = (process.env.SIZE || "1500,1000").split(",").map(Number);
const view = process.env.VIEW || "constellation", lanesLayout = process.env.LANES || "columns";
const layout = process.env.LAYOUT || "glass", theme = process.env.THEME || "light";
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", `--window-size=${W},${H}`, "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const base = new URL(wsUrl);
const targets = await (await fetch(`http://${base.host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map(); const errors = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.method === "Runtime.consoleAPICalled" && ["warning", "error"].includes(m.params.type)) errors.push(m.params.args.map((a) => a.value ?? a.description).join(" "));
  if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description?.split("\n")[0]);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
});
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;
const MARGIN = 28;
// A shot of `box` ({l, t, r, b} in client px) plus a margin, kept inside the window.
const shot = async (name, box) => {
  const l = Math.max(0, Math.floor(box.l - MARGIN)), t = Math.max(0, Math.floor(box.t - MARGIN));
  const r = Math.min(W, Math.ceil(box.r + MARGIN)), b = Math.min(H, Math.ceil(box.b + MARGIN));
  const sx = 0, sy = 0;
  const res = await send("Page.captureScreenshot", {format: "png", captureBeyondViewport: false, clip: {x: l + sx, y: t + sy, width: Math.max(1, r - l), height: Math.max(1, b - t), scale: 2}});
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(res.result.data, "base64"));
  console.log("shot", `${prefix}-${name}`);
};
const mouse = (type, x, y, extra = {}) => send("Input.dispatchMouseEvent", {type, x, y, button: type === "mouseMoved" ? "none" : "left", clickCount: 1, pointerType: "mouse", ...extra});
const press = async (p) => { await mouse("mouseMoved", p.x, p.y); await sleep(250); await mouse("mousePressed", p.x, p.y); await mouse("mouseReleased", p.x, p.y); await sleep(500); };
const key = (k, code, vk) => send("Input.dispatchKeyEvent", {type: "keyDown", key: k, code, windowsVirtualKeyCode: vk})
  .then(() => send("Input.dispatchKeyEvent", {type: "keyUp", key: k, code, windowsVirtualKeyCode: vk}));
const centre = (sel, scroll = true) => js(`(() => { for (const el of document.querySelectorAll(${JSON.stringify(sel)})) {
  const r = el.getBoundingClientRect(); if (!r.width) continue;
  ${scroll ? "el.scrollIntoView({block: 'center', inline: 'center'});" : ""} const q = el.getBoundingClientRect();
  return {x: q.x + q.width / 2, y: q.y + q.height / 2, w: q.width, h: q.height}; } return null; })()`);
const token = () => js(`document.querySelector('meta[name=hage-token]').content`);
const rpc = (method, params) => js(`(async () => { const r = await fetch('/api/rpc', {method: 'POST', headers: {'content-type': 'application/json', 'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
  body: JSON.stringify({method: ${JSON.stringify(method)}, params: ${JSON.stringify(params)}})}); return (await r.json()).result; })()`);
const sid = async (name) => (await rpc("session.list", {tempCwd: "show"}))?.sessions.find((s) => s.name === name)?.sessionId;
const card = () => js(`(() => { const c = document.getElementById('card'); return c && !c.hidden ? c.textContent.slice(0, 80) : null; })()`);
const node = (s, c) => `.xcorner[data-sid="${s}"][data-corner="${c}"]:not(.xover)`;
const row = (s, c) => `.xrows .xcorner[data-sid="${s}"][data-corner="${c}"]`;
const VIEWS = {constellation: "/", lanes: "/?view=lanes.lanes", ledger: "/?view=ledger.ledger"};

// What the open row is, against its node, the box that clips the node and the window.
const facts = (s, c) => js(`(() => {
  const n = document.querySelector('${node(s, c)}'), o = document.querySelector('${row(s, c)}');
  if (!n) return null;
  const box = (e) => { const r = e.getBoundingClientRect(); return {l: +r.left.toFixed(1), t: +r.top.toFixed(1), r: +r.right.toFixed(1), b: +r.bottom.toFixed(1)}; };
  const clip = [];
  for (let e = n.parentElement; e && e !== document.documentElement; e = e.parentElement) {
    const cs = getComputedStyle(e);
    if (cs.overflowX !== 'visible' || cs.overflowY !== 'visible') clip.push({el: e.tagName.toLowerCase() + (e.className && e.className.baseVal === undefined ? '.' + String(e.className).split(' ').filter(Boolean).slice(0, 2).join('.') : ''),
      ox: cs.overflowX, oy: cs.overflowY, ...box(e)});
  }
  const out = {cls: n.getAttribute('class'), over: !!n.dataset.over, viewport: [innerWidth, innerHeight], clip: clip.slice(0, 3),
    collapsed: [...n.querySelectorAll('.xcol .xmark')].map((m) => m.dataset.more ? '+' + m.dataset.more : (m.dataset.mark || '').slice(0, 8)),
    open: !!o, openRows: document.querySelectorAll('.xrows .xcorner').length, layer: [...document.querySelectorAll('.xrows .xcorner')].map((e) => e.dataset.sid + '|' + e.dataset.corner)};
  if (!o) return out;
  const seats = [...o.querySelectorAll('.xexp .xmark-seat')], hit = [];
  let hidden = 0, offscreen = 0;
  for (const seat of seats) {
    const b = box(seat), x = (b.l + b.r) / 2, y = (b.t + b.b) / 2;
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) { offscreen++; continue; }
    const top = document.elementFromPoint(x, y);
    if (!top || top.closest('.xrows .xcorner') !== o) { hidden++; hit.push((top && (top.tagName + '.' + String(top.getAttribute('class') || '').split(' ')[0])) || null); }
  }
  const pill = o.querySelector('.xpill'), pb = box(pill), ys = [...new Set(seats.map((e) => Math.round((box(e).t + box(e).b) / 2)))].sort((a, b) => a - b);
  const m1 = n.getScreenCTM(), m2 = o.getScreenCTM();
  const near = (a, b) => Math.abs(a - b) < 0.05;
  const near1 = clip[0];
  return {...out, seatCount: seats.length, marks: o.querySelectorAll('.xexp .xmark:not(.xmore)').length, lines: ys.length, pill: pb,
    pillSize: [Math.round(pb.r - pb.l), Math.round(pb.b - pb.t)], hiddenSeats: hidden, hiddenBy: hit.slice(0, 3), offscreenSeats: offscreen,
    sameMatrixAsNode: ['a', 'b', 'c', 'd', 'e', 'f'].every((k) => near(m1[k], m2[k])),
    inWindow: pb.l >= 0 && pb.t >= 0 && pb.r <= innerWidth && pb.b <= innerHeight,
    pastClip: near1 ? {left: +(near1.l - pb.l).toFixed(1), top: +(near1.t - pb.t).toFixed(1), right: +(pb.r - near1.r).toFixed(1), bottom: +(pb.b - near1.b).toFixed(1)} : null};
})()`);
const snap = (f, extra = {}) => ({stillOpen: !!f?.open, sameMatrixAsNode: f?.sameMatrixAsNode, hiddenSeats: f?.hiddenSeats, hiddenBy: f?.hiddenBy, offscreenSeats: f?.offscreenSeats, inWindow: f?.inWindow, pill: f?.pill, ...extra});
const openCount = () => js(`document.querySelectorAll('.xcorner.open').length`);
const layerRows = () => js(`document.querySelectorAll('.xrows .xcorner').length`);
const away = async () => { await mouse("mouseMoved", W - 40, 6); await sleep(450); };
// Move to the collapsed corner (the first seat) the way a person does: from empty page beside it, then onto it. A point over a node
// or a mark would preview that node's panel or open its row, and change what the test reads.
const hover = async (s, c) => {
  const first = await centre(`${node(s, c)} .xcol .xmark circle`);
  if (!first) return null;
  const side = c.startsWith("top") ? -1 : 1;
  const offsets = [[-60, side * 60], [60, side * 60], [-60, -side * 60], [60, -side * 60], [0, side * 40], [0, -side * 40], [-110, 0], [110, 0], [-160, side * 120], [160, side * 120]];
  const from = await js(`(() => { for (const [dx, dy] of ${JSON.stringify(offsets)}) { const x = ${first.x} + dx, y = ${first.y} + dy;
    if (x < 4 || y < 4 || x > innerWidth - 4 || y > innerHeight - 4) continue;
    const e = document.elementFromPoint(x, y);
    if (e && !e.closest('g[data-key], .leafg, .xcorner, .xrows, aside, #ctx, #card, button, input, select, a')) return {x, y}; } return null; })()`);
  report.hoversWithNoClearSide = (report.hoversWithNoClearSide || 0) + (from ? 0 : 1);
  if (from) { await mouse("mouseMoved", from.x, from.y); await sleep(250); }
  await mouse("mouseMoved", first.x, first.y); await sleep(800);
  return first;
};

const report = {view, lanes: view === "lanes" ? lanesLayout : null, layout, theme, size: [W, H], targets: {}};
const summary = report.summary = {hiddenSeats: 0, offscreenSeats: 0, rowsChecked: 0, rowsNotOpen: 0, rowsNotInWindow: 0};
const check = (name, f) => {
  report.targets[name] = f;
  if (!f) return;
  summary.rowsChecked++;
  if (!f.open) summary.rowsNotOpen++;
  if (f.open && !f.inWindow) summary.rowsNotInWindow++;
  summary.hiddenSeats += f.hiddenSeats || 0;
  summary.offscreenSeats += f.offscreenSeats || 0;
};

// One target: the collapsed row, the pointer on it, the open row, a shot cropped to the whole row.
async function target(name, c) {
  const s = await sid(name);
  const first = await hover(s, c);
  if (!first) return {sid: s, missing: true};
  const f = await facts(s, c);
  f.sid = s; f.card = await card();
  if (f.pill) await shot(`${name}-${c}-open`, f.pill);
  return f;
}

try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: W, height: H, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(3000);
  await js(`localStorage.setItem('hage.ledger.details', 'full'); localStorage.setItem('hage.lanes.details', 'full'); localStorage.setItem('hage.lanes.layout', ${JSON.stringify(lanesLayout)}); localStorage.setItem('hage.window', 'all'); true`);
  await js(`fetch('/api/settings', {method: 'PUT', headers: {'content-type': 'application/json', 'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
    body: JSON.stringify({layout: ${JSON.stringify(layout)}, theme: ${JSON.stringify(theme)}, subagentNodes: 'beads', subagentsTree: 'all'})}).then((r) => r.status)`);
  await send("Page.navigate", {url: `http://127.0.0.1:${port}${VIEWS[view]}`});
  await sleep(7000);
  report.settings = await js(`({layout: document.documentElement.dataset.layout, theme: document.documentElement.dataset.theme, view: document.body.dataset.view})`);
  await send("Page.captureScreenshot", {format: "png"}).then((r) => writeFileSync(`${outDir}/${prefix}-page.png`, Buffer.from(r.result.data, "base64")));

  for (const [name, c] of [["a20", "bottom-left"], ["a65", "bottom-left"], ["a110", "bottom-left"], ["w65", "top-left"], ["b45", "bottom-left"]]) {
    check(`${name}-${c}`, await target(name, c));
    await away();
    report.targets[`${name}-${c}`].closedAfter = {open: await openCount(), layerRows: await layerRows()};
  }

  // The pin seat: a press on it keeps the row; the pointer leaves and the row stays; Esc closes it.
  {
    const name = "a110", c = "bottom-left", s = await sid(name);
    await hover(s, c);
    const pin = await centre(`${row(s, c)} .xpin circle`, false);
    const p = report.pin = {seat: pin};
    if (pin) {
      await press(pin);
      await away();
      p.afterPress = await facts(s, c).then((f) => f && {cls: f.cls, open: f.open, hiddenSeats: f.hiddenSeats});
      p.pinnedClass = await js(`!!document.querySelector('${row(s, c)}.pinned')`);
      const f = await facts(s, c);
      if (f?.pill) await shot(`${name}-${c}-pinned`, f.pill);
      p.card = await card();
      // Scroll the nearest scroller (else the window) while pinned: the row goes where its node goes.
      const before = await facts(s, c);
      const moved = await js(`(() => { const n = document.querySelector('${node(s, c)}');
        for (let e = n.parentElement; e; e = e.parentElement) { if (e.scrollHeight > e.clientHeight + 4 && ['auto', 'scroll'].includes(getComputedStyle(e).overflowY)) { const t0 = e.scrollTop; e.scrollTop = t0 + 60; return {by: e.tagName.toLowerCase() + '.' + String(e.className).split(' ')[0], dy: e.scrollTop - t0}; } }
        const t0 = scrollY; scrollTo(0, t0 + 60); return {by: 'window', dy: scrollY - t0}; })()`);
      await sleep(300);
      const after = await facts(s, c);
      const dyRow = before?.pill && after?.pill ? +(after.pill.t - before.pill.t).toFixed(1) : null;
      const nodeY = (f2) => f2 && f2.collapsed && null;
      p.scroll = snap(after, {...moved, rowDy: dyRow});
      // A resize of the window: the row goes where its node goes.
      await send("Emulation.setDeviceMetricsOverride", {width: W - 260, height: H, deviceScaleFactor: 1, mobile: false});
      await sleep(900);
      const small = await facts(s, c);
      p.resize = snap(small);
      await send("Emulation.setDeviceMetricsOverride", {width: W, height: H, deviceScaleFactor: 1, mobile: false});
      await sleep(900);
      const back = await facts(s, c);
      p.resizeBack = snap(back);
      if (view === "constellation") {
        // The Constellation's own scale: the Size range in the settings strip, a real change event.
        p.size = await js(`(() => { const r = [...document.querySelectorAll('input[type=range]')].find((e) => /size/i.test(e.closest('label,.set,.opt')?.textContent || e.name || e.id || '')); if (!r) return null;
          const was = r.value; r.value = String(Math.min(+r.max, +was + 0.4)); r.dispatchEvent(new Event('input', {bubbles: true})); r.dispatchEvent(new Event('change', {bubbles: true})); return {was, now: r.value}; })()`);
        await sleep(1200);
        const zoomed = await facts(s, c);
        p.sizeUp = snap(zoomed, {pillSize: zoomed?.pillSize});
        if (p.size) {
          await js(`(() => { const r = [...document.querySelectorAll('input[type=range]')].find((e) => /size/i.test(e.closest('label,.set,.opt')?.textContent || e.name || e.id || '')); r.value = ${JSON.stringify(p.size.was)}; r.dispatchEvent(new Event('input', {bubbles: true})); r.dispatchEvent(new Event('change', {bubbles: true})); })()`);
          await sleep(1200);
          const down = await facts(s, c);
          p.sizeBack = snap(down, {pillSize: down?.pillSize});
        }
      }
      await key("Escape", "Escape", 27); await sleep(500);
      p.afterEsc = {open: await openCount(), layerRows: await layerRows()};
    }
  }

  // A press on a mark of the open row, then the pointer goes to the panel: the row closes.
  {
    const s = await sid("a110"), c = "bottom-left";
    await hover(s, c);
    const last = await js(`(() => { const e = [...document.querySelectorAll('${row(s, c)} .xexp .xmark[data-mark]')]; const m = e[e.length - 1]; if (!m) return null; const q = m.querySelector('circle').getBoundingClientRect(); return {x: q.x + q.width / 2, y: q.y + q.height / 2, mark: m.dataset.mark}; })()`);
    const r = report.pressThenPanel = {last};
    if (last) {
      await press(last);
      await sleep(1000);
      r.afterPress = {open: await openCount(), layerRows: await layerRows()};
      const panel = await js(`(() => { const p = document.getElementById('ctx'); if (!p || p.hidden) return null; const q = p.getBoundingClientRect(); return {x: q.x + q.width / 2, y: q.y + 60}; })()`);
      r.panel = panel;
      if (panel) {
        await mouse("mouseMoved", panel.x, panel.y); await sleep(600);
        r.afterPanel = {open: await openCount(), layerRows: await layerRows()};
      }
      await away();
      await key("Escape", "Escape", 27); await sleep(600);
      r.panelClosed = await js(`(() => { const p = document.getElementById('ctx'); return !p || p.hidden; })()`);
    }
  }

  // The wide top-left row over the top-right clear bead: a press on the seat above the bead pins the row, and clears nothing.
  {
    const s = await sid("w65"), c = "top-left";
    const bead = await centre(`${node(s, "top-right")} .xmark[data-mark=clear] circle`);
    const r = report.clearBead = {bead};
    if (bead) {
      await hover(s, c);
      const at = await js(`(() => { const o = document.querySelector('${row(s, c)}'); if (!o) return null; const x = ${bead.x}, y = ${bead.y};
        const top = document.elementFromPoint(x, y), seat = [...o.querySelectorAll('.xexp .xmark-seat')].find((e) => { const q = e.getBoundingClientRect(); return x >= q.left && x <= q.right && y >= q.top && y <= q.bottom; });
        return {topIsRow: !!top?.closest('.xrows .xcorner'), seatUnderBead: !!seat, mark: seat?.closest('.xmark')?.dataset.mark ?? null}; })()`);
      r.hit = at;
      await press(bead);
      r.afterPress = {pinned: await js(`!!document.querySelector('${row(s, c)}.pinned')`), cleared: !(await js(`!!document.querySelector('${node(s, "top-right")} .xmark[data-mark=clear]')`))};
      const after = await facts(s, c);
      if (after?.pill) await shot("w65-press-over-clear-bead", after.pill);
      await key("Escape", "Escape", 27); await away();
    }
  }

  // The collapsed beads against the badge strip: no seat is under a badge, and no badge text is under a seat.
  {
    const out = report.strip = {};
    for (const name of ["a65", "asmall", "b45"]) {
      const s = await sid(name);
      const first = await centre(`${node(s, "bottom-left")} .xcol .xmark circle`);
      if (!first) { out[name] = null; continue; }
      out[name] = await js(`(() => { const n = document.querySelector('${node(s, "bottom-left")}'), svg = n.closest('svg'), strip = svg && svg.querySelector('.xstrip');
        const box = (e) => { const r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom}; };
        const seats = [...n.querySelectorAll('.xcol .xmark-seat')].map(box), badge = strip && [...strip.querySelectorAll('text, rect:not(.xstrip-bg)')].map(box);
        const seatsBottom = Math.max(...seats.map((b) => b.b)), seatsLeft = Math.min(...seats.map((b) => b.l)), seatsRight = Math.max(...seats.map((b) => b.r));
        const overlap = badge && badge.some((b) => b.l < seatsRight && b.r > seatsLeft && b.t < seatsBottom && b.b > Math.min(...seats.map((x) => x.t)));
        const afterStrip = strip ? strip.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING : null;
        return {hasStrip: !!strip, seats: seats.length, seatsBottom: +seatsBottom.toFixed(1), badgeTop: badge && badge.length ? +Math.min(...badge.map((b) => b.t)).toFixed(1) : null, seatOverBadge: !!overlap, cornerAfterStrip: !!afterStrip}; })()`);
      const f = out[name];
      if (f) {
        const box = await js(`(() => { const n = document.querySelector('${node(s, "bottom-left")}'), svg = n.closest('svg'); const q = (svg.querySelector('.xstrip') || n).getBoundingClientRect(); const p = n.getBoundingClientRect(); return {l: Math.min(q.left, p.left), t: p.top - 14, r: Math.min(q.left + 330, q.right), b: q.bottom}; })()`);
        await shot(`${name}-beads-and-strip`, box);
      }
    }
  }

  // The Ledger: the last row of a section with bottom marks, open at the foot of the page. Nothing open: no blank room under the section.
  if (view === "ledger") {
    const last = await js(`(() => { const sects = [...document.querySelectorAll('.ext-ledger .sect')].filter((s) => s.querySelector('.xcorner[data-corner="bottom-left"][data-over]:not(.xover)'));
      const s = sects[sects.length - 1]; if (!s) return null; const g = [...s.querySelectorAll('.xcorner[data-corner="bottom-left"][data-over]:not(.xover)')].pop(); return {sid: g.dataset.sid}; })()`);
    const r = report.ledgerLast = {};
    if (last) {
      const s = last.sid, c = "bottom-left";
      await js(`scrollTo(0, document.documentElement.scrollHeight); true`); await sleep(400);
      const room = () => js(`(() => { const g = document.querySelector('${node(s, c)}'), sect = g.closest('.sect'), cs = getComputedStyle(sect), sb = sect.getBoundingClientRect(); const rows = [...sect.querySelectorAll('tr')]; const lastRow = rows[rows.length - 1].getBoundingClientRect();
        return {sectBottom: Math.round(sb.bottom), lastRowBottom: Math.round(lastRow.bottom), blankUnderLastRow: Math.round(sb.bottom - lastRow.bottom), paddingBottom: cs.paddingBottom, scrollH: document.documentElement.scrollHeight, innerH: innerHeight, scrollY: Math.round(scrollY)}; })()`);
      r.closed = await room();
      const first = await hover(s, c);
      r.open = {...(await facts(s, c)), room: await room()};
      if (r.open.pill) await shot("ledger-last-row-open", r.open.pill);
      check("ledger-last-row", r.open);
      await away();
    }
  }
  // The state shapes in a seat against the seat (WCAG contrast; a non-text shape needs 3:1).
  {
    const lum = (rgb) => { const [r, g, b] = rgb.match(/[\d.]+/g).slice(0, 3).map(Number).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
    const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return +((x + 0.05) / (y + 0.05)).toFixed(2); };
    const seen = await js(`(() => Object.fromEntries(['running', 'done', 'stopped', 'failed'].map((st) => { const sh = document.querySelector('.xcol .sm-' + st); if (!sh) return [st, null];
      const seat = sh.closest('.xmark').querySelector('.xmark-seat'); return [st, {fill: getComputedStyle(sh).fill, seat: getComputedStyle(seat).fill}]; })))()`);
    report.shapes = Object.fromEntries(Object.entries(seen || {}).map(([st, v]) => [st, v && {...v, ratio: ratio(v.fill, v.seat)}]));
  }
  report.errors = errors;
  report.pageErrors = errors.length;
} finally {
  writeFileSync(`${outDir}/${prefix}-report.json`, JSON.stringify(report, null, 2));
  console.log(JSON.stringify({view: report.view, lanes: report.lanes, layout, theme, summary}, null, 2));
  ws.close(); chrome.kill();
}

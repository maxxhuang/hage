// Subagent beads on the bottom-left corner (#1220): <port> <chrome profile dir> <out dir> <prefix>; env VIEW (constellation, lanes
// or ledger), STYLE (beads, rail or tab; the setting is saved by the caller), SIZE ("1500,1000"). The instance has codex sessions
// `big` (twenty subagents) and `small` (three) made with codex_subagents.py, and the env VH and HV_ROOT of the instance. Beads:
// the collapsed row, +N, the open row, a bead's hover card and a real press that opens the panel at its row, as facts in JSON and shots.
// Rail and Tab: the edge's boxes and a shot, to compare with another build.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
import {execFileSync} from "node:child_process";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
const [W, H] = (process.env.SIZE || "1500,1000").split(",").map(Number);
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
const shot = async (name, clip) => {
  const r = await send("Page.captureScreenshot", {format: "png", ...(clip ? {clip: {...clip, scale: 2}} : {})});
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", `${prefix}-${name}`);
};
const mouse = (type, x, y) => send("Input.dispatchMouseEvent", {type, x, y, button: type === "mouseMoved" ? "none" : "left", clickCount: 1, pointerType: "mouse"});
const click = async (p) => { await mouse("mouseMoved", p.x, p.y); await sleep(120); await mouse("mousePressed", p.x, p.y); await mouse("mouseReleased", p.x, p.y); await sleep(250); };
const press = (k, code, vk) => send("Input.dispatchKeyEvent", {type: "keyDown", key: k, code, windowsVirtualKeyCode: vk})
  .then(() => send("Input.dispatchKeyEvent", {type: "keyUp", key: k, code, windowsVirtualKeyCode: vk}));
const escape = () => press("Escape", "Escape", 27);
const typeText = async (text) => { for (const ch of text) { await send("Input.insertText", {text: ch}); await sleep(30); } };
const centre = (sel, text = null, scroll = true) => js(`(() => { for (const el of document.querySelectorAll(${JSON.stringify(sel)})) {
  if (${JSON.stringify(text)} !== null && el.textContent.trim() !== ${JSON.stringify(text)}) continue;
  const r = el.getBoundingClientRect(); if (!r.width) continue;
  ${scroll ? "el.scrollIntoView({block: 'center', inline: 'center'});" : ""} const q = el.getBoundingClientRect();
  return {x: q.x + q.width / 2, y: q.y + q.height / 2, w: q.width, h: q.height}; } return null; })()`);

const sid = (name) => js(`(async () => { const r = await fetch('/api/rpc', {method: 'POST', headers: {'content-type': 'application/json', 'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
  body: JSON.stringify({method: 'session.list', params: {tempCwd: 'show'}})}); return (await r.json()).result.sessions.find((s) => s.name === ${JSON.stringify(name)})?.sessionId; })()`);
const card = () => js(`(() => { const c = document.getElementById('card'); return c && !c.hidden ? c.textContent : null; })()`);
const corner = (s) => `.xcorner[data-sid="${s}"][data-corner="bottom-left"]`;
const edgeOf = (s) => `.xedge.ext-subagents[data-sid="${s}"]`;
const state = (s) => js(`(() => { const c = document.querySelector('${corner(s)}'); return c ? {cls: c.getAttribute('class'),
  collapsed: [...c.querySelectorAll('.xcol .xmark')].map((m) => m.dataset.more ? '+' + m.dataset.more : m.dataset.mark),
  expanded: [...document.querySelectorAll('.xrows ${corner(s)} .xexp .xmark')].filter((m) => !m.dataset.more).length,
  lit: [...c.querySelectorAll('.sm-lit'), ...document.querySelectorAll('.xrows ${corner(s)} .sm-lit')].length, bg: c.querySelectorAll('.bead-bg').length} : null; })()`);
const edges = (s) => js(`({beads: document.querySelectorAll('.xcorner[data-sid="${s}"][data-corner="bottom-left"]').length,
  pills: document.querySelectorAll('${edgeOf(s)} .subn').length, tabs: document.querySelectorAll('${edgeOf(s)} .subx').length,
  tabBox: (() => { const e = document.querySelector('${edgeOf(s)} path.tab'); if (!e) return null; const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); })(),
  pillBoxes: [...document.querySelectorAll('${edgeOf(s)} .pill')].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }),
  more: document.querySelector('${edgeOf(s)} .sub-more')?.textContent ?? null})`);
const panel = () => js(`(() => ({picked: document.querySelector('.picked')?.textContent?.slice(0, 30) ?? null,
  focus: [...document.querySelectorAll('.sub-focus')].map((e) => e.textContent.slice(0, 30))}))()`);
const report = {style: process.env.STYLE || "beads", views: {}};
const VIEWS = {constellation: "/", lanes: "/?view=lanes.lanes", ledger: "/?view=ledger.ledger"};
const view = process.env.VIEW || "constellation";
const style = report.style;
const clip = (c, w = 640, h = 150) => ({x: Math.max(0, c.x - 70), y: Math.max(0, c.y - 90), width: w, height: h});
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: W, height: H, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(3000);
  await js(`localStorage.setItem('hage.ledger.details', 'full'); localStorage.setItem('hage.lanes.details', 'full'); true`);
  await send("Page.navigate", {url: `http://127.0.0.1:${port}${VIEWS[view]}`});
  await sleep(7000);
  const big = await sid("big"), small = await sid("small");
  const r = report.views[view] = {big, small};
  await shot("page");
  if (style !== "beads") {
    r.big_edge = await edges(big); r.small_edge = await edges(small);
    const at = await centre(`${edgeOf(big)}`, null, true);
    if (at) await shot(`${style}-big`, {x: Math.max(0, at.x - at.w / 2 - 40), y: Math.max(0, at.y - 120), width: 700, height: 360});
    process.exitCode = 0;
  } else {
    r.small = await state(small); r.big = await state(big);
    const sm = await centre(`${corner(small)} .xcol .xmark circle`);
    if (sm) await shot("small-fits", clip(sm, 300));
    const first = await centre(`${corner(big)} .xcol .xmark circle`);
    await shot("big-collapsed", clip(first));
    await mouse("mouseMoved", first.x - 60, first.y + 60); await sleep(200);
    await mouse("mouseMoved", first.x, first.y); await sleep(700);
    r.bigHover = await state(big);
    r.firstCard = await card();
    await shot("big-hover-expanded-card", {...clip(first, 700, 330), y: Math.max(0, first.y - 150), height: 330});
    const pill = await js(`(() => { const e = document.querySelectorAll('.xrows ${corner(big)} .xexp .xmark[data-mark]'); const m = e[e.length - 1]; const c = m.querySelector('circle'); const q = c.getBoundingClientRect(); return {x: q.x + q.width / 2, y: q.y + q.height / 2, mark: m.dataset.mark}; })()`);
    await mouse("mouseMoved", pill.x, pill.y); await sleep(700);
    r.lastCard = {mark: pill.mark, text: await card()};
    await shot("big-last-bead-card", {...clip(first, 700, 330), y: Math.max(0, first.y - 150), height: 330});
    await mouse("mousePressed", pill.x, pill.y); await mouse("mouseReleased", pill.x, pill.y); await sleep(1500);
    r.afterPress = {panel: await panel(), corner: await state(big)};
    await shot("after-press");
    await mouse("mouseMoved", 5, 5); await sleep(500);
    r.afterAway = await state(big);
    await shot("after-press-corner", clip(first, 640, 160));
    // A pointer that leaves a redrawn row sends no pointerout; the next pointerover anywhere on the page lets the row go.
    const other = await centre(`.xcorner[data-sid="${small}"] .xmark circle`, null, false);
    if (other) { await mouse("mouseMoved", other.x, other.y); await sleep(500); await mouse("mouseMoved", 5, 5); await sleep(500); }
    r.afterOtherNode = await state(big);
    // The row again: the bead the panel is open at is outlined.
    const again = await centre(`${corner(big)} .xcol .xmark circle`);
    if (again) { await mouse("mouseMoved", again.x - 50, again.y + 50); await sleep(200); await mouse("mouseMoved", again.x, again.y); await sleep(700);
      await shot("lit-bead-open-row", clip(again, 700, 160)); }
  }
  report.errors = errors;
} finally {
  writeFileSync(`${outDir}/${prefix}-report.json`, JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  ws.close(); chrome.kill();
}

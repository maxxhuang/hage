// Skill beads past the fold (#1219): <port> <chrome profile dir> <out dir> <prefix>.
// Needs a session `many` that used twelve skills s01..s12 (prompts `skill:human:s01` ..), the saved rules
// [{"pattern":"^s01$","icon":"A"}, .. {"pattern":"^s12$","icon":"L"}] (one bead for each skill), and the env VH and HV_ROOT
// of the instance. With real mouse input: the row opens on hover, a press on a bead that sits only in the hidden part pins
// its card, the pointer leaves, and the card stays at its bead (and its row stays open) across polls, also while the
// session changes under it (a prompt on every second 3 s poll makes one poll draw a changed node and the next an unchanged one).
// Esc closes the card and the row.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
import {execFileSync} from "node:child_process";
const [port, chromeDir, outDir, prefix] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1500,1000", "about:blank"]);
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
const marks = (sid) => js(`[...document.querySelectorAll('.xcorner[data-sid="${sid}"][data-corner="top-left"] .xcol .xmark')].filter((m) => m.getBoundingClientRect().width).map((m) => [m.dataset.ext, m.dataset.mark, m.textContent.trim()])`);
const card = () => js(`(() => { const c = document.getElementById('card'); return c && !c.hidden ? c.textContent : null; })()`);
const pinned = () => js(`(() => { const p = document.querySelector('.xlayer-popover.ext-skill-beads, .xlayer-popover [class]'); const q = document.querySelector('.xlayer-popover'); return q ? q.textContent : null; })()`);
const sid = (name) => js(`(async () => { const r = await fetch('/api/rpc', {method: 'POST', headers: {'content-type': 'application/json', 'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
  body: JSON.stringify({method: 'session.list', params: {tempCwd: 'show'}})}); return (await r.json()).result.sessions.find((s) => s.name === ${JSON.stringify(name)})?.sessionId; })()`);
const report = {};
const corner = (s) => `.xcorner[data-sid="${s}"][data-corner="top-left"]`;
const state = (s) => js(`(() => { const c = document.querySelector('${corner(s)}'), o = document.querySelector('.xrows ${corner(s)}'); return c ? {cls: c.getAttribute('class'), shown: [...c.querySelectorAll('.xmark'), ...(o ? o.querySelectorAll('.xmark') : [])].filter((m) => m.getBoundingClientRect().width).map((m) => m.dataset.mark || '+' + m.dataset.more)} : null; })()`);
const popover = () => js(`(() => { const q = document.querySelector('.xlayer-popover'); if (!q) return null; const r = q.getBoundingClientRect(); return {left: Math.round(r.left), top: Math.round(r.top), w: Math.round(r.width), text: q.textContent.slice(0, 60)}; })()`);
const rectOf = (sel) => js(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return null; const r = e.getBoundingClientRect(); return {left: Math.round(r.left), top: Math.round(r.top), bottom: Math.round(r.bottom), w: Math.round(r.width)}; })()`);
const prompt = (text) => execFileSync(process.env.VH, ["hage", "prompt", "many", text], {env: process.env, encoding: "utf8"});
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1500, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(7000);
  const many = await sid("many");
  report.sid = many;
  const first = await centre(`${corner(many)} .xcol .xmark[data-ext="skill-beads"] circle`);
  report.closed = await state(many);
  await shot("closed", {x: Math.max(0, first.x - 60), y: Math.max(0, first.y - 40), width: 460, height: 120});
  await mouse("mouseMoved", first.x - 40, first.y - 40); await sleep(200);
  await mouse("mouseMoved", first.x, first.y); await sleep(600);
  report.open = await state(many);
  const lastSel = `.xrows ${corner(many)} .xexp .xmark[data-ext="skill-beads"][data-mark="rule-11"]`;
  const last = await centre(`${lastSel} circle`);
  report.lastBead = {at: last, inCollapsedRow: await js(`!!document.querySelector('${corner(many)} .xcol [data-mark="rule-11"]')`)};
  await mouse("mouseMoved", last.x, last.y); await sleep(300);
  await mouse("mousePressed", last.x, last.y); await mouse("mouseReleased", last.x, last.y); await sleep(600);
  report.pinned = {popover: await popover(), bead: await rectOf(lastSel), corner: await state(many)};
  await shot("pinned", {x: Math.max(0, first.x - 60), y: Math.max(0, first.y - 40), width: 560, height: 360});
  // The pointer leaves the corner: the row stays open, because the card is anchored on a bead of it.
  await mouse("mouseMoved", last.x + 500, last.y + 400); await sleep(500);
  report.pointerAway = {popover: await popover(), bead: await rectOf(lastSel), corner: await state(many)};
  // Polls, some with a changed node: a prompt on polls 0 and 2 while the card is pinned.
  report.polls = [];
  for (let i = 0; i < 4; i++) {
    if (process.env.LIVE !== "off" && i % 2 === 0) prompt("skill:human:s12");
    await sleep(3000);
    report.polls.push({i, popover: await popover(), bead: await rectOf(lastSel), corner: (await state(many))?.cls});
  }
  await shot("pinned-after-polls", {x: Math.max(0, first.x - 60), y: Math.max(0, first.y - 40), width: 560, height: 360});
  await escape(); await sleep(700);
  report.afterEscape = {popovers: await js(`document.querySelectorAll('.xlayer-popover').length`), corner: await state(many)};
  report.errors = errors;
} finally {
  writeFileSync(`${outDir}/${prefix}-report.json`, JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  ws.close(); chrome.kill();
}

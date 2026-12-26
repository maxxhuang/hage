// Skill beads (#1219): <port> <chrome profile dir> <out dir> <prefix>.
// Needs a session `skilled` with skill uses (grilling by a person, pstack:tdd twice, pstack:why, tools:wayfinder by the model),
// a parent `lead` with a child `review` (--start blank) that has used `grilling`, and no saved rules.
// With real mouse and keyboard input: writes rules in Settings -> Skill beads, then hovers, presses and closes the card
// in the Constellation, and reads the beads in Lanes and the Ledger at Full. STEP=off runs the part with the Skills rail off.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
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
const inputAt = (label) => centre(`input[aria-label="${label}"]`);
const fill = async (label, text) => { const p = await inputAt(label); await click(p); await send("Input.dispatchKeyEvent", {type: "keyDown", key: "a", code: "KeyA", modifiers: 4, windowsVirtualKeyCode: 65}); await send("Input.dispatchKeyEvent", {type: "keyUp", key: "a", code: "KeyA", modifiers: 4, windowsVirtualKeyCode: 65}); await typeText(text); };
const settingsRules = () => js(`(async () => { const r = await fetch('/api/rpc', {method: 'POST', headers: {'content-type': 'application/json', 'X-Hage-Token': document.querySelector('meta[name=hage-token]').content},
  body: JSON.stringify({method: 'settings.get', params: {}})}); const j = await r.json(); return j.result?.extensions?.['skill-beads']?.rules ?? j; })()`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1500, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(7000);
  const skilled = await sid("skilled"), review = await sid("review");
  report.sessions = {skilled, review};
  if (process.env.STEP !== "off") {
    report.beforeRules = {skilled: await marks(skilled), review: await marks(review)};
    await click(await centre("button", "Settings"));
    await sleep(800);
    report.tabs = await js(`[...document.querySelectorAll('#settings *')].filter((e) => e.children.length === 0 && e.textContent.trim() === 'Skill beads').map((e) => e.tagName + '.' + e.className)`);
    await click(await centre("#settings *", "Skill beads"));
    await sleep(600);
    report.emptyTab = await js(`document.querySelector('.ext-skill-beads .sb-empty')?.textContent`);
    await shot("tab-empty");
    // Two rules, typed with real keys: every pstack skill gets P, the grilling skill gets a bolt glyph.
    await click(await centre(".sb-add", "Add a rule")); await sleep(500);
    await fill("Rule 1 pattern", "^pstack:"); await fill("Rule 1 icon", "P"); await sleep(1200);
    await click(await centre(".sb-add", "Add a rule")); await sleep(500);
    await fill("Rule 2 pattern", "grill"); await fill("Rule 2 icon", ":bolt"); await sleep(1200);
    await click(await centre(".sb-add", "Add a rule")); await sleep(500);
    await fill("Rule 3 pattern", "(");
    await sleep(300);
    report.errorLine = await js(`[...document.querySelectorAll('.ext-skill-beads .sb-row')].map((r) => r.querySelector('.sb-error')?.textContent)`);
    await fill("Try a skill name", "pstack:tdd"); await sleep(300);
    report.tryResult = await js(`document.querySelector('.ext-skill-beads .sb-try-result')?.textContent`);
    await shot("tab-rules");
    await sleep(1200);
    report.saved = await settingsRules();
    // Remove the bad rule; the saved list has two.
    const rm = await js(`(() => { const b = [...document.querySelectorAll('.ext-skill-beads .sb-row')][2].querySelector('button[aria-label="Remove the rule"]'); const r = b.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
    await click(rm); await sleep(1000);
    report.savedAfterRemove = await settingsRules();
    // Move rule 2 up: order of beads follows.
    await click(await js(`(() => { const b = [...document.querySelectorAll('.ext-skill-beads .sb-row')][1].querySelector('button[aria-label="Move up"]'); const r = b.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`));
    await sleep(1000);
    report.savedAfterMove = await settingsRules();
    await click(await js(`(() => { const b = [...document.querySelectorAll('.ext-skill-beads .sb-row')][0].querySelector('button[aria-label="Move down"]'); const r = b.getBoundingClientRect(); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`));
    await sleep(1000);
    report.savedAfterBack = await settingsRules();
    await click(await centre("button", "Settings")); await sleep(1500);
  }
  report.afterRules = {skilled: await marks(skilled), review: await marks(review)};
  report.rail = await js(`document.querySelectorAll('.xedge.ext-skills').length`);
  const first = await centre(`.xcorner[data-sid="${skilled}"][data-corner="top-left"] .xcol .xmark[data-ext="skill-beads"] circle`);
  await shot("constellation-node", {x: Math.max(0, first.x - 120), y: Math.max(0, first.y - 60), width: 420, height: 200});
  await mouse("mouseMoved", first.x - 40, first.y - 40); await sleep(200);
  await mouse("mouseMoved", first.x, first.y); await sleep(700);
  report.hoverCard = await card();
  await shot("hover-card", {x: Math.max(0, first.x - 120), y: Math.max(0, first.y - 60), width: 520, height: 300});
  report.beforePress = {first, now: await centre(`.xcorner[data-sid="${skilled}"][data-corner="top-left"] .xcol .xmark[data-ext="skill-beads"] circle`),
    under: await js(`(() => { const e = document.elementFromPoint(${first.x}, ${first.y}); return e ? e.tagName + '.' + (e.getAttribute('class') || '') + ' in ' + (e.closest('g[class]')?.getAttribute('class') || '') : null; })()`)};
  await mouse("mousePressed", first.x, first.y); await mouse("mouseReleased", first.x, first.y);
  report.trace = [];
  for (let i = 0; i < 10; i++) { report.trace.push(await js(`document.querySelectorAll('.xlayer-popover').length`)); await sleep(70); }
  await sleep(100);
  report.pinnedCard = await pinned();
  report.pinnedCount = await js(`document.querySelectorAll('.xlayer-popover').length`);
  await shot("pinned-card", {x: Math.max(0, first.x - 120), y: Math.max(0, first.y - 60), width: 560, height: 360});
  await mouse("mouseMoved", first.x + 600, first.y + 300); await sleep(2500);
  report.pinnedAfterPollsAndMove = await js(`document.querySelectorAll('.xlayer-popover').length`);
  await escape(); await sleep(600);
  report.afterEscape = await js(`document.querySelectorAll('.xlayer-popover').length`);
  const again = await centre(`.xcorner[data-sid="${skilled}"][data-corner="top-left"] .xcol .xmark[data-ext="skill-beads"] circle`);
  await mouse("mouseMoved", again.x, again.y); await sleep(300);
  await mouse("mousePressed", again.x, again.y); await mouse("mouseReleased", again.x, again.y); await sleep(600);
  report.pinnedAgain = await js(`document.querySelectorAll('.xlayer-popover').length`);
  await mouse("mousePressed", again.x + 700, again.y + 400); await mouse("mouseReleased", again.x + 700, again.y + 400); await sleep(600);
  report.afterPressOutside = await js(`document.querySelectorAll('.xlayer-popover').length`);
  report.nodeStillAt = {before: again, after: await centre(`.xcorner[data-sid="${skilled}"][data-corner="top-left"] .xcol .xmark[data-ext="skill-beads"] circle`)};
  // A plain node and a tray row have no corner marks.
  report.plainMarks = await marks(await sid("plain"));
  // Lanes and Ledger at Full.
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(7000);
  report.lanes = await js(`[...document.querySelectorAll('.ext-lanes .xcorner')].map((c) => [c.dataset.sid, c.dataset.corner, [...c.querySelectorAll('.xcol .xmark')].map((m) => m.dataset.mark)])`);
  const lm = await centre(`.ext-lanes .xcorner[data-sid="${skilled}"][data-corner="top-left"] .xcol .xmark[data-ext="skill-beads"] circle`);
  if (lm) { await mouse("mouseMoved", lm.x + 200, lm.y + 100); await sleep(300); await mouse("mouseMoved", lm.x, lm.y); await sleep(600);
    report.lanesCard = await card(); await shot("lanes", {x: Math.max(0, lm.x - 120), y: Math.max(0, lm.y - 60), width: 520, height: 300}); }
  await js("localStorage.setItem('hage.ledger.details', 'full')");
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=ledger.ledger`});
  await sleep(7000);
  report.ledger = await js(`[...document.querySelectorAll('.xcorner')].map((c) => [c.dataset.sid, c.dataset.corner, [...c.querySelectorAll('.xcol .xmark')].map((m) => m.dataset.mark)])`);
  const km = await centre(`.xcorner[data-sid="${skilled}"][data-corner="top-left"] .xcol .xmark[data-ext="skill-beads"] circle`);
  if (km) await shot("ledger", {x: Math.max(0, km.x - 120), y: Math.max(0, km.y - 60), width: 520, height: 300});
  report.errors = errors;
} finally {
  writeFileSync(`${outDir}/${prefix}-report.json`, JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
  ws.close(); chrome.kill();
}

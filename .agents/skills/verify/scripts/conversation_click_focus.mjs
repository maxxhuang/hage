// A click on the Toad input bar gives the shown Toad the keys (#1027), also after a press on a panel
// resize grip. Three presses, each in a fresh page after a control click:
// - right: a right-button press on a grip; macOS's context menu takes the release.
// - lost: a left drag on a grip whose release goes elsewhere (the window lost focus mid-drag).
// - drag: a left drag on a grip with its release. It must resize the panel and end the drag, and the
//   size must stay after a reload.
// In right and lost, Chrome drops the grip's pointer capture at the next move, with no pointerup.
// After each press: a real CDP click on Toad's prompt row, `say:<tag>`, Enter; the tag must reach the
// session's thread in the fake codex request log, once.
// Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl> <sid>
// Prints one JSON line per step and writes click-focus.json; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {existsSync, mkdirSync, readFileSync, writeFileSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, sid] = process.argv.slice(2);
mkdirSync(outDir, {recursive: true});
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1600,1000", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiting = new Map(), errors = [], results = [], failures = [];
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// textual.js gives its view to the page, so the script can read Toad's grid and its socket's messages.
async function paused({requestId, responseStatusCode, responseHeaders}) {
  const r = await send("Fetch.getResponseBody", {requestId});
  let body = r.result.base64Encoded ? Buffer.from(r.result.body, "base64").toString("utf8") : r.result.body;
  const at = "const t=new w(e,{ping:r});";
  if (!body.includes(at)) errors.push("textual.js instrumentation target missing");
  body = body.replace(at, at + "window.__view=t;");
  await send("Fetch.fulfillRequest", {requestId, responseCode: responseStatusCode || 200,
    responseHeaders: (responseHeaders || []).filter((h) => !/^content-length$/i.test(h.name)),
    body: Buffer.from(body).toString("base64")});
}
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.method === "Fetch.requestPaused") paused(m.params).catch((err) => errors.push(String(err)));
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text || "exception");
});
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || expression);
  return r.result?.result?.value;
};
const log = (r) => { console.log(JSON.stringify(r)); results.push(r); };
const check = (step, ok, detail) => { log({step, ok, ...detail}); if (!ok) failures.push(step); };
const mouse = (type, x, y, button = "none", buttons = 0) =>
  send("Input.dispatchMouseEvent", {type, x, y, button, buttons, clickCount: type === "mouseMoved" ? 0 : 1});
async function click(x, y) {
  await mouse("mouseMoved", x, y);
  await mouse("mousePressed", x, y, "left", 1);
  await mouse("mouseReleased", x, y, "left", 0);
}
// Keys as a person types them: a keyDown with its text, then a keyUp.
async function type(text) {
  for (const ch of text) {
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: ch, text: ch, unmodifiedText: ch});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: ch});
  }
}
async function enter() {
  await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
  await send("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
}

// The shown Toad: its prompt row's centre, what the top page has there, and where the focus is.
const SHOWN = `(() => {
  const hs = [...document.querySelectorAll('.conv-host')].filter((h) => getComputedStyle(h).visibility !== 'hidden');
  const host = hs.length === 1 ? hs[0] : null, f = host?.querySelector('iframe'), v = f?.contentWindow?.__view;
  if (!v?.terminal) return null;
  const t = v.terminal, b = t.buffer.active, r = host.getBoundingClientRect();
  let row = -1;
  for (let i = t.rows - 1; i >= 0; i--) {
    const l = b.getLine(b.viewportY + i)?.translateToString(true) || '';
    if (l.includes('▊') && !/[▔▁]/.test(l) && l.trim() !== '▊') { row = i; break; }
  }
  const found = row >= 0;
  if (!found) row = t.rows - 6;
  const screen = found ? null : Array.from({length: t.rows}, (_, i) => b.getLine(b.viewportY + i)?.translateToString(true).trimEnd()).slice(-8);
  const x = Math.round(r.left + r.width / 2), y = Math.round(r.top + (row + 0.5) * r.height / t.rows);
  const top = document.elementsFromPoint(x, y)[0];
  const s = v.socket;
  if (s && !s.__log) { const o = s.send.bind(s); s.__log = []; s.send = (d) => { if (/^\\["(focus|blur)"\\]$/.test(d)) s.__log.push(d); o(d); }; }
  return {x, y, row, found, screen, rows: t.rows, phase: f.contentWindow.hageView?.phase,
    top: top ? top.tagName + (top.className ? '.' + String(top.className).split(' ')[0] : '') : null,
    topIsShownFrame: top === f, hostPointerEvents: getComputedStyle(host).pointerEvents,
    bodyResizing: document.body.classList.contains('conv-resizing'), dragging: ui.dragging,
    frameFocus: f.contentDocument.activeElement?.className || null, focusSent: s?.__log?.slice(-2) || []};
})()`;
const shown = () => evalJs(SHOWN);
// The panel size the page draws, and the one this browser keeps for the next load.
const SIZE = `(() => { const s = document.documentElement.style;
  return {w: s.getPropertyValue('--conv-w'), h: s.getPropertyValue('--conv-h'), kept: localStorage.getItem('hage.convSize')}; })()`;
const size = () => evalJs(SIZE);

const thread = {};
// The threads of the fake codex turns whose text is this one, from its own request log.
function sent(text) {
  if (!existsSync(codexLog)) return [];
  return readFileSync(codexLog, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))
    .filter((m) => m.method === "turn/start" && m.params.input.some((i) => i.type === "text" && i.text === text))
    .map((m) => m.params.threadId);
}

// A person's click on the input bar, then typed text and Enter: it must reach this session once.
async function clickAndType(step) {
  let before = await shown();
  // Toad redraws a taken-back view at one row more first; wait for its prompt row, else take 6 rows up.
  for (let t0 = Date.now(); !before?.found && Date.now() - t0 < 5000; await sleep(250)) before = await shown();
  await click(before.x, before.y);
  await sleep(400);
  const after = await shown();
  const text = `say:${step.replace(/\W+/g, "-")}-${Date.now() % 100000}`;
  await type(text); await enter();
  let got = [];
  for (let t0 = Date.now(); Date.now() - t0 < 8000; await sleep(200)) if ((got = sent(text)).length) break;
  check(step, got.length === 1 && got[0] === thread[sid], {text, reached: got, before, after});
}

async function openPage(label) {
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs(`typeof openPanel === 'function' && typeof rowOf === 'function' && !!rowOf(${JSON.stringify(sid)})`).catch(() => false)); i++) await sleep(500);
  thread[sid] = await evalJs(`rowOf(${JSON.stringify(sid)})?.agentSessionId || null`);
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  let s = null;
  for (let t0 = Date.now(); Date.now() - t0 < 60000; await sleep(250)) if ((s = await shown())?.phase === "ready" && s.found) break;
  await sleep(1500);
  log({step: `${label}: page open`, thread: thread[sid], shown: await shown(), size: await size()});
}

// A press on the panel's first grip. A left press drags 80 px towards the panel's centre, so the
// panel shrinks on any edge. With no release, the next move has no buttons, and Chrome drops the
// capture.
async function gripPress(scenario) {
  const g = await evalJs(`(() => { const g = document.querySelector('.conv-grip'); if (!g) return null;
    const r = g.getBoundingClientRect(), p = g.parentElement.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    return {edge: g.dataset.edge, x: Math.round(x), y: Math.round(y),
      dx: Math.sign(p.left + p.width / 2 - x), dy: Math.sign(p.top + p.height / 2 - y)}; })()`);
  await mouse("mouseMoved", g.x, g.y);
  if (scenario === "right") await mouse("mousePressed", g.x, g.y, "right", 2);
  else {
    await mouse("mousePressed", g.x, g.y, "left", 1);
    for (let i = 1; i <= 4; i++) await mouse("mouseMoved", g.x + g.dx * 20 * i, g.y + g.dy * 20 * i, "left", 1);
  }
  if (scenario === "drag") await mouse("mouseReleased", g.x + g.dx * 80, g.y + g.dy * 80, "left", 0);
  else await mouse("mouseMoved", g.x + 300, g.y + 100);
  await sleep(300);
  return g;
}

try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Network.enable"); await send("Network.setCacheDisabled", {cacheDisabled: true});
  await send("Fetch.enable", {patterns: [{urlPattern: "*textual.js*", requestStage: "Response"}]});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});

  for (const scenario of ["right", "lost"]) {
    await openPage(scenario);
    await clickAndType(`${scenario}: control click on the input bar types into Toad`);
    const grip = await gripPress(scenario);
    log({step: `${scenario}: press on the ${grip.edge} grip, its release never comes`, shown: await shown()});
    await clickAndType(`${scenario}: a click on the input bar after the grip press types into Toad`);
  }

  await openPage("drag");
  await clickAndType("drag: control click on the input bar types into Toad");
  const from = await size();
  const grip = await gripPress("drag");
  const to = await size(), after = await shown();
  check(`drag: a left drag on the ${grip.edge} grip resizes the panel and ends`,
    (to.w !== from.w || to.h !== from.h) && !after.bodyResizing && !after.dragging, {from, to, shown: after});
  await clickAndType("drag: a click on the input bar after the drag types into Toad");
  await openPage("drag: reload");
  const reloaded = await size();
  check("drag: the dragged size stays after a reload", reloaded.w === to.w && reloaded.h === to.h, {to, reloaded});
} catch (error) {
  errors.push(String(error?.stack || error));
  failures.push("driver error");
} finally {
  writeFileSync(`${outDir}/click-focus.json`, JSON.stringify({results, errors, failures}, null, 2));
  if (errors.length) console.log(JSON.stringify({errors}));
  console.log(JSON.stringify({failures}));
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = failures.length ? 1 : 0;
}

// How long the ask block above Toad stays after the ask is answered. Args: <port> <chrome profile dir>
// <out dir> <sid> <how>, where <how> is `toad` (Enter at Toad's dialog) or `rpc` (ask.answer from the page).
// The session must have a pending ask. Env: VIEW (a view button's text, e.g. `lanes`), DIALOG (a regex
// for Toad's dialog, default `Allow`), SETTLE_MS (1500). Prints one JSON; exits 1 when the block
// outlives MAX_MS (2500).
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, sid, how] = process.argv.slice(2);
const MAX_MS = Number(process.env.MAX_MS || 2500);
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
const waiting = new Map(), errors = [];
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails?.exception?.description || "exception");
});
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || expression);
  return r.result?.result?.value;
};
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64"));
};
const IFRAME = `[...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe')`;
const screen = () => evalJs(`(() => { const f = ${IFRAME}; const d = f?.contentDocument; if (!d) return null;
  return [...d.querySelectorAll('.xterm-rows > div')].map((r) => r.textContent.trimEnd()).filter(Boolean).join("\\n"); })()`);
const blocks = () => evalJs(`document.querySelectorAll('.conv-head .ask[data-ask]').length`);
const daemonPending = () => evalJs(`rpc('ask.pending').then((r) => (r.asks || []).filter((a) => a.sessionId === ${JSON.stringify(sid)}).map((a) => a.askId))`);
async function until(test, ms) {
  const t0 = Date.now();
  for (;;) {
    if (await test()) return Date.now() - t0;
    if (Date.now() - t0 > ms) return null;
    await sleep(25);
  }
}

let out = {sid, how};
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  if (process.env.VIEW) out.views = await evalJs(`(() => { const b = [...document.querySelectorAll('#root button, header button, button')]
    .find((x) => x.textContent.trim().toLowerCase() === ${JSON.stringify(process.env.VIEW)}); b?.click(); return Ext.views().map(([k]) => k); })()`);
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  out.blockShownMs = await until(async () => (await blocks()) > 0, 15000);
  out.toadDialogMs = await until(async () => new RegExp(process.env.DIALOG || "Allow", "i").test((await screen()) || ""), 30000);
  await sleep(Number(process.env.SETTLE_MS || 1500));
  const [askId] = await daemonPending();
  out.askId = askId;
  await shot(`${how}-before`);
  const t0 = Date.now();
  if (how === "toad") {
    await evalJs(`(() => { ${IFRAME}?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
  } else {
    await evalJs(`rpc('ask.answer', {askId: ${JSON.stringify(askId)}, kind: 'allow_once'}).then(() => 1)`);
  }
  const marks = [];
  let daemonDone = null, blockGone = null;
  while (Date.now() - t0 < 15000 && (daemonDone === null || blockGone === null)) {
    const t = Date.now() - t0;
    if (daemonDone === null && !(await daemonPending()).includes(askId)) daemonDone = t;
    if (blockGone === null && (await blocks()) === 0) blockGone = t;
    const state = await evalJs(`({view: shownView(), renderWaiting: ui.renderWaiting, active: document.activeElement?.tagName, focus: document.hasFocus()})`);
    if (!marks.length || JSON.stringify(marks.at(-1).state) !== JSON.stringify(state)) marks.push({t, state});
    await sleep(25);
  }
  await shot(`${how}-after`);
  out = {...out, daemonDoneMs: daemonDone, blockGoneMs: blockGone, marks, screenTail: ((await screen()) || "").split("\n").slice(-6)};
  out.ok = blockGone !== null && blockGone <= MAX_MS;
} catch (err) {
  out.error = String(err);
} finally {
  out.errors = errors;
  console.log(JSON.stringify(out));
  chrome.kill();
  process.exit(out.ok ? 0 : 1);
}

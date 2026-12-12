// A session switch in an open Conversation panel, measured on screen with retained Toad views.
// Args: <port> <chrome profile dir> <out dir> <sidA:tokenA> <sidB:tokenB> [sidC:tokenC]
// Env: BASELINE_DIR=<dir with panel-motion.js and conversation.js> adds an interleaved run of
// that build; ROUNDS (default 5). Prints one JSON line per measure and writes switch.json.
import {launchChrome} from "./chrome.mjs";
import {readFileSync, writeFileSync} from "node:fs";
const [port, chromeDir, outDir, ...pairs] = process.argv.slice(2);
const [A, B, C] = pairs.map((p) => { const [sid, token] = p.split(":"); return {sid, token}; });
const ROUNDS = +(process.env.ROUNDS || 5), BASE = process.env.BASELINE_DIR || null;
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1400,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0, build = "branch";
const waiting = new Map(), errors = [];
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// textual.js gives its view to the page, so a probe can read Toad's buffer; a baseline build
// swaps two page scripts.
async function paused({requestId, request, responseStatusCode, responseHeaders}) {
  const name = new URL(request.url).pathname.split("/").pop();
  const swap = build === "baseline" && ["panel-motion.js", "conversation.js"].includes(name);
  let body;
  if (swap) body = readFileSync(`${BASE}/${name}`, "utf8");
  else {
    const r = await send("Fetch.getResponseBody", {requestId});
    body = r.result.base64Encoded ? Buffer.from(r.result.body, "base64").toString("utf8") : r.result.body;
    if (name === "textual.js") {
      const at = "const t=new w(e,{ping:r});";
      if (!body.includes(at)) errors.push("textual.js instrumentation target missing");
      body = body.replace(at, at + "window.__view=t;");
    }
  }
  await send("Fetch.fulfillRequest", {requestId, responseCode: responseStatusCode || 200,
    responseHeaders: (responseHeaders || []).filter((h) => !/^content-length$/i.test(h.name)),
    body: Buffer.from(body).toString("base64")});
}
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
  if (m.method === "Fetch.requestPaused") paused(m.params).catch((err) => errors.push(String(err)));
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
const motion = (value) => send("Emulation.setEmulatedMedia", {features: [{name: "prefers-reduced-motion", value}]});
const viewport = (width, height) => send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false});

// In the page: switch to `sid` and sample every frame for 700 ms. Visible: one unparked Toad,
// in the window, at opacity >= 0.8 with its panel, whose buffer has the session's token.
const PROBE = `window.__sw = (sid, token, prevToken, how) => new Promise((resolve) => {
  const text = (host) => { const v = host.querySelector('iframe')?.contentWindow?.__view; if (!v?.terminal) return '';
    const b = v.terminal.buffer.active; let s = ''; for (let i = 0; i < b.length; i++) s += (b.getLine(i)?.translateToString(true) || '') + '\\n'; return s; };
  const t0 = performance.now(); let visibleMs = null, leaks = 0; const samples = [];
  if (how === 'pick') pick(sid); else openPanel(sid, null, 'conversation');
  const tick = () => {
    const t = performance.now() - t0, p = document.getElementById('ctx'), ps = getComputedStyle(p);
    const seen = [...document.querySelectorAll('.conv-host')].filter((h) => getComputedStyle(h).visibility !== 'hidden');
    const host = seen.length === 1 ? seen[0] : null, r = host?.getBoundingClientRect();
    if (prevToken && seen.some((h) => text(h).includes(prevToken))) leaks++;
    const ok = host && !p.hidden && text(host).includes(token) && r.width > 50 && r.height > 50 && r.left < innerWidth
      && r.right > 0 && r.top < innerHeight && r.bottom > 0 && +getComputedStyle(host).opacity >= 0.8 && +ps.opacity >= 0.8;
    if (ok && visibleMs === null) visibleMs = t;
    samples.push({t: Math.round(t), opacity: ps.opacity, transform: p.style.transform, w: host?.style.width ?? null, h: host?.style.height ?? null});
    if (t < 700 || (visibleMs === null && t < 60000)) requestAnimationFrame(tick);
    else resolve({visibleMs, leaks, tab: currentPanelTab(sid), minOpacity: Math.min(...samples.map((s) => +s.opacity)),
      scaled: samples.filter((s) => s.transform).length, frames: samples.length,
      sizes: [...new Set(samples.filter((s) => s.w).map((s) => s.w + 'x' + s.h))],
      focus: document.activeElement?.tagName, panel: p.className});
  };
  requestAnimationFrame(tick);
}); 1`;

async function load() {
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  await evalJs(PROBE);
  const served = (await evalJs("typeof PanelMotion.opens")) === "function" ? "branch" : "baseline";
  if (served !== build) errors.push(`asked for the ${build} build, the page runs the ${served} one`);
}
const sw = async (to, from, how = "open") => JSON.parse(JSON.stringify(await evalJs(`__sw(${JSON.stringify(to.sid)}, ${JSON.stringify(to.token)}, ${JSON.stringify(from?.token ?? null)}, ${JSON.stringify(how)})`)));
const results = [];
const log = (r) => { console.log(JSON.stringify(r)); results.push(r); };

try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Network.enable"); await send("Network.setCacheDisabled", {cacheDisabled: true});
  await send("Fetch.enable", {patterns: [{urlPattern: "*textual.js*", requestStage: "Response"},
    {urlPattern: "*/static/panel-motion.js*", requestStage: "Response"}, {urlPattern: "*/static/conversation.js*", requestStage: "Response"}]});
  await viewport(1600, 1000);
  await load();
  await evalJs(`chooseSetting("layout", "glass").then(() => chooseSetting("placement", "anchored")).then(() => 1)`);

  // Warm switches: the branch build, normal and reduced motion interleaved.
  log({step: "warm A", ...(await sw(A, null))});
  log({step: "warm B", to: B.sid, ...(await sw(B, A))});
  for (let i = 0; i < ROUNDS; i++) {
    for (const mode of i % 2 ? ["reduce", "no-preference"] : ["no-preference", "reduce"]) {
      await motion(mode);
      const [to, from] = results.at(-1).to === A.sid ? [B, A] : [A, B];
      log({step: "motion", build, mode, round: i, to: to.sid, ...(await sw(to, from))});
    }
  }
  await motion("no-preference");

  // Branch against a baseline build: each round loads the page, warms A and B, then measures B to A.
  if (BASE) {
    for (let i = 0; i < ROUNDS; i++) {
      for (const which of i % 2 ? ["baseline", "branch"] : ["branch", "baseline"]) {
        build = which;
        await load();
        await sw(A, null); await sw(B, A);
        log({step: "compare", build, round: i, ...(await sw(A, B))});
        if (i === 0) {
          await sw(B, A);
          evalJs(`openPanel(${JSON.stringify(A.sid)}, null, 'conversation'); 1`);
          await sleep(80);
          await shot(`switch-80ms-${which}`);
        }
      }
    }
    build = "branch";
    await load();
  }

  // Each placement: a pick keeps Conversation, the size stays, no second opening.
  for (const place of ["anchored", "floating", "docked"]) {
    await evalJs(`chooseSetting("placement", ${JSON.stringify(place)}).then(() => 1)`);
    await sw(A, null); await sw(B, A);
    log({step: "place", place, ...(await sw(A, B, "pick"))});
    await shot(`place-${place}`);
  }
  await evalJs(`chooseSetting("placement", "floating").then(() => 1)`);
  await sw(A, null);
  const grip = await evalJs(`(() => { const r = document.querySelector('#ctx > .conv-grip-se').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  await send("Input.dispatchMouseEvent", {type: "mousePressed", x: grip[0], y: grip[1], button: "left", clickCount: 1});
  for (let k = 1; k <= 10; k++) await send("Input.dispatchMouseEvent", {type: "mouseMoved", x: grip[0] - 12 * k, y: grip[1] - 6 * k, button: "left"});
  await send("Input.dispatchMouseEvent", {type: "mouseReleased", x: grip[0] - 120, y: grip[1] - 60, button: "left", clickCount: 1});
  await sleep(300);
  log({step: "resized", ...(await sw(B, A, "pick"))});
  await shot("place-resized");
  await viewport(800, 1000);
  await evalJs(`chooseSetting("placement", "anchored").then(() => 1)`);
  await sw(A, null);
  log({step: "narrow", ...(await sw(B, A, "pick"))});
  await shot("place-narrow");
  await viewport(1600, 1000);

  // A cold view after a pick: it loads as before, and typed input reaches its agent.
  if (C) {
    await sw(A, null);
    log({step: "cold pick", ...(await sw(C, A, "pick"))});
    const typed = `echo:switch-input-${Date.now()}`;
    // Toad takes keys once its replay is drawn; the switch gave its textarea the focus.
    const ready = `(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
      const v = f?.contentWindow?.__view, b = v?.terminal?.buffer.active; if (!b) return false;
      let s = ''; for (let i = 0; i < b.length; i++) s += b.getLine(i)?.translateToString(true) || '';
      return !s.includes('Initializing') && f.contentDocument.activeElement?.classList.contains('xterm-helper-textarea'); })()`;
    let waited = 0;
    while (!(await evalJs(ready)) && waited < 30000) { await sleep(250); waited += 250; }
    log({step: "input ready", waitedMs: waited, ready: await evalJs(ready)});
    await send("Input.insertText", {text: typed});
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
    await sleep(4000);
    log({step: "typed", sid: C.sid, typed});
    await shot("cold-pick-typed");
  }
} finally {
  writeFileSync(`${outDir}/switch.json`, JSON.stringify({results, errors}, null, 2));
  if (errors.length) console.log(JSON.stringify({errors}));
  ws.close();
  chrome.kill("SIGTERM");
}

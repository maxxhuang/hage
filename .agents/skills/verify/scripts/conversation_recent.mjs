// Recent text while a Toad view loads (#562): cold, large, empty, failed read, rapid switch with a late read,
// evicted and reconnected views. Times the first visible recent text apart from Toad's readiness and an exact
// prompt receipt in the fake codex log. Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl>
// <cold>:<token> <large>:<token> <empty> <failing> <late>:<token> <other>:<token> <e1> <e2>
// Prints one JSON line per step and writes recent.json; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {readFileSync, writeFileSync, existsSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, ...args] = process.argv.slice(2);
const pair = (a) => { const [sid, token] = a.split(":"); return {sid, token}; };
const [COLD, LARGE] = [pair(args[0]), pair(args[1])];
const [EMPTY, FAILING] = [args[2], args[3]];
const [LATE, OTHER] = [pair(args[4]), pair(args[5])];
const [E1, E2] = [args[6], args[7]];
const all = [COLD.sid, LARGE.sid, EMPTY, FAILING, LATE.sid, OTHER.sid, E1, E2];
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
const LATE_MS = 1500;
// textual.js gives its view to the page, so the script can end its socket. A read for FAILING fails in
// the network; one for LATE answers LATE_MS late.
async function paused({requestId, request, responseStatusCode, responseHeaders}) {
  if (request.url.includes("/recent")) {
    if (request.url.includes(FAILING)) return send("Fetch.failRequest", {requestId, errorReason: "ConnectionRefused"});
    if (request.url.includes(LATE.sid)) await sleep(LATE_MS);
    return send("Fetch.continueRequest", {requestId});
  }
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
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64"));
};
const log = (r) => { console.log(JSON.stringify(r)); results.push(r); };
const check = (step, ok, detail) => { log({step, ok, ...detail}); if (!ok) failures.push(step); };

// In the page: each frame, what the recent text shows and for which session, and the frame on show.
const WATCH = `(() => {
  window.__seen = []; window.__t0 = performance.now();
  const tick = () => {
    const r = document.querySelector('.conv-recent'), hs = [...document.querySelectorAll('.conv-host')].filter((h) => getComputedStyle(h).visibility !== 'hidden');
    const f = hs.length === 1 ? hs[0].querySelector('iframe') : null, v = f?.contentWindow?.hageView;
    const s = {t: performance.now() - window.__t0, picked: ui.picked,
      recent: r ? {sid: r.dataset.sid, text: r.querySelector('.conv-recent-text')?.textContent ?? null,
        note: document.querySelector('.conv-state')?.textContent ?? '', h: r.getBoundingClientRect().height} : null,
      loaded: Boolean(f?.contentDocument?.body?.classList.contains('-loaded')), covered: Boolean(hs[0]?.classList.contains('conv-covered')),
      opacity: f ? getComputedStyle(f).opacity : null, phase: v?.phase || null};
    const last = window.__seen[window.__seen.length - 1];
    if (!last || JSON.stringify({...last, t: 0}) !== JSON.stringify({...s, t: 0})) window.__seen.push(s);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick); return 1; })()`;
const mark = () => evalJs("(() => { const n = window.__seen.length; window.__mark = performance.now() - window.__t0; return n; })()");
const since = (n) => evalJs(`window.__seen.slice(${n}).map((s) => ({...s, t: Math.round(s.t - window.__mark)}))`);
const open = (sid) => evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
async function until(n, test, ms = 30000) {
  const t0 = Date.now();
  for (;;) {
    const seen = await since(n), hit = seen.find(test);
    if (hit) return hit;
    if (Date.now() - t0 > ms) return null;
    await sleep(50);
  }
}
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
const focusToad = () => evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
  f?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
const thread = {};
function sent(sid) {
  if (!existsSync(codexLog)) return [];
  return readFileSync(codexLog, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))
    .filter((m) => m.method === "turn/start" && m.params.threadId === thread[sid])
    .map((m) => m.params.input.filter((i) => i.type === "text").map((i) => i.text).join(""));
}
async function received(sid, text, ms = 10000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms && !sent(sid).includes(text)) await sleep(50);
  const at = Date.now() - t0;
  await sleep(1500);
  return {count: sent(sid).filter((t) => t === text).length, others: all.filter((s) => s !== sid && sent(s).includes(text)).length, receiptMs: at};
}

// One cold or evicted open: time to visible recent text, to Toad shown and taking input, then an exact prompt.
async function opened(step, sid, expect, prompt, png) {
  const n = await mark();
  await open(sid);
  const recent = await until(n, (s) => s.picked === sid && s.recent && s.recent.h > 0, 15000);
  if (png) await shot(png);
  const loaded = await until(n, (s) => s.picked === sid && s.loaded, 30000);
  const ready = await until(n, (s) => s.picked === sid && s.phase === "ready" && !s.covered && s.opacity === "1", 30000);
  const seen = await since(n);
  const coveredUntilReady = seen.every((s) => s.phase === "ready" || !s.loaded || s.covered);
  const out = {sid, previewMs: recent?.t ?? null, pageLoadedMs: loaded?.t ?? null, readyMs: ready?.t ?? null,
    text: recent?.recent.text?.slice(-80) ?? null, textLength: recent?.recent.text?.length ?? null, note: recent?.recent.note ?? null,
    coveredUntilReady, goneWhenReady: Boolean(ready && !ready.recent)};
  let ok = Boolean(recent && ready) && expect(recent.recent) && coveredUntilReady && out.goneWhenReady && recent.t < ready.t;
  if (prompt) {
    await focusToad(); await type(prompt);
    await sleep(500);
    const early = sent(sid).includes(prompt);
    await enter();
    const got = await received(sid, prompt);
    Object.assign(out, {early, ...got});
    ok = ok && !early && got.count === 1 && got.others === 0;
  }
  check(step, ok, out);
  return out;
}

try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Network.enable"); await send("Network.setCacheDisabled", {cacheDisabled: true});
  await send("Fetch.enable", {patterns: [{urlPattern: "*textual.js*", requestStage: "Response"}, {urlPattern: "*/recent*", requestStage: "Request"}]});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  for (const sid of all) thread[sid] = await evalJs(`rowOf(${JSON.stringify(sid)})?.agentSessionId || null`);
  await evalJs(WATCH);
  const stamp = Date.now() % 100000;

  // Cold: the session's last reply shows while Toad starts; typing waits for Toad; Enter sends once.
  // Typed before ready: the prompt is typed while covered, so Toad's held draft is exercised too.
  const n0 = await mark();
  await open(COLD.sid);
  const coldRecent = await until(n0, (s) => s.picked === COLD.sid && s.recent?.text, 15000);
  await sleep(150);
  await shot("cold-recent");
  // Keys typed before textual-serve's page has its input go to the fleet page (#560's known limit).
  const hasInput = await until(n0, (s) => s.picked === COLD.sid && s.loaded, 15000);
  await focusToad();
  const typedWhileLoading = (await since(n0)).at(-1)?.phase !== "ready";
  await type(`echo:${COLD.token} cold ${stamp}`);
  const coldReady = await until(n0, (s) => s.picked === COLD.sid && s.phase === "ready" && !s.covered, 30000);
  await sleep(800);
  const coldEarly = sent(COLD.sid).includes(`echo:${COLD.token} cold ${stamp}`);
  await focusToad(); await enter();
  const coldGot = await received(COLD.sid, `echo:${COLD.token} cold ${stamp}`);
  check("cold: recent text first, Toad replaces it, typed text sends once on Enter",
    Boolean(coldRecent?.recent.text?.includes(COLD.token) && coldReady && coldRecent.t < coldReady.t) && !coldEarly && coldGot.count === 1 && coldGot.others === 0,
    {previewMs: coldRecent?.t, pageLoadedMs: hasInput?.t, readyMs: coldReady?.t, typedWhileLoading, early: coldEarly, ...coldGot, note: coldRecent?.recent.note});
  await shot("cold-ready");

  await opened("large: the end of a long reply, bounded, says the start is cut", LARGE.sid,
    (r) => r.text?.length <= 4000 && r.text.endsWith(`${LARGE.token}-END`) && /earlier part/.test(r.note), null, "large-recent");
  await opened("empty: says there is no assistant text, Toad still starts", EMPTY,
    (r) => r.text === null && /no assistant text/.test(r.note), `plain empty ${stamp}`);
  await opened("failed read: says so, Toad still starts", FAILING,
    (r) => r.text === null && /could not be read/.test(r.note) && /Toad still starts/.test(r.note));

  // Rapid switch: LATE's read answers late; the panel is on OTHER by then and must never show LATE's text.
  const n1 = await mark();
  await open(LATE.sid); await sleep(40); await open(OTHER.sid);
  const other = await until(n1, (s) => s.picked === OTHER.sid && s.recent, 15000);
  await sleep(LATE_MS + 800);
  const rapid = await since(n1);
  const leaks = rapid.filter((s) => s.recent && (s.recent.sid !== s.picked || (s.recent.text || "").includes(LATE.token)));
  check("rapid switch: no other session's recent text, the late read is dropped",
    leaks.length === 0 && Boolean(other?.recent.text?.includes(OTHER.token)), {leaks: leaks.slice(0, 3), otherPreviewMs: other?.t});
  await until(n1, (s) => s.picked === OTHER.sid && s.phase === "ready", 30000);

  // Evicted: three views later COLD's Toad is gone; it opens cold again with its recent text.
  for (const s of [E1, E2]) { await open(s); const k = await mark(); await until(k, (x) => x.picked === s && x.phase === "ready", 30000); }
  const hosts = await evalJs("document.querySelectorAll('.conv-host').length");
  const ev = await opened("evicted: recent text shows again while its new Toad starts", COLD.sid,
    (r) => (r.text || "").includes(COLD.token), `echo:${COLD.token} evicted ${stamp}`);
  check("evicted: COLD's view had been evicted", hosts === 3 && ev.previewMs !== null, {hosts});

  // Reconnect: the socket ends; the new view of the same session shows recent text until ready.
  await sleep(10500);
  const n2 = await mark();
  await evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden').querySelector('iframe');
    f.contentWindow.__view.socket.close(); return 1; })()`);
  const rc = await until(n2, (s) => s.picked === COLD.sid && s.recent?.text, 15000);
  const rcReady = await until(n2, (s) => s.picked === COLD.sid && s.phase === "ready" && !s.covered && !s.recent, 30000);
  await focusToad(); await type(`echo:${COLD.token} reconnect ${stamp}`); await sleep(300); await enter();
  const rcGot = await received(COLD.sid, `echo:${COLD.token} reconnect ${stamp}`);
  check("reconnect: recent text until the new view is ready, then a prompt sends once",
    Boolean(rc && rcReady && rc.t < rcReady.t) && rcGot.count === 1 && rcGot.others === 0, {previewMs: rc?.t, readyMs: rcReady?.t, ...rcGot});
  await shot("reconnect-ready");
  check("no page errors", errors.length === 0, {errors});
} catch (error) {
  failures.push(String(error));
  console.log(JSON.stringify({error: String(error)}));
} finally {
  writeFileSync(`${outDir}/recent.json`, JSON.stringify({results, errors, failures}, null, 2));
  console.log(JSON.stringify({failures, errors: errors.length}));
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = failures.length ? 1 : 0;
}

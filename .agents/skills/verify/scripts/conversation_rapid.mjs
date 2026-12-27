// Rapid switch of Toad views in the Conversation tab (#745): opens A, B, C with no wait between
// clicks. Checks that A took the spare once and B, C came up cold (`server: new`, no missing marks),
// that each view shows only its own token (SMALLTOKEN, MIDTOKEN, DDTOKEN in A, B, C's history), and
// that a typed `say:rapid-…` prompt reaches each session once in the fake codex log.
// Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl> <opens.jsonl> <sidA> <sidB> <sidC>
// Needs HAGE_TRACE_OPENS=1 at `vh up`. BASELINE=1 runs the page without toad-view.js.
// Prints one JSON line per step and writes input.json; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {readFileSync, writeFileSync, existsSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, opensPath, ...sids] = process.argv.slice(2);
const [A, B, C, D, E] = sids;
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
// textual.js gives its view to the page, so the script can end its socket as a lost connection does.
// BASELINE=1 blocks toad-view.js: the page then runs as before #560, to reproduce the old faults.
async function paused({requestId, request, responseStatusCode, responseHeaders}) {
  if (request.url.includes("toad-view.js")) return send("Fetch.failRequest", {requestId, errorReason: "BlockedByClient"});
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
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push(m.params.args.map((a) => a.value ?? a.description).join(" "));
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error" && !/favicon\.ico/.test(m.params.entry.url || "")) errors.push(`${m.params.entry.text} ${m.params.entry.url || ""}`);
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

// The one Toad on show, and its toad-view.js state.
const VIEW = `(() => { const hs = [...document.querySelectorAll('.conv-host')].filter((h) => getComputedStyle(h).visibility !== 'hidden');
  const f = hs.length === 1 ? hs[0].querySelector('iframe') : null, v = f?.contentWindow?.hageView;
  return v ? {phase: v.phase, draft: v.draft, focused: f.contentDocument.activeElement?.className || null} : null; })()`;
const view = async () => evalJs(VIEW) ?? null;
async function until(test, ms = 30000) {
  const t0 = Date.now();
  for (;;) {
    const v = await view();
    if (test(v)) return {...v, waitedMs: Date.now() - t0};
    if (Date.now() - t0 > ms) return {...v, waitedMs: Date.now() - t0, timedOut: true};
    await sleep(50);
  }
}
const open = (sid) => evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
// Keys as a person types them: a keyDown with its text, then a keyUp.
async function type(text) {
  for (const ch of text) {
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: ch, text: ch, unmodifiedText: ch});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: ch});
  }
}
async function key(k, code, vk, modifiers = 0, text) {
  await send("Input.dispatchKeyEvent", {type: "keyDown", key: k, code, windowsVirtualKeyCode: vk, modifiers, ...(text ? {text} : {})});
  await send("Input.dispatchKeyEvent", {type: "keyUp", key: k, code, windowsVirtualKeyCode: vk, modifiers});
}
const enter = () => key("Enter", "Enter", 13, 0, "\r");
const shiftEnter = () => key("Enter", "Enter", 13, 8, "\r");
// A paste as the browser fires it, at the focused field of the Toad on show.
const paste = (text) => evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden').querySelector('iframe');
  const w = f.contentWindow, d = new w.DataTransfer(); d.setData('text/plain', ${JSON.stringify(text)});
  (f.contentDocument.activeElement || f.contentDocument.body).dispatchEvent(new w.ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); return 1; })()`);
// Toad's screen, for a failure's diagnosis only.
const screen = () => evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
  const b = f?.contentWindow?.__view?.terminal?.buffer.active; if (!b) return null; const out = [];
  for (let i = 0; i < b.length; i++) { const l = b.getLine(i)?.translateToString(true).trimEnd(); if (l) out.push(l); } return out.slice(-12).join("\\n"); })()`);
// Each stdin message of the Toad on show since the last call, for a failure's diagnosis only.
const stdin = () => evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
  const s = f?.contentWindow?.__view?.socket; if (!s) return null;
  if (!s.__log) { const o = s.send; s.__log = []; s.send = (d) => { if (d.startsWith('["stdin"')) s.__log.push(JSON.parse(d)[1]); o(d); }; }
  return s.__log.splice(0).join(''); })()`);
const focusToad = () => evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
  f?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);

const thread = {};
// The turns the fake codex got for a session, from its own request log.
function sent(sid) {
  if (!existsSync(codexLog)) return [];
  return readFileSync(codexLog, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))
    .filter((m) => m.method === "turn/start" && m.params.threadId === thread[sid])
    .map((m) => m.params.input.filter((i) => i.type === "text").map((i) => i.text).join(""));
}
async function received(step, sid, text, ms = 10000) {
  const t0 = Date.now();
  let got;
  while (Date.now() - t0 < ms) {
    got = sent(sid).filter((t) => t === text);
    if (got.length) break;
    await sleep(100);
  }
  await sleep(1500);
  const count = sent(sid).filter((t) => t === text).length;
  const others = sids.filter((s) => s !== sid && sent(s).includes(text));
  const ok = count === 1 && others.length === 0;
  check(step, ok, {sid, text, count, others, stdin: await stdin(), ...(ok ? {} : {screen: ((await screen()) || "").split("\n").slice(-5)})});
}
// The live reply, from the session's journal through the page's own API.
async function replied(step, sid, reply) {
  const t0 = Date.now();
  while (Date.now() - t0 < 10000) {
    // The journal stream follows the session: read what is there, then stop.
    const text = await evalJs(`(async () => { const stop = new AbortController(); setTimeout(() => stop.abort(), 1500);
      let out = ''; try { const r = await fetch('/api/sessions/${sid}/journal?since=0', {headers: {'X-Hage-Token': TOKEN}, signal: stop.signal});
        const reader = r.body.getReader(), dec = new TextDecoder();
        for (;;) { const {value, done} = await reader.read(); if (done) break; out += dec.decode(value); } } catch {} return out; })()`);
    if (text.includes(reply)) return check(step, true, {sid, reply});
    await sleep(300);
  }
  check(step, false, {sid, reply});
}

try {
  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Network.enable"); await send("Network.setCacheDisabled", {cacheDisabled: true});
  await send("Fetch.enable", {patterns: [{urlPattern: "*textual.js*", requestStage: "Response"},
    ...(process.env.BASELINE ? [{urlPattern: "*toad-view.js*", requestStage: "Request"}] : [])]});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  // The evicted step needs a count of 3 kept views; the default is 5 (#563).
  await evalJs("chooseSetting('convKeepViews', '3').then(() => settings.convKeepViews)");
  for (const sid of sids) thread[sid] = await evalJs(`rowOf(${JSON.stringify(sid)})?.agentSessionId || null`);
  log({step: "threads", thread});

  // Rapid switch (#745): A, then B, then C, clicked with no wait between clicks and no wait for
  // a record. A's spare is ready at its click; B and C start while the next spare is starting.
  await sleep(4000);
  const TOKENS = ["SMALLTOKEN", "MIDTOKEN", "DDTOKEN"];
  const label = ["A", "B", "C"];
  const stamp = Date.now() % 100000;
  const records = () => (existsSync(opensPath) ? readFileSync(opensPath, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)) : []);
  const before = records().length;
  await open(A); await open(B); await open(C);
  const cReady = await until((v) => v?.phase === "ready", 60000);
  log({step: "rapid: C is on show and ready", ok: cReady?.phase === "ready", waitedMs: cReady?.waitedMs});
  const screenText = () => evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
    const b = f?.contentWindow?.__view?.terminal?.buffer.active; if (!b) return null; const out = [];
    for (let i = 0; i < b.length; i++) { const l = b.getLine(i)?.translateToString(true).trimEnd(); if (l) out.push(l); } return out.join("\\n"); })()`);
  for (const [i, sid] of [A, B, C].entries()) {
    await open(sid);
    await until((v) => v?.phase === "ready", 60000);
    await sleep(1500);
    const text = (await screenText()) || "";
    const others = TOKENS.filter((t, j) => j !== i && text.includes(t));
    const own = text.includes(TOKENS[i]);
    log({step: `screen: ${label[i]} shows its own history only`, ok: own && others.length === 0, own, others});
  }
  for (const [i, sid] of [A, B, C].entries()) {
    await open(sid);
    await until((v) => v?.phase === "ready", 60000);
    await focusToad();
    const text = `say:rapid-${stamp}-${label[i]}`;
    await type(text);
    await enter();
    await received(`rapid: typed input reaches ${label[i]} once`, sid, text);
  }

  // A hidden view's record is posted at its first key (its iframe comes when it is shown), so the
  // records are read after the typed input below.
  let fresh = [];
  for (let t0 = Date.now(); Date.now() - t0 < 30000; ) {
    fresh = records().slice(before);
    if ([A, B, C].every((sid) => fresh.some((o) => o.sessionId === sid))) break;
    await sleep(500);
  }
  const first = (sid) => fresh.find((o) => o.sessionId === sid);
  const shape = (sid) => { const r = first(sid);
    return r ? {server: r.server, view: r.view, reason: r.reason, outcome: r.outcome, missing: r.missing.length, total: r.steps?.total} : null; };
  const shapes = [shape(A), shape(B), shape(C)];
  const spares = fresh.filter((o) => o.server === "spare").length;
  log({step: "rapid: A took the spare once, B and C were cold", ok: shapes[0]?.server === "spare" && shapes[1]?.server === "new" && shapes[2]?.server === "new" && spares === 1 && fresh.every((o) => o.missing.length === 0), A: shapes[0], B: shapes[1], C: shapes[2]});

} catch (error) {
  failures.push(String(error));
  console.log(JSON.stringify({error: String(error)}));
} finally {
  writeFileSync(`${outDir}/input.json`, JSON.stringify({results, errors, failures}, null, 2));
  console.log(JSON.stringify({failures, errors: errors.length}));
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = failures.length ? 1 : 0;
}

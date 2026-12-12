// Typed input to Toad views in the Conversation tab (#560): cold, retained, evicted, reconnected
// and rapidly switched views, a paste and a multi-line prompt. Proof is the fake codex request
// log, never the screen. Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl> <sidA>..<sidE>
// BASELINE=1 runs the page without toad-view.js. Prints one JSON line per step and writes input.json; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {readFileSync, writeFileSync, existsSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, ...sids] = process.argv.slice(2);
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
  const stamp = Date.now() % 100000;

  // Cold: keys typed while the socket connects and Toad replays are held, then put in its prompt.
  await open(A);
  const early = await until((v) => v && v.focused?.includes("xterm-helper-textarea"), 15000);
  const sentBefore = sent(A).length;
  await type(`say:cold-${stamp}`);
  const held = await view();
  check("cold: typed while loading is held, not sent", held?.phase !== "ready" && held?.draft === `say:cold-${stamp}` && sent(A).length === sentBefore,
    {early, held});
  await shot("cold-held");
  const ready = await until((v) => v?.phase === "ready");
  await stdin();
  check("cold: ready", ready?.phase === "ready" && ready?.draft === "", ready);
  await sleep(1000);
  check("cold: a held draft is not sent when Toad becomes ready", !sent(A).includes(`say:cold-${stamp}`), {sent: sent(A)});
  log({step: "cold: screen before Enter", screen: await screen()});
  await enter();
  await received("cold: typed then Enter arrives once", A, `say:cold-${stamp}`);
  await shot("cold-sent");
  await replied("cold: live reply", A, `cold-${stamp}`);
  if (process.env.BASELINE) throw new Error("baseline: the cold step only");

  // Multi-line: Shift+Enter makes a line break; Enter sends both lines as one prompt.
  await type(`say:multi-${stamp}`); await shiftEnter(); await type("second line");
  await enter();
  await received("multi-line arrives once, unchanged", A, `say:multi-${stamp}\nsecond line`);

  // Retained: B is cold, A comes back with its socket; typing goes to A only.
  await open(B);
  await until((v) => v?.phase === "ready");
  await open(A);
  const back = await until((v) => v?.phase === "ready", 5000);
  await focusToad();
  await type(`say:retained-${stamp}`); await enter();
  await received("retained: arrives once in A only", A, `say:retained-${stamp}`);
  check("retained: A came back ready", back.phase === "ready" && back.waitedMs < 2000, back);

  // Rapid switch: D starts loading, gets keys, then C and D again before D is ready.
  await open(D);
  await until((v) => v && v.focused?.includes("xterm-helper-textarea"), 15000);
  await type(`say:rapid-${stamp}`); await shiftEnter(); await paste("held  pasted"); await type(" line");
  await open(C); await sleep(80); await open(D);
  await until((v) => v?.phase === "ready");
  await sleep(800);
  check("rapid: the held draft went to no session by itself", !sids.some((s) => sent(s).some((t) => t.includes(`rapid-${stamp}`))), {});
  await focusToad(); await enter();
  await received("rapid: Enter sends the held typing and paste once, in D only", D, `say:rapid-${stamp}\nheld  pasted line`);

  // Evicted: an unsent prompt in B; three more views evict B (3 kept, set above); its next Toad has it back.
  await open(B);
  await until((v) => v?.phase === "ready");
  await focusToad();
  await type(`say:evicted-${stamp}`);
  await sleep(800);
  for (const s of [C, D, E]) { await open(s); await until((v) => v?.phase === "ready"); }
  const hosts = await evalJs("document.querySelectorAll('.conv-host').length");
  await open(B);
  const evicted = await until((v) => v?.phase === "ready");
  await sleep(1000);
  await shot("evicted-draft-back");
  check("evicted: B was evicted and comes back with no send", hosts === 3 && !sent(B).includes(`say:evicted-${stamp}`), {hosts, evicted});
  await focusToad(); await enter();
  await received("evicted: its kept prompt sends once on Enter", B, `say:evicted-${stamp}`);

  // Reconnect: an unsent prompt, then the socket ends; the view starts again with it.
  await sleep(10500); // past FAILED_WITHIN_MS, so the end means start again, not failed
  await focusToad();
  await type(`say:reconnect-${stamp}`);
  await sleep(800);
  await evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden').querySelector('iframe');
    f.contentWindow.__view.socket.close(); return 1; })()`);
  await sleep(500);
  const again = await until((v) => v?.phase === "ready");
  await sleep(1000);
  check("reconnect: the view starts again, nothing sent", again.phase === "ready" && !sent(B).includes(`say:reconnect-${stamp}`), again);
  await focusToad(); await enter();
  await received("reconnect: the kept prompt sends once on Enter", B, `say:reconnect-${stamp}`);
  await shot("reconnect-sent");
  // Paste in a ready view, then Enter.
  await focusToad();
  await paste(`say:paste-${stamp} with  two spaces`);
  await sleep(300);
  await enter();
  await received("paste then Enter arrives once, unchanged", B, `say:paste-${stamp} with  two spaces`);

  const socketErrors = errors.filter((e) => /CONNECTING|InvalidStateError/.test(e));
  check("no send on a connecting socket", socketErrors.length === 0, {socketErrors});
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

// One cold Conversation tab on a long session (#561): time to the replay's last line on Toad's
// screen and to the view's ready phase, then a typed prompt, proven by the fake codex log.
// Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl> <sid> <last line> <label>
// Prints one JSON line and appends it to <out dir>/replay.jsonl; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {appendFileSync, existsSync, readFileSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, sid, lastLine, label] = process.argv.slice(2);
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
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push(m.params.args.map((a) => a.value ?? a.description).join(" "));
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error") errors.push(m.params.entry.text);
});
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || expression);
  return r.result?.result?.value;
};
// The Toad on show: its phase, and whether its visible rows hold the last line.
const STATE = `(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden');
  const f = h?.querySelector('iframe'), v = f?.contentWindow?.hageView, t = f?.contentWindow?.__view?.terminal;
  let rows = ''; const b = t?.buffer.active;
  if (b) for (let i = b.viewportY; i < b.viewportY + t.rows; i++) rows += (b.getLine(i)?.translateToString(true) || '') + '\\n';
  return {phase: v?.phase || null, shown: rows.includes(${JSON.stringify(lastLine)}), focused: f?.contentDocument?.activeElement?.className || null}; })()`;
function sent(thread) {
  if (!existsSync(codexLog)) return [];
  return readFileSync(codexLog, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))
    .filter((m) => m.method === "turn/start" && m.params.threadId === thread)
    .map((m) => m.params.input.filter((i) => i.type === "text").map((i) => i.text).join(""));
}
const result = {label, sid};
try {
  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Network.enable"); await send("Network.setCacheDisabled", {cacheDisabled: true});
  await send("Fetch.enable", {patterns: [{urlPattern: "*textual.js*", requestStage: "Response"}]});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  const thread = await evalJs(`rowOf(${JSON.stringify(sid)})?.agentSessionId || null`);
  const t0 = Date.now();
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  let state = null;
  while (Date.now() - t0 < 60000 && !(result.visibleMs && result.readyMs)) {
    state = await evalJs(STATE);
    if (state.shown && !result.visibleMs) result.visibleMs = Date.now() - t0;
    if (state.phase === "ready" && !result.readyMs) result.readyMs = Date.now() - t0;
    await sleep(25);
  }
  await evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
    f?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
  // Plain words: Toad runs a prompt that starts with a shell word as a shell command.
  const typed = `Replay input ${label} ${Date.now() % 100000}, with a comma`;
  const before = sent(thread).length;
  const t1 = Date.now();
  for (const ch of typed) {
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: ch, text: ch, unmodifiedText: ch});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: ch});
  }
  await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
  await send("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
  while (Date.now() - t1 < 15000 && !sent(thread).includes(typed)) await sleep(100);
  result.receivedMs = sent(thread).includes(typed) ? Date.now() - t1 : null;
  await sleep(1500);
  const got = sent(thread).slice(before);
  result.received = got;
  result.inputOk = got.length === 1 && got[0] === typed;
  result.state = state;
} catch (error) {
  result.error = String(error);
} finally {
  result.errors = errors;
  result.ok = !!(result.visibleMs && result.readyMs && result.inputOk && !result.error);
  console.log(JSON.stringify(result));
  appendFileSync(`${outDir}/replay.jsonl`, JSON.stringify(result) + "\n");
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = result.ok ? 0 : 1;
}

// A Conversation tab opened while the page's polls are slow (#839). Loads the page, waits idle, lists the
// HTTP requests the page still holds, opens the session's Conversation and times each open-critical request
// (the open POST, the frame document, its assets) until Toad is ready. Run it through
// `slow_polls_proxy.py` to slow the polls. Args: <port> <chrome profile dir> <sid> [idle ms]
// Prints one JSON line per request of the open, then a summary line: readyMs, the slowest open request, the
// requests held at idle, the calls sent on the page socket by method, and the POST /api/rpc count.
import {launchChrome} from "./chrome.mjs";
const [port, chromeDir, sid, idleMs = "8000"] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1600,1000", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const host = new URL(wsUrl).host;
const targets = await (await fetch(`http://${host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiting = new Map();
const send = (method, params = {}, sessionId) => new Promise((r) => {
  waiting.set(++id, r); ws.send(JSON.stringify({id, method, params, ...(sessionId && {sessionId})}));
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pathOf = (url) => url.replace(/^[a-z]+:\/\/[^/]+/, "");
const critical = (url) => url === "/api/conversation" || url.startsWith("/conversation/") || url.includes("toad-view");
const inflight = new Map();
const log = [];
const socketCalls = {};
let httpRpc = 0;
const t0 = Date.now();
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
  const p = m.params;
  if (m.method === "Network.requestWillBeSent" && p.request.url.includes(`:${port}`)) {
    const url = pathOf(p.request.url);
    if (url === "/api/rpc") httpRpc++;
    inflight.set(p.requestId, {url, at: p.timestamp, type: p.type});
    log.push({ev: "send", t: Date.now() - t0, url: url.slice(0, 80), type: p.type, busy: inflight.size - 1});
  }
  if (m.method === "Network.responseReceived" && inflight.has(p.requestId)) {
    const r = inflight.get(p.requestId);
    r.headers = true;
    if (critical(r.url)) log.push({ev: "resp", t: Date.now() - t0, url: r.url.slice(0, 80), ms: Math.round((p.timestamp - r.at) * 1000)});
  }
  if ((m.method === "Network.loadingFinished" || m.method === "Network.loadingFailed") && inflight.has(p.requestId)) {
    inflight.delete(p.requestId);
  }
  if (m.method === "Network.webSocketFrameSent") {
    const said = p.response?.payloadData || "";
    const kind = /"method":"([^"]+)"/.exec(said)?.[1] || (said.includes('"follow"') ? "(follow)" : said.includes('"subscribe"') ? "(subscribe)" : null);
    if (kind) socketCalls[kind] = (socketCalls[kind] || 0) + 1;
  }
  if (m.method === "Target.attachedToTarget") {
    send("Network.enable", {}, p.sessionId);
    send("Runtime.runIfWaitingForDebugger", {}, p.sessionId);
  }
});
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || expression);
  return r.result?.result?.value;
};
await send("Network.enable");
await send("Page.enable"); await send("Runtime.enable");
await send("Target.setAutoAttach", {autoAttach: true, waitForDebuggerOnStart: true, flatten: true});
await send("Emulation.setFocusEmulationEnabled", {enabled: true});
await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')").catch(() => false)); i++) await sleep(500);
await sleep(+idleMs);
const heldAtIdle = [...inflight.values()].map((r) => `${r.type} ${r.url.slice(0, 70)}`);
const mark = log.length;
const o0 = Date.now();
await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
const PHASE = `(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
  return h?.querySelector('iframe')?.contentWindow?.hageView?.phase || null; })()`;
let phase = null;
while (Date.now() - o0 < 120000 && (phase = await evalJs(PHASE).catch(() => null)) !== "ready" && phase !== "failed") await sleep(50);
const readyMs = Date.now() - o0;
const opened = log.slice(mark);
for (const l of opened) console.log(JSON.stringify(l));
const slowest = opened.filter((l) => l.ev === "resp").reduce((a, l) => (l.ms > a.ms ? l : a), {ms: 0, url: null});
console.log(JSON.stringify({phase, readyMs, slowestOpenMs: slowest.ms, slowestOpenUrl: slowest.url, heldAtIdle, socketCalls, httpRpc}));
process.exit(phase === "ready" ? 0 : 1);

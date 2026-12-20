// Opens one session's Conversation view in headless Chrome and holds it until <hold file> exists.
// node toad_group_end_open.mjs <port> <token> <session id> <chrome dir> <hold file> <end: 1|0>
// end=1: after the hold, POST /api/conversation/end for the view (what the page does for a session hage no longer drives).
import {launchChrome} from "./chrome.mjs";
import {existsSync} from "node:fs";
const [port, token, session, chromeDir, holdFile, end] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1200,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 60000);
});
const base = new URL(wsUrl);
const targets = await (await fetch(`http://${base.host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;
const rows = () => evalJs(`[...document.querySelectorAll('.xterm-rows > div')].map(r => r.textContent)`);
const post = (path, body) => evalJs(`fetch(${JSON.stringify(path)}, {method: 'POST', headers: {'Content-Type': 'application/json',
  'X-Hage-Token': ${JSON.stringify(token)}}, body: ${JSON.stringify(JSON.stringify(body))}}).then(r => r.text())`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(4000);
  const reply = JSON.parse(await post("/api/conversation", {sessionId: session}));
  const url = reply.result?.url;
  if (!url) throw new Error(`no conversation url: ${JSON.stringify(reply)}`);
  const view = url.split("/")[2];
  await send("Page.navigate", {url: `http://127.0.0.1:${port}${url}`});
  let ready = false;
  for (let i = 0; i < Number(process.env.READY_WAIT_S ?? 120) && !ready; i++) {
    await sleep(1000);
    ready = ((await rows()) || []).some((t) => t.includes("live from here"));
  }
  console.log(JSON.stringify({event: "shown", view, ready}));
  while (!existsSync(holdFile)) await sleep(500);
  if (end === "1") console.log(JSON.stringify({event: "ended", reply: await post("/api/conversation/end", {view})}));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}

// Opens each session's Conversation view in turn in one headless Chrome tab, then closes Chrome,
// so every view parks with its Toad running. Prints {"<session id>": "<view url>", ...}.
// node toad_stall_open.mjs <port> <token> <chrome dir> <sid,sid,...>
import {launchChrome} from "./chrome.mjs";
const [port, token, chromeDir, sidList] = process.argv.slice(2);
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
const opened = {};
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(4000);
  for (const sid of sidList.split(",")) {
    const reply = JSON.parse(await post("/api/conversation", {sessionId: sid}));
    const url = reply.result?.url;
    if (!url) throw new Error(`no conversation url for ${sid}: ${JSON.stringify(reply)}`);
    await send("Page.navigate", {url: `http://127.0.0.1:${port}${url}`});
    let ready = false;
    for (let i = 0; i < 120 && !ready; i++) {
      await sleep(1000);
      ready = ((await rows()) || []).some((t) => t.includes("live from here"));
    }
    if (!ready) throw new Error(`${sid}: Toad did not show the replay end`);
    opened[sid] = url;
    await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
    await sleep(2000);
  }
  console.log(JSON.stringify(opened));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}

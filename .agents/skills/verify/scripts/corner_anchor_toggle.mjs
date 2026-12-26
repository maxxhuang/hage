// Corner anchor (#1217), concern 12: <port> <chrome profile dir> <out dir> <state>.
// Loads the page and counts the start and clear marks and the corner groups; the walk runs it with
// session-node on, off, and on again, and a reload keeps one of each mark per session. With EXT=<id> it also
// counts that extension's marks (skill-beads).
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, state] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`, "--remote-debugging-port=0", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map();
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const js = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true})).result?.result?.value;
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await new Promise((r) => setTimeout(r, 7000));
  const count = (sel) => js(`document.querySelectorAll(${JSON.stringify(sel)}).length`);
  const out = {state, start: await count(".xmark[data-mark=start]"), clear: await count(".xmark[data-mark=clear]"),
    corners: await count(".xcorner"),
    ...(process.env.EXT ? {[process.env.EXT]: await count(`.xmark[data-ext="${process.env.EXT}"]`)} : {}),
    duplicates: await js(`(() => { const seen = new Set(); let dup = 0; for (const m of document.querySelectorAll('.xcol .xmark')) {
      const k = m.closest('.xcorner').dataset.sid + m.closest('.xcorner').dataset.corner + m.dataset.ext + m.dataset.reg + (m.dataset.mark || m.dataset.more);
      if (seen.has(k)) dup++; seen.add(k); } return dup; })()`)};
  writeFileSync(`${outDir}/toggle-${state}.json`, JSON.stringify(out));
  console.log(JSON.stringify(out));
} finally { ws.close(); chrome.kill(); }

// Cold Conversation opens in one browser tab, for the open trace (#742). Needs an instance
// started with `--env HAGE_TRACE_OPENS=1`. Kept conversations is set to 1, so each switch ends
// the view before it and every open is cold. For each round and each session: open its
// Conversation tab, wait until Toad takes input, type one key and Backspace (the first keystroke
// ends the record), wait for hage web's record, then wait <gap ms> so that a session's server
// ends its 30 s idle grace before its next open. With AGAIN=<n>, n more rounds of a reload
// and a new page load right after each session's view (see below).
// Args: <port> <chrome profile dir> <out dir> <opens.jsonl> <rounds> <gap ms> <label>=<sid>...
// Writes <out dir>/trace-run.jsonl (one line per open); exits 1 when an open has no record.
import {launchChrome} from "./chrome.mjs";
import {appendFileSync, existsSync, readFileSync} from "node:fs";
const [port, chromeDir, outDir, opensPath, rounds, gap, ...pairs] = process.argv.slice(2);
const sessions = pairs.map((p) => p.split("="));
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
const records = () => (existsSync(opensPath) ? readFileSync(opensPath, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)) : []);
const PHASE = `(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
  return h?.querySelector('iframe')?.contentWindow?.hageView?.phase || null; })()`;
const key = async (k, text) => {
  await send("Input.dispatchKeyEvent", {type: "keyDown", key: k, ...(text ? {text, unmodifiedText: text} : {windowsVirtualKeyCode: 8, code: k})});
  await send("Input.dispatchKeyEvent", {type: "keyUp", key: k});
};
let failed = 0;
const pageReady = async () => {
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')").catch(() => false)); i++) await sleep(500);
};
// One open of the session's Conversation tab, to its record; `kind` names what came before it.
async function openOnce(round, label, sid, kind) {
  const before = records().length;
  const t0 = Date.now();
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  let phase = null;
  while (Date.now() - t0 < 90000 && (phase = await evalJs(PHASE).catch(() => null)) !== "ready" && phase !== "failed") await sleep(25);
  const readyMs = Date.now() - t0;
  await evalJs(`(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
    h?.querySelector('iframe')?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
  await key("x", "x");
  await sleep(300);
  await key("Backspace");
  while (Date.now() - t0 < 120000 && records().length === before) await sleep(100);
  const record = records().slice(before).find((r) => r.sessionId === sid) || null;
  if (!record) failed += 1;
  const line = {round, kind, label, sid, phase, readyMs, openId: record?.openId || null, reason: record?.reason || null,
    server: record?.server || null, missing: record?.missing || null, errors: errors.splice(0)};
  console.log(JSON.stringify(line));
  appendFileSync(`${outDir}/trace-run.jsonl`, JSON.stringify(line) + "\n");
}
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await pageReady();
  await evalJs("chooseSetting('convKeepViews', '1').then(() => settings.convKeepViews)");
  for (let round = 1; round <= +rounds; round++) {
    for (const [label, sid] of sessions) {
      await openOnce(round, label, sid, "switch");
      await sleep(+gap);
    }
  }
  // AGAIN=<n>: n rounds of a page reload and of a new page load (as a new tab) right after the
  // session was on show, so its server is still up: the opens a hage-web-owned view (#743) saves.
  for (let round = 1; round <= +(process.env.AGAIN || 0); round++) {
    for (const [label, sid] of sessions) {
      // Each open leaves the session's view on show for the next page load.
      await openOnce(round, label, sid, "warm-up");
      for (const kind of ["reload", "new-page"]) {
        if (kind === "reload") await send("Page.reload", {ignoreCache: false});
        else await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
        await sleep(1000);
        await pageReady();
        await openOnce(round, label, sid, kind);
      }
      await sleep(+gap);
    }
  }
} finally {
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = failed ? 1 : 0;
}

// Soak of the Conversation tab's kept views (#747): one browser tab visits each session in turn
// (a view on show, a key typed in it, the browser's latency in views.jsonl), and each session gets
// a prompt every 2 min so that its Toad takes live updates. Needs an instance started with
// `--env HAGE_TRACE_OPENS=1`. Kept conversations stays at its default (5).
// Args: <port> <chrome profile dir> <out dir> <vh> <opens.jsonl> <duration s> <label>=<sid>...
// Writes <out dir>/soak-visits.jsonl (one line per visit and prompt failure).
import {execFile} from "node:child_process";
import {launchChrome} from "./chrome.mjs";
import {appendFileSync, existsSync, readFileSync} from "node:fs";
const [port, chromeDir, outDir, vh, opensPath, durationS, ...pairs] = process.argv.slice(2);
const sessions = pairs.map((p) => p.split("="));
const TICK_MS = 60000, PROMPT_MS = 120000, PROMPT = process.env.PROMPT || "output:1000";
const deadline = Date.now() + +durationS * 1000;
const log = (o) => appendFileSync(`${outDir}/soak-visits.jsonl`, JSON.stringify({at: Date.now(), ...o}) + "\n");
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
const waiting = new Map();
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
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
const vhRun = (args) => new Promise((res) => execFile(vh, args, {env: process.env, timeout: 120000}, (err, stdout, stderr) => res({ok: !err, out: stdout.trim().split("\n").pop(), err: err ? String(stderr).slice(0, 300) : ""})));
const busy = new Map();
async function prompts() {
  for (const [label, sid] of sessions) {
    if (busy.get(sid)) continue;
    busy.set(sid, true);
    vhRun(["hage", "prompt", sid, PROMPT]).then((r) => { busy.set(sid, false); if (!r.ok) log({kind: "prompt-failed", label, err: r.err}); });
  }
}
async function visit(label, sid) {
  const t0 = Date.now();
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  let phase = null;
  while (Date.now() - t0 < 90000 && (phase = await evalJs(PHASE).catch(() => null)) !== "ready" && phase !== "failed") await sleep(25);
  const readyMs = Date.now() - t0;
  await evalJs(`(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
    h?.querySelector('iframe')?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`).catch(() => {});
  const before = records().length;
  await key("x", "x");
  await sleep(300);
  await key("Backspace");
  while (Date.now() - t0 < 150000 && records().length === before) await sleep(100);
  log({kind: "visit", label, sid, phase, readyMs, traced: records().length > before});
}
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await sleep(4000);
  await prompts();
  const promptTimer = setInterval(() => { if (Date.now() < deadline) prompts(); }, PROMPT_MS);
  let i = 0;
  while (Date.now() < deadline) {
    const [label, sid] = sessions[i % sessions.length];
    await visit(label, sid).catch((e) => log({kind: "visit-error", label, err: String(e).slice(0, 200)}));
    i += 1;
    await sleep(Math.max(0, TICK_MS - 1000));
  }
  clearInterval(promptTimer);
  log({kind: "done", visits: i});
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}

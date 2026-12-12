// Reload reason (#796). Needs an instance started with `--env HAGE_TRACE_OPENS=1`, and two sessions
// that were never opened since hage web started. Opens A, reloads, opens B (no kept view: reason
// `never-opened`), reloads, opens A again (its view is kept: reason `reload`, view `reattached`).
// Args: <port> <chrome profile dir> <out dir> <opens.jsonl> <sidA> <sidB>
// Writes <out dir>/reload-run.jsonl and reload-check.json; exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync} from "node:fs";
const [port, chromeDir, outDir, opensPath, sidA, sidB] = process.argv.slice(2);
mkdirSync(outDir, {recursive: true});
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
const pageReady = async () => {
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')").catch(() => false)); i++) await sleep(500);
};
const log = [];
async function openOnce(label, sid, kind) {
  const before = records().length;
  const t0 = Date.now();
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  let phase = null;
  while (Date.now() - t0 < 90000 && (phase = await evalJs(PHASE).catch(() => null)) !== "ready" && phase !== "failed") await sleep(25);
  await evalJs(`(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
    h?.querySelector('iframe')?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
  await key("x", "x");
  await sleep(300);
  await key("Backspace");
  while (Date.now() - t0 < 120000 && records().length === before) await sleep(100);
  const record = records().slice(before).find((r) => r.sessionId === sid) || null;
  const line = {label, kind, sid, phase, openId: record?.openId || null, reason: record?.reason || null,
    view: record?.view || null, server: record?.server || null, missing: record?.missing || null,
    total: record?.steps?.total ?? null, clock: record?.clock || null, errors: errors.splice(0)};
  console.log(JSON.stringify(line));
  log.push(line);
  appendFileSync(`${outDir}/reload-run.jsonl`, JSON.stringify(line) + "\n");
}
let code = 0;
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  await pageReady();
  await openOnce("A-first", sidA, "first page load");
  await send("Page.reload", {ignoreCache: false});
  await sleep(1500);
  await pageReady();
  await openOnce("B-after-reload", sidB, "reload, no kept view of B");
  await send("Page.reload", {ignoreCache: false});
  await sleep(1500);
  await pageReady();
  await openOnce("A-after-reload", sidA, "reload, A kept");
  const want = [["never-opened", "spare"], ["never-opened", "spare"], ["reload", "reattached"]];
  const got = log.map((l) => [l.reason, l.view]);
  const ok = JSON.stringify(got) === JSON.stringify(want) && log.every((l) => l.clock === "hage-web" && !l.missing?.length && l.total > 0);
  writeFileSync(`${outDir}/reload-check.json`, JSON.stringify({want, got, ok, lines: log}, null, 2));
  console.log(ok ? "CHECK OK" : `CHECK FAILED got=${JSON.stringify(got)}`);
  code = ok ? 0 : 1;
} finally {
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = code;
}

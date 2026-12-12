// Typed input while a latest-first replay fills in (#746). One browser tab, Kept conversations 1,
// so each open is cold. Per round and session: open the Conversation tab, wait until Toad takes
// input, type a unique `say:` prompt with its Enter, and wait for the fake codex log to show it. The
// proof is the log: one `turn/start` with the text, and the reply drawn on the Toad screen under it
// (`replyRows` is 2: the prompt and the reply). The open record (opens.jsonl, needs
// HAGE_TRACE_OPENS=1) must show the key taken before the fill was done (`keyTaken` < `fillDone`).
// Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl> <opens.jsonl> <rounds> <gap ms> <label>=<sid>...
// Writes <out dir>/fill-run.jsonl (one line per open); exits 1 when a prompt is missing, doubled,
// or not typed while the fill ran.
import {launchChrome} from "./chrome.mjs";
import {appendFileSync, existsSync, readFileSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, opensPath, rounds, gap, ...pairs] = process.argv.slice(2);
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
const lines = (path) => (existsSync(path) ? readFileSync(path, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)) : []);
const PHASE = `(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
  return h?.querySelector('iframe')?.contentWindow?.hageView?.phase || null; })()`;
// Keys as a person types them: a keyDown with its text, then a keyUp.
const typeText = async (text) => {
  for (const ch of text) {
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: ch, text: ch, unmodifiedText: ch});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: ch});
  }
};
const enter = async () => {
  await send("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
  await send("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
};
// The rows of the Toad on show that carry the marker: the typed prompt and the reply, 2 when both are drawn.
const shownRows = (marker) => evalJs(`(() => { const host = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
  const rows = [...(host?.querySelector('iframe')?.contentDocument?.querySelectorAll('.xterm-rows > div') || [])];
  return rows.filter((r) => r.textContent.includes(${JSON.stringify(marker)})).length; })()`).catch(() => 0);
const sent = (text) => lines(codexLog).filter((l) => JSON.stringify(l).includes(text)).length;
let failed = 0;
const pageReady = async () => {
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')").catch(() => false)); i++) await sleep(500);
};
async function openOnce(round, label, sid) {
  const marker = `Fill ${round} ${label} ${Date.now()}`;
  const text = `say:${marker}`;
  const before = lines(opensPath).length;
  const t0 = Date.now();
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  let phase = null;
  while (Date.now() - t0 < 90000 && (phase = await evalJs(PHASE).catch(() => null)) !== "ready" && phase !== "failed") await sleep(10);
  const readyMs = Date.now() - t0;
  await evalJs(`(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
    h?.querySelector('iframe')?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
  await typeText(text);
  await enter();
  let seen = 0;
  while (Date.now() - t0 < 120000 && (seen = sent(text)) === 0) await sleep(50);
  await sleep(2000);
  const doubled = sent(text);
  let replyRows = 0;
  while (Date.now() - t0 < 150000 && (replyRows = await shownRows(marker)) < 2) await sleep(250);
  // The open's record names the key and the fill's end, in the open's clock.
  while (Date.now() - t0 < 120000 && lines(opensPath).length === before) await sleep(100);
  const record = lines(opensPath).slice(before).find((r) => r.sessionId === sid) || null;
  const marks = record?.marks || {};
  const duringFill = marks.keyTaken !== undefined && marks.fillDone !== undefined && marks.keyTaken < marks.fillDone;
  const ok = seen === 1 && doubled === 1 && duringFill && replyRows >= 2;
  if (!ok) failed += 1;
  const line = {round, label, sid, phase, readyMs, prompts: doubled, typedText: text, duringFill, replyRows,
    keyTaken: marks.keyTaken ?? null, fillDone: marks.fillDone ?? null, told: marks.told ?? null,
    missing: record?.missing ?? null, errors: errors.splice(0)};
  console.log(JSON.stringify(line));
  appendFileSync(`${outDir}/fill-run.jsonl`, JSON.stringify(line) + "\n");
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
      await openOnce(round, label, sid);
      await sleep(+gap);
    }
  }
} finally {
  ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = failed ? 1 : 0;
}

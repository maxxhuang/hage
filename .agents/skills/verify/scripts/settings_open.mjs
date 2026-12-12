// Settings opens where it can be seen, in every view, from a scrolled page:
//   node settings_open.mjs <port> <chrome profile dir> [view ...]
// The page's HTTP session.list answers are padded to ROWS (1100) rows, copies of the instance's first
// session, so the Lanes, Ledger and Artifacts views are long enough to scroll. Per view: open it,
// scroll to 400 px, then press Settings N (3) times with the mouse. An odd press must show the panel
// with its top inside the window and on top; an even press must close it.
// Prints one JSON line per view; exits 1 when a press missed the button or the panel was out of sight.
import {launchChrome} from "./chrome.mjs";
const [port, chromeDir, ...asked] = process.argv.slice(2);
const VIEWS = asked.length ? asked : ["constellation", "lanes.lanes", "ledger.ledger", "scheduler.schedules", "artifacts.list"];
const ROWS = Number(process.env.ROWS || 1100), N = Number(process.env.N || 3);

// Runs in the page before its own scripts. The page socket is refused, so the page reads over HTTP.
const PAD = `(() => {
  const RealSocket = window.WebSocket;
  window.WebSocket = function (url, ...rest) {
    if (!String(url).includes("/api/page/ws")) return new RealSocket(url, ...rest);
    const refused = {readyState: 0, send() {}, close() {}};
    setTimeout(() => { refused.readyState = 3; refused.onclose?.({code: 1006}); });
    return refused;
  };
  const realFetch = window.fetch.bind(window);
  window.fetch = async (path, opts) => {
    const reply = await realFetch(path, opts);
    if (String(path) !== "/api/rpc" || !opts?.body) return reply;
    const body = JSON.parse(opts.body);
    if (body.method !== "session.list") return reply;
    const said = await reply.json();
    let base = said.result.sessions[0];
    if (!base) {
      const all = await realFetch(path, {...opts, body: JSON.stringify({...body, params: {...body.params, span: "all", tempCwd: "show"}})});
      base = (await all.json()).result.sessions[0];
    }
    const now = Date.now() / 1000;
    for (let i = 0; base && i < ${ROWS}; i++) {
      said.result.sessions.push({...base, sessionId: "s_pad" + String(i).padStart(7, "0"), name: "pad " + i,
        origin: "adopted", cwd: "/tmp/work/proj" + (i % 70), tempCwd: false, live: i < 40,
        liveness: i < 40 ? "alive" : "exited", lastActivityAt: now - i * 5000, createdAt: now - i * 5000 - 3600});
    }
    return new Response(JSON.stringify(said), {status: reply.status, headers: {"Content-Type": "application/json"}});
  };
})();`;

const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1440,900", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map(); const errors = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description?.split("\n")[0]);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
});
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const js = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;

const BUTTON = `[...document.querySelectorAll("button")].find((b) => b.textContent === "Settings")`;
// The button's centre, brought into the window first as a person would scroll to it.
const TARGET = `(() => { const b = ${BUTTON}; let r = b.getBoundingClientRect();
  if (r.top < 0 || r.bottom > innerHeight) { b.scrollIntoView({block: "nearest"}); r = b.getBoundingClientRect(); }
  const x = r.x + r.width / 2, y = r.y + r.height / 2, at = document.elementFromPoint(x, y);
  return {x, y, hit: Boolean(at && b.contains(at))}; })()`;
const PANEL = `(() => { const el = document.getElementById("settings"); if (!el) return null;
  const r = el.getBoundingClientRect(), at = document.elementFromPoint(r.x + r.width / 2, Math.max(1, r.y + 10));
  return {top: Math.round(r.top), scrollY: Math.round(scrollY), onTop: r.top >= 0 && r.top < innerHeight && Boolean(at && el.contains(at))}; })()`;

let failed = false;
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
  await send("Page.addScriptToEvaluateOnNewDocument", {source: PAD});
  for (const view of VIEWS) {
    await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=${encodeURIComponent(view)}`});
    await sleep(6000);
    await js("scrollTo(0, 400)");
    await sleep(600);
    const report = {view: await js("document.body.dataset.view"), scrolledTo: await js("Math.round(scrollY)"), presses: []};
    for (let i = 1; i <= N; i++) {
      const t = await js(TARGET);
      if (!t?.hit) { report.presses.push({i, missed: true}); failed = true; continue; }
      await send("Input.dispatchMouseEvent", {type: "mouseMoved", x: t.x, y: t.y});
      await send("Input.dispatchMouseEvent", {type: "mousePressed", x: t.x, y: t.y, button: "left", clickCount: 1});
      await sleep(120);
      await send("Input.dispatchMouseEvent", {type: "mouseReleased", x: t.x, y: t.y, button: "left", clickCount: 1});
      await sleep(600);
      const panel = await js(PANEL);
      const ok = i % 2 ? Boolean(panel?.onTop) : panel === null;
      if (!ok) failed = true;
      report.presses.push({i, ok, panel});
    }
    console.log(JSON.stringify(report));
  }
  if (errors.length) { failed = true; console.log(JSON.stringify({errors})); }
} finally {
  ws.close();
}
process.exit(failed ? 1 : 0);

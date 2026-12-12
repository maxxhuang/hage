// Kept Toad views owned by hage web (#743), in headless Chrome. Needs an instance started with
// `--env HAGE_TRACE_OPENS=1`. Steps, each in its own browser tab:
//   1. count: one tab opens A B C D E F A (Kept conversations 5). The second A is a new view: the
//      oldest hidden view (A) ended for the count, and the tab says so (reason evicted-count).
//   2. reattach: that tab closes (its views park, their Toads run on); a second tab opens C. C is
//      handed back (view reattached, no replay) and takes exact typed input once.
//   3. two tabs: the second tab opens C while the first shows it: a new view on the same server,
//      and each tab's input reaches the agent once.
// Args: <port> <chrome profile dir> <out dir> <opens.jsonl> <fake-codex.jsonl> <A,B,C,D,E,F sids>
// Writes <out dir>/reattach-run.json. Exits 1 when a check fails.
import {launchChrome} from "./chrome.mjs";
import {existsSync, readFileSync, writeFileSync} from "node:fs";
import {execSync} from "node:child_process";
const [port, chromeDir, outDir, opensPath, fakeLog, sidList] = process.argv.slice(2);
const [A, B, C, D, E, F] = sidList.split(",");
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1600,1000", "about:blank"]);
const devtools = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(`http://127.0.0.1:${new URL(m[1]).port}`); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const records = () => (existsSync(opensPath) ? readFileSync(opensPath, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)) : []);
const turnsWith = (text) => (existsSync(fakeLog) ? readFileSync(fakeLog, "utf8").split("\n").filter((l) => l.includes(text)).length : 0);
// The process groups of this instance: one per server, with its proxies and apps, by exact pid
// and pgid from `ps`. Read before and after each open, so each eviction shows what it ended.
const HOME_DIR = `${process.env.HV_ROOT}/h`;
// A Toad server's own command line does not name the home, so a group is found by its proxies
// and apps, and then kept while its server (`toad acp --serve`, pid = pgid) is still there.
let known = new Set();
let missed = [];
function groups() {
  missed = [];
  const rows = execSync("ps -A -o pid=,ppid=,pgid=,command=", {encoding: "utf8", timeout: 10000}).split("\n")
    .map((l) => l.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/)).filter(Boolean)
    .map((m) => ({pid: +m[1], pgid: +m[3], cmd: m[4]}));
  const home = new Set(rows.filter((r) => r.cmd.includes(HOME_DIR)).map((r) => r.pgid));
  const out = {};
  for (const pgid of new Set([...home, ...known])) {
    const g = rows.filter((r) => r.pgid === pgid);
    const server = g.some((r) => r.pid === pgid && r.cmd.includes("toad acp --serve"));
    if (!server) {
      if (known.has(pgid)) missed.push({pgid, lines: g.map((r) => `${r.pid} ${r.pgid} ${r.cmd.slice(0, 80)}`)});
      continue;
    }
    const proxies = g.filter((r) => r.pid !== pgid && / -m hage --home .* acp-proxy /.test(r.cmd) && !r.cmd.startsWith("sh "));
    const views = g.filter((r) => r.pid !== pgid && !proxies.includes(r) && !r.cmd.includes("acp-proxy"));
    out[pgid] = {
      sid: proxies[0] ? proxies[0].cmd.split(" ").pop() : null,
      server: true,
      proxies: proxies.length,
      apps: views.length,
    };
  }
  known = new Set(Object.keys(out).map(Number));
  return out;
}
const cleanup = [];
const snap = (label) => cleanup.push({label, at: Date.now(), groups: groups(), missed});

const checks = [];
const check = (name, ok, detail = null) => { checks.push({name, ok: Boolean(ok), detail}); console.log(`${ok ? "ok  " : "FAIL"} ${name}`, detail ?? ""); };

// One CDP page: its own websocket, its own errors.
async function page(target) {
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));
  let id = 0;
  const waiting = new Map(), errors = [];
  const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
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
  const key = async (k, text) => {
    await send("Input.dispatchKeyEvent", {type: "keyDown", key: k, ...(text ? {text, unmodifiedText: text} : {windowsVirtualKeyCode: k === "Enter" ? 13 : 8, code: k})});
    await send("Input.dispatchKeyEvent", {type: "keyUp", key: k});
  };
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  const PHASE = `(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
    return h?.querySelector('iframe')?.contentWindow?.hageView?.phase || null; })()`;
  return {
    id: target.id, errors,
    async open(url) {
      await send("Page.navigate", {url});
      for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')").catch(() => false)); i++) await sleep(500);
    },
    // Opens the session's Conversation tab, waits until Toad takes input, and types one key and a
    // Backspace (the first key ends the open's record). Returns that record.
    async openOnce(sid) {
      const before = records().length;
      await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
      const t0 = Date.now();
      let phase = null;
      while (Date.now() - t0 < 90000 && (phase = await evalJs(PHASE).catch(() => null)) !== "ready" && phase !== "failed") await sleep(25);
      await evalJs(`(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
        h?.querySelector('iframe')?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
      await key("x", "x"); await sleep(300); await key("Backspace");
      while (Date.now() - t0 < 120000 && records().length === before) await sleep(100);
      return records().slice(before).find((r) => r.sessionId === sid) || null;
    },
    // Types a prompt and Enter into the focused Toad.
    async prompt(text) {
      await evalJs(`(() => { const h = [...document.querySelectorAll('.conv-host')].find((h) => !h.classList.contains('conv-parked'));
        h?.querySelector('iframe')?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
      await send("Input.insertText", {text});
      await sleep(200);
      await key("Enter", "\r");
      await sleep(2500);
    },
    async shot(path) {
      const r = await send("Page.captureScreenshot", {format: "png"});
      writeFileSync(path, Buffer.from(r.result.data, "base64"));
    },
    close: () => fetch(`${devtools}/json/close/${target.id}`).catch(() => {}),
    ws,
  };
}
async function newTab(url) {
  const target = await (await fetch(`${devtools}/json/new?about:blank`, {method: "PUT"})).json();
  const p = await page(target);
  await p.open(url);
  return p;
}
const log = {steps: {}};
const root = `http://127.0.0.1:${port}/`;
let t1 = null, t2 = null, t3 = null;
try {
  // 1. count: A B C D E F A in one tab.
  const [first] = (await (await fetch(`${devtools}/json`)).json()).filter((t) => t.type === "page");
  t1 = await page(first);
  await t1.open(root);
  const opens = [];
  const names = {[A]: "A", [B]: "B", [C]: "C", [D]: "D", [E]: "E", [F]: "F"};
  for (const sid of [A, B, C, D, E, F, A]) {
    snap(`before ${names[sid] ?? "A again"}`);
    opens.push(await t1.openOnce(sid));
    snap(`after ${names[sid] ?? "A again"}`);
  }
  // The server of an ended view stops after the 30 s idle grace.
  await sleep(35000);
  snap("35 s after the last open");
  log.steps.count = opens.map((r) => ({view: r?.view, reason: r?.reason, server: r?.server, sid: r?.sessionId}));
  check("count: the first five and F are new views", opens.slice(0, 6).every((r) => r?.view === "new"));
  check("count: the second A is a new view, as its first one was evicted", opens[6]?.view === "new", opens[6]?.view);
  check("count: the second A says it was ended for the count", opens[6]?.reason === "evicted-count", opens[6]?.reason);

  // 2. reattach: close tab 1, then a second tab opens C (it stayed parked).
  await t1.close();
  await sleep(1500);
  t2 = await newTab(root);
  const c = await t2.openOnce(C);
  log.steps.reattach = {view: c?.view, server: c?.server, missing: c?.missing, marks: Object.keys(c?.marks || {})};
  check("reattach: C is handed back, not a new view", c?.view === "reattached", c?.view);
  check("reattach: no replay was asked for", !("replayRequest" in (c?.marks || {})));
  check("reattach: the record has every mark it needs", Array.isArray(c?.missing) && c.missing.length === 0, c?.missing);
  await t2.prompt("echo:reattach-743");
  await t2.shot(`${outDir}/reattach-tab2.png`);
  check("reattach: typed input reached the agent exactly once", turnsWith("reattach-743") === 1, turnsWith("reattach-743"));

  // 3. two tabs on one session: the second tab's C is a new view, both take input.
  t3 = await newTab(root);
  const c2 = await t3.openOnce(C);
  log.steps.twoTabs = {view: c2?.view, server: c2?.server};
  check("two tabs: the second tab gets its own view of C", c2?.view === "new", c2?.view);
  check("two tabs: the second view runs on the same server", c2?.server === "reused", c2?.server);
  await t3.prompt("echo:two-tab-743-t3");
  await t2.prompt("echo:two-tab-743-t2");
  check("two tabs: each prompt reached the agent once", turnsWith("two-tab-743-t3") === 1 && turnsWith("two-tab-743-t2") === 1,
    {t3: turnsWith("two-tab-743-t3"), t2: turnsWith("two-tab-743-t2")});
  await t3.shot(`${outDir}/two-tabs-t3.png`);
  await t3.close();
  log.errors = {t2: t2.errors, t3: t3.errors};
} finally {
  for (const t of [t1, t2, t3]) if (t) { t.ws.close(); }
  chrome.kill("SIGTERM");
  writeFileSync(`${outDir}/reattach-run.json`, JSON.stringify({...log, cleanup, checks}, null, 2));
  process.exitCode = checks.every((c) => c.ok) && checks.length ? 0 : 1;
}

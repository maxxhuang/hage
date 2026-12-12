// Refill of kept Toad views after a hage web restart (#744), in headless Chrome. Needs an instance
// started with `--env HAGE_TRACE_OPENS=1`, and VH set to this worktree's vh script. Steps:
//   1. one tab opens A, B and C cold (Kept conversations 5), then hage web restarts (`vh
//      restart-web`): every view ends, and the list of sessions opened last survives in
//      `<home>/opened-views.json`.
//   2. refill rounds (3): the list holds A, B, C; hage web restarts; a new tab opens a new session D
//      at once. Its first report refills A, B, C (most recent first), while the click on D runs.
//      Then B is selected: a refilled view, reattached with no replay, takes exact typed input once.
//   3. control rounds (3): the list is empty, so nothing refills; the same restart and click on a
//      new session. The click times of the two groups show whether the refill slows a click.
// Args: <port> <chrome profile dir> <out dir> <opens.jsonl> <fake-codex.jsonl> <A,B,C sids>
//       <D sids: six new sessions, three per group>
// Env: HV_ROOT (the instance), VH (its vh script). Writes <out dir>/refill-run.json; exits 1 when a
// check fails.
import {execSync} from "node:child_process";
import {launchChrome} from "./chrome.mjs";
import {existsSync, readFileSync, writeFileSync} from "node:fs";
const [port, chromeDir, outDir, opensPath, fakeLog, sidList, refillSid, controlSid, pairsArg] = process.argv.slice(2);
const [A, B, C] = sidList.split(",");
const PAIRS = Number(pairsArg || 5);
const TOKEN = `refill-744-${Date.now()}`;
const OPENED = `${process.env.HV_ROOT}/h/opened-views.json`;
const VH = process.env.VH;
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
const log = {steps: {}, load: {start: null, end: null}};
const root = `http://127.0.0.1:${port}/`;
const median = (xs) => { const s = [...xs].sort((a, b) => a - b); return s.length ? s[Math.floor(s.length / 2)] : null; };
const setList = (sessions) => writeFileSync(OPENED, JSON.stringify({sessions}, null, 2));
const restart = () => execSync(`"${VH}" restart-web`, {env: process.env, stdio: ["ignore", "ignore", "inherit"], timeout: 120000});
const waitFor = async (check, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (check()) return true; await sleep(250); } return false; };
const refillCount = () => (existsSync(fakeLog) ? readFileSync(fakeLog, "utf8").split("\n").filter((l) => l.includes('"thread/resume"')).length : 0);
const summary = (xs) => { const t = xs.filter((x) => x != null); const s = [...t].sort((a, b) => a - b);
  return {n: t.length, p50: median(t), min: s[0] ?? null, max: s[s.length - 1] ?? null}; };
const load = () => execSync("uptime", {encoding: "utf8"}).trim();

let t1 = null, t2 = null;
const pairs = [];
try {
  log.load.start = load();
  // Setup: A, B, C cold in one tab, then a restart: no view survives it.
  const [first] = (await (await fetch(`${devtools}/json`)).json()).filter((t) => t.type === "page");
  t1 = await page(first);
  await t1.open(root);
  for (const sid of [A, B, C]) await t1.openOnce(sid);
  await t1.close();
  setList([A, B, C]);
  restart();
  await sleep(1500);
  check("restart: every Toad of the setup ended with hage web", Object.keys(groups()).length === 0, groups());

  for (let i = 1; i <= PAIRS; i++) {
    // Refill round: the list holds A, B, C; a restart; a new tab clicks a session not on the list.
    setList([A, B, C]);
    restart();
    await sleep(1000);
    t2 = await newTab(root);
    const before = refillCount();
    const click = await t2.openOnce(refillSid);
    const refilled = await waitFor(() => Object.keys(groups()).length >= 4, 90000);
    check(`pair ${i} refill: A, B and C each have a Toad`, refilled, Object.keys(groups()).length);
    check(`pair ${i} refill: no agent was resumed`, refillCount() === before, {before, after: refillCount()});
    if (i === 1) {
      const b = await t2.openOnce(B);
      log.steps.refilledClick = {view: b?.view, reason: b?.reason, missing: b?.missing, marks: Object.keys(b?.marks || {})};
      check("refill: B is handed back, not a new view", b?.view === "reattached", b?.view);
      check("refill: the record says the view was refilled", b?.reason === "refilled", b?.reason);
      check("refill: no replay was asked for on the click", !("replayRequest" in (b?.marks || {})));
      check("refill: the record has every mark it needs", Array.isArray(b?.missing) && b.missing.length === 0, b?.missing);
      const typed = turnsWith(TOKEN);
      await t2.prompt(`echo:${TOKEN}`);
      check("refill: typed input reached the agent exactly once", turnsWith(TOKEN) - typed === 1, turnsWith(TOKEN) - typed);
    }
    await t2.close();
    t2 = null;
    const refillTotal = click?.steps?.total ?? null;

    // Control round: the list is empty, so nothing refills; the same click on another session.
    setList([]);
    restart();
    await sleep(1000);
    t2 = await newTab(root);
    const control = await t2.openOnce(controlSid);
    await sleep(1500);
    check(`pair ${i} control: no refill (one Toad, the click's)`, Object.keys(groups()).length === 1, Object.keys(groups()).length);
    await t2.close();
    t2 = null;
    pairs.push({pair: i, refill: refillTotal, control: control?.steps?.total ?? null,
      refillView: click?.view, refillReason: click?.reason, controlView: control?.view, controlReason: control?.reason});
  }
  const r = pairs.map((p) => p.refill), c = pairs.map((p) => p.control);
  const diffs = pairs.map((p) => (p.refill != null && p.control != null ? p.refill - p.control : null));
  log.steps.summary = {refill: summary(r), control: summary(c), pairedDiff: summary(diffs)};
  const cRange = summary(c).max - summary(c).min;
  const bar = Math.max(300, cRange);
  check(`the click on a session not on the list is not slower with a refill: p50 difference ${Math.round(summary(r).p50 - summary(c).p50)} ms within max(300, control range ${Math.round(cRange)}) ms`,
    summary(r).p50 - summary(c).p50 <= bar, log.steps.summary);
} finally {
  log.load.end = load();
  for (const t of [t1, t2]) if (t) { t.ws.close(); }
  chrome.kill("SIGTERM");
  writeFileSync(`${outDir}/refill-run.json`, JSON.stringify({...log, pairs, cleanup, checks}, null, 2));
  process.exitCode = checks.every((c) => c.ok) && checks.length ? 0 : 1;
}

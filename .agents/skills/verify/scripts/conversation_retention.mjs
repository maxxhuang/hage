// Kept Toad views in the Conversation tab (#563): reuse, count and memory-pressure eviction,
// several browser tabs, and the memory of Toad's servers, apps and proxies and of the browser.
// Args: <port> <chrome profile dir> <out dir> <fake-codex.jsonl> <sid>...
// MODE=reuse (default, 8 sids A..H): A, B, A, C, D, E, A; then F, G, H; an evicted view
//   reloaded and an exact prompt typed in it; a second browser tab; memory before and after
//   the 30 s idle grace.
// MODE=workload (any sids): views one after another, then live updates in the last. FULL=1 starts
//   each with Full history; CARDS=1 opens each one's last tool card (a large output) as it comes.
// MODE=pressure (5 sids, hage web started with a low HAGE_CONV_PRESSURE_MB): views end before
//   the count is reached, and never the one on show.
// MODE=tabs (3 sids A B C, a HAGE_CONV_PRESSURE_MB between two and three views): the first tab
//   shows B with A hidden, a second tab shows C; A ends while the second tab keeps reporting. The
//   first tab's reports do not arrive for 12 s, as a hidden tab's timers run once a minute.
// Prints one JSON line per step and writes retention-<mode>.json; exits 1 when a check fails.
import {execFileSync} from "node:child_process";
import {launchChrome} from "./chrome.mjs";
import {readFileSync, writeFileSync, existsSync} from "node:fs";
const [port, chromeDir, outDir, codexLog, ...sids] = process.argv.slice(2);
const MODE = process.env.MODE || "reuse";
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1600,1000", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const devtools = `http://${new URL(wsUrl).host}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const errors = [], results = [], failures = [], memory = [];
const log = (r) => { console.log(JSON.stringify(r)); results.push(r); };
const check = (step, ok, detail = {}) => { log({step, ok, ...detail}); if (!ok) failures.push(step); };

// One CDP connection per browser tab.
async function connect(target) {
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));
  let id = 0;
  const waiting = new Map(), conn = {socketsMade: 0};
  ws.addEventListener("message", (e) => {
    const m = JSON.parse(e.data);
    if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
    if (m.method === "Network.webSocketCreated") conn.socketsMade++;
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails?.exception?.description || "exception");
  });
  const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
  const evalJs = async (expression) => {
    const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
    if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || expression);
    return r.result?.result?.value;
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  await send("Emulation.setFocusEmulationEnabled", {enabled: true});
  await send("Emulation.setDeviceMetricsOverride", {width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')").catch(() => false)); i++) await sleep(500);
  return Object.assign(conn, {ws, send, evalJs});
}

const page = await connect((await (await fetch(`${devtools}/json`)).json()).find((t) => t.type === "page"));
let tab = page;

// The view on show: its toad-view.js phase, and the tag this script put on its iframe and socket.
const VIEW = `(() => { const hs = [...document.querySelectorAll('.conv-host')].filter((h) => getComputedStyle(h).visibility !== 'hidden');
  const f = hs.length === 1 ? hs[0].querySelector('iframe') : null, v = f?.contentWindow?.hageView;
  if (!v) return null;
  return {recent: Boolean(document.querySelector('.conv-recent .conv-recent-text')), phase: v.phase, draft: v.draft, frameTag: f.__tag || null, hosts: document.querySelectorAll('.conv-host').length}; })()`;
// sawRecent: #562's recent text showed while the view loaded.
async function until(test, ms = 60000) {
  const t0 = Date.now();
  let sawRecent = false;
  for (;;) {
    const v = await tab.evalJs(VIEW).catch(() => null);
    sawRecent ||= Boolean(v?.recent);
    if (test(v)) return {...v, sawRecent, waitedMs: Date.now() - t0};
    if (Date.now() - t0 > ms) return {...v, sawRecent, waitedMs: Date.now() - t0, timedOut: true};
    await sleep(50);
  }
}
let tags = 0;
const tagView = () => tab.evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
  if (!f) return null; f.__tag ||= 'f${++tags}'; return f.__tag; })()`);
// readyMs: from the pick to Toad taking input; socketsMade: the WebSockets the page opened meanwhile.
const open = async (sid) => {
  const made = tab.socketsMade, t0 = Date.now();
  await tab.evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  const v = await until((x) => x?.phase === "ready");
  const readyMs = Date.now() - t0;
  return {...v, frameTag: await tagView(), readyMs, socketsMade: tab.socketsMade - made};
};
const hostSids = () => tab.evalJs(`[...document.querySelectorAll('.conv-host')].map((h) => h.dataset.sid)`);

// What the bridge owns, through its own report endpoint; a probe tab with no views.
const usage = () => tab.evalJs(`fetch('/api/conversation/views', {method: 'POST', headers: {'X-Hage-Token': TOKEN, 'content-type': 'application/json'},
  body: JSON.stringify({tab: 'probe', shown: null, views: []})}).then((r) => r.json()).then((j) => j.result)`);
// The browser's processes: Chrome and every descendant, summed RSS in MiB.
function browserMb() {
  const rows = execFileSync("ps", ["-A", "-o", "pid=,ppid=,rss="], {encoding: "utf8"}).trim().split("\n").map((l) => l.trim().split(/\s+/).map(Number));
  const mine = new Set([chrome.pid]);
  for (let grew = true; grew;) { grew = false; for (const [pid, ppid] of rows) if (mine.has(ppid) && !mine.has(pid)) { mine.add(pid); grew = true; } }
  return {processes: mine.size, rssMb: Math.round(rows.filter(([pid]) => mine.has(pid)).reduce((s, [, , rss]) => s + rss, 0) / 1024)};
}
async function mem(label) {
  const u = await usage();
  const sum = (k) => Object.values(u.usage).reduce((s, x) => s + x[k], 0);
  const m = {label, usedMb: u.usedMb, limitMb: u.limitMb, serversMb: sum("serverMb"), appsMb: sum("appsMb"), proxiesMb: sum("proxiesMb"),
    servers: Object.keys(u.usage).length, apps: sum("apps"), sockets: sum("sockets"), browser: browserMb(), perSession: u.usage};
  memory.push(m);
  log({step: `memory: ${label}`, ...m, perSession: undefined});
  return m;
}

const thread = {};
function sent(sid) {
  if (!existsSync(codexLog)) return [];
  return readFileSync(codexLog, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l))
    .filter((m) => m.method === "turn/start" && m.params.threadId === thread[sid])
    .map((m) => m.params.input.filter((i) => i.type === "text").map((i) => i.text).join(""));
}
async function type(text) {
  for (const ch of text) {
    await tab.send("Input.dispatchKeyEvent", {type: "keyDown", key: ch, text: ch, unmodifiedText: ch});
    await tab.send("Input.dispatchKeyEvent", {type: "keyUp", key: ch});
  }
}
async function enter() {
  await tab.send("Input.dispatchKeyEvent", {type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r"});
  await tab.send("Input.dispatchKeyEvent", {type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13});
}
const focusToad = () => tab.evalJs(`(() => { const f = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')?.querySelector('iframe');
  f?.contentDocument?.querySelector('.xterm-helper-textarea')?.focus(); return 1; })()`);
async function received(step, sid, text) {
  for (let t0 = Date.now(); Date.now() - t0 < 15000 && !sent(sid).includes(text);) await sleep(100);
  await sleep(1500);
  const count = sent(sid).filter((t) => t === text).length;
  const others = sids.filter((s) => s !== sid && sent(s).includes(text));
  check(step, count === 1 && others.length === 0, {sid, text, count, others});
}
// A click on the last tool card title in sight in the view on show (`▶` closed, `▼` open), through
// the iframe's place on the page: clicks one after another open and close one large output.
const clickCard = async () => {
  const at = await tab.evalJs(`(() => { const host = [...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden');
    const f = host?.querySelector('iframe'); const rs = [...(f?.contentDocument?.querySelectorAll('.xterm-rows > div') || [])];
    const fb = f.getBoundingClientRect(), r = rs.filter((r) => /[▶▼].*exec_command/.test(r.textContent)).pop();
    if (!r) return null;
    const b = r.getBoundingClientRect(), x = r.textContent.indexOf('exec_command'), w = b.width / r.textContent.length;
    return {x: fb.left + b.left + w * (x + 2), y: fb.top + b.top + b.height / 2, open: r.textContent.includes('▼')}; })()`);
  if (!at) return null;
  for (const type of ["mousePressed", "mouseReleased"]) await tab.send("Input.dispatchMouseEvent", {type, x: at.x, y: at.y, button: "left", clickCount: 1});
  return at.open ? "closed" : "opened";
};
const prompt = (sid, text) => tab.evalJs(`rpc('session.prompt', {sessionId: ${JSON.stringify(sid)}, text: ${JSON.stringify(text)}}).then(() => 1, (e) => String(e))`);

try {
  for (const sid of sids) thread[sid] = await tab.evalJs(`rowOf(${JSON.stringify(sid)})?.agentSessionId || null`);
  log({step: "threads", thread, settings: await tab.evalJs("({views: settings.convKeepViews, minutes: settings.convKeepMinutes})")});
  await mem("start, no view");

  if (MODE === "reuse") {
    const [A, B, C, D, E, F, G, H] = sids;
    const seen = {};
    for (const [i, sid] of [A, B, A, C, D, E, A].entries()) {
      const v = await open(sid);
      const back = seen[sid];
      const name = "ABACDEA"[i];
      log({step: `sequence ${i + 1}: ${name}`, sid, readyMs: v.readyMs, frameTag: v.frameTag, socketsMade: v.socketsMade, hosts: v.hosts});
      if (back) check(`sequence ${i + 1}: ${name} comes back to the same page and socket`, v.frameTag === back && v.socketsMade === 0 && v.readyMs < 1000, {readyMs: v.readyMs});
      seen[sid] = v.frameTag;
    }
    const five = await mem("five views kept (A on show)");
    check("five views: five apps, five servers, one socket each", five.apps === 5 && five.servers === 5 && five.sockets === 5, {apps: five.apps, servers: five.servers});

    // A working set past the count: each new view ends the one left longest ago.
    const order = [];
    for (const sid of [F, G, H]) {
      const v = await open(sid);
      seen[sid] = v.frameTag;
      order.push({sid, hosts: v.hosts, kept: await hostSids()});
      check(`working set: ${sid} opens with five views kept`, v.hosts === 5, {hosts: v.hosts});
    }
    const kept = [...order.at(-1).kept].sort().join(" ");
    check("working set: B, C and D ended, least recently shown first", kept === [A, E, F, G, H].sort().join(" "), {order});
    await sleep(3000);
    const after = await usage();
    check("evicted views do not reconnect by themselves", [B, C, D].every((s) => !after.usage[s] || after.usage[s].sockets === 0), {B: after.usage[B], C: after.usage[C], D: after.usage[D]});
    await mem("eight sessions seen, five kept, before idle grace");
    await sleep(36000);
    const grace = await mem("after the 30 s idle grace");
    check("idle grace: the servers of ended views stopped, with their process groups", [B, C, D].every((s) => !grace.perSession[s]) && grace.servers === 5, {servers: grace.servers});

    // An evicted view comes back as a new Toad that takes an exact prompt once.
    const b = await open(B);
    check("evicted: B comes back as a new view, with recent text while it loads", b.phase === "ready" && b.frameTag !== seen[B] && b.sawRecent, {readyMs: b.readyMs, sawRecent: b.sawRecent});
    await focusToad();
    const exact = `retention 563, after eviction: ${Date.now() % 100000}`;
    await type(exact); await enter();
    await received("evicted: an exact prompt typed in its new view arrives once", B, exact);

    // A second browser tab: its own app on the same server; closing it leaves the first tab's view.
    const second = await (await fetch(`${devtools}/json/new?about:blank`, {method: "PUT"})).json();
    tab = await connect(second);
    await open(H);
    const both = await usage();
    check("two tabs: H has one server with two apps and two sockets", both.usage[H]?.apps === 2 && both.usage[H]?.sockets === 2, {H: both.usage[H]});
    await mem("two browser tabs");
    tab.ws.close();
    await fetch(`${devtools}/json/close/${second.id}`);
    tab = page;
    await sleep(3000);
    const one = await usage();
    check("closing the second tab ends its app, not the server the first tab uses", one.usage[H]?.apps === 1 && one.usage[H]?.sockets === 1, {H: one.usage[H]});
    const h = await open(H);
    check("the first tab's H is still its own view", h.frameTag === seen[H] && h.socketsMade === 0, {frameTag: h.frameTag});
  }

  if (MODE === "workload") {
    for (const sid of sids) {
      let v = await open(sid);
      if (process.env.FULL) {
        await tab.evalJs(`document.querySelector('.conv-history')?.click(); 1`);
        await sleep(500);
        v = {...(await until((x) => x?.phase === "ready", 120000)), readyMs: "full history"};
        await tagView();
      }
      await sleep(3000);
      log({step: `workload: ${sid} ready`, readyMs: v.readyMs, sawRecent: v.sawRecent});
      await mem(`after ${sid}`);
      if (process.env.CARDS) {
        const click = await clickCard();
        await sleep(4000);
        check(`large output: ${sid}'s last card opened`, click === "opened", {click});
        await mem(`after ${sid}'s last card opened`);
      }
    }
    const last = sids.at(-1);
    // Live updates: a turn every half second for 30 s, while one view is on show and others hidden.
    for (let i = 0; i < 60; i++) { await prompt(last, `echo:live update ${i} ${"x".repeat(200)}`); await sleep(500); }
    await sleep(3000);
    const v = await until((x) => x?.phase === "ready", 5000);
    check("live updates: the view on show stays ready", v.phase === "ready" && v.hosts === sids.length, {hosts: v.hosts});
    await mem("after 60 live turns");
    await sleep(36000);
    await mem("after the 30 s idle grace, all views kept");
  }

  if (MODE === "pressure") {
    let lowest = 99;
    for (const sid of sids) {
      const v = await open(sid);
      await sleep(6500);  // a report, and the bridge's settle time
      const hosts = (await hostSids()).length;
      lowest = Math.min(lowest, hosts);
      log({step: `pressure: ${sid} on show`, hosts, readyMs: v.readyMs});
      await mem(`pressure, ${sid} on show`);
    }
    const last = await until((x) => x?.phase === "ready", 5000);
    check("pressure: hidden views end before the count of five", (await hostSids()).length < 5, {hosts: (await hostSids()).length});
    check("pressure: the view on show stays", last.phase === "ready" && (await hostSids()).includes(sids.at(-1)), {});
  }
  if (MODE === "tabs") {
    const [A, B, C] = sids;
    await open(A);
    await open(B);
    const first = tab, second = await (await fetch(`${devtools}/json/new?about:blank`, {method: "PUT"})).json();
    tab = await connect(second);
    await first.evalJs(`(() => { const real = window.fetch; window.__fetch = real; window.fetch = (u, o) =>
      String(u).includes('/api/conversation/views') ? Promise.reject(new Error('silent')) : real(u, o); return 1; })()`);
    await open(C);
    await sleep(12000);
    await first.evalJs("window.fetch = window.__fetch; 1");
    const firstSids = () => first.evalJs(`[...document.querySelectorAll('.conv-host')].map((h) => h.dataset.sid)`);
    const t0 = Date.now();
    let kept = await firstSids();
    while (kept.includes(A) && Date.now() - t0 < 45000) { await sleep(500); kept = await firstSids(); }
    check("tabs: the first tab's hidden view ends under pressure while the second tab reports", !kept.includes(A), {kept, waitedMs: Date.now() - t0});
    check("tabs: the views on show in both tabs stay", kept.includes(B) && (await hostSids()).includes(C), {kept, second: await hostSids()});
    await mem("two tabs after pressure");
    tab.ws.close();
    await fetch(`${devtools}/json/close/${second.id}`);
    tab = first;
  }
} catch (error) {
  failures.push(String(error));
  console.log(JSON.stringify({error: String(error)}));
} finally {
  writeFileSync(`${outDir}/retention-${MODE}.json`, JSON.stringify({mode: MODE, results, memory, errors, failures}, null, 2));
  console.log(JSON.stringify({failures, errors: errors.length}));
  page.ws.close();
  chrome.kill("SIGTERM");
  process.exitCode = failures.length ? 1 : 0;
}

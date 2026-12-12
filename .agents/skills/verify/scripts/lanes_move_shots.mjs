// Lanes move (#638): <port> <chrome profile dir> <out dir> <prefix> <task id> <task name>.
// With two sessions of the task and one unassigned session running and an ended session, it drags
// the Done lane header onto the left half of the first lane, moves a card in its group, drops the
// unassigned card in the task's group (Assign, then Undo), drops a running card in Done (refused),
// presses a lane's fold icon twice, and reloads. Real mouse and drag events throughout.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync} from "node:fs";
const [port, chromeDir, outDir, prefix, taskId, taskName] = process.argv.slice(2);
const chrome = launchChrome(["--disable-gpu", "--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", "--window-size=1800,1100", "about:blank"]);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const base = new URL(wsUrl);
const targets = await (await fetch(`http://${base.host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const waiting = new Map(), events = [];
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } else if (m.method) events.push(m);
});
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const evalJs = async (expression) => (await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true})).result?.result?.value;
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${prefix}-${name}.png`, Buffer.from(r.result.data, "base64"));
  console.log("shot", `${prefix}-${name}`);
};
const report = {};
const read = async (step) => {
  report[step] = await evalJs(`(() => ({
    lanes: [...document.querySelectorAll('.ext-lanes section.lane')].map((l) => l.dataset.lane),
    groups: Object.fromEntries([...document.querySelectorAll('.ext-lanes section.lane')].map((l) => [l.dataset.lane,
      [...l.querySelectorAll('.tgrp')].map((g) => ({group: g.dataset.group, shut: g.classList.contains('shut'),
        cards: [...g.querySelectorAll('.fam')].map((f) => f.dataset.fam)}))])),
    toast: document.querySelector('.ext-lanes .ltoast')?.innerText ?? null,
    kept: Object.fromEntries(Object.keys(localStorage).filter((k) => /^hage\\.lanes\\.(laneorder|cards|collapsed)/.test(k))
      .map((k) => [k, localStorage.getItem(k)])),
  }))()`);
  console.log(step, JSON.stringify(report[step]));
};
const rect = (css) => evalJs(`(() => { const e = document.querySelector(${JSON.stringify(css)}); if (!e) return null;
  e.scrollIntoView({block: "nearest", inline: "nearest"}); const r = e.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, l: r.left, t: r.top, w: r.width, h: r.height}; })()`);
const mouse = (type, p, extra = {}) => send("Input.dispatchMouseEvent", {type, x: p.x, y: p.y, button: "left", clickCount: 1, ...extra});
const click = async (p) => { await mouse("mouseMoved", p, {button: "none"}); await mouse("mousePressed", p); await mouse("mouseReleased", p); await sleep(400); };
// Press at `from`, move so Chrome starts the drag, then drag events at `to` and the drop.
async function drag(from, to, name) {
  events.length = 0;
  await send("Input.setInterceptDrags", {enabled: true});
  await mouse("mouseMoved", from, {button: "none"});
  await mouse("mousePressed", from);
  await mouse("mouseMoved", {x: from.x + 14, y: from.y + 6});
  await sleep(250);
  const it = events.find((e) => e.method === "Input.dragIntercepted");
  if (!it) throw new Error(`no drag started: ${name}`);
  const data = it.params.data;
  await send("Input.dispatchDragEvent", {type: "dragEnter", x: to.x, y: to.y, data});
  await send("Input.dispatchDragEvent", {type: "dragOver", x: to.x, y: to.y, data});
  await sleep(120);
  await shot(`${name}-over`);
  await send("Input.dispatchDragEvent", {type: "drop", x: to.x, y: to.y, data});
  await mouse("mouseReleased", to);
  await send("Input.setInterceptDrags", {enabled: false});
  await sleep(700);
}
const assignedTask = (sid) => evalJs(`fetch('/api/rpc', {method: 'POST', headers: {'content-type': 'application/json',
  'x-hage-token': document.querySelector('meta[name=hage-token]')?.content || ''},
  body: JSON.stringify({method: 'session.list', params: {span: 'all', tempCwd: 'show'}})}).then((r) => r.json())
  .then((j) => (j.result?.sessions || j.sessions || []).find((x) => x.sessionId === ${JSON.stringify(sid)})?.taskId ?? null)`);
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1800, height: 1100, deviceScaleFactor: 1, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/?view=lanes.lanes`});
  await sleep(3000);
  // Show: everything, so an ended session (a fake codex row has no activity time) has its lane.
  await evalJs(`localStorage.setItem("hage.window", "all")`);
  await send("Page.reload"); await sleep(7000);
  await read("default");
  await shot("default");

  // 1. Drag the Done header into the margin left of the first lane.
  const head = await rect('.ext-lanes section.lane[data-lane="done"] .lhd h2');
  const first = await rect('.ext-lanes section.lane');
  await drag(head, {x: first.l + 10, y: first.t + 20}, "lane");
  await read("lane-moved");
  await shot("lane-moved");

  // 2. Move the task's second card above its first.
  const cards = report["lane-moved"].groups.run.find((g) => g.group === taskId).cards;
  const famCss = (sid) => `.ext-lanes section.lane[data-lane="run"] .tgrp[data-group="${taskId}"] .fam[data-fam="${sid}"]`;
  const lastCard = await rect(`${famCss(cards[1])} .famwhy, ${famCss(cards[1])} svg`);
  const firstCard = await rect(famCss(cards[0]));
  await drag({x: lastCard.x, y: lastCard.t + 8}, {x: firstCard.x, y: firstCard.t + 6}, "card");
  await read("card-moved");

  // 3. Drop the unassigned card in the task's group: the ask, Assign, then Undo.
  const loose = report["card-moved"].groups.run.find((g) => g.group === "unassigned").cards[0];
  const looseCard = await rect(`.ext-lanes .tgrp[data-group="unassigned"] .fam[data-fam="${loose}"] svg`);
  const taskGroup = await rect(`.ext-lanes section.lane[data-lane="run"] .tgrp[data-group="${taskId}"] h3`);
  await drag({x: looseCard.x, y: looseCard.t + 8}, taskGroup, "assign");
  await read("assign-asked");
  await shot("assign-asked");
  await click(await rect('.ext-lanes .ltoast button'));
  await sleep(2500);
  report.taskAfterAssign = await assignedTask(loose);
  await read("assigned");
  await shot("assigned");
  await click(await rect('.ext-lanes .ltoast button'));
  await sleep(2500);
  report.taskAfterUndo = await assignedTask(loose);
  await read("undone");

  // 4. A running card dropped in Done is refused.
  // Done first: rect() scrolls its header into view, which moves the running card.
  const doneGroup = await rect('.ext-lanes section.lane[data-lane="done"] .tgrp h3');
  const runCard = await rect(`${famCss(cards[0])} svg`);
  await drag({x: runCard.x, y: runCard.t + 8}, doneGroup, "refuse");
  await read("refused");
  await shot("refused");

  // 5. The Running lane's fold icon, twice.
  await click(await rect('.ext-lanes section.lane[data-lane="run"] .lfold'));
  await read("lane-folded");
  await shot("lane-folded");
  await click(await rect('.ext-lanes section.lane[data-lane="run"] .lfold'));
  await read("lane-opened");

  await send("Page.reload"); await sleep(7000);
  await read("after-reload");
  await shot("after-reload");
  writeFileSync(`${outDir}/${prefix}.json`, JSON.stringify(report, null, 1));
} finally {
  ws.close();
  chrome.kill("SIGTERM");
}

// Measures the Conversation tab's two phases for one session: the recent-text panel (#562) and the
// ready Toad (textual-serve iframe), at one viewport, and records the swap between them.
// Args: <port> <sid> <out dir> [last-line token] [hold ms]; env VW, VH_, DPR, CONV_H (the panel's height, px).
// Writes 1-recent.png, 2-toad.png, frames/ around the swap and measure.json, whose `summary` sets the two side by side.
// The loading phase is held by stalling the textual.js response for the Toad iframe (CDP Fetch,
// Response stage) until the recent panel is captured, then releasing it.
import {launchChrome} from "./chrome.mjs";
import {writeFileSync, mkdirSync} from "node:fs";
const [port, sid, outDir, token = "SWAPTOKEN-END", holdArg = "4000"] = process.argv.slice(2);
const HOLD_MS = Number(holdArg);
const W = Number(process.env.VW || 1600), H = Number(process.env.VH_ || 1000), DPR = Number(process.env.DPR || 1);
mkdirSync(`${outDir}/frames`, {recursive: true});
const chromeDir = `${outDir}/chrome-profile`;
const chrome = launchChrome(["--no-first-run", `--user-data-dir=${chromeDir}`,
  "--remote-debugging-port=0", `--window-size=${W},${H}`, "about:blank"]);
const killTimer = setTimeout(() => { console.log(JSON.stringify({error: "global timeout"})); chrome.kill("SIGKILL"); process.exit(2); }, 180000);
const wsUrl = await new Promise((res, rej) => {
  let buf = "";
  chrome.stderr.on("data", (d) => { buf += d; const m = /DevTools listening on (ws:\S+)/.exec(buf); if (m) res(m[1]); });
  setTimeout(() => rej(new Error("no devtools url")), 20000);
});
const targets = await (await fetch(`http://${new URL(wsUrl).host}/json`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const waiting = new Map(), errors = [], fontRequests = [], frames = [];
const send = (method, params = {}) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let release;
const released = new Promise((r) => { release = r; });
let textualHeldAt = null;
async function paused({requestId, responseStatusCode, responseHeaders}) {
  textualHeldAt = Date.now();
  const r = await send("Fetch.getResponseBody", {requestId});
  let body = r.result.base64Encoded ? Buffer.from(r.result.body, "base64").toString("utf8") : r.result.body;
  const at = "const t=new w(e,{ping:r});";
  if (!body.includes(at)) errors.push("textual.js instrumentation target missing");
  body = body.replace(at, at + "window.__view=t;");
  await Promise.race([released, sleep(60000)]);
  await send("Fetch.fulfillRequest", {requestId, responseCode: responseStatusCode || 200,
    responseHeaders: (responseHeaders || []).filter((h) => !/^content-length$/i.test(h.name)),
    body: Buffer.from(body).toString("base64")});
}
let recording = false;
ws.addEventListener("message", (e) => {
  const m = JSON.parse(e.data);
  if (m.method === "Fetch.requestPaused") paused(m.params).catch((err) => errors.push(String(err)));
  if (m.method === "Page.screencastFrame") {
    send("Page.screencastFrameAck", {sessionId: m.params.sessionId});
    if (recording) frames.push({ts: m.params.metadata.timestamp * 1000, data: m.params.data});
  }
  if (m.method === "Network.responseReceived" && /font|googleapis|gstatic|\.ttf|\.woff/i.test(m.params.response.url)) {
    fontRequests.push({url: m.params.response.url, status: m.params.response.status});
  }
  if (m.method === "Network.loadingFailed") fontRequests.push({failed: m.params.errorText, requestId: m.params.requestId});
  if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text || "exception");
});
const evalJs = async (expression) => {
  const r = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || expression);
  return r.result?.result?.value;
};
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", {format: "png"});
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, "base64"));
  return r.result.data;
};

// Color histogram (top 6, as #rrggbb with share) of each rect of a PNG, decoded in the page.
const sample = (png, rects) => evalJs(`(async () => {
  const bin = Uint8Array.from(atob(${JSON.stringify(png)}), (c) => c.charCodeAt(0));
  const bmp = await createImageBitmap(new Blob([bin], {type: 'image/png'}));
  const c = new OffscreenCanvas(bmp.width, bmp.height), x = c.getContext('2d'); x.drawImage(bmp, 0, 0);
  const out = {};
  for (const [name, r] of Object.entries(${JSON.stringify(rects)})) {
    if (!r || r.w < 1 || r.h < 1) { out[name] = null; continue; }
    const d = x.getImageData(Math.round(r.x * ${DPR}), Math.round(r.y * ${DPR}), Math.max(1, Math.round(r.w * ${DPR})), Math.max(1, Math.round(r.h * ${DPR}))).data;
    const n = new Map();
    for (let i = 0; i < d.length; i += 4) { const k = '#' + [d[i], d[i+1], d[i+2]].map((v) => v.toString(16).padStart(2, '0')).join(''); n.set(k, (n.get(k) || 0) + 1); }
    const total = d.length / 4;
    out[name] = {rect: r, top: [...n.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([k, v]) => k + ' ' + (100 * v / total).toFixed(1) + '%')};
  }
  return out; })()`);

const style = (sel, root = "document") => `(() => { const el = ${root}.querySelector(${JSON.stringify(sel)}); if (!el) return null;
  const s = getComputedStyle(el), r = el.getBoundingClientRect();
  return {fontFamily: s.fontFamily, fontSize: s.fontSize, lineHeight: s.lineHeight, fontStyle: s.fontStyle, fontWeight: s.fontWeight,
    color: s.color, background: s.backgroundColor, padding: s.padding, gap: s.gap, letterSpacing: s.letterSpacing,
    rect: {x: r.x, y: r.y, w: r.width, h: r.height}, text: (el.textContent || '').slice(0, 120)}; })()`;

const HOST = `[...document.querySelectorAll('.conv-host')].find((h) => getComputedStyle(h).visibility !== 'hidden')`;
const WATCH = `(() => {
  window.__log = [];
  const tick = () => {
    const h = ${HOST}, f = h?.querySelector('iframe'), d = f?.contentDocument, term = d?.querySelector('.textual-terminal');
    const s = {t: performance.timeOrigin + performance.now(), recent: Boolean(document.querySelector('.conv-recent')),
      covered: Boolean(h?.classList.contains('conv-covered')), iframeOpacity: f ? getComputedStyle(f).opacity : null,
      termOpacity: term ? getComputedStyle(term).opacity : null, body: d?.body ? [...d.body.classList].join(' ') : null,
      phase: f?.contentWindow?.hageView?.phase || null, slot: document.querySelector('.conv-slot')?.className || null,
      slotBox: (() => { const r = document.querySelector('.conv-slot')?.getBoundingClientRect(); return r ? [r.x, r.y, r.width, r.height].map((v) => Math.round(v * 10) / 10).join(',') : null; })(),
      hostBox: (() => { const r = h?.getBoundingClientRect(); return r ? [r.x, r.y, r.width, r.height].map((v) => Math.round(v * 10) / 10).join(',') : null; })(),
      panelBox: (() => { const p = document.querySelector('#root .ctx-inline') || document.getElementById('ctx'); const r = p?.getBoundingClientRect(); return r ? [r.x, r.y, r.width, r.height].map((v) => Math.round(v * 10) / 10).join(',') + ' ' + p.className : null; })(),
      docClientW: document.documentElement.clientWidth};
    const last = window.__log[window.__log.length - 1];
    if (!last || JSON.stringify({...last, t: 0}) !== JSON.stringify({...s, t: 0})) window.__log.push(s);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick); return 1; })()`;

const result = {sid, viewport: {W, H, DPR}, holdMs: HOLD_MS};
try {
  await send("Page.enable"); await send("Runtime.enable");
  await send("Network.enable"); await send("Network.setCacheDisabled", {cacheDisabled: true});
  await send("Fetch.enable", {patterns: [{urlPattern: "*textual.js*", requestStage: "Response"}]});
  await send("Emulation.setDeviceMetricsOverride", {width: W, height: H, deviceScaleFactor: DPR, mobile: false});
  await send("Page.navigate", {url: `http://127.0.0.1:${port}/`});
  for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  result.convFontSize = await evalJs("settings.convFontSize");
  if (process.env.CONV_H) {
    await evalJs(`localStorage.setItem('hage.convSize', JSON.stringify({w: +settings.convWidth, h: ${Number(process.env.CONV_H)}})); 1`);
    await send("Page.reload");
    await sleep(1000);
    for (let i = 0; i < 60 && !(await evalJs("typeof openPanel === 'function' && !!document.querySelector('#root g.leafg, #root .xview')")); i++) await sleep(500);
  }
  await evalJs(WATCH);
  await evalJs(`openPanel(${JSON.stringify(sid)}, null, 'conversation'); 1`);
  for (let i = 0; i < 100 && !(await evalJs("!!document.querySelector('.conv-recent-text')")); i++) await sleep(100);
  await sleep(Math.min(HOLD_MS, 600));

  const recentPng = await shot("1-recent");
  const recent = result.recent = {
    slot: await evalJs(style(".conv-slot")),
    slotClass: await evalJs("document.querySelector('.conv-slot')?.className"),
    busy: await evalJs(style(".conv-slot .conv-busy")),
    prompt: await evalJs(style(".conv-recent-prompt")),
    text: await evalJs(style(".conv-recent-text")),
    headState: await evalJs(style(".conv-state")),
    usedFont: null,
    pageFonts: await evalJs(`(async () => { await document.fonts.ready;
      const urls = performance.getEntriesByType('resource').map((e) => e.name).filter((u) => /RobotoMono/.test(u));
      return {faces: [...document.fonts].map((f) => ({family: f.family, status: f.status})), urls,
        fetched: await Promise.all(urls.map(async (u) => { const r = await fetch(u); return {url: u, status: r.status, type: r.headers.get('content-type'), bytes: (await r.arrayBuffer()).byteLength}; }))}; })()`),
    host: await evalJs(`(() => { const h = ${HOST}; if (!h) return null; const r = h.getBoundingClientRect(), f = h.querySelector('iframe');
      return {rect: {x: r.x, y: r.y, w: r.width, h: r.height}, covered: h.classList.contains('conv-covered'), iframeOpacity: getComputedStyle(f).opacity,
        transition: getComputedStyle(f).transition, transform: h.style.transform}; })()`),
    // The last line box of the recent text: its distance from the slot's bottom and left.
    lastLine: await evalJs(`(() => { const p = document.querySelector('.conv-recent-text'), s = document.querySelector('.conv-slot');
      if (!p) return null; const r = document.createRange(); r.selectNodeContents(p); const rs = [...r.getClientRects()]; const l = rs[rs.length - 1], sr = s.getBoundingClientRect();
      const f = [...r.getClientRects()][0];
      return {lastLine: {x: l.x, y: l.y, w: l.width, h: l.height}, fromSlotBottom: sr.bottom - l.bottom, fromSlotLeft: l.x - sr.x,
        lines: rs.length, firstLineTop: f.y, charWidth: (() => { const c = document.createElement('canvas').getContext('2d'); c.font = getComputedStyle(p).font; return c.measureText('M').width; })()}; })()`),
  };
  // Which face renders the recent text: the platform font that ui-monospace resolves to.
  await send("DOM.enable"); await send("CSS.enable");
  const doc = await send("DOM.getDocument", {depth: -1});
  for (const [k, sel] of [["text", ".conv-recent-text"], ["prompt", ".conv-recent-prompt"], ["busy", ".conv-slot .conv-busy"]]) {
    const q = await send("DOM.querySelector", {nodeId: doc.result.root.nodeId, selector: sel});
    if (!q.result?.nodeId) continue;
    const f = await send("CSS.getPlatformFontsForNode", {nodeId: q.result.nodeId});
    recent[k] && (recent[k].platformFonts = f.result?.fonts);
  }
  const R = (o) => o && {x: o.rect.x, y: o.rect.y, w: o.rect.w, h: o.rect.h};
  const sr = recent.slot.rect;
  result.recentPixels = await sample(recentPng, {
    slotEmpty: {x: sr.x + 20, y: sr.y + 6, w: 60, h: 6},
    text: R(recent.text), prompt: R(recent.prompt), busy: R(recent.busy),
    lastLine: recent.lastLine && {x: recent.lastLine.lastLine.x, y: recent.lastLine.lastLine.y, w: recent.lastLine.lastLine.w, h: recent.lastLine.lastLine.h},
  });

  await sleep(Math.max(0, HOLD_MS - 600));
  await shot("1b-recent-late");
  result.recentLateSlot = await evalJs(style(".conv-slot"));
  await send("Page.startScreencast", {format: "png", everyNthFrame: 1, maxWidth: W * DPR, maxHeight: H * DPR});
  recording = true;
  const releasedAt = Date.now();
  release();
  let readyAt = null;
  for (let i = 0; i < 600; i++) {
    if (await evalJs(`(() => { const h = ${HOST}; return Boolean(h && !h.classList.contains('conv-covered') && !document.querySelector('.conv-recent')); })()`)) { readyAt = Date.now(); break; }
    await sleep(50);
  }
  await sleep(2500);
  recording = false;
  await send("Page.stopScreencast");
  const log = await evalJs("window.__log");
  const uncoveredT = log.find((s) => s.iframeOpacity === "1" && !s.covered)?.t ?? null;
  result.swap = {releasedAt, readyAt, toadReadyAfterReleaseMs: readyAt && readyAt - releasedAt,
    log: log.map((s) => ({...s, t: uncoveredT ? Math.round(s.t - uncoveredT) : Math.round(s.t)}))};
  const kept = [];
  for (const f of frames) {
    const rel = uncoveredT ? Math.round(f.ts - uncoveredT) : Math.round(f.ts);
    const lastBefore = frames.filter((g) => g.ts < uncoveredT).at(-1) === f;
    if (uncoveredT && !lastBefore && (rel < -400 || rel > 1500)) continue;
    const name = `frames/f${String(kept.length).padStart(3, "0")}_${rel}ms.png`;
    writeFileSync(`${outDir}/${name}`, Buffer.from(f.data, "base64"));
    kept.push({name, rel});
  }
  result.swap.frames = kept;
  result.swap.framesTotal = frames.length;

  const toadPng = await shot("2-toad");
  const IF = `${HOST}.querySelector('iframe')`;
  const toad = result.toad = await evalJs(`(async () => {
    const f = ${IF}, w = f.contentWindow, d = f.contentDocument, v = w.__view, t = v.terminal, core = t._core;
    const fr = f.getBoundingClientRect(), scale = fr.width / f.clientWidth;
    const screen = d.querySelector('.xterm-screen').getBoundingClientRect(), xt = d.querySelector('.xterm').getBoundingClientRect();
    const term = d.querySelector('.textual-terminal').getBoundingClientRect();
    const dims = core._renderService.dimensions;
    await d.fonts.ready;
    const faces = []; d.fonts.forEach((ff) => faces.push({family: ff.family, style: ff.style, weight: ff.weight, status: ff.status}));
    const renderer = core._renderService._renderer?.value?.constructor?.name || core._renderService._renderer?.constructor?.name || null;
    const canvases = [...d.querySelectorAll('.xterm-screen canvas')].map((c) => ({cls: c.className, ctx: c.getContext ? (c.getContext('webgl2') ? 'webgl2' : 'other') : null}));
    return {
      url: f.src, iframeRect: {x: fr.x, y: fr.y, w: fr.width, h: fr.height}, iframeClient: {w: f.clientWidth, h: f.clientHeight}, scale,
      rightEdge: (() => { const vp = d.querySelector('.xterm-viewport'), at = d.elementFromPoint(f.clientWidth - 3, 50);
        return {viewportBg: getComputedStyle(vp).backgroundColor, scrollbarPx: vp.offsetWidth - vp.clientWidth, at: at && (at.className || at.tagName), atBg: at && getComputedStyle(at).backgroundColor}; })(),
      iframeBodyBg: getComputedStyle(d.body).backgroundColor, bodyMargin: getComputedStyle(d.body).margin, htmlBg: getComputedStyle(d.documentElement).backgroundColor,
      dataFontSize: d.querySelector('.textual-terminal').dataset.fontSize,
      terminalRect: {x: term.x, y: term.y, w: term.width, h: term.height},
      xtermRect: {x: xt.x, y: xt.y, w: xt.width, h: xt.height}, screenRect: {x: screen.x, y: screen.y, w: screen.width, h: screen.height},
      options: {fontFamily: t.options.fontFamily, fontSize: t.options.fontSize, fontSizeType: typeof t.options.fontSize, lineHeight: t.options.lineHeight,
        letterSpacing: t.options.letterSpacing, fontWeight: t.options.fontWeight, theme: t.options.theme, minimumContrastRatio: t.options.minimumContrastRatio},
      cols: t.cols, rows: t.rows,
      cell: {css: dims.css.cell, char: dims.css.canvas ? {canvasW: dims.css.canvas.width, canvasH: dims.css.canvas.height} : null, device: dims.device?.cell, deviceChar: dims.device?.char},
      fonts: {robotoCheck: d.fonts.check(t.options.fontSize + 'px "Roboto Mono"'), faces, linkSheets: [...d.styleSheets].map((s) => s.href).filter(Boolean)},
      renderer, webglAddonActive: Boolean(v.webglAddon?._renderer), canvasAddonActive: Boolean(v.canvasAddon?._renderer), canvases,
      textualTerminalTransition: getComputedStyle(d.querySelector('.textual-terminal')).transition,
    };
  })()`);
  // Every visible row: text, the first and last non-blank column, and the colors Toad sent for its cells.
  toad.rowsDump = await evalJs(`(() => {
    const t = ${IF}.contentWindow.__view.terminal, b = t.buffer.active, cell = b.getNullCell(), out = [];
    const col = (mode, v, def) => mode === 0 ? def : (mode === 50331648 ? '#' + v.toString(16).padStart(6, '0') : 'p' + v);
    for (let y = 0; y < t.rows; y++) {
      const line = b.getLine(b.viewportY + y), text = line.translateToString(true);
      const m = /\\S/.exec(text), first = m ? m.index : -1, colors = new Map();
      for (let x = 0; x < t.cols; x++) {
        line.getCell(x, cell);
        const ch = cell.getChars();
        const k = (ch.trim() ? 'fg ' + col(cell.getFgColorMode(), cell.getFgColor(), 'default') + ' ' : '') + 'bg ' + col(cell.getBgColorMode(), cell.getBgColor(), 'default') + (cell.isItalic() ? ' italic' : '') + (cell.isBold() ? ' bold' : '') + (cell.isDim() ? ' dim' : '');
        colors.set(k, (colors.get(k) || 0) + 1);
      }
      const lead = [];
      for (let x = 0; x < 8; x++) { line.getCell(x, cell); lead.push(JSON.stringify(cell.getChars() || ' ') + ':' + col(cell.getFgColorMode(), cell.getFgColor(), 'default') + '/' + col(cell.getBgColorMode(), cell.getBgColor(), 'default')); }
      const a = /[A-Za-z0-9]/.exec(text);
      // Runs of cells with one style: [first col, text, style].
      const spans = [];
      for (let x = 0; x < t.cols; x++) {
        line.getCell(x, cell);
        const k = col(cell.getFgColorMode(), cell.getFgColor(), 'fg') + '/' + col(cell.getBgColorMode(), cell.getBgColor(), 'bg') + (cell.isBold() ? ' bold' : '') + (cell.isItalic() ? ' italic' : '') + (cell.isUnderline() ? ' underline' : '') + (cell.isStrikethrough() ? ' strike' : '') + (cell.isDim() ? ' dim' : '');
        const last = spans.at(-1);
        if (last && last[2] === k) last[1] += cell.getChars() || ' ';
        else spans.push([x, cell.getChars() || ' ', k]);
      }
      out.push({y, first, firstAlnum: a ? a.index : -1, lead: lead.join(' '), last: text.length - 1, text, spans: spans.filter((s) => s[1].trim() || !s[2].endsWith("/bg")),
        attrs: [...colors.entries()].sort((a, b) => b[1] - a[1]).slice(0, 4).map(([k, v]) => k + ' x' + v)});
    }
    return out; })()`);
  const cw = toad.cell.css.width, ch = toad.cell.css.height, s = toad.scale;
  const ox = toad.iframeRect.x + toad.screenRect.x * s, oy = toad.iframeRect.y + toad.screenRect.y * s;
  const rowRect = (y, x0 = 0, x1 = toad.cols) => ({x: ox + x0 * cw * s, y: oy + y * ch * s, w: (x1 - x0) * cw * s, h: ch * s});
  const find = (re) => toad.rowsDump.find((r) => re.test(r.text));
  const rx = new RegExp(token), lastRow = toad.rowsDump.filter((r) => rx.test(r.text)).at(-1);
  const sumRow = toad.rowsDump.find((r) => /^\W*Here is the summary/.test(r.text)), promptRow = toad.rowsDump.find((r) => /echo:Here is/.test(r.text));
  const blank = toad.rowsDump.find((r) => r.first < 0);
  toad.layout = {
    lastAssistantRow: lastRow && {y: lastRow.y, firstCol: lastRow.first, textCol: lastRow.firstAlnum, textInsetPx: lastRow.firstAlnum * cw * s + toad.screenRect.x * s, leftInsetPx: lastRow.first * cw * s + toad.screenRect.x * s,
      rowsBelow: toad.rows - 1 - lastRow.y, pxFromIframeBottom: toad.iframeRect.h - (toad.screenRect.y + (lastRow.y + 1) * ch) * s},
    gridUnusedPx: {right: toad.iframeRect.w - (toad.screenRect.x + toad.cols * cw) * s, bottom: toad.iframeRect.h - (toad.screenRect.y + toad.rows * ch) * s},
  };
  const iff = toad.iframeRect;
  result.toadPixels = await sample(toadPng, {
    blankRow: blank && rowRect(blank.y),
    lastAssistantRow: lastRow && rowRect(lastRow.y, lastRow.firstAlnum, lastRow.firstAlnum + token.length),
    summaryRow: sumRow && rowRect(sumRow.y, sumRow.firstAlnum, sumRow.last + 1),
    userPromptRow: promptRow && rowRect(promptRow.y, promptRow.firstAlnum, promptRow.last + 1),
    placeholderRow: (() => { const r = toad.rowsDump.find((x) => /How can I help/.test(x.text)); return r && rowRect(r.y, r.firstAlnum, r.firstAlnum + 26); })(),
    footerRow: rowRect(toad.rows - 1, 0, 40),
    bottom3Rows: rowRect(toad.rows - 3, 0, toad.cols),
    gridRightGap: toad.layout.gridUnusedPx.right >= 1 ? {x: ox + toad.cols * cw * s, y: oy, w: toad.layout.gridUnusedPx.right, h: toad.rows * ch * s} : null,
    gridBottomGap: toad.layout.gridUnusedPx.bottom >= 1 ? {x: iff.x, y: oy + toad.rows * ch * s, w: iff.w, h: toad.layout.gridUnusedPx.bottom} : null,
    slotTopLeft: {x: iff.x + 20, y: iff.y + 6, w: 60, h: 6},
  });
  result.fontRequests = fontRequests;
  // The two phases side by side: the swap does not show when each pair matches.
  const ll = recent.lastLine?.lastLine, lastTop = oy + (lastRow?.y ?? NaN) * ch * s, lastX = toad.iframeRect.x + (toad.layout.lastAssistantRow?.textInsetPx ?? NaN);
  result.summary = {
    background: {recent: recent.slot.background, toadGrid: result.toadPixels.blankRow?.top[0], toadEdges: [result.toadPixels.gridRightGap?.top[0], result.toadPixels.gridBottomGap?.top[0]]},
    font: {recent: recent.text?.platformFonts?.map((f) => f.postScriptName).join(","), pageFaces: recent.pageFonts.faces, toad: `${toad.options.fontFamily} loaded=${toad.fonts.robotoCheck}`},
    sizeAndLine: {recent: `${recent.text?.fontSize}/${recent.text?.lineHeight}`, toadCell: `${toad.options.fontSize}px ${cw}x${ch}`},
    lastReplyLine: {recent: ll && [ll.x, ll.y], toad: [lastX, lastTop], delta: ll && [ll.x - lastX, ll.y - lastTop]},
  };
} catch (error) {
  result.error = String(error.stack || error);
} finally {
  result.errors = errors;
  writeFileSync(`${outDir}/measure.json`, JSON.stringify(result, null, 2));
  console.log(JSON.stringify({error: result.error || null, errors, out: `${outDir}/measure.json`, frames: result.swap?.frames?.length, summary: result.summary}));
  clearTimeout(killTimer);
  ws.close();
  chrome.kill("SIGTERM");
}

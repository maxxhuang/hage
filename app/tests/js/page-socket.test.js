"use strict";
// The page socket (#839): rpc calls, events and journal follows on one WebSocket, with the HTTP routes
// while no socket is ready. A fake WebSocket stands in for the browser's.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PageSocket = require("../../src/hage/web/static/page-socket.js");

const STATIC = path.join(__dirname, "../../src/hage/web/static");

class FakeSocket {
  static made = [];
  constructor(url) {
    this.url = url;
    this.sent = [];
    FakeSocket.made.push(this);
  }
  send(text) { this.sent.push(JSON.parse(text)); }
  open() { this.onopen?.(); }
  say(message) { this.onmessage?.({data: JSON.stringify(message)}); }
  ready() { this.open(); this.say({ready: true}); }
  drop(code = 1006) { this.onclose?.({code}); }
  get calls() { return this.sent.filter((m) => m.id !== undefined); }
}

function link() {
  FakeSocket.made = [];
  const timers = [];
  const ps = PageSocket.create({url: "ws://127.0.0.1:1/api/page/ws", token: "t0k", WebSocket: FakeSocket,
    later: (fn, ms) => timers.push([fn, ms])});
  return {ps, timers, socket: () => FakeSocket.made.at(-1)};
}

const settle = () => new Promise((r) => setImmediate(r));

test("the token is the first message, and the socket is used only once hage web says ready", () => {
  const {ps, socket} = link();
  assert.equal(socket().url, "ws://127.0.0.1:1/api/page/ws");
  assert.equal(ps.isReady(), false);
  socket().open();
  assert.deepEqual(socket().sent, [{token: "t0k"}]);
  assert.equal(ps.isReady(), false);
  socket().say({ready: true});
  assert.equal(ps.isReady(), true);
});

test("each call has its own id, and a reply goes to its own call in any order", async () => {
  const {ps, socket} = link();
  socket().ready();
  const one = ps.call("session.list", {span: "all"});
  const two = ps.call("ask.pending");
  const [a, b] = socket().calls;
  assert.notEqual(a.id, b.id);
  assert.deepEqual([a.method, a.params, b.method], ["session.list", {span: "all"}, "ask.pending"]);
  socket().say({id: b.id, result: {asks: []}});
  socket().say({id: a.id, result: {sessions: [1]}});
  assert.deepEqual(await one, {sessions: [1]});
  assert.deepEqual(await two, {asks: []});
});

test("a refusal maps to the error request() throws for that status and body", async () => {
  const {ps, socket} = link();
  socket().ready();
  const cases = [
    [{status: 403, body: {detail: "daemon.stop is not forwarded by hage web"}}, {message: "hage web is not answering", kind: "bridge-gone"}],
    [{status: 502, body: {error: "daemon-error", code: -32001, message: "no session matches 'nope'", data: {x: 1}}},
      {message: "no session matches 'nope'", kind: "daemon-error", code: -32001, data: {x: 1}}],
    [{status: 422, body: {detail: "bad"}}, {message: "bad", kind: "http", code: undefined, data: undefined}],
    [{status: 500, body: {}}, {message: "HTTP 500", kind: "http", code: undefined, data: undefined}],
  ];
  for (const [said, want] of cases) {
    const p = ps.call("m");
    socket().say({id: socket().calls.at(-1).id, ...said});
    const error = await p.then(() => null, (e) => e);
    assert.deepEqual({message: error.message, kind: error.kind, code: error.code, data: error.data},
      {code: undefined, data: undefined, ...want});
  }
});

test("a socket that closes fails its calls in flight as bridge-gone, and sends none of them again", async () => {
  const {ps, timers, socket} = link();
  socket().ready();
  const p = ps.call("session.prompt", {sessionId: "s_1", text: "hi"});
  const first = socket();
  first.drop();
  const error = await p.then(() => null, (e) => e);
  assert.equal(error.kind, "bridge-gone");
  assert.equal(ps.isReady(), false);
  timers.shift()[0]();
  assert.notEqual(socket(), first);
  socket().ready();
  assert.deepEqual(socket().sent, [{token: "t0k"}]);
});

test("the socket comes back with a growing backoff, reset once it is ready", () => {
  const {timers, socket} = link();
  socket().drop();
  socket().drop();  // the same closed socket again: nothing more
  assert.deepEqual(timers.map(([, ms]) => ms), [500]);
  timers.shift()[0]();
  socket().drop();
  timers.shift()[0]();
  socket().drop();
  assert.deepEqual(timers.map(([, ms]) => ms), [2000]);
  timers.shift()[0]();
  socket().ready();
  socket().drop();
  assert.deepEqual(timers.map(([, ms]) => ms), [500]);
  assert.equal(FakeSocket.made.length, 4);
});

test("a refused socket is not opened again: the page stays on HTTP", () => {
  const {ps, timers, socket} = link();
  socket().drop(1008);
  assert.deepEqual(timers, []);
  assert.equal(ps.isReady(), false);
});

test("events come until the socket closes, and a socket drop ends the follow as a stream end does", async () => {
  const {ps, socket} = link();
  socket().ready();
  const seen = [];
  let ended = false;
  const following = ps.followEvents((ev) => seen.push(ev)).then(() => { ended = true; });
  assert.deepEqual(socket().sent.at(-1), {subscribe: "events"});
  socket().say({event: "extensions.ready", data: null});
  socket().say({event: "sessions.changed", data: {ids: ["s_1"]}});
  await settle();
  assert.equal(ended, false);
  socket().drop();
  await following;
  assert.deepEqual(seen.map((e) => e.event), ["extensions.ready", "sessions.changed"]);
});

test("the daemon's going is the last events line", async () => {
  const {ps, socket} = link();
  socket().ready();
  const seen = [];
  const following = ps.followEvents((ev) => seen.push(ev));
  socket().say({error: "daemon-unreachable", message: "the daemon went away"});
  await following;
  assert.deepEqual(seen, [{error: "daemon-unreachable", message: "the daemon went away"}]);
});

test("a journal follow gets its lines and its end; a stop sends an unfollow; a drop says bridge-gone", () => {
  const {ps, socket} = link();
  socket().ready();
  const a = [], b = [], c = [];
  ps.follow({sessionId: "s_1", lastTurn: true}, (l) => a.push(l));
  const stopB = ps.follow({sessionId: "s_2", since: 4}, (l) => b.push(l));
  ps.follow({sessionId: "s_3"}, (l) => c.push(l));
  const [fa, fb, fc] = socket().sent.slice(1);
  assert.deepEqual(fa, {follow: fa.follow, sessionId: "s_1", since: 0, lastTurn: true});
  assert.deepEqual(fb, {follow: fb.follow, sessionId: "s_2", since: 4, lastTurn: false});
  socket().say({follow: fa.follow, line: {seq: 1}});
  socket().say({follow: fa.follow, line: {end: {seq: 1}}});
  socket().say({follow: fa.follow, line: {seq: 2}});
  stopB();
  assert.deepEqual(socket().sent.at(-1), {unfollow: fb.follow});
  socket().say({follow: fb.follow, line: {seq: 9}});
  socket().drop();
  socket().say({follow: fc.follow, line: {seq: 3}});
  assert.deepEqual(a, [{seq: 1}, {end: {seq: 1}}]);
  assert.deepEqual(b, []);
  assert.deepEqual(c, [{error: "bridge-gone", message: "the stream broke"}]);
});

// ---------------------------------------------------------------- the page, as the browser loads it

const stub = () => new Proxy(function () {}, {
  get: (t, k) => (k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k in t ? t[k] : (t[k] = stub())),
  apply: () => stub(), construct: () => stub(), set: (t, k, v) => ((t[k] = v), true)});

// The page scripts over a fetch that answers every call with `answer(url, body, init)`.
function page({socket = true, answer}) {
  FakeSocket.made = [];
  const fetched = [];
  const fetch = async (url, init = {}) => {
    const body = init.body ? JSON.parse(init.body) : null;
    fetched.push([url, body]);
    return answer(url, body, init);
  };
  const ctx = {document: stub(), console, URLSearchParams, URL, AbortController, TextDecoder, innerWidth: 1200, innerHeight: 800,
    scrollX: 0, scrollY: 0, setTimeout: () => 0, setInterval: () => 0, clearTimeout() {}, clearInterval() {},
    requestAnimationFrame: () => 0, fetch, localStorage: {getItem: () => null, setItem() {}, removeItem() {}},
    location: stub(), navigator: stub(), matchMedia: () => stub(), getComputedStyle: () => stub(), addEventListener() {},
    ResizeObserver: stub(), MutationObserver: stub(), IntersectionObserver: stub()};
  if (socket) ctx.WebSocket = FakeSocket;
  ctx.window = ctx.self = ctx;
  vm.createContext(ctx);
  const html = fs.readFileSync(path.join(STATIC, "fleet.html"), "utf8");
  for (const [, src] of html.matchAll(/<script src="\/static\/([^"]+)"/g)) {
    vm.runInContext(fs.readFileSync(path.join(STATIC, src), "utf8"), ctx, {filename: src});
  }
  fetched.length = 0;  // what the scripts ask for as they load
  return {run: (code) => vm.runInContext(code, ctx), fetched, socket: () => FakeSocket.made.at(-1)};
}

const json = (status, body) => ({ok: status < 300, status, json: async () => body});

test("with no WebSocket, rpc goes to POST /api/rpc as before", async () => {
  const p = page({socket: false, answer: () => json(200, {result: {asks: []}})});
  assert.deepEqual(await p.run(`rpc("ask.pending")`), {asks: []});
  assert.deepEqual(p.fetched, [["/api/rpc", {method: "ask.pending"}]]);
  assert.equal(FakeSocket.made.length, 0);
});

test("rpc uses HTTP until the socket is ready, then the socket; a dropped socket sends it back to HTTP", async () => {
  const p = page({answer: () => json(200, {result: "http"})});
  assert.equal(await p.run(`rpc("task.list")`), "http");
  p.socket().ready();
  const onSocket = p.run(`rpc("task.list")`);
  const sent = p.socket().calls.at(-1);
  assert.deepEqual([sent.method, p.fetched.length], ["task.list", 1]);
  p.socket().say({id: sent.id, result: "socket"});
  assert.equal(await onSocket, "socket");
  p.socket().drop();
  assert.equal(await p.run(`rpc("task.list")`), "http");
  assert.equal(p.fetched.length, 2);
});

test("a refusal on the socket throws the same error as the same refusal over HTTP", async () => {
  const refusals = [
    [403, {detail: "x is not forwarded by hage web"}],
    [502, {error: "daemon-error", code: -32602, message: "no session matches 'nope'", data: {k: 1}}],
    [503, {error: "daemon-unreachable", message: "the daemon is not running"}],
    [409, {error: "no-terminal", message: "Herdr is not running: nothing was ended"}],
    [422, {detail: [{msg: "Field required"}]}],
  ];
  for (const [status, body] of refusals) {
    const p = page({answer: () => json(status, body)});
    const shape = (e) => JSON.parse(JSON.stringify({message: e.message, kind: e.kind, code: e.code, data: e.data}));
    const viaHttp = await p.run(`rpc("m")`).then(() => null, shape);
    p.socket().ready();
    const pending = p.run(`rpc("m")`);
    p.socket().say({id: p.socket().calls.at(-1).id, status, body});
    const viaSocket = await pending.then(() => null, shape);
    assert.deepEqual(viaSocket, viaHttp, `HTTP ${status}`);
  }
});

test("the HTTP events stream gives way to the socket once it is ready", async () => {
  let aborted = false;
  const p = page({answer: (url, body, init) => {
    if (url !== "/api/events") return json(200, {result: null});
    const read = () => new Promise((_, fail) => init.signal.addEventListener("abort", () => {
      aborted = true;
      fail(Object.assign(new Error("aborted"), {name: "AbortError"}));
    }));
    return {ok: true, status: 200, body: {getReader: () => ({read})}};
  }});
  p.run("globalThis.seen = []");
  const following = p.run(`extFollow((ev) => seen.push(ev))`);
  await settle();
  assert.deepEqual(p.fetched.map(([url]) => url), ["/api/events"]);
  p.socket().ready();
  await settle();
  assert.equal(aborted, true);
  assert.deepEqual(p.socket().sent.at(-1), {subscribe: "events"});
  p.socket().say({event: "extensions.ready", data: null});
  p.socket().drop();
  await following;
  assert.deepEqual(JSON.parse(p.run("JSON.stringify(seen)")), [{event: "extensions.ready", data: null}]);
});

test("a journal follow goes on the socket when it is ready, and over HTTP when not", async () => {
  const p = page({answer: () => ({ok: false, status: 500, body: null})});
  p.run("globalThis.followed = []");
  p.run(`extCoreFollow("session.journal", {sessionId: "s_1"}, (l) => followed.push(l))`);
  await settle();
  assert.equal(p.fetched[0][0], "/api/sessions/s_1/journal?");
  p.socket().ready();
  p.run(`extCoreFollow("session.journal", {sessionId: "s_2", lastTurn: true}, (l) => followed.push(l))`);
  const sent = p.socket().sent.at(-1);
  assert.deepEqual(sent, {follow: sent.follow, sessionId: "s_2", since: 0, lastTurn: true});
  p.socket().say({follow: sent.follow, line: {end: {seq: 3}}});
  assert.deepEqual(JSON.parse(p.run("JSON.stringify(followed)")), [{error: "http", message: "HTTP 500"}, {end: {seq: 3}}]);
});

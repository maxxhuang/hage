// installed by hage (`hage hook install --agent opencode`); reinstalling overwrites this file.
// It reports this server's sessions to hage and gives the model hage's standing text. It never
// throws: with no daemon it does nothing.
// @ts-nocheck

import { createHash } from "node:crypto";
import net from "node:net";
import { homedir } from "node:os";

const SOCKET = "__HAGE_SOCKET__";
const AGENT = "__HAGE_AGENT__";
const REPLY_MS = 2000;
const STANDING_MS = 1000;
const RETRY_MS = 5000;
// The daemon opens an ask in about this time: an event that ends it never comes before.
const SETTLE_MS = 250;
const NO_STANDING_MS = 30000;
const REMEMBERED = 500;
const STORE_NAME = "opencode.db";

// The shared service inherits HAGE_STARTED from whichever pane started it: never step aside there.
function stepsAside(env, argv) {
  return Boolean(env.HAGE_STARTED) && !argv.includes("--service");
}

function serverKind(argv) {
  return argv.includes("--service") ? "service" : "private";
}

function joinPath(folder, name) {
  return folder.endsWith("/") ? folder + name : `${folder}/${name}`;
}

// Must match `store_path()` in extensions/opencode/store.py.
function storePath(env, home) {
  const folder = joinPath(env.XDG_DATA_HOME || joinPath(home, ".local/share"), "opencode");
  const override = env.OPENCODE_DB;
  if (override === ":memory:") return undefined;
  if (override) return override.startsWith("/") ? override : joinPath(folder, override);
  return joinPath(folder, STORE_NAME);
}

function memberPath(store, id) {
  return store ? `${store}/${id}` : "";
}

function learn(sessions, created) {
  if (!created?.sessionID) return;
  remember(sessions, created.sessionID, {
    parentID: created.parentID, cwd: created.location?.directory, agent: created.agent });
}

function remember(map, key, value) {
  map.delete(key);
  map.set(key, value);
  if (map.size > REMEMBERED) map.delete(map.keys().next().value);
}

function questionsOf(form) {
  return (Array.isArray(form?.fields) ? form.fields : []).map((f) => ({
    question: String(f.description || f.title || f.key || ""),
    header: String(f.title || ""),
    options: (Array.isArray(f.options) ? f.options : []).map((o) => ({
      label: String(o.label ?? o.value), description: o.description })),
  }));
}

const DESCRIBE = {
  "session.execution.started": (d) => ({ session: d.sessionID }),
  "session.execution.succeeded": (d) => ({ session: d.sessionID }),
  "session.execution.failed": (d) => ({ session: d.sessionID }),
  "session.execution.interrupted": (d) => ({ session: d.sessionID }),
  "permission.asked": (d) => ({ session: d.sessionID, key: d.id,
    extra: { toolCallId: d.source?.id, action: d.action, resources: d.resources, save: d.save } }),
  "permission.replied": (d) => ({ session: d.sessionID, key: d.requestID, extra: { reply: d.reply } }),
  "form.created": (d) => d.form?.metadata?.kind === "question"
    ? { session: d.form.sessionID, key: d.form.id,
      extra: { toolCallId: d.form.metadata.tool?.id, questions: questionsOf(d.form) } }
    : undefined,
  "form.cancelled": (d) => ({ session: d.sessionID, key: d.id }),
  "session.tool.success": (d) => ({ session: d.sessionID, toolCallId: d.id }),
  "session.tool.failed": (d) => ({ session: d.sessionID, toolCallId: d.id,
    extra: { error: d.error?.message } }),
};

function describe(type, data) {
  try {
    return DESCRIBE[type]?.(data ?? {});
  } catch {
    return undefined;
  }
}

const TURN_ENDS = ["session.execution.succeeded", "session.execution.failed",
  "session.execution.interrupted"];

// Never "always": OpenCode saves it as a rule for the whole project in the user's store.
function replyFor(stdout) {
  const decision = stdout?.decision;
  return decision === "once" || decision === "reject" ? decision : undefined;
}

// OpenCode sets up one instance per project folder, all on one event bus, and again at a reload:
// one state per process, and the first instance reports.
const STATE = Symbol.for(`hage.opencode.plugin:${SOCKET}`);

function shared() {
  return (globalThis[STATE] ??= {
    members: new Map(),
    sessions: new Map(),
    turns: new Map(),
    open: new Map(),
    byTool: new Map(),
    standing: new Map(),
    dead: false,
  });
}

function leads(S, member) {
  return S.members.keys().next().value === member;
}

function line(id, method, params) {
  return JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n";
}

function event(id, name, payload) {
  return line(id, "hook.permission", { agent: AGENT, event: name, payload });
}

function lines(socket, onMessage) {
  let buffer = "";
  socket.on("data", (chunk) => {
    buffer += chunk.toString();
    let at;
    while ((at = buffer.indexOf("\n")) >= 0) {
      const text = buffer.slice(0, at);
      buffer = buffer.slice(at + 1);
      try { onMessage(JSON.parse(text)); } catch {}
    }
  });
}

function connect() {
  const socket = net.createConnection(SOCKET);
  socket.unref?.();
  socket.on("error", () => {});
  return socket;
}

async function infoOf(S, ctx, id) {
  const known = S.sessions.get(id);
  if (known) return known;
  try {
    const got = await ctx.session.get({ sessionID: id });
    const info = { parentID: got?.parentID, cwd: got?.location?.directory, agent: got?.agent };
    remember(S.sessions, id, info);
    return info;
  } catch {
    return {};
  }
}

async function rootOf(S, ctx, id) {
  let top = id;
  let info = await infoOf(S, ctx, top);
  for (let hops = 0; info.parentID && hops < 16; hops++) {
    top = info.parentID;
    info = await infoOf(S, ctx, top);
  }
  return { top, info };
}

function identity(top, info) {
  return { sessionId: top, sessionFile: memberPath(storePath(process.env, process.env.HOME || homedir()), top),
    cwd: info.cwd || process.cwd(), pid: process.pid, server: serverKind(process.argv) };
}

function startTurn(S, top, who) {
  if (S.dead) return undefined;
  const known = S.turns.get(top);
  if (known) return known;
  const turn = { top, who, conn: undefined, queue: Promise.resolve(), replies: new Map(), next: 1,
    over: false, retry: undefined };
  S.turns.set(top, turn);
  hold(turn);
  return turn;
}

// Never answered: the drop of this connection tells the daemon the server is gone, even on SIGKILL.
function hold(turn) {
  clearTimeout(turn.retry);
  if (turn.over) return;
  const socket = connect();
  turn.conn = socket;
  socket.on("connect", () => socket.write(event(turn.next++, "session.execution.started", turn.who)));
  lines(socket, (message) => turn.replies.get(message.id)?.(message));
  socket.on("close", () => {
    if (turn.conn !== socket) return;
    turn.conn = undefined;
    for (const done of turn.replies.values()) done();
    if (!turn.over) {
      turn.retry = setTimeout(() => hold(turn), RETRY_MS);
      turn.retry.unref?.();
    }
  });
}

function send(turn, name, extra, after) {
  turn.queue = turn.queue.then(async () => {
    if (after) await after;
    await new Promise((resolve) => {
      const socket = turn.conn;
      if (!socket) return resolve();
      const write = () => {
        const id = turn.next++;
        const timer = setTimeout(done, REPLY_MS);
        function done() {
          clearTimeout(timer);
          turn.replies.delete(id);
          resolve();
        }
        turn.replies.set(id, done);
        socket.write(event(id, name, { ...turn.who, ...extra }));
      };
      if (!socket.connecting) return write();
      socket.once("connect", write);
      socket.once("close", resolve);
    });
  }).catch(() => {});
}

function finishTurn(S, turn, name) {
  S.turns.delete(turn.top);
  turn.over = true;
  clearTimeout(turn.retry);
  send(turn, name, {});
  turn.queue = turn.queue.then(() => turn.conn?.end());
  for (const [key, item] of S.open) {
    if (item.top !== turn.top) continue;
    forget(S, key);
    item.socket?.destroy();
  }
}

function forget(S, key) {
  const item = S.open.get(key);
  if (!item) return;
  S.open.delete(key);
  if (item.toolCallId) S.byTool.delete(item.toolCallId);
}

function track(S, key, item) {
  S.open.set(key, item);
  if (item.toolCallId) S.byTool.set(item.toolCallId, key);
}

function askDaemon(item, payload) {
  return new Promise((resolve) => {
    const socket = connect();
    item.socket = socket;
    let settled = false;
    const settle = (value) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(value);
    };
    const registered = setTimeout(() => item.release?.(), SETTLE_MS);
    registered.unref?.();
    socket.on("connect", () => socket.write(event(1, "permission.asked", payload)));
    lines(socket, (message) => settle(message.result?.stdout ?? undefined));
    socket.on("close", () => settle(undefined));
  });
}

async function answer(S, item, key, payload) {
  const decision = replyFor(await askDaemon(item, payload));
  if (!decision || !S.open.has(key)) return;
  for (const ctx of S.members.values()) {
    try {
      await ctx.permission.reply({ sessionID: item.session, requestID: key, decision });
      return;
    } catch {}
  }
}

const ENDS = ["permission.replied", "form.cancelled", "session.tool.success", "session.tool.failed"];

// The ask's own connection stays open: the daemon closes it once it has this end.
function end(S, type, key, item, said) {
  const turn = S.turns.get(item.top);
  if (turn) send(turn, type, { ...said.extra, callKey: key }, item.settled);
  forget(S, key);
}

function ask(S, top, who, said, key, asker) {
  const item = { session: said.session, top, toolCallId: said.extra.toolCallId };
  item.settled = new Promise((resolve) => { item.release = resolve; });
  track(S, key, item);
  answer(S, item, key, { ...who, ...said.extra, callKey: key, ...asker }).catch(() => {});
}

async function onEvent(S, ctx, ev) {
  const type = ev?.type;
  if (type === "session.created") return learn(S.sessions, ev.data);
  const said = describe(type, ev.data);
  if (!said) return;
  const key = said.key ?? S.byTool.get(said.toolCallId);
  const item = key ? S.open.get(key) : undefined;
  if (ENDS.includes(type)) return item ? end(S, type, key, item, said) : undefined;
  const { top, info } = await rootOf(S, ctx, said.session);
  const who = identity(top, info);
  const asker = said.session === top ? {} : {
    subagent: { id: said.session, type: (await infoOf(S, ctx, said.session)).agent } };
  if (type === "session.execution.started") {
    if (top === said.session) startTurn(S, top, who);
  } else if (TURN_ENDS.includes(type)) {
    const turn = S.turns.get(top);
    if (turn && top === said.session) finishTurn(S, turn, type);
  } else if (key && !item) {
    const turn = startTurn(S, top, who);
    if (!turn) return;
    if (type === "permission.asked") return ask(S, top, who, said, key, asker);
    track(S, key, { session: said.session, top, toolCallId: said.extra.toolCallId });
    send(turn, type, { ...said.extra, callKey: key, ...asker });
  }
}

function askStanding(who) {
  return new Promise((resolve) => {
    const socket = connect();
    let settled = false;
    const settle = (text) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      socket.destroy();
      resolve(typeof text === "string" && text ? text : undefined);
    };
    const timer = setTimeout(() => settle(undefined), STANDING_MS);
    socket.on("connect", () => socket.write(line(1, "hook.standing",
      { agent: AGENT, payload: who, hageHome: process.env.HAGE_HOME })));
    lines(socket, (message) => settle(message.result?.stdout?.text));
    socket.on("close", () => settle(undefined));
  });
}

async function standingFor(S, ctx, sessionID) {
  const { top, info } = await rootOf(S, ctx, sessionID);
  const kept = S.standing.get(top);
  if (kept?.pending) return kept.pending;
  if (kept && (kept.text || Date.now() - kept.at < NO_STANDING_MS)) return kept.text;
  const pending = askStanding(identity(top, info)).then((text) => {
    remember(S.standing, top, { text, at: Date.now() });
    return text;
  });
  remember(S.standing, top, { pending, at: Date.now() });
  return pending;
}

async function addStanding(S, ctx, e) {
  const text = await standingFor(S, ctx, e.sessionID);
  if (!text || !Array.isArray(e.system) || !e.system.length) return;
  // A second hage file (another home's) or a reload finds the text already there.
  if (e.system.some((part) => String(part?.text ?? "").includes(text))) return;
  e.system.push({ ...e.system[e.system.length - 1], text });
}

async function follow(S, ctx, member) {
  const iterator = ctx.event.subscribe()[Symbol.asyncIterator]();
  member.stop = () => {
    member.alive = false;
    try { iterator.return?.(); } catch {}
  };
  while (member.alive) {
    const { value, done } = await iterator.next();
    if (done) break;
    if (!leads(S, member)) continue;
    try { await onEvent(S, ctx, value); } catch {}
  }
}

function leave(S, member) {
  try {
    member.stop?.();
    S.members.delete(member);
    if (S.members.size) return;
    S.dead = true;
    for (const turn of S.turns.values()) {
      turn.over = true;
      clearTimeout(turn.retry);
      turn.conn?.destroy();
    }
    for (const item of S.open.values()) item.socket?.destroy();
    if (globalThis[STATE] === S) delete globalThis[STATE];
  } catch {}
}

const ID = `hage-${createHash("sha256").update(SOCKET).digest("hex").slice(0, 8)}`;

export default {
  id: ID,
  pure: { stepsAside, serverKind, storePath, memberPath, replyFor, describe, questionsOf, learn },
  setup: async (ctx) => {
    try {
      if (stepsAside(process.env, process.argv)) return () => {};
      const S = shared();
      const member = { alive: true };
      S.members.set(member, ctx);
      try {
        await ctx.session.hook("context", async (e) => {
          try { await addStanding(S, ctx, e); } catch {}
        });
      } catch {}
      follow(S, ctx, member).catch(() => {}).finally(() => leave(S, member));
      return () => leave(S, member);
    } catch {
      return () => {};
    }
  },
};

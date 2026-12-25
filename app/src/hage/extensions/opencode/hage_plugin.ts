// installed by hage (`hage hook install --agent opencode`, and in hage's own OpenCode config home
// for the servers hage drives); reinstalling overwrites this file. It reports this server's sessions
// to hage and gives the model hage's standing text. It never throws: with no daemon it does nothing.
// @ts-nocheck

import { createHash } from "node:crypto";
import net from "node:net";
import { homedir } from "node:os";

const SOCKET = "__HAGE_SOCKET__";
const AGENT = "__HAGE_AGENT__";
const REPLY_MS = 2000;
const STANDING_MS = 1000;
const RETRY_MS = 5000;
const NO_STANDING_MS = 30000;
const REMEMBERED = 500;
const STORE_NAME = "opencode.db";

// The shared service inherits HAGE_STARTED from whichever pane started it: it is never "driven".
function serverKind(env, argv) {
  if (argv.includes("--service")) return "service";
  return env.HAGE_STARTED ? "driven" : "private";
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

function sharedState() {
  return (globalThis[STATE] ??= {
    members: new Map(),
    sessions: new Map(),
    turns: new Map(),
    open: new Map(),
    byTool: new Map(),
    standing: new Map(),
    dead: false,
    driven: serverKind(process.env, process.argv) === "driven",
  });
}

function leads(state, member) {
  return state.members.keys().next().value === member;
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

async function infoOf(state, ctx, id) {
  const known = state.sessions.get(id);
  if (known) return known;
  for (const asked of [ctx, ...[...state.members.values()].filter((other) => other !== ctx)]) {
    try {
      const got = await asked.session.get({ sessionID: id });
      if (!got) continue;
      const info = { parentID: got.parentID, cwd: got.location?.directory, agent: got.agent };
      remember(state.sessions, id, info);
      return info;
    } catch {}
  }
  return {};
}

async function rootOf(state, ctx, id) {
  let rootId = id;
  let info = await infoOf(state, ctx, rootId);
  for (let hops = 0; info.parentID && hops < 16; hops++) {
    rootId = info.parentID;
    info = await infoOf(state, ctx, rootId);
  }
  return { rootId, info };
}

function identityOf(rootId, info) {
  return { sessionId: rootId, sessionFile: memberPath(storePath(process.env, process.env.HOME || homedir()), rootId),
    cwd: info.cwd || process.cwd(), pid: process.pid, server: serverKind(process.env, process.argv) };
}

function startTurn(state, rootId, identity) {
  if (state.dead) return undefined;
  const known = state.turns.get(rootId);
  if (known) return known;
  const turn = { rootId, identity, conn: undefined, queue: Promise.resolve(), replies: new Map(), next: 1,
    over: false, retry: undefined };
  state.turns.set(rootId, turn);
  hold(turn);
  return turn;
}

// Never answered: the drop of this connection tells the daemon the server is gone, even on SIGKILL.
function hold(turn) {
  clearTimeout(turn.retry);
  if (turn.over) return;
  const socket = connect();
  turn.conn = socket;
  socket.on("connect", () => socket.write(event(turn.next++, "session.execution.started", turn.identity)));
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

function send(turn, name, extra) {
  turn.queue = turn.queue.then(async () => {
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
        socket.write(event(id, name, { ...turn.identity, ...extra }));
      };
      if (!socket.connecting) return write();
      socket.once("connect", write);
      socket.once("close", resolve);
    });
  }).catch(() => {});
}

function finishTurn(state, turn, name) {
  state.turns.delete(turn.rootId);
  turn.over = true;
  clearTimeout(turn.retry);
  send(turn, name, {});
  turn.queue = turn.queue.then(() => turn.conn?.end()).catch(() => {});
  for (const [key, item] of state.open) {
    if (item.rootId !== turn.rootId) continue;
    forget(state, key);
    item.socket?.destroy();
  }
}

function forget(state, key) {
  const item = state.open.get(key);
  if (!item) return;
  state.open.delete(key);
  if (item.toolCallId) state.byTool.delete(item.toolCallId);
}

function track(state, key, item) {
  state.open.set(key, item);
  if (item.toolCallId) state.byTool.set(item.toolCallId, key);
}

function sendOnce(name, payload) {
  const socket = connect();
  const timer = setTimeout(() => socket.destroy(), REPLY_MS);
  timer.unref?.();
  socket.on("connect", () => socket.write(event(1, name, payload)));
  lines(socket, () => socket.destroy());
  socket.on("close", () => clearTimeout(timer));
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
    socket.on("connect", () => socket.write(event(1, "permission.asked", payload)));
    lines(socket, (message) => settle(message.result));
    socket.on("close", () => settle(undefined));
  });
}

async function answer(state, item, key, payload) {
  const result = await askDaemon(item, payload);
  // Declined in a driven server: a hage prompt is open and ACP carries the ask.
  if (result?.declined) return forget(state, key);
  // A driven server shows no dialog: an unanswered cancel would hold the fire forever.
  const cancelled = state.driven && result?.stdout?.cancelled;
  const decision = replyFor(result?.stdout) ?? (cancelled ? "reject" : undefined);
  if (!decision || !state.open.has(key)) return;
  for (const ctx of state.members.values()) {
    try {
      await ctx.permission.reply({ sessionID: item.session, requestID: key, decision });
      return;
    } catch {}
  }
}

const ENDS = ["permission.replied", "form.cancelled", "session.tool.success", "session.tool.failed"];

// The ask's own connection stays open: the daemon closes it once it has this end.
function end(state, type, key, item, described) {
  const turn = state.turns.get(item.rootId);
  if (turn) send(turn, type, { ...described.extra, callKey: key });
  forget(state, key);
}

function ask(state, rootId, identity, described, key, asker) {
  const item = { session: described.session, rootId, identity, toolCallId: described.extra.toolCallId };
  track(state, key, item);
  answer(state, item, key, { ...identity, ...described.extra, callKey: key, ...asker }).catch(() => {});
}

async function onEvent(state, ctx, ev) {
  const type = ev?.type;
  if (type === "session.created") return learn(state.sessions, ev.data);
  const described = describe(type, ev.data);
  if (!described) return;
  const key = described.key ?? state.byTool.get(described.toolCallId);
  const item = key ? state.open.get(key) : undefined;
  if (ENDS.includes(type)) return item ? end(state, type, key, item, described) : undefined;
  const { rootId, info } = await rootOf(state, ctx, described.session);
  const identity = identityOf(rootId, info);
  const asker = described.session === rootId ? {} : {
    subagent: { id: described.session, type: (await infoOf(state, ctx, described.session)).agent } };
  if (type === "session.execution.started") {
    if (rootId === described.session) startTurn(state, rootId, identity);
  } else if (TURN_ENDS.includes(type)) {
    const turn = state.turns.get(rootId);
    if (turn && rootId === described.session) finishTurn(state, turn, type);
  } else if (key && !item) {
    const turn = startTurn(state, rootId, identity);
    if (!turn) return;
    if (type === "permission.asked") return ask(state, rootId, identity, described, key, asker);
    track(state, key, { session: described.session, rootId, toolCallId: described.extra.toolCallId });
    send(turn, type, { ...described.extra, callKey: key, ...asker });
  }
}

// No turn connection and no standing text here: hage drives this server over ACP, which carries
// everything but the asks raised while no hage prompt is open (an automation fire, #1183).
async function onDrivenEvent(state, ctx, ev) {
  const type = ev?.type;
  if (type !== "permission.asked" && !ENDS.includes(type)) return;
  const described = describe(type, ev.data);
  if (!described) return;
  const key = described.key ?? state.byTool.get(described.toolCallId);
  const item = key ? state.open.get(key) : undefined;
  if (ENDS.includes(type)) {
    if (!item || state.dead) return;
    forget(state, key);
    return sendOnce(type, { ...item.identity, ...described.extra, callKey: key });
  }
  if (!key || item) return;
  const { rootId, info } = await rootOf(state, ctx, described.session);
  const asker = described.session === rootId ? {} : {
    subagent: { id: described.session, type: (await infoOf(state, ctx, described.session)).agent } };
  ask(state, rootId, identityOf(rootId, info), described, key, asker);
}

function askStanding(identity) {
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
      { agent: AGENT, payload: identity, hageHome: process.env.HAGE_HOME })));
    lines(socket, (message) => settle(message.result?.stdout?.text));
    socket.on("close", () => settle(undefined));
  });
}

async function standingFor(state, ctx, sessionID) {
  const { rootId, info } = await rootOf(state, ctx, sessionID);
  const kept = state.standing.get(rootId);
  if (kept?.pending) return kept.pending;
  if (kept && (kept.text || Date.now() - kept.at < NO_STANDING_MS)) return kept.text;
  const pending = askStanding(identityOf(rootId, info)).then((text) => {
    remember(state.standing, rootId, { text, at: Date.now() });
    return text;
  });
  remember(state.standing, rootId, { pending, at: Date.now() });
  return pending;
}

async function addStanding(state, ctx, context) {
  const text = await standingFor(state, ctx, context.sessionID);
  if (!text || !Array.isArray(context.system) || !context.system.length) return;
  // A second hage file (another home's) or a reload finds the text already there.
  if (context.system.some((part) => String(part?.text ?? "").includes(text))) return;
  context.system.push({ ...context.system[context.system.length - 1], text });
}

async function follow(state, ctx, member, handle) {
  const iterator = ctx.event.subscribe()[Symbol.asyncIterator]();
  member.stop = () => {
    member.alive = false;
    try { iterator.return?.(); } catch {}
  };
  while (member.alive) {
    const { value, done } = await iterator.next();
    if (done) break;
    if (!leads(state, member)) continue;
    try { await handle(state, ctx, value); } catch {}
  }
}

function leave(state, member) {
  try {
    member.stop?.();
    state.members.delete(member);
    if (state.members.size) return;
    state.dead = true;
    for (const turn of state.turns.values()) {
      turn.over = true;
      clearTimeout(turn.retry);
      turn.conn?.destroy();
    }
    for (const item of state.open.values()) item.socket?.destroy();
    if (globalThis[STATE] === state) delete globalThis[STATE];
  } catch {}
}

const ID = `hage-${createHash("sha256").update(SOCKET).digest("hex").slice(0, 8)}`;

export default {
  id: ID,
  pure: { serverKind, storePath, memberPath, replyFor, describe, questionsOf, learn },
  setup: async (ctx) => {
    try {
      const state = sharedState();
      const { driven } = state;
      const member = { alive: true };
      state.members.set(member, ctx);
      if (!driven) {
        try {
          await ctx.session.hook("context", async (context) => {
            try { await addStanding(state, ctx, context); } catch {}
          });
        } catch {}
      }
      follow(state, ctx, member, driven ? onDrivenEvent : onEvent).catch(() => {})
        .finally(() => leave(state, member));
      return () => leave(state, member);
    } catch {
      return () => {};
    }
  },
};

// Loads hage's OpenCode plugin the way an OpenCode server does and runs the commands read from
// stdin, one JSON line each. The first argument is the plugin file; a `--service` argument stays in
// `process.argv`, as it does in the shared service. Commands:
//   {cmd: "setup", instance}            set up one more instance of the plugin (one for each project folder)
//   {cmd: "cleanup", instance}          run that instance's cleanup
//   {cmd: "emit", type, data}           put an event on the bus every instance listens to
//   {cmd: "session", id, info[, instance]}   what `ctx.session.get` returns for a session; with an
//                                        instance, only that instance's ctx finds it
//   {cmd: "context", instance, sessionID, system}   run the instance's `session.context` hooks
//   {cmd: "fail", get, reply, hook, end}   make `ctx.session.get`, `ctx.permission.reply`, `ctx.session.hook`
//                                        or a socket's `end()` throw
//   {cmd: "pure", name, args}           call a pure function of the plugin
// Each result is one JSON line on stdout: {setup}, {cleanup}, {reply}, {context, gets}, {pure},
// {ended} (a socket `end()` that was made to throw) and {unhandled} (a rejection nobody handled).
// @ts-nocheck

import net from "node:net";

const plugin = (await import(process.argv[2])).default;
const out = (value) => console.log(JSON.stringify(value));
process.on("unhandledRejection", (reason) => out({ unhandled: String(reason) }));

const streams = new Set();
function subscribe() {
  const queue = [];
  let wake;
  let closed = false;
  const stream = {
    push(value) { queue.push(value); wake?.(); },
  };
  streams.add(stream);
  return {
    [Symbol.asyncIterator]() {
      return {
        next: async () => {
          while (!queue.length && !closed) await new Promise((resolve) => { wake = resolve; });
          return queue.length ? { value: queue.shift(), done: false } : { value: undefined, done: true };
        },
        return: async () => {
          closed = true;
          streams.delete(stream);
          wake?.();
          return { value: undefined, done: true };
        },
      };
    },
  };
}

const sessions = new Map();
const scopes = new Map();
const failing = { get: false, reply: false, hook: false, end: false };
const realEnd = net.Socket.prototype.end;
net.Socket.prototype.end = function (...args) {
  if (!failing.end) return realEnd.apply(this, args);
  out({ ended: true });
  throw new Error("end failed");
};
let gets = 0;
const instances = new Map();

function makeCtx(instance) {
  const hooks = [];
  return {
    hooks,
    event: { subscribe },
    session: {
      hook: async (name, fn) => {
        if (failing.hook) throw new Error("hook refused");
        if (name === "context") hooks.push(fn);
      },
      get: async ({ sessionID }) => {
        gets++;
        const scope = scopes.get(sessionID);
        if (failing.get || !sessions.has(sessionID) || (scope !== undefined && scope !== instance)) {
          throw new Error("no such session");
        }
        return sessions.get(sessionID);
      },
    },
    permission: {
      reply: async (args) => {
        if (failing.reply) throw new Error("reply failed");
        out({ reply: args, instance });
      },
    },
  };
}

let buffer = "";
for await (const chunk of Bun.stdin.stream()) {
  buffer += new TextDecoder().decode(chunk);
  let at;
  while ((at = buffer.indexOf("\n")) >= 0) {
    const command = JSON.parse(buffer.slice(0, at));
    buffer = buffer.slice(at + 1);
    const { cmd, instance } = command;
    if (cmd === "setup") {
      const ctx = makeCtx(instance);
      const cleanup = await plugin.setup(ctx);
      instances.set(instance, { ctx, cleanup });
      out({ setup: instance, id: plugin.id, cleanup: typeof cleanup });
    } else if (cmd === "cleanup") {
      await instances.get(instance)?.cleanup?.();
      instances.delete(instance);
      out({ cleanup: instance });
    } else if (cmd === "emit") {
      for (const stream of streams) stream.push({ type: command.type, data: command.data });
    } else if (cmd === "session") {
      sessions.set(command.id, command.info);
      if (instance != null) scopes.set(command.id, instance);
    } else if (cmd === "fail") {
      Object.assign(failing, { get: !!command.get, reply: !!command.reply, hook: !!command.hook,
        end: !!command.end });
    } else if (cmd === "context") {
      const event = { sessionID: command.sessionID, system: command.system };
      for (const fn of instances.get(instance)?.ctx.hooks ?? []) await fn(event);
      out({ context: event.system, gets });
    } else if (cmd === "pure") {
      out({ pure: plugin.pure[command.name](...command.args) ?? null });
    }
  }
}
await new Promise(() => {});

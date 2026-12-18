// installed by hage (`hage hook install --agent <agent>`); reinstalling overwrites this file.
// It reports, and steers a running turn when hage asks: the agent's own dialog still decides
// every call. In a session hage starts it also registers hage's question tool, whose
// Question ask a human answers in hage (#425).
// @ts-nocheck

import net from "node:net";

const SOCKET = "__HAGE_SOCKET__";
const AGENT = "__HAGE_AGENT__";
const RETRY_MS = 5000;
const REPLY_MS = 2000;
const STANDING_MS = 1000;
const QUESTION_TOOL = "ask";
// The daemon's frames this file reads; one without "session.prompt" has no live delivery.
const FRAMES = ["session.steer", "session.prompt"];
// How long a live delivery may wait for its run to start before the channel is free again.
const START_MS = 5000;
// How many answered live deliveries are kept, to answer a resend the same way.
const ANSWERS_KEPT = 100;
// hage's question tool, by name, only in the process of a session hage starts (the daemon
// sets the variable); a terminal omp keeps its own `ask`, a terminal pi has none.
const HAGE_QUESTION_TOOL = process.env.HAGE_QUESTION_TOOL;
const QUESTION_GUIDELINE = (tool) =>
  `When you need a decision or an approval from the user (which option to pick, whether to`
  + ` commit, push, merge, delete, or go on), do not ask it in prose at the end of your reply.`
  + ` Call \`${tool}\` with clear options instead. Only use prose for plain information.`;
const QUESTION_PARAMETERS = {
  type: "object",
  properties: {
    questions: {
      type: "array",
      minItems: 1,
      description: "The questions for the user, each with its options; the user may also answer in their own words.",
      items: {
        type: "object",
        properties: {
          question: { type: "string", description: "The question, one sentence." },
          header: { type: "string", description: "A short label for the question (optional)." },
          options: {
            type: "array",
            // An object option must stay an object: omp JSON-encodes one that the schema types as a string (#433).
            items: { anyOf: [
              { type: "string" },
              { type: "object", properties: { label: { type: "string" }, description: { type: "string" } }, required: ["label"] },
            ] },
            description: "The choices to offer, two or more (optional): a label, or {label, description}.",
          },
          multiSelect: { type: "boolean", description: "The user may pick several options." },
        },
        required: ["question"],
      },
    },
  },
  required: ["questions"],
};

export default function (pi) {
  let conn;
  let session;
  let context;
  let retry;
  let shuttingDown = false;
  // The turn a live delivery started ({requestId, started, at}), until its `agent_end`.
  let channelTurn;
  // Prompts queued behind a turn ({text, requestId}), until their user message starts a turn.
  let queued = [];
  // The outcome of each live delivery that sent or queued, by request id.
  const answers = new Map();
  let nextId = 1;
  let queue = Promise.resolve();
  const replies = new Map();
  const argsByCall = new Map();

  function identity(ctx) {
    const manager = ctx?.sessionManager;
    let file;
    let id;
    try { file = manager?.getSessionFile?.(); } catch {}
    try { id = manager?.getSessionId?.(); } catch {}
    if (typeof id !== "string" || !id) return undefined;
    return { sessionId: id, sessionFile: typeof file === "string" ? file : "", cwd: ctx?.cwd || process.cwd(),
      pid: process.pid };
  }

  function request(event, payload) {
    const id = nextId++;
    return { id, line: JSON.stringify({ jsonrpc: "2.0", id, method: "hook.permission",
      params: { agent: AGENT, event, payload: { ...session, ...payload } } }) + "\n" };
  }

  // One connection per session, held by a request the daemon never answers: when the
  // agent exits, even by SIGKILL, the connection drops and the daemon closes every open
  // wait and stops calling the session live.
  function open() {
    clearTimeout(retry);
    if (!session || shuttingDown) return;
    const socket = net.createConnection(SOCKET);
    conn = socket;
    let buffer = "";
    socket.on("connect", () => socket.write(request("session_start", { frames: FRAMES,
      channelTurn: channelTurn?.requestId }).line));
    socket.on("data", (chunk) => {
      buffer += chunk.toString();
      let at;
      while ((at = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, at);
        buffer = buffer.slice(at + 1);
        let message;
        try { message = JSON.parse(line); } catch { continue; }
        if (message.method === "session.steer") steer(socket, message);
        else if (message.method === "session.prompt") prompt(socket, message);
        else replies.get(message.id)?.(message);
      }
    });
    socket.on("error", () => {});
    socket.on("close", () => {
      if (conn !== socket) return;
      conn = undefined;
      for (const done of replies.values()) done();
      if (!shuttingDown) {
        retry = setTimeout(open, RETRY_MS);
        retry.unref?.();
      }
    });
  }

  // A steer joins the running turn. Sent while idle it would start a run that ACP never
  // shows, so hage gets "idle" and sends a prompt.
  function steer(socket, message) {
    let outcome = "idle";
    try {
      if (context && !context.isIdle()) {
        pi.sendUserMessage(String(message.params?.text ?? ""), { deliverAs: "steer" });
        outcome = "queued";
      }
    } catch {
      outcome = "failed";
    }
    socket.write(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { outcome } }) + "\n");
  }

  // A live delivery: check and send in one step, so no turn and no draft of the human's can
  // come in between. With `queue`, a running turn gets it in the agent's follow-up queue.
  function prompt(socket, message) {
    const text = String(message.params?.text ?? "");
    const requestId = message.params?.requestId;
    let outcome = answers.get(requestId);
    try {
      if (outcome) {
        // A resend of one the daemon got no answer to: it was sent already.
      } else if (context && message.params?.queue && !context.isIdle()) {
        pi.sendUserMessage(text, { deliverAs: "followUp", expandPromptTemplates: false });
        queued.push({ text, requestId });
        outcome = "queued";
      } else if (!context || channelBusy() || !context.isIdle() || context.hasPendingMessages?.()) {
        outcome = "busy";
      } else if (String(context.ui?.getEditorText?.() ?? "").trim()) {
        outcome = "typing";
      } else {
        pi.sendUserMessage(text, { expandPromptTemplates: false });
        channelTurn = { requestId, started: false, at: Date.now() };
        outcome = "sent";
      }
    } catch {
      outcome = "busy";
    }
    if (typeof requestId === "string" && (outcome === "sent" || outcome === "queued")) {
      answers.set(requestId, outcome);
      if (answers.size > ANSWERS_KEPT) answers.delete(answers.keys().next().value);
    }
    socket.write(JSON.stringify({ jsonrpc: "2.0", id: message.id, result: { outcome } }) + "\n");
  }

  // A send whose run never started (the agent took it as no turn) frees the channel again.
  function channelBusy() {
    if (!channelTurn) return false;
    if (channelTurn.started || Date.now() - channelTurn.at < START_MS || !context.isIdle()
      || context.hasPendingMessages?.()) return true;
    endChannelTurn();
    return false;
  }

  function close() {
    const socket = conn;
    conn = undefined;
    socket?.end();
  }

  // One event at a time, each after the daemon's reply to the one before: an ask must be
  // open before its end arrives. Never awaited by the agent, so its dialog never waits on hage.
  function send(event, payload) {
    queue = queue.then(() => new Promise((resolve) => {
      const socket = conn;
      if (!socket) return resolve();
      const write = () => {
        const { id, line } = request(event, payload);
        const timer = setTimeout(done, REPLY_MS);
        function done() {
          clearTimeout(timer);
          replies.delete(id);
          resolve();
        }
        replies.set(id, done);
        socket.write(line);
      };
      if (!socket.connecting) return write();
      // After the hold, which `open` writes on the same event.
      socket.once("connect", write);
      socket.once("close", resolve);
    }));
  }

  // One request on its own connection, held open until the daemon answers: the human's
  // answer, a decline, a cancel (the session was stopped or interrupted), or nothing (the
  // daemon is gone or gave no answer). The drop of this connection ends the ask in hage.
  function askHage(ctx, toolCallId, questions, signal) {
    return new Promise((resolve) => {
      const who = identity(ctx) || { cwd: ctx?.cwd || process.cwd(), pid: process.pid };
      const { line } = request("question", { ...who, toolCallId, questions });
      const socket = net.createConnection(SOCKET);
      let buffer = "";
      let settled = false;
      const settle = (result) => {
        if (settled) return;
        settled = true;
        socket.end();
        resolve(result);
      };
      socket.on("connect", () => socket.write(line));
      socket.on("data", (chunk) => {
        buffer += chunk.toString();
        const at = buffer.indexOf("\n");
        if (at < 0) return;
        let message;
        try { message = JSON.parse(buffer.slice(0, at)); } catch { return settle(undefined); }
        settle(message.result?.stdout ?? undefined);
      });
      socket.on("error", () => settle(undefined));
      socket.on("close", () => settle(undefined));
      signal?.addEventListener("abort", () => settle({ cancelled: "the turn was aborted" }), { once: true });
    });
  }

  function questionResult(questions, said) {
    if (said?.answers) {
      const lines = questions.map((q) => `${q.question}\n→ ${said.answers[q.question] ?? "(no answer)"}`);
      return { content: [{ type: "text", text: `The user answered:\n${lines.join("\n")}` }],
        details: { answers: said.answers } };
    }
    if (said?.declined) {
      const why = said.feedback ? ` The user said: ${said.feedback}` : "";
      return { content: [{ type: "text", text: `The user declined to answer.${why}` }],
        details: { declined: true } };
    }
    const why = said?.cancelled ? `the question was cancelled: ${said.cancelled}`
      : "hage could not reach the user";
    return { content: [{ type: "text", text: `No answer: ${why}.` }], isError: true,
      details: { cancelled: said?.cancelled ?? null } };
  }

  if (HAGE_QUESTION_TOOL) {
    pi.registerTool({
      name: HAGE_QUESTION_TOOL,
      label: "Ask the user",
      description: "Ask the user one or more questions and wait for the answers. Offer clear"
        + " options; the user can also answer in their own words, or decline.",
      promptGuidelines: [QUESTION_GUIDELINE(HAGE_QUESTION_TOOL)],
      parameters: QUESTION_PARAMETERS,
      async execute(toolCallId, params, signal, _onUpdate, ctx) {
        const questions = Array.isArray(params?.questions) ? params.questions : [];
        const said = await askHage(ctx, toolCallId, questions, signal);
        return questionResult(questions, said);
      },
    });
  }

  function start(ctx) {
    if (ctx?.hasUI !== true) return false;
    const next = identity(ctx);
    if (!next) return false;
    context = ctx;
    if (session?.sessionId === next.sessionId && conn) return true;
    close();
    session = next;
    open();
    return true;
  }

  function text(result) {
    const content = Array.isArray(result?.content) ? result.content : [];
    return content.filter((c) => c?.type === "text").map((c) => c.text).join("\n");
  }

  // pi ends the old session with a shutdown before `/new`, `/resume` and `/fork`.
  pi.on("session_start", (_event, ctx) => { shuttingDown = false; start(ctx); });
  pi.on("session_switch", (_event, ctx) => { start(ctx); });

  pi.on("tool_execution_start", (event, ctx) => {
    if (!start(ctx)) return;
    argsByCall.set(event.toolCallId, event.args);
    if (event.toolName === QUESTION_TOOL) {
      send("tool_execution_start", { toolName: event.toolName, toolCallId: event.toolCallId,
        args: event.args });
    }
  });

  pi.on("tool_approval_requested", (event, ctx) => {
    if (!start(ctx)) return;
    send("tool_approval_requested", { toolName: event.toolName, toolCallId: event.toolCallId,
      args: argsByCall.get(event.toolCallId), reason: event.reason,
      approvalMode: event.approvalMode });
  });

  pi.on("tool_approval_resolved", (event, ctx) => {
    if (!start(ctx)) return;
    send("tool_approval_resolved", { toolName: event.toolName, toolCallId: event.toolCallId,
      approved: event.approved, reason: event.reason });
  });

  pi.on("tool_execution_end", (event, ctx) => {
    argsByCall.delete(event.toolCallId);
    if (event.toolName !== QUESTION_TOOL || !start(ctx)) return;
    send("tool_execution_end", { toolName: event.toolName, toolCallId: event.toolCallId,
      isError: event.isError, result: text(event.result) });
  });

  // The standing text for a session hage did not start, from the daemon (#531). Nothing when
  // the daemon does not answer in STANDING_MS.
  function askStanding(ctx) {
    return new Promise((resolve) => {
      const who = identity(ctx);
      const line = JSON.stringify({ jsonrpc: "2.0", id: 1, method: "hook.standing",
        params: { agent: AGENT, payload: who || {}, hageHome: process.env.HAGE_HOME } }) + "\n";
      const socket = net.createConnection(SOCKET);
      let buffer = "";
      let settled = false;
      const settle = (text) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        socket.destroy();
        resolve(typeof text === "string" && text ? text : undefined);
      };
      const timer = setTimeout(() => settle(undefined), STANDING_MS);
      socket.on("connect", () => socket.write(line));
      socket.on("data", (chunk) => {
        buffer += chunk.toString();
        const at = buffer.indexOf("\n");
        if (at < 0) return;
        let message;
        try { message = JSON.parse(buffer.slice(0, at)); } catch { return settle(undefined); }
        settle(message.result?.stdout?.text);
      });
      socket.on("error", () => settle(undefined));
      socket.on("close", () => settle(undefined));
    });
  }

  // The standing text hage's extensions gave at create or resume, in this process's
  // environment; in a session hage did not start, asked from the daemon at each turn. omp's
  // prompt is a list, pi's a string. A second hage.ts (a test home's) sees the text already
  // there and adds nothing.
  pi.on("before_agent_start", async (event, ctx) => {
    const standing = process.env.HAGE_STANDING
      || (process.env.HAGE_STARTED ? undefined : await askStanding(ctx ?? context));
    const prompt = event?.systemPrompt;
    if (!standing) return undefined;
    if (Array.isArray(prompt)) {
      if (prompt.some((part) => String(part).includes(standing))) return undefined;
      return { systemPrompt: [...prompt, standing] };
    }
    if (typeof prompt !== "string" || prompt.includes(standing)) return undefined;
    return { systemPrompt: `${prompt}\n\n${standing}` };
  });

  function endChannelTurn() {
    const requestId = channelTurn?.requestId;
    channelTurn = undefined;
    if (typeof requestId === "string") send("channel_turn_end", { requestId });
  }

  pi.on("agent_start", () => {
    if (channelTurn) channelTurn.started = true;
  });

  // A queued prompt is known by its text: one the human edited or cleared is never reported.
  pi.on("message_start", (event) => {
    const message = event?.message;
    if (!queued.length || message?.role !== "user") return;
    const content = message.content;
    const said = typeof content === "string" ? content
      : Array.isArray(content) ? content.filter((c) => c?.type === "text").map((c) => c.text).join("\n")
      : "";
    const at = queued.findIndex((q) => q.text === said);
    if (at < 0) return;
    const [{ requestId }] = queued.splice(at, 1);
    endChannelTurn();
    channelTurn = { requestId, started: true, at: Date.now() };
    if (typeof requestId === "string") send("channel_turn_start", { requestId });
  });

  // What is still queued here then was edited or cleared by the human: it never starts.
  pi.on("agent_end", (_event, ctx) => {
    endChannelTurn();
    if (start(ctx ?? context)) send("agent_end", {});
    if ((ctx ?? context)?.hasPendingMessages?.() || !queued.length) return;
    const requestIds = queued.map((q) => q.requestId).filter((r) => typeof r === "string");
    queued = [];
    if (requestIds.length) send("channel_queue_drop", { requestIds });
  });

  pi.on("session_shutdown", () => {
    shuttingDown = true;
    clearTimeout(retry);
    close();
  });
}

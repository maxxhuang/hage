// Loads an omp or pi extension the way the agent does and fires the events read from stdin,
// one JSON line each: {"event": name, "data": {...}}. An optional second argument is the
// session id. The event "busy" sets what `ctx.isIdle()` says, "editor" what
// `ctx.ui.getEditorText()` says; each `pi.sendUserMessage` is printed as one JSON line, and so
// is each handler's result as {event, result}. The event "tools" prints the registered tools
// as {tools: [{name, guidelines}]}; "call_tool" {name, toolCallId, params} runs one and prints
// its result as {event, result}. Used by test_omp_observe.py, test_pi_liveness.py,
// test_standing_text.py, test_live_delivery.py and test_question_tool.py.
// @ts-nocheck

const handlers = new Map();
const tools = new Map();
let idle = true;
let editor = "";
const pi = {
  on: (name, fn) => handlers.set(name, [...(handlers.get(name) || []), fn]),
  sendUserMessage: (text, options) => console.log(JSON.stringify({ text, options })),
  registerTool: (tool) => tools.set(tool.name, tool),
};
const sessionId = process.argv[3] || "01JOMP000000000000000000AA";
const ctx = {
  hasUI: true,
  isIdle: () => idle,
  hasPendingMessages: () => false,
  ui: { getEditorText: () => editor },
  cwd: "/tmp/omp-ws",
  sessionManager: {
    getSessionId: () => sessionId,
    getSessionFile: () => `/tmp/omp/${sessionId}.jsonl`,
  },
};

const extension = await import(process.argv[2]);
extension.default(pi);

// FAKE_OMP_EVENT_DELAY_MS delays each stdin event: a race check for the test's ordering.
const eventDelay = Number(process.env.FAKE_OMP_EVENT_DELAY_MS || 0);
let buffer = "";
for await (const chunk of Bun.stdin.stream()) {
  buffer += new TextDecoder().decode(chunk);
  let at;
  while ((at = buffer.indexOf("\n")) >= 0) {
    const { event, data } = JSON.parse(buffer.slice(0, at));
    buffer = buffer.slice(at + 1);
    if (eventDelay) await Bun.sleep(eventDelay);
    if (event === "busy") idle = !data.busy;
    if (event === "editor") editor = data.text;
    if (event === "tools") {
      console.log(JSON.stringify({ tools: [...tools.values()].map((t) => ({ name: t.name,
        guidelines: t.promptGuidelines, parameters: t.parameters })) }));
      continue;
    }
    if (event === "call_tool") {
      const result = await tools.get(data.name).execute(data.toolCallId, data.params,
        new AbortController().signal, undefined, ctx);
      console.log(JSON.stringify({ event, result }));
      continue;
    }
    for (const fn of handlers.get(event) || []) {
      const result = await fn({ type: event, ...data }, ctx);
      if (result !== undefined) console.log(JSON.stringify({ event, result }));
    }
  }
}
await new Promise(() => {});

// hage's gate for the pi it drives over pi-acp, loaded with `-e`; never installed.
// pi-acp turns `ctx.ui.confirm` into `session/request_permission`; the message carries
// the call, so hage can show the tool and its input instead of a bare confirm.
// @ts-nocheck

const READ_ONLY = new Set(["read", "grep", "find", "ls"]);

export default function (pi) {
  pi.on("tool_call", async (event, ctx) => {
    if (READ_ONLY.has(event.toolName)) return;
    const call = JSON.stringify({ toolCallId: event.toolCallId, toolName: event.toolName,
      input: event.input });
    if (await ctx.ui.confirm(`pi wants to run ${event.toolName}`, call)) return;
    return { block: true, reason: `${event.toolName} was not approved` };
  });
}

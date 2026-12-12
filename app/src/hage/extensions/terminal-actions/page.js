// Reach a session's terminal from its panel, at the `actions` anchor: Focus in Herdr, Watch in
// Herdr, and the command that reopens the conversation, with Copy and Open in Herdr.

const SAID_MS = 4000;
const STALL_MS = 2000;

// null: nothing to offer.
export function offers(session, herdr) {
  const t = session.terminal;
  if (!t || !(t.pane || t.resume || session.drives)) return null;
  const r = t.resume;
  return {focus: t.pane, watch: herdr && session.drives,
    resume: r ? {command: r.command, warning: r.warning, open: herdr && !r.live} : null};
}

const inFront = (raised) => raised ? ", and its window is in front"
  : " — hage could not bring its window forward: only an iTerm window can be raised";

const watchTitle = (view) => view === "toad"
  ? "open Toad in a new Herdr tab: it replays this session and follows it; hage stays its one writer (Settings → Session panel → Terminal view)"
  : "open hage watch in a new Herdr tab: it replays this session and follows it, read-only (Settings → Session panel → Terminal view)";

// The browser can leave the clipboard promise pending forever when it wants a gesture.
async function copy(text) {
  const stalled = new Promise((_, no) => setTimeout(() => no(new Error("stalled")), STALL_MS));
  try {
    await Promise.race([navigator.clipboard.writeText(text), stalled]);
  } catch {
    throw new Error("the browser did not copy it — click the command to select it, then press ⌘C");
  }
}

export default function register(hage) {
  const runs = {
    focus: async (sid) => {
      const {pane, raised, viewMoves, herdrVersion} = await hage.core.call("terminal.focus", {sessionId: sid});
      if (!viewMoves) {
        return ["Herdr too old", `Herdr ${herdrVersion} does not move your view to a pane (fixed in 0.9.1): `
          + `upgrade Herdr, or go to pane ${pane} yourself`, "warn"];
      }
      return ["Focused ✓", raised ? `Herdr is on pane ${pane}, and its window is in front`
        : `Herdr is on pane ${pane}, but hage could not bring its window forward — only an iTerm window can be raised`];
    },
    watch: async (sid) => {
      const {pane, raised, view, toadMissing} = await hage.core.call("terminal.watch", {sessionId: sid});
      const what = view === "toad" ? "Toad" : toadMissing ? "hage found no Toad (see hage doctor), so hage watch" : "hage watch";
      return ["Opened ✓", `${what} runs in Herdr pane ${pane}${inFront(raised)}`];
    },
    copy: async (sid, command) => {
      await copy(command);
      return ["Copied ✓", "the command is on the clipboard"];
    },
    // The new pane shows on the row at the next poll.
    open: async (sid) => {
      const {pane, raised} = await hage.core.call("terminal.open", {sessionId: sid});
      return ["Opened ✓", `the command runs in Herdr pane ${pane}${inFront(raised)}`];
    },
  };

  hage.panel.section({key: "reach", title: "", at: "actions", mount: (el, ctx) => {
    let now = ctx, ack = null;
    const draw = () => el.replaceChildren(...body(now).filter(Boolean));

    async function press(action, busy, ...args) {
      const mine = {action, state: "busy", label: busy, said: null};
      ack = mine;
      draw();
      try {
        [mine.label, mine.said, mine.state = "done"] = await runs[action](now.session.id, ...args);
      } catch (error) {
        Object.assign(mine, {state: "failed", label: "Failed", said: error.message});
      }
      draw();
      setTimeout(() => { if (ack === mine) { ack = null; draw(); } }, SAID_MS);
    }

    const button = (action, label, busy, title, ...args) => now.html("button", {
      class: `act${ack?.action === action ? ` ack-${ack.state}` : ""}`,
      text: ack?.action === action ? ack.label : label, title,
      disabled: ack?.state === "busy" || null,
      onclick: () => press(action, busy, ...args)});

    function body(c) {
      const h = c.html, o = offers(c.session, c.herdr());
      if (!o) return [];
      const r = o.resume;
      return [h("div", {class: "reach"},
        o.focus ? button("focus", "Focus in Herdr", "Focusing…", `make Herdr jump to pane ${o.focus} and bring its window forward`) : null,
        o.watch ? button("watch", "Watch in Herdr", "Opening…", watchTitle(c.settings("terminalView"))) : null,
        r ? [
          h("div", {class: "resume"},
            h("span", {class: "rlabel", text: "starts a new process over this conversation — it does not reconnect"}),
            h("code", {class: "mono cmd", text: r.command}),
            r.warning ? h("span", {class: "rwarn", text: r.warning}) : null),
          button("copy", "Copy command", "Copying…", null, r.command),
          // Never while a process runs the conversation (#156): hand it over instead.
          r.open ? button("open", "Open in Herdr", "Opening…", "open a new Herdr tab in the session's cwd and run the command there") : null,
        ] : null,
        ack?.said ? h("span", {class: `ack-said ack-${ack.state}`, role: "status", text: ack.said}) : null)];
    }

    draw();
    return {update: (c) => { now = c; draw(); }};
  }});
}

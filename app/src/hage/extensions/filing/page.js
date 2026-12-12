// File a session under a task, and describe it. Orders below 100 keep both before terminal-actions.

const keptOut = (x) => !x.taskId && x.taskAssignedBy === "human";
const taskName = (tasks, id) => tasks.find((t) => t.id === id)?.name;

// A forgotten parent has no form, so its children are roots.
function rootOf(x, forms) {
  let r = x, p;
  while (r.parentId && (p = forms.find((f) => f.id === r.parentId))) r = p;
  return r;
}

function filing(c, save) {
  const h = c.html, x = c.session, tasks = c.tasks(), root = rootOf(x, c.sessions());
  if (root.id !== x.id) {
    return h("div", {class: "row"}, h("span", {class: "hint",
      text: `Task: ${taskName(tasks, root.taskId) || "Unassigned"}, its root's. Move the root ${root.id.slice(2, 10)} to move this tree.`}));
  }
  const open = tasks.filter((t) => !t.archived || t.id === x.taskId).sort((a, b) => a.name.localeCompare(b.name));
  const picker = h("select", {class: "pick", "aria-label": "file under a task",
    onclick: (e) => e.stopPropagation(),
    onchange: (e) => {
      const id = e.target.value;
      e.target.blur();
      save("session.assign", {sessionId: x.id, task: id || null},
        id ? `filed under ${taskName(open, id)} by you` : "taken out by hand — no rule will file it");
    }},
    h("option", {value: "", selected: !x.taskId, text: "Unassigned"}),
    open.map((t) => h("option", {value: t.id, selected: t.id === x.taskId, text: t.name + (t.archived ? " (archived)" : "")})));
  return h("div", {class: "row"},
    h("label", {}, "file under ", picker),
    x.taskAssignedBy === "rule" ? h("button", {class: "act", text: "keep it here",
      title: "record this placement as yours, not the rule's",
      onclick: () => save("session.assign", {sessionId: x.id, task: x.taskId}, `kept under ${taskName(tasks, x.taskId)} by you`)})
      : null,
    keptOut(x) ? h("button", {class: "act", text: "let rules file this",
      onclick: () => save("session.assign", {sessionId: x.id, release: true}, "released to the rules")})
      : null);
}

export default function register(hage) {
  // The row shows the change at the next poll.
  async function save(method, params, said) {
    try {
      await hage.core.call(method, params);
      hage.notice(said);
    } catch (error) {
      hage.notice(`${method} refused: ${error.message}`, {tone: "caution"});
    }
  }

  hage.panel.section({key: "filing", title: "", at: "actions", order: 10, mount: (el, ctx) => {
    const draw = (c) => el.replaceChildren(filing(c, save));
    draw(ctx);
    return {update: draw};
  }});

  hage.panel.section({key: "describe", title: "", at: "actions", order: 20, mount: (el, ctx) => {
    let now = ctx, text = null;   // text: the Description being written, or null
    const draw = () => el.replaceChildren(describing());
    const close = () => { text = null; draw(); };

    function describing() {
      const h = now.html, x = now.session;
      if (text === null) {
        return h("div", {class: "row"}, h("button", {class: "act", text: x.description ? "edit description" : "describe it…",
          title: "your own words for this session; they name its row before anything inferred",
          onclick: () => { text = x.description || ""; draw(); }}));
      }
      const box = h("textarea", {class: "describe", rows: "2", "aria-label": "description",
        oninput: (e) => { text = e.target.value; },
        // Esc closes the box, not the panel.
        onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); box.blur(); close(); } }});
      box.value = text;
      const done = (description, said) => {
        box.blur();
        close();
        save("session.describe", {sessionId: x.id, description}, said);
      };
      // Pressing a button would blur the box, and the render waiting on that blur would
      // replace the button before its click lands.
      const keep = (e) => e.preventDefault();
      return h("div", {class: "row"},
        box,
        h("button", {class: "act fill", text: "Save", onpointerdown: keep, onclick: () => done(text, "described by you")}),
        x.description ? h("button", {class: "act", text: "Clear", onpointerdown: keep,
          onclick: () => done(null, "description cleared")}) : null,
        h("button", {class: "act", text: "Cancel", onpointerdown: keep, onclick: () => { box.blur(); close(); }}));
    }

    draw();
    return {update: (c) => { now = c; draw(); }};
  }});
}

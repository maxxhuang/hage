// Acting rules: Settings → Acting rules, and "Make a rule from this reply" on a reply the
// human sent. Only hage web writes them; the daemon
// refuses a write from anywhere else.

export const KINDS = [["approval", "approval"], ["decision", "decision"], ["offer", "promoted offer"]];
const ACTS = [["act", "act"], ["never", "never act"]];

// The rule a sent reply suggests: its kind, its session, the sent words, a draft condition.
export function ruleFromReply(item) {
  const parts = item.items || [];
  const target = parts.find((p) => p.kind === "approval" || p.kind === "decision") || {};
  const kind = target.rule ? "offer" : target.kind || "approval";
  const words = target.quote || "";
  return {kind, scope: `session:${item.sessionId}`, act: "act", on: true,
    condition: words ? `The agent asks the same as: "${words}"` : "",
    answer: (item.sent && item.sent.text) || ""};
}

// [value, label] for the scope picker: all sessions, each task, each session.
export function scopes(ctx, keep) {
  const out = [["all", "all sessions"],
    ...(ctx.tasks() || []).map((t) => [`task:${t.id}`, `task ${t.name || t.id}`]),
    ...(ctx.sessions() || []).map((s) => [`session:${s.id}`, `session ${s.name || s.line || s.id}`])];
  if (keep && !out.some(([v]) => v === keep)) out.push([keep, keep]);
  return out;
}

function select(h, value, options, label, onchange) {
  return h("select", {"aria-label": label, onchange: (e) => onchange(e.target.value)},
    options.map(([v, text]) => h("option", {value: v, selected: v === value, text})));
}

// The fields of one rule, edited in place.
function fields(h, ctx, rule) {
  return [
    h("label", {class: "acting-line"},
      select(h, rule.act, ACTS, "Action", (v) => { rule.act = v; }),
      select(h, rule.kind, KINDS, "Kind", (v) => { rule.kind = v; }),
      h("span", {text: "in"}),
      select(h, rule.scope, scopes(ctx, rule.scope), "Scope", (v) => { rule.scope = v; })),
    h("textarea", {rows: 2, "aria-label": "When", placeholder: "When: the condition, in plain words",
      oninput: (e) => { rule.condition = e.target.value; }}, rule.condition),
    h("textarea", {rows: 2, "aria-label": "Answer", placeholder: "Answer: your words, sent as they are (on a Question ask, the label of an option)",
      oninput: (e) => { rule.answer = e.target.value; }}, rule.answer),
  ];
}

const errText = (err) => err.message || String(err);

// `actingSwitch(html)` draws the Acting for you switch at the top of the tab.
export function actingTab(hage, actingSwitch = () => null) {
  return {key: "acting", title: "Acting rules", mount: (root, ctx) => {
    const h = ctx.html;
    let rules = [];
    const list = h("div", {class: "acting-rules"});
    const note = h("p", {class: "promotion-note"});
    const say = (text) => note.replaceChildren(text);
    const draw = () => list.replaceChildren(...rules.map((rule, i) => h("div", {class: "acting-rule"},
      h("input", {type: "checkbox", checked: rule.on, title: "On",
        onchange: (e) => { rule.on = e.target.checked; }}),
      h("div", {class: "acting-fields"}, ...fields(h, ctx, rule)),
      h("button", {type: "button", text: "Remove", onclick: () => { rules.splice(i, 1); draw(); }}))));
    const show = (r) => { rules = r.rules.map((x) => ({...x})); draw(); };
    const save = () => hage.call("setActingRules", {rules})
      .then((r) => { show(r); say("Saved. Turns and asks from now on are matched with these rules."); })
      .catch((err) => say(`Not saved: ${errText(err)}`));
    root.append(
      h("div", {class: "acting-switch"}, h("b", {text: "Acting for you "}), actingSwitch(h)),
      h("p", {text: "An acting rule answers for you when an approval, a decision or a promoted offer meets its condition: with your words, or with one of the agent's options on a Question ask. A never-act rule that matches wins. Rules act only while Acting for you is on; else a match shows \"a rule would act\"."}),
      list,
      h("button", {type: "button", text: "Add a rule", onclick: () => {
        rules.push({kind: "approval", scope: "all", condition: "", answer: "", act: "act", on: true});
        draw();
      }}),
      h("button", {type: "button", class: "promotion-save", text: "Save", onclick: save}),
      note);
    hage.call("actingRules", {}).then(show).catch((err) => say(`Cannot read the rules: ${errText(err)}`));
    return {};
  }};
}

// The modal of "Make a rule from this reply": the rule filled in from the item, saved on Save.
export function makeRuleLayer(hage) {
  return hage.layer({key: "make-rule", kind: "modal", mount: (el, ctx) => {
    const h = ctx.html, rule = ruleFromReply(ctx.args.item);
    const note = h("p", {class: "promotion-note"});
    const save = () => hage.call("addActingRule", rule)
      .then(() => { hage.notice("acting rule saved: it acts only while Acting for you is on"); ctx.close(); })
      .catch((err) => note.replaceChildren(`Not saved: ${errText(err)}`));
    el.append(h("div", {class: "acting-make"},
      h("h2", {text: "Make a rule from this reply"}),
      h("p", {text: "Check the condition: the model matches later turns and asks against it."}),
      ...fields(h, ctx, rule),
      h("div", {class: "acting-buttons"},
        h("button", {type: "button", class: "act", text: "Save rule", onclick: save}),
        h("button", {type: "button", class: "act plain", text: "Cancel", onclick: () => ctx.close()})),
      note));
    return {};
  }});
}

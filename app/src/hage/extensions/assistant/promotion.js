// Settings → Promotion rules: the plain-words rules the loose-end model reads. A
// matching offer becomes an approval. A change applies to turns that end after it.

export function promotionTab(hage) {
  return {key: "promotion", title: "Promotion rules", mount: (root, ctx) => {
    const h = ctx.html;
    let rules = [];
    const list = h("div", {class: "promotion-rules"});
    const note = h("p", {class: "promotion-note"});
    const say = (text) => note.replaceChildren(text);
    const draw = () => list.replaceChildren(...rules.map((rule, i) => h("div", {class: "promotion-rule"},
      h("input", {type: "checkbox", checked: rule.on, title: "On",
        onchange: (e) => { rule.on = e.target.checked; }}),
      h("textarea", {rows: 2, "aria-label": `Rule ${i + 1}`,
        oninput: (e) => { rule.text = e.target.value; }}, rule.text),
      h("button", {type: "button", text: "Remove", onclick: () => { rules.splice(i, 1); draw(); }}))));
    const show = (r) => { rules = r.rules.map((x) => ({...x})); draw(); };
    const save = () => hage.call("setPromotionRules", {rules})
      .then((r) => { show(r); say("Saved. Turns that end from now on use these rules."); })
      .catch((err) => say(`Not saved: ${err.message || err}`));
    root.append(
      h("p", {text: "When an offer at a turn end matches a rule that is on, the Assistant makes it an approval and prepares a reply. With model summaries off, no rule applies."}),
      list,
      h("button", {type: "button", text: "Add a rule", onclick: () => { rules.push({text: "", on: true}); draw(); }}),
      h("button", {type: "button", class: "promotion-save", text: "Save", onclick: save}),
      note);
    hage.call("promotionRules", {}).then(show).catch((err) => say(`Cannot read the rules: ${err.message || err}`));
    return {};
  }};
}

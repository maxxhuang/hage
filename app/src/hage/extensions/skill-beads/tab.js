// Settings → Skill beads: the skill icon rules, one row each. Typing changes the preview and the error
// line at once and saves a moment later; a button saves at once. The beads follow the saved list.

import {disc, iconFor} from "./beads.js";
import {drawGlyph, GLYPH_NAMES} from "./glyphs.js";
import {iconOf, matchRule, parseRules, readList, writeList} from "./rules.js";

const SAVE_MS = 600;

export function beadsTab(hage) {
  return {key: "rules", title: "Skill beads", mount: (root, ctx) => {
    const h = ctx.html;
    // `seen` is the last value read from the setting, as stored; `saved` is the list as this tab writes it.
    let seen = hage.settings.get("rules");
    let list = readList(seen);
    let saved = writeList(list);
    let timer = null;
    let name = "";
    let inflight = 0;
    let cells = [];

    const rowsEl = h("div", {class: "sb-rules"});
    const empty = h("p", {class: "sb-empty", text: "No beads show. Add a rule to give a skill a bead."});
    const note = h("p", {class: "sb-note"});
    const stored = h("p", {class: "sb-error", role: "alert"});
    const tryResult = h("p", {class: "sb-try-result"});
    const say = (text) => note.replaceChildren(text);
    // A stored value that is not a list shows no rule: say so, because the first save replaces it.
    const showStored = (raw) => {
      const bad = parseRules(raw).errors.find((e) => e.index < 0);
      stored.replaceChildren(bad ? `${bad.message} The first rule you save replaces it.` : "");
    };

    const save = () => {
      clearTimeout(timer);
      timer = null;
      const raw = writeList(list);
      if (raw === saved) return Promise.resolve();
      const before = saved;
      saved = raw;
      inflight++;
      return hage.settings.set("rules", raw)
        .then(() => { seen = raw; showStored(raw); say("Saved."); }, (err) => {
          if (saved === raw) saved = before;
          say(`Not saved: ${err.message || err}`);
        })
        .finally(() => { inflight--; });
    };
    const later = () => { clearTimeout(timer); timer = setTimeout(save, SAVE_MS); };

    // Preview, error lines, the empty text and the try box: no input is built again.
    const refresh = () => {
      const {rules, errors} = parseRules(writeList(list));
      const bad = new Map(errors.filter((e) => e.index >= 0).map((e) => [e.index, e.message]));
      const matched = name.trim() ? matchRule(name.trim(), rules) : null;
      cells.forEach((c, i) => {
        const rule = list[i], typed = rule.icon.trim(), icon = iconOf(rule.icon);
        const own = matched?.index === i;
        c.preview.replaceChildren(disc(ctx.svg, iconFor(rule.icon, own ? name.trim() : "?"), 22));
        c.error.replaceChildren(bad.get(i) || "");
        c.iconError.replaceChildren(typed && !icon ? `No glyph named ${typed.slice(1) || "that"}: the bead shows the first letter of the skill's name.` : "");
        c.root.classList.toggle("sb-match", own);
      });
      empty.hidden = list.length > 0;
      tryResult.replaceChildren(!name.trim() ? "" : matched ? `Rule ${matched.index + 1} matches: ${matched.pattern}`
        : "No rule matches, so this skill has no bead.");
    };

    const changed = () => { refresh(); later(); };
    const edit = (fn) => { fn(); draw(); void save(); };

    const row = (rule, i) => {
      const preview = h("span", {class: "sb-preview", title: "The bead"});
      const error = h("div", {class: "sb-error", role: "alert"});
      const iconError = h("div", {class: "sb-error"});
      const button = (text, label, onclick, off) => h("button", {type: "button", class: "sb-btn", text, title: label, "aria-label": label, disabled: off, onclick});
      const root = h("div", {class: "sb-row"},
        h("div", {class: "sb-fields"},
          h("input", {type: "text", class: "sb-pattern", value: rule.pattern, placeholder: "pstack:.*", spellcheck: "false", "aria-label": `Rule ${i + 1} pattern`,
            oninput: (e) => { rule.pattern = e.target.value; changed(); }, onchange: () => void save()}),
          h("input", {type: "text", class: "sb-icon-in", value: rule.icon, placeholder: "T, 🧪 or :bolt", spellcheck: "false", "aria-label": `Rule ${i + 1} icon`,
            oninput: (e) => { rule.icon = e.target.value; changed(); }, onchange: () => void save()}),
          preview,
          h("span", {class: "sb-moves"},
            button("↑", "Move up", () => edit(() => { [list[i - 1], list[i]] = [list[i], list[i - 1]]; }), i === 0),
            button("↓", "Move down", () => edit(() => { [list[i + 1], list[i]] = [list[i], list[i + 1]]; }), i === list.length - 1),
            button("✕", "Remove the rule", () => edit(() => { list.splice(i, 1); })))),
        error, iconError);
      return {root, preview, error, iconError};
    };

    const draw = () => {
      cells = list.map(row);
      rowsEl.replaceChildren(...cells.map((c) => c.root));
      refresh();
    };

    const tryBox = h("input", {type: "text", class: "sb-try", placeholder: "pstack:tdd", spellcheck: "false", "aria-label": "Try a skill name",
      oninput: (e) => { name = e.target.value; refresh(); }});
    const glyphs = h("div", {class: "sb-glyphs"}, GLYPH_NAMES.map((g) => h("span", {class: "sb-glyph-help", title: `:${g}`},
      disc(ctx.svg, (svg) => drawGlyph(svg, g), 18), h("code", {text: `:${g}`}))));

    root.append(
      h("p", {text: "A skill bead is a small icon on a session node's top-left corner. Each rule has a pattern, a regular expression that matches the full skill name (such as pstack:tdd) in any letter case, and an icon. The first rule that matches a skill decides, and a skill that no rule matches has no bead. A session shows one bead for each rule that matched, in the order below."}),
      stored, rowsEl, empty,
      h("button", {type: "button", class: "sb-add", text: "Add a rule", onclick: () => edit(() => { list.push({pattern: "", icon: ""}); })}),
      note,
      h("h4", {text: "Try a skill name"}), tryBox, tryResult,
      h("h4", {text: "Icons"}),
      h("p", {text: "A letter, a symbol or an emoji: the first character is the icon. Or a named glyph, written with a colon. With no icon, the bead shows the first letter of the skill's name."}),
      glyphs);
    draw();
    showStored(seen);

    return {
      // Rules that this tab did not save (another page did): read the list again.
      update: () => {
        const now = hage.settings.get("rules");
        if (now === seen || now === saved || timer || inflight) return;
        seen = now;
        list = readList(now);
        saved = writeList(list);
        showStored(now);
        draw();
      },
      dispose: () => { if (timer) void save(); },
    };
  }};
}

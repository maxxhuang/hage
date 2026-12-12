// Acting as the human in hage web: the acting line with Stop on an
// item, the "Acting: on/off" switch in the Rail and Desk headers, and "Done as you" as a Rail
// fold and a Desk tab, each act an actionable card.

import {actNote, shown, doneTitle, sentWords, replyNote} from "./acts-model.js";
import {escapeBlurs} from "./card.js";
import {sessionTitle} from "./rail-model.js";

const errText = (err) => err.message || String(err);

export function actingParts(hage, store) {
  const switches = new Set();
  const counters = new Set();
  const replies = new Map();

  function readSwitch() {
    hage.core.call("settings.acting", {}).then((r) => { store.actingOn = r.assistantActing; paint(); }).catch(() => {});
  }
  function paintOne({el, label}) {
    const on = store.actingOn === true;
    el.classList.toggle("off", !on);
    el.setAttribute("aria-checked", String(on));
    el.setAttribute("title", on ? "Acting rules that are on may act as you. Press to turn acting off."
      : "No acting rule acts as you: a match shows \"a rule would act\". Press to turn acting on.");
    label.textContent = on ? "Acting: on" : "Acting: off";
  }
  function paint() {
    for (const sw of switches) {
      if (sw.el.isConnected === false) switches.delete(sw);
      else paintOne(sw);
    }
  }
  function flip() {
    const on = store.actingOn !== true;
    hage.core.call("settings.acting", {on}).then((r) => { store.actingOn = r.assistantActing; paint(); })
      .catch((err) => hage.notice(`acting not turned ${on ? "on" : "off"}: ${errText(err)}`));
  }

  const header = (api) => {
    const h = api.html;
    const label = h("span", {text: "Acting: off"});
    const el = h("button", {class: "ai-switch off", type: "button", role: "switch", "aria-checked": "false", onclick: flip},
      h("i", {}), label);
    // Not in the page yet, so `paint` would drop it: paint it alone.
    const sw = {el, label};
    switches.add(sw);
    paintOne(sw);
    return el;
  };

  // The countdown of a waiting act: its text, each second, until the act happens.
  if (typeof setInterval === "function") {
    const timer = setInterval(() => {
      const now = Date.now() / 1000;
      for (const c of counters) {
        if (c.el.isConnected === false) { counters.delete(c); continue; }
        c.el.textContent = actNote(c.item, now)?.text || "";
      }
    }, 1000);
    timer.unref?.();
  }

  const action = {key: "acting", draw: (item, api) => {
    const note = actNote(item, Date.now() / 1000);
    if (!note) return null;
    const h = api.html;
    const text = h("span", {class: "ai-acttext", text: note.text});
    if (note.stop) counters.add({el: text, item});
    return h("div", {class: `ai-acting a-${note.icon}`, role: "status"}, api.mark(note.icon, 16), text,
      note.struck ? h("s", {class: "ai-struck", text: note.struck}) : null,
      note.stop ? h("button", {class: "act", type: "button", text: "Stop", title: "send nothing: the item waits for you",
        onclick: (e) => {
          e.currentTarget.disabled = true;
          hage.call("stopAct", {id: item.id}).catch((err) => hage.notice(`not stopped: ${errText(err)}`));
        }}) : null);
  }};

  function card(act, api) {
    const h = api.html;
    const f = api.ctx.session(act.sessionId);
    const name = sessionTitle(f, act.sessionId);
    const box = h("textarea", {class: "ai-draft", rows: 2, placeholder: "a follow-up reply, as you…",
      "aria-label": "a follow-up reply to the session", onkeydown: escapeBlurs,
      oninput: (e) => replies.set(act.id, e.target.value)});
    box.value = replies.get(act.id) || "";
    const note = replyNote(act);
    return h("div", {class: "ai-did", dataset: {id: act.id}},
      h("div", {class: "ai-didh"}, api.mark("done", 16), h("b", {text: name}),
        h("span", {class: "ai-note", text: new Date(act.at * 1000).toLocaleTimeString()})),
      act.quote ? h("blockquote", {class: "ai-quote", text: act.quote}) : null,
      h("div", {class: "ai-didsent"}, h("span", {class: "ai-note", text: "sent as you: "}), h("b", {text: sentWords(act)})),
      h("div", {class: "ai-note", text: `under the rule ${act.rule}${act.condition ? `: when ${act.condition}` : ""}`}),
      box,
      h("div", {class: "ai-acts"},
        h("button", {class: "act", type: "button", text: "Send", onclick: () => {
          const text = (replies.get(act.id) || "").trim();
          if (!text) { hage.notice("nothing to send: the reply box is empty"); return; }
          hage.call("replyAct", {id: act.id, text}).then(() => replies.delete(act.id))
            .catch((err) => hage.notice(`not sent: ${errText(err)}`));
        }}),
        h("button", {class: "act plain", type: "button", text: "Open session",
          onclick: (e) => api.go({sessionId: act.sessionId}, e.currentTarget)}),
        h("button", {class: "act plain", type: "button", text: "Dismiss",
          onclick: () => hage.call("dismissAct", {id: act.id}).catch((err) => hage.notice(`not dismissed: ${errText(err)}`))}),
        h("button", {class: "act plain", type: "button", text: "Turn this rule off",
          title: "the rule stays in Settings → Acting rules, off",
          onclick: () => hage.call("ruleOff", {id: act.rule}).then(() => hage.notice(`rule ${act.rule} is off`))
            .catch((err) => hage.notice(`not turned off: ${errText(err)}`))})),
      note ? h("div", {class: "ai-sendnote", text: note}) : null);
  }

  const list = (api) => {
    const acts = shown(store.acts);
    return acts.length ? acts.map((a) => card(a, api))
      : [api.html("p", {class: "ai-note", text: "Nothing done as you yet. An acting rule acts only while Acting is on."})];
  };

  // The Rail's fold: built again only when the acts changed.
  let fold = null, foldAt = -1;
  const railFold = (api) => {
    if (!shown(store.acts).length) return null;
    if (fold && foldAt === store.actsVersion) return fold;
    foldAt = store.actsVersion;
    fold = api.html("details", {class: "ai-fold ai-done", open: fold?.open || null},
      api.html("summary", {}, api.mark("done", 16), ` ${doneTitle(store.acts)}`), ...list(api));
    return fold;
  };

  const tab = {key: "done", title: (s) => doneTitle(s.acts),
    draw: (api) => api.html("div", {class: "ai-donelist"}, ...list(api))};

  return {readSwitch, header, action, railFold, tab};
}

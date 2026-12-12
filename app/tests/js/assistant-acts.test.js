"use strict";
// Acting as the human in hage web (#502): what an item says about its act, and Done as you.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const MODEL = path.join(__dirname, "../../src/hage/extensions/assistant/acts-model.js");
const load = () => import(MODEL);

const ACT = {state: "act", rule: "r_push", answer: "Yes, push."};
const item = (more = {}) => ({id: "t_1", kind: "approval", acting: ACT, act: null, ...more});

test("a waiting act counts down and has Stop", async () => {
  const {actNote} = await load();
  const note = actNote(item({act: {state: "waiting", rule: "r_push", due: 115}}), 100.2);
  assert.equal(note.text, "Acting as you in 15 s: “Yes, push.” (rule r_push)");
  assert.equal(note.stop, true);
  assert.equal(note.icon, "done");
});

test("each act state says what became of it", async () => {
  const {actNote} = await load();
  const says = (act) => actNote(item({act}), 0).text;
  assert.match(says({state: "off", rule: "r_push"}), /^A rule would act: “Yes, push\.”.*Acting for you is off/);
  assert.match(says({state: "stopped"}), /You stopped the act/);
  assert.equal(says({state: "capped", count: 3}), "Stopped by the cap: 3 acts in a row in this session. The next turn is yours.");
  assert.match(says({state: "never", why: "slash"}), /slash command/);
  assert.match(says({state: "never", why: "messages-off"}), /does not accept agent messages/);
  assert.match(says({state: "refused", why: "typing"}), /you are typing.*not tried again/);
  assert.match(says({state: "done", rule: "r_push"}), /^Done as you: “Yes, push\.”/);
  assert.equal(actNote(item({act: {state: "capped", count: 3}}), 0).icon, "capped");
  assert.equal(actNote(item({act: {state: "never", why: "late"}}), 0).icon, "blocked");
});

test("deny wins strikes the act rule through; a part match and a failed model call say so", async () => {
  const {actNote} = await load();
  const deny = actNote(item({acting: {state: "blocked", why: "deny", rule: "r_push", never: ["r_no"]}}), 0);
  assert.equal(deny.struck, "rule r_push");
  assert.match(deny.text, /deny wins.*r_no/);
  assert.match(actNote(item({acting: {state: "partial", rules: ["r_push"]}}), 0).text, /matched part of this/);
  assert.match(actNote(item({acting: {state: "blocked", why: "model"}}), 0).text, /model call/);
  assert.equal(actNote(item({acting: null}), 0), null);
  assert.equal(actNote(item(), 0), null);
});

test("a Question ask's act names the labels it picks", async () => {
  const {actNote, sentWords} = await load();
  const ask = item({acting: {state: "act", rule: "r_q", answers: {"Colour?": "Blue", "Sizes?": ["S", "L"]}},
    act: {state: "waiting", rule: "r_q", due: 5}});
  assert.match(actNote(ask, 0).text, /“Blue, S, L”/);
  assert.equal(sentWords({answers: {"Colour?": "Blue"}}), "Colour? → Blue");
});

test("Done as you lists the acts not dismissed, and says what came of a follow-up", async () => {
  const {shown, doneTitle, replyNote} = await load();
  const acts = [{id: "a", dismissed: false}, {id: "b", dismissed: true}];
  assert.deepEqual(shown(acts).map((a) => a.id), ["a"]);
  assert.equal(doneTitle(acts), "Done as you · 1");
  assert.equal(replyNote({reply: {sent: "started"}}), "your reply was sent");
  assert.match(replyNote({reply: {sent: null, refused: "busy"}}), /in a turn/);
  assert.equal(replyNote({reply: null}), null);
});

// A switch is drawn before its caller puts it in the page (the Rail header, Settings → Acting rules).
test("the Acting switch shows the new state after a press", async () => {
  const {actingParts} = await import(path.join(__dirname, "../../src/hage/extensions/assistant/acts.js"));
  const html = (tag, props = {}, ...kids) => {
    const node = {tag, attrs: {...props}, kids, isConnected: false, text: props.text || "",
      onclick: props.onclick,
      setAttribute: (k, v) => { node.attrs[k] = v; },
      getAttribute: (k) => node.attrs[k],
      classList: {toggle: (c, on) => {
        const set = new Set((node.attrs.class || "").split(" ").filter(Boolean));
        if (on) set.add(c); else set.delete(c);
        node.attrs.class = [...set].join(" ");
      }},
      set textContent(v) { node.text = v; },
      get textContent() { return node.text; },
    };
    return node;
  };
  let on = false;
  const hage = {core: {call: async (_name, params) => {
    if (typeof params.on === "boolean") on = params.on;
    return {assistantActing: on};
  }}, notice: () => {}};
  const parts = actingParts(hage, {actingOn: false});
  const el = parts.header({html});
  el.isConnected = true;
  el.onclick();
  await new Promise((r) => setImmediate(r));
  assert.equal(on, true);
  assert.equal(el.getAttribute("aria-checked"), "true");
  assert.equal(el.kids[1].textContent, "Acting: on");
});

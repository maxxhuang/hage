// Acting as the human, as data: what an item says about an acting
// rule's match and its act, and the "Done as you" list. No page here, so the node tests read it.

const NEVER = {
  slash: "the answer is a slash command, and the Assistant never sends one",
  late: "the turn ended while hage was down",
  "messages-off": "the session does not accept agent messages",
};

const BLOCKED = {
  late: "the turn ended while hage was down",
  label: "the rule's answer names no option the agent offered",
  model: "the model call that matches rules was off or failed",
};

const REFUSED = {
  busy: "the session is in a turn",
  typing: "you are typing in the pane",
  "no-channel": "hage has no way to send into this session as you",
  "no-answer": "the agent did not answer in time; it may have sent it: look at the session",
  ask: "the session waits on an ask",
  queued: "the session has a queued prompt",
  "not-driven": "hage does not drive the session, and an act never wakes one",
  "acting-off": "acting for you is off",
  "not-a-question": "only you answer a permission ask or a plan approval",
  "not-an-option": "the rule named no option the agent offered",
  incomplete: "the rule did not answer every question",
  closed: "the ask had ended",
};

// What the rule sends: its words, or the labels it picks on a Question ask.
export function said(acting) {
  if (!acting) return "";
  if (acting.answer) return acting.answer;
  return Object.values(acting.answers || {}).flat().join(", ");
}

export const left = (due, now) => Math.max(0, Math.ceil(due - now));

// The item's acting line, or null: {icon, text, stop?, due?, struck?}. `item.act` (what became
// of an act) goes first; else a match that blocks or matched only part.
export function actNote(item, now) {
  const act = item.act, m = item.acting;
  const words = said(m);
  if (act) {
    const rule = act.rule ? ` (rule ${act.rule})` : "";
    switch (act.state) {
      case "waiting": return {icon: "done", stop: true, due: act.due,
        text: `Acting as you in ${left(act.due, now)} s: “${words}”${rule}`};
      case "stopped": return {icon: "done", text: "You stopped the act: the reply is yours to send."};
      case "off": return {icon: "done", text: `A rule would act: “${words}”${rule}. Acting for you is off.`};
      case "capped": return {icon: "capped",
        text: `Stopped by the cap: ${act.count} acts in a row in this session. The next turn is yours.`};
      case "never": return {icon: "blocked", text: `Not done as you: ${NEVER[act.why] || act.why}.`};
      case "refused": return {icon: "blocked",
        text: `Not done as you: ${REFUSED[act.why] || act.reason || act.why}. It is not tried again.`};
      case "done": return {icon: "done", text: `Done as you: “${words}”${rule}.`};
      default: return null;
    }
  }
  if (!m) return null;
  if (m.state === "partial") return {icon: "blocked", text: "A rule matched part of this: nothing is sent."};
  if (m.state !== "blocked") return null;
  if (m.why === "deny") {
    const never = (m.never || []).join(", ");
    return {icon: "blocked", struck: m.rule ? `rule ${m.rule}` : null,
      text: `Blocked: deny wins. The never-act rule ${never} matched.`};
  }
  return {icon: "blocked", text: `Not done as you: ${BLOCKED[m.why] || m.why}.`};
}

// The acts not dismissed, newest first.
export const shown = (acts) => (acts || []).filter((a) => !a.dismissed);

export const doneTitle = (acts) => `Done as you · ${shown(acts).length}`;

// What an act sent, in words.
export function sentWords(act) {
  if (act.text) return act.text;
  return Object.entries(act.answers || {}).map(([q, a]) => `${q} → ${[a].flat().join(", ")}`).join("; ");
}

// What came of the follow-up reply on an act card, or null.
export function replyNote(act) {
  const r = act.reply;
  if (!r) return null;
  if (r.sent) return "your reply was sent";
  return `your reply was not sent: ${REFUSED[r.refused] || r.reason || r.refused}`;
}

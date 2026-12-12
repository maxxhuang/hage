// What the Desk says and where its keys go, as data, so the node tests read it as it is.

import {KIND_NAMES, isUnseen, kindCount} from "./rail-model.js";

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// The Desk speaks first: "4 things wait: 1 ask, 2 decisions, 1 offer." The queue is ranked, so
// the kinds come in rank order.
export function opening(items) {
  if (!items.length) return "Nothing waits on you.";
  const by = new Map();
  for (const i of items) by.set(i.kind, (by.get(i.kind) || 0) + 1);
  const kinds = [...by].map(([kind, n]) => kindCount(n, kind)).join(", ");
  return `${plural(items.length, "thing")} wait${items.length === 1 ? "s" : ""}: ${kinds}.`;
}

export function cardLine(item, lead, titleOf) {
  const seen = item.kind !== "ask" && !isUnseen(item) ? " (seen)" : "";
  return `${lead}the ${KIND_NAMES[item.kind] || item.kind} in ${titleOf(item.sessionId)}${seen}.`;
}

// j and k: the next or the previous item, round the end. An item that left starts at the top.
export function step(items, id, d) {
  if (!items.length) return null;
  const k = items.findIndex((i) => i.id === id);
  if (k < 0) return items[0].id;
  return items[(k + d + items.length) % items.length].id;
}

// After a send or a dismiss: the item now at the place of the one that left.
export function nextAt(items, at) {
  if (!items.length) return null;
  return items[Math.min(Math.max(0, at), items.length - 1)].id;
}

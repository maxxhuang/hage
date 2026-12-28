// A session whose work folder is `wN` gets N top-left marks, `bN` gets N bottom-left marks, and a65, asmall and b45 get a badge.
const folder = (x) => (x.cwd || "").split("/").pop();
const count = (x, letter) => Number(new RegExp(`^${letter}(\\d+)$`).exec(folder(x))?.[1] || 0);
const marks = (n) => Array.from({length: n}, (_, i) => ({key: `m${i}`, icon: String.fromCharCode(65 + (i % 26)), title: `mark ${i}`}));

export default function register(hage) {
  hage.session.corner("wide", {corner: "top-left", order: 5, marks: (x) => marks(count(x, "w"))});
  hage.session.corner("low", {corner: "bottom-left", order: 5, marks: (x) => marks(count(x, "b"))});
  hage.session.badge("tokens", (x) => (["a65", "asmall", "b45"].includes(folder(x)) ? {text: "12k tokens", tone: "quiet"} : null));
}

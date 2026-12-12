// The artifact-notes page half: Describe on each artifacts row, from the artifacts `item` marks point.

let off = null;

const message = (err) => err?.message || String(err);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function register(hage) {
  hage.watch("status", {}, (st) => { off = st?.off || null; });

  const describe = async (ids) => {
    try {
      const said = await hage.call("describe", {ids});
      off = said?.off || null;
      if (off) hage.notice(`Describe cannot run: ${off}`, {tone: "caution"});
      else hage.notice(`Describing ${plural(said?.queued ?? ids.length, "artifact")}…`);
    } catch (err) {
      hage.notice(`describe: ${message(err)}`, {tone: "caution"});
    }
  };

  hage.ext("artifacts").marks("item").add("describe", (a) => ({text: "Describe", tone: "info",
    title: off ? `cannot run: ${off}` : "write one sentence about it with the model; again if it has one",
    press: () => describe([a.id])}));
}

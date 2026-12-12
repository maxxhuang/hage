// The viewer pane's content: what one read of `artifacts.file` shows. No innerHTML: Markdown
// comes as page elements, and HTML, text and code as the text of a <pre>.

export const MB = 1024 * 1024;

export function bytes(n) {
  if (n === null || n === undefined) return "";
  if (n < 1024) return `${n} B`;
  if (n < MB) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / MB).toFixed(1)} MB`;
}

// A file that is there shows its content, an inline row its text; a link row has only Open.
export const viewable = (a) => Boolean(a) && ((a.kind === "file" && !a.gone) || a.kind === "inline");

// The parts of a relative address, decoded, with its query and fragment cut; null when it has a scheme.
function parts(url) {
  const path = String(url).split(/[?#]/)[0];
  if (/^[a-z][\w+.-]*:/i.test(path) || path.includes("\\")) return null;
  try {
    return path.split("/").map(decodeURIComponent);
  } catch {
    return null;
  }
}

// `![](img/x.png)` in the file's folder: its address under the Markdown artifact's `base`, else null.
// hage web checks the same rules again.
export function imageAt(base, url) {
  const p = parts(url);
  if (!base || !p || p[0] === "" || p.some((s) => s === ".." || s.includes("/") || s.includes("\0"))) return null;
  const kept = p.filter((s) => s !== "" && s !== ".");
  return kept.length ? base + kept.map(encodeURIComponent).join("/") : null;
}

// The path a relative link names from the file `from`; null for an absolute path or a place in this file.
export function linkedPath(from, url) {
  const p = parts(url);
  if (!p || p[0] === "") return null;
  const out = from.split("/").slice(0, -1);
  for (const s of p) {
    if (s === "..") out.length > 1 && out.pop();
    else if (s !== "." && s !== "") out.push(s);
  }
  return out.join("/") || null;
}

const said = (h, big, ...more) => h("div", {class: "art-pane-empty"},
  h("div", {class: "art-pane-big", text: big}), ...more.filter(Boolean));

// `read`: {loading} | {error} | {info}; `limits`: {text, file} in bytes; `open()`: the Open button or null;
// `view(row)` shows another artifact in the pane.
export function paneBody(h, markdown, a, read, limits, open, view = () => {}) {
  if (a.kind === "inline") return h("pre", {class: "art-pane-text", text: a.body || a.value});
  if (!read || read.loading) return said(h, "Reading…");
  if (read.error) return said(h, "Not read", h("div", {class: "art-pane-faint", text: read.error}));
  const info = read.info;
  if (!info.exists) return said(h, "This file is not there now.");
  if (!info.viewer) return said(h, "No viewer for this type", h("div", {class: "art-pane-faint", text: info.mediaType || "unknown type"}), open());
  const textual = ["markdown", "html", "text"].includes(info.viewer);
  const limit = textual ? limits.text : limits.file;
  if (info.tooLarge || (info.size ?? 0) > limit) {
    return said(h, "Too large to show",
      h("div", {class: "art-pane-faint", text: `${bytes(info.size)}, limit ${Math.round(limit / MB)} MB`}), open());
  }
  if (info.viewer === "markdown") {
    const image = (url) => {
      const at = imageAt(info.base, url);
      return at && `${at}?max=${limits.file}&r=${read.seq}`;
    };
    // A link opens only a file artifact of this session: the page sends its id, never a path.
    const files = info.sessionFiles || [];
    const href = (f) => `#artifact-${f.id}`;
    const link = (url) => {
      const path = linkedPath(a.value, url);
      const to = files.find((f) => f.value === path);
      return to ? href(to) : null;
    };
    const follow = (e) => {
      const at = e.target?.closest?.("a")?.getAttribute?.("href");
      const to = files.find((f) => href(f) === at);
      if (!to) return;
      e.preventDefault();
      view(to);
    };
    const body = h("div", {class: "art-md", onclick: follow}, markdown(info.text || "", {link, image}));
    // An image hage web refuses (a symlink out of the folder, not there) shows only its alt text.
    body.addEventListener("error", (e) => { if (e.target?.tagName === "IMG") e.target.replaceWith(e.target.alt); }, true);
    return body;
  }
  if (textual) return h("pre", {class: "art-pane-text", text: info.text || ""});
  // The read count makes a Reload fetch the bytes again, past the browser's cache.
  const src = `${info.url}?max=${limits.file}&r=${read.seq}`;
  if (info.viewer === "image") {
    return h("div", {class: "art-pane-image"}, h("img", {src, alt: a.value.split("/").pop()}));
  }
  return h("iframe", {class: "art-pane-pdf", src, title: a.value.split("/").pop()});
}

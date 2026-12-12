"use strict";
// Markdown to page elements, for text an agent wrote: it builds nodes with the `h` it is given,
// never an HTML string, so raw HTML in the source shows as text.

const Markdown = (() => {
  const BLANK = /^[ \t]*$/;
  const HEADING = /^ {0,3}(#{1,6})(?=[ \t]|$)(.*)$/;
  const FENCE = /^( {0,3})(`{3,}|~{3,})[ \t]*([^`]*?)[ \t]*$/;
  const HR = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
  const QUOTE = /^ {0,3}> ?/;
  const ITEM = /^( {0,3})([-*+]|\d{1,9}[.)])([ \t]+|$)/;
  const CODE_INDENT = /^ {4}/;
  const SETEXT = /^ {0,3}(=+|-+)[ \t]*$/;
  const DELIMS = /^ {0,3}\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;
  const TASK = /^\[([ xX])\][ \t]+/;
  // Deeper quotes, lists and emphasis show as plain text, so hostile nesting cannot exhaust the stack.
  const MAX_DEPTH = 16;

  // `opts`: `h(tag, props, ...kids)` builds an element; `link(url)` and `image(url)` (optional)
  // answer the address for a relative link or an image, or null.
  function render(source, opts) {
    const lines = String(source ?? "").replace(/\r\n?/g, "\n").split("\n")
      .map((l) => l.replace(/^[ \t]+/, (ws) => ws.replace(/ {0,3}\t/g, "    ")));
    return blocks(lines, opts, 0);
  }

  // Does this line start a block that ends a paragraph? In a list, any item marker does.
  function starts(line, inList) {
    if (HEADING.test(line) || FENCE.test(line) || HR.test(line) || QUOTE.test(line)) return true;
    const m = ITEM.exec(line);
    return Boolean(m) && (inList || (m[3] !== "" && (!/\d/.test(m[2]) || /^1[.)]$/.test(m[2]))));
  }

  // `lead` goes in front of the first paragraph (a task's checkbox); `tight` drops the `p`.
  function blocks(lines, opts, depth, {tight = false, lead = [], inList = false} = {}) {
    const h = opts.h, out = [];
    if (depth > MAX_DEPTH) return [h("p", {}, lead, lines.join("\n"))];
    const first = () => { const l = lead; lead = []; return l; };
    const para = (text) => {
      const kids = [...first(), ...inline(text.replace(/[ \t]+$/, ""), opts)];
      if (tight) out.push(...kids); else out.push(h("p", {}, kids));
    };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (BLANK.test(line)) { i++; continue; }
      let m;
      if ((m = FENCE.exec(line))) {
        const [, indent, mark, info] = m, close = new RegExp(`^ {0,3}${mark[0] === "`" ? "`" : "~"}{${mark.length},}[ \\t]*$`);
        const body = [];
        for (i++; i < lines.length && !close.test(lines[i]); i++) body.push(lines[i].replace(new RegExp(`^ {0,${indent.length}}`), ""));
        i++;
        const lang = (info.split(/\s/)[0] || "").replace(/[^\w+-]/g, "");
        out.push(h("pre", {}, h("code", {class: lang ? `language-${lang}` : undefined}, body.join("\n"))));
      } else if ((m = HEADING.exec(line))) {
        out.push(h(`h${m[1].length}`, {}, inline(m[2].trim().replace(/(^|[ \t]+)#+$/, "").trim(), opts)));
        i++;
      } else if (HR.test(line)) {
        out.push(h("hr", {}));
        i++;
      } else if (QUOTE.test(line)) {
        const body = [];
        for (; i < lines.length; i++) {
          const l = lines[i];
          if (QUOTE.test(l)) body.push(l.replace(QUOTE, ""));
          else if (!BLANK.test(l) && !BLANK.test(body[body.length - 1]) && !starts(l, inList)) body.push(l);
          else break;
        }
        out.push(h("blockquote", {}, blocks(body, opts, depth + 1)));
      } else if (ITEM.test(line)) {
        const got = list(lines, i, opts, depth);
        out.push(got.node);
        i = got.next;
      } else if (CODE_INDENT.test(line)) {
        const body = [];
        for (; i < lines.length && (CODE_INDENT.test(lines[i]) || BLANK.test(lines[i])); i++) body.push(lines[i].slice(4));
        while (BLANK.test(body[body.length - 1])) body.pop();
        out.push(h("pre", {}, h("code", {}, body.join("\n"))));
      } else if (line.includes("|") && DELIMS.test(lines[i + 1] || "") && cells(line).length === cells(lines[i + 1]).length) {
        const got = table(lines, i, opts, inList);
        out.push(got.node);
        i = got.next;
      } else {
        const text = [line.replace(/^[ \t]+/, "")];
        let setext = null;
        for (i++; i < lines.length && !BLANK.test(lines[i]); i++) {
          if ((m = SETEXT.exec(lines[i]))) { setext = m[1][0] === "=" ? "h1" : "h2"; i++; break; }
          if (starts(lines[i], inList)) break;
          text.push(lines[i].replace(/^[ \t]+/, ""));
        }
        if (setext) out.push(h(setext, {}, inline(text.join("\n").trim(), opts)));
        else para(text.join("\n"));
      }
    }
    if (lead.length) out.unshift(...first());
    return out;
  }

  function list(lines, i, opts, depth) {
    const h = opts.h, start = ITEM.exec(lines[i]), ordered = /\d/.test(start[2]);
    const kind = (m) => (ordered ? /\d/.test(m[2]) && m[2].slice(-1) : m[2]);
    const items = [];
    let loose = false;
    while (i < lines.length) {
      const m = ITEM.exec(lines[i]);
      if (!m || kind(m) !== kind(start) || HR.test(lines[i])) break;
      if (items.length && items[items.length - 1].gap) loose = true;
      const spaces = m[3].length, width = m[1].length + m[2].length + (spaces === 0 || spaces > 4 ? 1 : spaces);
      const body = [lines[i].slice(width)];
      for (i++; i < lines.length; i++) {
        const l = lines[i];
        if (BLANK.test(l)) body.push("");
        else if (l.match(/^ */)[0].length >= width) body.push(l.slice(width));
        else if (!BLANK.test(body[body.length - 1]) && !starts(l, true)) body.push(l);
        else break;
      }
      let gap = 0;
      while (body.length > 1 && BLANK.test(body[body.length - 1])) { body.pop(); gap++; }
      if (body.slice(1).some((l) => BLANK.test(l))) loose = true;
      const task = TASK.exec(body[0]);
      if (task) body[0] = body[0].slice(task[0].length);
      items.push({body, task, gap});
    }
    const tasks = items.some((it) => it.task);
    const lis = items.map(({body, task}) => {
      const lead = task ? [h("input", {type: "checkbox", disabled: true, checked: task[1] !== " "}), " "] : [];
      return h("li", task ? {class: "task-list-item"} : {}, blocks(body, opts, depth + 1, {tight: !loose, lead, inList: true}));
    });
    const n = ordered ? parseInt(start[2], 10) : 1;
    const props = {class: tasks ? "contains-task-list" : undefined, start: n !== 1 ? String(n) : undefined};
    return {node: h(ordered ? "ol" : "ul", props, lis), next: i};
  }

  // A row's cells; `\|` is a pipe inside a cell, even in a code span.
  function cells(line) {
    let t = line.trim();
    if (t.startsWith("|")) t = t.slice(1);
    if (t.endsWith("|") && !t.endsWith("\\|")) t = t.slice(0, -1);
    const out = [];
    let cur = "";
    for (let k = 0; k < t.length; k++) {
      if (t[k] === "\\" && t[k + 1] === "|") { cur += "|"; k++; } else if (t[k] === "|") { out.push(cur.trim()); cur = ""; } else cur += t[k];
    }
    out.push(cur.trim());
    return out;
  }

  function table(lines, i, opts, inList) {
    const h = opts.h, head = cells(lines[i]);
    const align = cells(lines[i + 1]).map((d) => {
      const side = d.startsWith(":") ? (d.endsWith(":") ? "center" : "left") : d.endsWith(":") ? "right" : null;
      return side ? `text-align: ${side}` : undefined;
    });
    const row = (tag, cs) => h("tr", {}, head.map((_, k) => h(tag, {style: align[k]}, inline(cs[k] ?? "", opts))));
    const rows = [];
    for (i += 2; i < lines.length && !BLANK.test(lines[i]) && !starts(lines[i], inList); i++) rows.push(row("td", cells(lines[i])));
    return {node: h("table", {}, h("thead", {}, row("th", head)), rows.length ? h("tbody", {}, rows) : null), next: i};
  }

  const PUNCT = /[!-/:-@[-`{-~]/;
  const SPACE = /\s/;
  const WORD = /[\p{L}\p{N}]/u;
  const TAGS = {"*": ["em", "strong"], "_": ["em", "strong"], "~": [null, "del"]};

  function runAt(s, i) {
    let j = i;
    while (s[j] === s[i]) j++;
    return j - i;
  }

  // Inline nodes of one block's text. `noCloser` remembers, per delimiter, from where no closer
  // exists, so unmatched delimiters cost one scan each, not one scan per opener.
  function inline(s, opts, inLink = false, depth = 0) {
    const out = [], noCloser = {};
    let text = "", i = 0;
    const flush = () => { if (text) out.push(text); text = ""; };
    const put = (node) => { flush(); out.push(node); };
    while (i < s.length) {
      const c = s[i];
      if (c === "\\" && s[i + 1] === "\n") { text = text.replace(/ +$/, ""); put(opts.h("br", {})); i += 2; continue; }
      if (c === "\\" && PUNCT.test(s[i + 1] || "")) { text += s[i + 1]; i += 2; continue; }
      if (c === "\n") {
        const hard = / {2,}$/.test(text);
        text = text.replace(/ +$/, "");
        if (hard) put(opts.h("br", {})); else text += "\n";
        i++;
        continue;
      }
      if (c === "`") {
        const n = runAt(s, i), end = codeEnd(s, i, n, noCloser);
        if (end < 0) { text += s.slice(i, i + n); i += n; continue; }
        let code = s.slice(i + n, end).replace(/\n/g, " ");
        if (/^ .*[^ ].* $/.test(code)) code = code.slice(1, -1);
        put(opts.h("code", {}, code));
        i = end + n;
        continue;
      }
      if ((c === "[" || (c === "!" && s[i + 1] === "[")) && !inLink) {
        const got = linkAt(s, i, opts, depth);
        if (got) { flush(); out.push(...got.nodes); i = got.next; continue; }
      }
      if (c === "<" && !inLink) {
        const m = AUTOLINK.exec(s.slice(i, i + MAX_URL));
        if (m) { put(anchor(m[1], m[1], opts)); i += m[0].length; continue; }
      }
      if (c === "h" && !inLink && !WORD.test(s[i - 1] || "")) {
        BARE.lastIndex = i;
        const m = BARE.exec(s);
        if (m) {
          const url = trimUrl(m[0]);
          put(anchor(url, url, opts));
          i += url.length;
          continue;
        }
      }
      if (TAGS[c]) {
        const got = emphasis(s, i, noCloser, opts, inLink, depth);
        if (got) { put(got.node); i = got.next; continue; }
        const n = runAt(s, i);
        text += s.slice(i, i + n);
        i += n;
        continue;
      }
      text += c;
      i++;
    }
    flush();
    return out;
  }

  const MAX_LABEL = 1000;
  const MAX_URL = 2048;
  const AUTOLINK = /^<(https?:\/\/[^\s<>]*)>/i;
  const BARE = /https?:\/\/[^\s<>]+/iy;
  const DEST = /^\(\s*(?:<([^<>\n]*)>|((?:\\.|[^\s()\\]|\((?:\\.|[^\s()\\])*\))*))(?:\s+("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))?\s*\)/;
  const SCHEME = /^[a-z][a-z0-9+.-]*:/i;
  // A browser drops these from an address before it reads the scheme.
  const bare = (url) => url.replace(/[\u0000-\u0020\u007f]/g, "");
  const unescape = (t) => t.replace(/\\([!-/:-@[-`{-~])/g, "$1");
  // Starts with `//` or `\`, or a mix: the browser reads another host from it.
  const otherHost = (url) => /^[\\/][\\/]/.test(url) || url.startsWith("\\");

  function trimUrl(url) {
    let u = url.replace(/[.,:;!?'"*_~]+$/, "");
    while (u.endsWith(")") && (u.match(/\(/g) || []).length < (u.match(/\)/g) || []).length) {
      u = u.slice(0, -1).replace(/[.,:;!?'"*_~]+$/, "");
    }
    return u;
  }

  // Only http(s) and relative addresses; a relative one goes through `opts.link` when it is given.
  function linkTarget(url, opts) {
    const b = bare(url);
    if (/^https?:\/\//i.test(b)) return {href: url, external: true};
    if (!b || SCHEME.test(b) || otherHost(b)) return null;
    const href = opts.link ? opts.link(url) : url;
    return typeof href === "string" && href ? {href, external: false} : null;
  }

  // Only what `opts.image` answers, and only a same-origin address (CSP `img-src 'self'`).
  function imageSrc(url, opts) {
    const src = opts.image ? opts.image(url) : null;
    if (typeof src !== "string") return null;
    const b = bare(src);
    return b && !SCHEME.test(b) && !otherHost(b) ? src : null;
  }

  // An address hage does not allow leaves only the link's text.
  function anchor(url, kids, opts, title = null) {
    const to = linkTarget(url, opts);
    if (!to) return kids;
    const out = to.external ? {target: "_blank", rel: "noopener noreferrer"} : {};
    return opts.h("a", {href: to.href, title, ...out}, kids);
  }

  function labelEnd(s, i) {
    let depth = 0;
    for (let j = i; j < s.length && j < i + MAX_LABEL; j++) {
      if (s[j] === "\\") { j++; continue; }
      if (s[j] === "[") depth++;
      else if (s[j] === "]" && --depth === 0) return j;
    }
    return -1;
  }

  // `[label](url "title")` or `![alt](url)`: the nodes it makes, or null when it is no link.
  function linkAt(s, i, opts, depth) {
    const img = s[i] === "!", open = img ? i + 1 : i, close = labelEnd(s, open);
    if (close < 0 || s[close + 1] !== "(") return null;
    const m = DEST.exec(s.slice(close + 1, close + 1 + MAX_URL));
    if (!m) return null;
    const url = unescape(m[1] ?? m[2]), title = m[3] ? unescape(m[3].slice(1, -1)) : null;
    const label = s.slice(open + 1, close), next = close + 1 + m[0].length;
    if (img) {
      const alt = unescape(label), src = imageSrc(url, opts);
      return {nodes: [src ? opts.h("img", {src, alt, title}) : alt], next};
    }
    return {nodes: [anchor(url, inline(label, opts, true, depth + 1), opts, title)], next};
  }

  function codeEnd(s, i, n, noCloser) {
    const key = "`" + n;
    if (i >= (noCloser[key] ?? Infinity)) return -1;
    for (let j = i + n; j < s.length;) {
      if (s[j] !== "`") { j++; continue; }
      const m = runAt(s, j);
      if (m === n) return j;
      j += m;
    }
    noCloser[key] = i;
    return -1;
  }

  // `*`/`_` make em (1) and strong (2), 3 makes both; `~~` makes del. An opener has text right
  // after it, a closer right before it, and `_` never opens or closes inside a word.
  function emphasis(s, i, noCloser, opts, inLink, depth) {
    if (depth >= MAX_DEPTH) return null;
    const c = s[i], run = runAt(s, i), n = Math.min(run, c === "~" ? 2 : 3);
    if (c === "~" && run !== 2) return null;
    const before = s[i - 1] || " ", after = s[i + run] || " ";
    if (SPACE.test(after)) return null;
    if (c === "_" && WORD.test(before)) return null;
    const key = c + n;
    if (i >= (noCloser[key] ?? Infinity)) return null;
    for (let j = i + run; j < s.length;) {
      if (s[j] === "\\") { j += 2; continue; }
      if (s[j] === "`") {
        const m = runAt(s, j), end = codeEnd(s, j, m, noCloser);
        j = end < 0 ? j + m : end + m;
        continue;
      }
      if (s[j] !== c) { j++; continue; }
      const m = runAt(s, j);
      const closes = (m === n || m >= 3) && !SPACE.test(s[j - 1])
        && !(c === "_" && WORD.test(s[j + m] || ""));
      if (closes && j > i + run) {
        // A longer closer run gives its last delimiters to this opener.
        const kids = inline(s.slice(i + n, j + m - n), opts, inLink, depth + 1);
        const [one, two] = TAGS[c];
        const node = n === 1 ? opts.h(one, {}, kids) : n === 2 ? opts.h(two, {}, kids) : opts.h(one, {}, opts.h(two, {}, kids));
        return {node, next: j + m};
      }
      j += m;
    }
    noCloser[key] = i;
    return null;
  }

  return {render};
})();

if (typeof module !== "undefined") module.exports = Markdown;

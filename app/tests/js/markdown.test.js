"use strict";
// Markdown in, an element tree out. The tree is `[tag, attrs, ...kids]`, a kid a string or a tree.
const test = require("node:test");
const assert = require("node:assert/strict");
const Markdown = require("../../src/hage/web/static/markdown.js");

function h(tag, props, ...kids) {
  return {tag, props, kids};
}
function tree({tag, props, kids}) {
  const attrs = {};
  for (const [k, v] of Object.entries(props || {})) if (v !== undefined && v !== null && v !== false) attrs[k] = v;
  const flat = [];
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    if (typeof kid === "string" && typeof flat[flat.length - 1] === "string") flat[flat.length - 1] += kid;
    else flat.push(typeof kid === "string" ? kid : tree(kid));
  }
  return [tag, attrs, ...flat];
}
const md = (source, opts = {}) => Markdown.render(source, {h, ...opts}).map(tree);

test("a heading and a paragraph", () => {
  assert.deepEqual(md("# Title\n\nSome text\non two lines."), [
    ["h1", {}, "Title"],
    ["p", {}, "Some text\non two lines."],
  ]);
});

test("emphasis, strong, strike and inline code", () => {
  assert.deepEqual(md("a *em* **strong** ***both*** ~~gone~~ `x < y`"), [
    ["p", {}, "a ", ["em", {}, "em"], " ", ["strong", {}, "strong"], " ",
      ["em", {}, ["strong", {}, "both"]], " ", ["del", {}, "gone"], " ", ["code", {}, "x < y"]],
  ]);
  assert.deepEqual(md("*a **b** c* and __u__ _v_"), [
    ["p", {}, ["em", {}, "a ", ["strong", {}, "b"], " c"], " and ", ["strong", {}, "u"], " ", ["em", {}, "v"]],
  ]);
});

test("an underscore inside a word and a lone star stay text", () => {
  assert.deepEqual(md("snake_case_name and 2 * 3 * 4 and **open"), [
    ["p", {}, "snake_case_name and 2 * 3 * 4 and **open"],
  ]);
});

test("code spans keep their text and win over emphasis", () => {
  assert.deepEqual(md("``a ` b`` and `*not em*` and `open"), [
    ["p", {}, ["code", {}, "a ` b"], " and ", ["code", {}, "*not em*"], " and `open"],
  ]);
});

test("a backslash escapes punctuation; two trailing spaces or a backslash break the line", () => {
  assert.deepEqual(md("\\*no em\\* \\# a\\\nb  \nc"), [
    ["p", {}, "*no em* # a", ["br", {}], "b", ["br", {}], "c"],
  ]);
});

const OUT = {target: "_blank", rel: "noopener noreferrer"};

test("an http(s) link opens in a new tab; a title is kept", () => {
  assert.deepEqual(md('see [the *docs*](https://example.com/a_b "Docs") now'), [
    ["p", {}, "see ", ["a", {href: "https://example.com/a_b", title: "Docs", ...OUT}, "the ", ["em", {}, "docs"]], " now"],
  ]);
});

test("autolinks and bare http(s) addresses become links", () => {
  assert.deepEqual(md("<https://example.com/x> and http://example.com/y, done."), [
    ["p", {}, ["a", {href: "https://example.com/x", ...OUT}, "https://example.com/x"], " and ",
      ["a", {href: "http://example.com/y", ...OUT}, "http://example.com/y"], ", done."],
  ]);
});

test("a relative link goes through the link option, or stays as it is", () => {
  assert.deepEqual(md("[notes](docs/notes.md)"), [["p", {}, ["a", {href: "docs/notes.md"}, "notes"]]]);
  const link = (href) => (href === "docs/notes.md" ? "/view?path=notes" : null);
  assert.deepEqual(md("[notes](docs/notes.md) [gone](other.md)", {link}), [
    ["p", {}, ["a", {href: "/view?path=notes"}, "notes"], " gone"],
  ]);
});

test("an image shows only from the image option; else its alt text", () => {
  const image = (src) => (src === "shot.png" ? "/api/artifact/7/file?rel=shot.png" : null);
  assert.deepEqual(md("![a shot](shot.png) ![remote](https://example.com/t.png)", {image}), [
    ["p", {}, ["img", {src: "/api/artifact/7/file?rel=shot.png", alt: "a shot"}], " remote"],
  ]);
  assert.deepEqual(md("![a shot](shot.png)"), [["p", {}, "a shot"]]);
});

test("an image option that answers an address of another origin is ignored", () => {
  const image = () => "https://example.com/t.png";
  assert.deepEqual(md("![x](t.png)", {image}), [["p", {}, "x"]]);
});

test("fenced and indented code blocks keep their text as it is", () => {
  assert.deepEqual(md("```py\nx = 1\n\n  **y**\n```\n\n    indented <b>\n    code\n\n~~~\nopen fence"), [
    ["pre", {}, ["code", {class: "language-py"}, "x = 1\n\n  **y**"]],
    ["pre", {}, ["code", {}, "indented <b>\ncode"]],
    ["pre", {}, ["code", {}, "open fence"]],
  ]);
});

test("a fence's language never adds a class of its own choosing", () => {
  assert.deepEqual(md('```js" onclick="x\nok\n```'), [["pre", {}, ["code", {class: "language-js"}, "ok"]]]);
});

test("rules, quotes and setext headings", () => {
  assert.deepEqual(md("Big\n===\nSmall\n---\n\n***\n\n> quoted *text*\n> > nested\n\n- - -"), [
    ["h1", {}, "Big"],
    ["h2", {}, "Small"],
    ["hr", {}],
    ["blockquote", {}, ["p", {}, "quoted ", ["em", {}, "text"]], ["blockquote", {}, ["p", {}, "nested"]]],
    ["hr", {}],
  ]);
});

test("lists: bullets, numbers with a start, nesting by indent", () => {
  assert.deepEqual(md("- one\n- two\n  - two a\n  - two b\n- three\n\n3. c\n4. d\n   1) inner"), [
    ["ul", {}, ["li", {}, "one"], ["li", {}, "two", ["ul", {}, ["li", {}, "two a"], ["li", {}, "two b"]]], ["li", {}, "three"]],
    ["ol", {start: "3"}, ["li", {}, "c"], ["li", {}, "d", ["ol", {}, ["li", {}, "inner"]]]],
  ]);
});

test("a loose list keeps paragraphs in its items; a lazy line joins the item", () => {
  assert.deepEqual(md("* a\nlazy\n\n* b\n\n  more b"), [
    ["ul", {}, ["li", {}, ["p", {}, "a\nlazy"]], ["li", {}, ["p", {}, "b"], ["p", {}, "more b"]]],
  ]);
});

test("task list items get a checkbox that cannot be changed", () => {
  assert.deepEqual(md("- [ ] todo\n- [x] done\n- [] not a task"), [
    ["ul", {class: "contains-task-list"},
      ["li", {class: "task-list-item"}, ["input", {type: "checkbox", disabled: true}], " todo"],
      ["li", {class: "task-list-item"}, ["input", {type: "checkbox", disabled: true, checked: true}], " done"],
      ["li", {}, "[] not a task"]],
  ]);
});

test("a table with alignment, inline content and an escaped pipe", () => {
  assert.deepEqual(md("| Name | Size |  Note |\n|:-----|-----:|:----:|\n| `a\\|b` | 2 | *ok* |\n| c |\n\nafter"), [
    ["table", {},
      ["thead", {}, ["tr", {}, ["th", {style: "text-align: left"}, "Name"], ["th", {style: "text-align: right"}, "Size"],
        ["th", {style: "text-align: center"}, "Note"]]],
      ["tbody", {},
        ["tr", {}, ["td", {style: "text-align: left"}, ["code", {}, "a|b"]], ["td", {style: "text-align: right"}, "2"],
          ["td", {style: "text-align: center"}, ["em", {}, "ok"]]],
        ["tr", {}, ["td", {style: "text-align: left"}, "c"], ["td", {style: "text-align: right"}], ["td", {style: "text-align: center"}]]]],
    ["p", {}, "after"],
  ]);
});

test("a pipe line without a delimiter row is a paragraph", () => {
  assert.deepEqual(md("a | b\nc | d"), [["p", {}, "a | b\nc | d"]]);
});

// Every attribute name and value in the tree, to show that no hostile part got into one.
const attrsOf = (nodes) => nodes.flatMap((n) => (typeof n === "string" ? [] : [n[1], ...attrsOf(n.slice(2))]));
const textOf = (nodes) => nodes.map((n) => (typeof n === "string" ? n : textOf(n.slice(2)))).join("");
const tagsOf = (nodes) => nodes.flatMap((n) => (typeof n === "string" ? [] : [n[0], ...tagsOf(n.slice(2))]));

test("raw HTML shows as text, in a paragraph and in a block", () => {
  const src = "<script>alert(1)</script>\n\n<img src=x onerror=alert(1)> and <b>bold</b>\n\n<div>\n*x*\n</div>";
  const tree = md(src);
  assert.deepEqual(tree, [
    ["p", {}, "<script>alert(1)</script>"],
    ["p", {}, "<img src=x onerror=alert(1)> and <b>bold</b>"],
    ["p", {}, "<div>\n", ["em", {}, "x"], "\n</div>"],
  ]);
  assert.deepEqual([...new Set(tagsOf(tree))].sort(), ["em", "p"]);
});

test("a link of another scheme is only its text", () => {
  const hostile = [
    "[a](javascript:alert(1))", "[a](JaVaScRiPt:alert(1))", "[a](java\tscript:alert(1))", "[a](  javascript:alert(1))",
    "[a](data:text/html,<script>x</script>)", "[a](vbscript:x)", "[a](file:///etc/passwd)", "[a](<javascript:alert(1)>)",
    "[a](//evil.example/x)", "[a](\\\\evil.example/x)", "[a](/\\evil.example/x)", "<javascript:alert(1)>",
  ];
  for (const src of hostile) {
    const tree = md(src);
    assert.ok(!tagsOf(tree).includes("a"), `${src} made a link: ${JSON.stringify(tree)}`);
  }
  // An entity is not decoded: setAttribute keeps it as is, a relative path.
  assert.deepEqual(md("[a](java&#115;cript:x)"), [["p", {}, ["a", {href: "java&#115;cript:x"}, "a"]]]);
});

test("an image of another scheme or origin never gets a src", () => {
  const image = (src) => src;
  for (const src of ["![x](javascript:alert(1))", "![x](data:image/svg+xml,<svg onload=alert(1)>)",
    "![x](https://evil.example/t.png)", "![x](//evil.example/t.png)", '![x" onerror="alert(1)](a.png)']) {
    const tree = md(src, {image});
    const srcs = attrsOf(tree).map((a) => a.src).filter(Boolean);
    assert.ok(srcs.every((s) => s === "a.png"), `${src} gave ${JSON.stringify(tree)}`);
  }
  assert.deepEqual(md('![x" onerror="alert(1)](a.png)', {image}), [["p", {}, ["img", {src: "a.png", alt: 'x" onerror="alert(1)'}]]]);
});

test("a link's text and title stay text, never markup", () => {
  assert.deepEqual(md('[<img src=x onerror=alert(1)>](https://example.com "\\" onmouseover=\\"x")'), [
    ["p", {}, ["a", {href: "https://example.com", title: '" onmouseover="x', ...OUT}, "<img src=x onerror=alert(1)>"]],
  ]);
});

test("the only attributes are the renderer's own", () => {
  const tree = md("# h\n\n| a |\n|:-:|\n| b |\n\n- [x] t\n\n3. n\n\n```c\nx\n```\n\n[l](https://example.com 't') ![i](p.png)",
    {image: () => "/p.png"});
  const names = new Set(attrsOf(tree).flatMap(Object.keys));
  for (const name of names) assert.ok(["class", "style", "start", "type", "disabled", "checked", "href", "title", "target", "rel", "src", "alt"].includes(name), name);
  assert.ok(![...names].some((n) => n.startsWith("on")));
});

test("deep nesting and long unmatched runs stay cheap and safe", () => {
  const deep = md(">".repeat(5000) + " x");
  assert.equal(textOf(deep).trim().endsWith("x"), true);
  const t0 = Date.now();
  md("*a ".repeat(20000) + "_b ".repeat(20000) + "`".repeat(3) + " [".repeat(20000) + "**".repeat(20000));
  assert.ok(Date.now() - t0 < 2000, `took ${Date.now() - t0} ms`);
});

test("no source is no elements", () => {
  assert.deepEqual(md(""), []);
  assert.deepEqual(md(null), []);
  assert.deepEqual(md("\n \n\t\n"), []);
});

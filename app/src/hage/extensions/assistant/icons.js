// The Assistant's icons: a white glyph on a small rounded tile with a soft
// top-to-bottom gradient. Each kind has its own glyph, so the shape tells the kinds apart without
// colour. A loose end takes the hue of its node's status glow; an ask the page's crimson
// (--signal), as a waiting node does.

const hue = (state) => `var(--k-${state})`;
export const HUES = {
  ask: ["var(--signal)", "var(--signal)"],
  decision: [hue("decision"), hue("decision")],
  approval: [hue("decision"), hue("decision")],
  action: [hue("action"), hue("action")],
  error: [hue("error"), hue("error")],
  interrupted: [hue("error"), hue("error")],
  offer: [hue("offer"), hue("offer")],
  promoted: [hue("offer"), hue("decision")],
  running: [hue("running"), hue("running")],
  job: [hue("job"), hue("job")],
  result: [hue("result"), hue("result")],
  done: ["#5A5A63", "#1F1F24"],
  blocked: ["#FF8A4C", "#E5480B"],
  capped: ["#B79BE0", "#7D5DB5"],
  assistant: ["#8E7CFF", "#3F3AC9"],
};
export const NAMES = {
  ask: "ask", decision: "decision", approval: "approval", action: "action", error: "error",
  interrupted: "interrupted", offer: "offer", result: "result to review", promoted: "promoted offer (offer → approval by a rule)", running: "running turn",
  job: "running job", done: "done as you", blocked: "blocked: deny wins", capped: "stopped by the cap", assistant: "the Assistant",
};
const W = "#fff";
// A presentation attribute does not read a CSS variable; a style does.
const paint = (prop, c) => (c.startsWith("var(") ? {style: `${prop}:${c}`} : {[prop]: c});

// `s` is the page's SVG builder (ctx.svg).
export function icons(s) {
  const el = (tag, attrs, ...kids) => s(tag, attrs, ...kids);
  const line = (d, w = 2.1) => el("path", {d, fill: "none", stroke: W, "stroke-width": w, "stroke-linecap": "round", "stroke-linejoin": "round"});
  const fill = (d, c = W) => el("path", {d, fill: c});
  const mark = (x, y, text, c, size = 8.5) => el("text", {x, y, "text-anchor": "middle", "font-size": size, "font-weight": 800,
    "font-family": "-apple-system, BlinkMacSystemFont, system-ui, sans-serif", ...paint("fill", c), text});
  const signalMark = () => el("text", {x: 12, y: 13.3, "text-anchor": "middle", "font-size": 8.2, "font-weight": 800,
    "font-family": "-apple-system, BlinkMacSystemFont, system-ui, sans-serif", style: "fill:var(--signal)", text: "?"});
  function giftParts(gap, dx = 0, dy = 0) {
    return [el("g", {transform: `translate(${dx} ${dy})`},
      el("rect", {x: 6.6, y: 11.6, width: 10.8, height: 6.8, rx: 1.2, fill: W}),
      el("rect", {x: 5.8, y: 8.6, width: 12.4, height: 3.4, rx: 1, fill: W}),
      el("rect", {x: 11.2, y: 8.6, width: 1.6, height: 9.8, ...paint("fill", gap)}),
      el("path", {d: "M12 8.4C10.8 6.2 8.6 5.6 8.3 7.2c-.2 1 1.6 1.4 3.7 1.2M12 8.4c1.2-2.2 3.4-2.8 3.7-1.2.2 1-1.6 1.4-3.7 1.2",
        fill: "none", stroke: W, "stroke-width": 1.4, "stroke-linecap": "round"}))];
  }

  const GLYPHS = {
    // a speech bubble
    ask: () => [fill("M6 7.6A2.6 2.6 0 0 1 8.6 5h6.8A2.6 2.6 0 0 1 18 7.6v4.8a2.6 2.6 0 0 1-2.6 2.6h-3.7L8 18.2V15h0A2.6 2.6 0 0 1 6 12.4z"),
      signalMark()],
    // a path that forks in two
    decision: () => [line("M12 19v-6.2M12 12.8 7.6 8.4M12 12.8l4.4-4.4"), line("M6.8 11.4V7.6h3.8", 1.9), line("M17.2 11.4V7.6h-3.8", 1.9)],
    // a flag: the go-ahead
    approval: () => [line("M8 19.2V5.2", 2.2), fill("M8.6 5.4h8.6l-2.4 3.4 2.4 3.4H8.6z")],
    // a prompt: something you run or do
    action: () => [line("M6.6 8.4 10.4 12l-3.8 3.6"), line("M12.6 16h4.8")],
    // a warning triangle
    error: () => [fill("M12 5.2a1.3 1.3 0 0 1 1.13.66l6.1 10.8A1.3 1.3 0 0 1 18.1 18.6H5.9a1.3 1.3 0 0 1-1.13-1.94l6.1-10.8A1.3 1.3 0 0 1 12 5.2z"),
      mark(12, 16.6, "!", HUES.error[1], 8.4)],
    // two bars: the turn stopped mid-way
    interrupted: () => [el("rect", {x: 7.6, y: 6.6, width: 3, height: 10.8, rx: 1.2, fill: W}),
      el("rect", {x: 13.4, y: 6.6, width: 3, height: 10.8, rx: 1.2, fill: W})],
    // a gift: something offered
    offer: () => giftParts(HUES.offer[1]),
    // a gift with an up-arrow badge: an offer a rule made an approval
    promoted: () => [...giftParts(HUES.promoted[1], -1.6, 1.2),
      el("circle", {cx: 17.2, cy: 6.8, r: 3.6, fill: W}),
      el("path", {d: "M17.2 8.7V5M15.5 6.6l1.7-1.7 1.7 1.7", fill: "none", ...paint("stroke", HUES.promoted[1]), "stroke-width": 1.4,
        "stroke-linecap": "round", "stroke-linejoin": "round"})],
    // a play mark: the turn runs
    running: () => [fill("M9 6.6a1 1 0 0 1 1.52-.85l7.1 4.9a1.6 1.6 0 0 1 0 2.7l-7.1 4.9A1 1 0 0 1 9 17.4z")],
    // a gear: a job works on with no turn
    job: () => [fill("M10.9 4.6h2.2l.4 2a5.4 5.4 0 0 1 1.5.86l1.9-.68 1.1 1.9-1.5 1.33a5.4 5.4 0 0 1 0 1.72l1.5 1.33-1.1 1.9-1.9-.68a5.4 5.4 0 0 1-1.5.86l-.4 2h-2.2l-.4-2a5.4 5.4 0 0 1-1.5-.86l-1.9.68-1.1-1.9 1.5-1.33a5.4 5.4 0 0 1 0-1.72L6 8.68l1.1-1.9 1.9.68a5.4 5.4 0 0 1 1.5-.86z"),
      el("circle", {cx: 12, cy: 11.6, r: 2, ...paint("fill", HUES.job[1])})],
    // a page with a tick: finished work to read
    result: () => [fill("M8 4.8h6.2l3.8 3.8v9.6a1.2 1.2 0 0 1-1.2 1.2H8a1.2 1.2 0 0 1-1.2-1.2V6A1.2 1.2 0 0 1 8 4.8z"),
      el("path", {d: "M9.6 13.4l2 2 3.6-4", fill: "none", ...paint("stroke", HUES.result[1]), "stroke-width": 1.8,
        "stroke-linecap": "round", "stroke-linejoin": "round"})],
    // a pen nib that has signed
    done: () => [fill("M15.6 4.6l3.8 3.8-6.9 6.9-4.4.6.6-4.4z"),
      el("path", {d: "M12.4 10.9l-1.6 1.6", stroke: HUES.done[1], "stroke-width": 1.2, "stroke-linecap": "round"}),
      line("M4.6 19.2c1.3-1.5 2.4-1.9 3.1-1.1.6.7-.2 1.6.6 1.9.9.3 2-1.3 3.1-1.3.8 0 .9.9 1.8.9 1 0 1.9-.6 2.7-1.1", 1.5)],
    // a no-entry sign: deny wins
    blocked: () => [el("circle", {cx: 12, cy: 12, r: 6.2, fill: "none", stroke: W, "stroke-width": 2.2}), line("M7.7 16.3 16.3 7.7", 2.2)],
    // a loop into a stop bar, over three pips
    capped: () => [line("M5.6 13.2a6.2 6.2 0 0 1 11-4.6", 2), line("M13.6 8.7l3.1.1.3-3", 1.9),
      el("rect", {x: 18.2, y: 5, width: 2.2, height: 9.2, rx: 1.1, fill: W}),
      ...[7.6, 12, 16.4].map((cx) => el("circle", {cx, cy: 18, r: 1.7, fill: W}))],
    // a sparkle: the Assistant
    assistant: () => [fill("M11 4.6c.7 4 2.6 5.9 6.6 6.6-4 .7-5.9 2.6-6.6 6.6-.7-4-2.6-5.9-6.6-6.6 4-.7 5.9-2.6 6.6-6.6z"),
      fill("M17.3 14.3c.3 1.7 1.1 2.5 2.8 2.8-1.7.3-2.5 1.1-2.8 2.8-.3-1.7-1.1-2.5-2.8-2.8 1.7-.3 2.5-1.1 2.8-2.8z")],
  };

  // Every gradient, once, in a hidden <svg> that the caller keeps in the page.
  function defs() {
    const stop = (offset, c) => (c.startsWith("var(")
      ? el("stop", {offset, style: `stop-color:${offset ? c : `color-mix(in srgb,${c} 78%,#fff)`}`})
      : el("stop", {offset, "stop-color": c}));
    return el("svg", {class: "ai-defs", width: 0, height: 0, "aria-hidden": "true"},
      el("defs", {},
        ...Object.entries(HUES).map(([k, [a, b]]) =>
          el("linearGradient", {id: `ai-${k}`, x1: 0, y1: 0, x2: k === "promoted" ? 1 : 0, y2: 1}, stop(0, a), stop(1, b))),
        el("linearGradient", {id: "ai-sheen", x1: 0, y1: 0, x2: 0, y2: 1},
          el("stop", {offset: 0, "stop-color": "#fff", "stop-opacity": 0.28}),
          el("stop", {offset: 0.5, "stop-color": "#fff", "stop-opacity": 0}))));
  }

  function icon(kind, size = 18, title = null) {
    const k = GLYPHS[kind] ? kind : "assistant";
    return el("svg", {class: `ai-icon ai-${k}`, viewBox: "0 0 24 24", width: size, height: size, role: "img",
      "aria-label": title || NAMES[k]},
    el("title", {text: title || NAMES[k]}),
    el("rect", {x: 0, y: 0, width: 24, height: 24, rx: 6.2, fill: `url(#ai-${k})`}),
    el("rect", {x: 0, y: 0, width: 24, height: 24, rx: 6.2, fill: "url(#ai-sheen)"}),
    el("rect", {x: 0.35, y: 0.35, width: 23.3, height: 23.3, rx: 5.9, fill: "none", stroke: "rgba(0,0,0,.12)", "stroke-width": 0.7}),
    ...GLYPHS[k]());
  }

  return {icon, defs};
}

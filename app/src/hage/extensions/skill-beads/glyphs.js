// Named glyphs in a 12-unit box, stroked like the start marks: the host styles the group.

const GLYPHS = {
  star: [["path", {d: "M6 1.3l1.45 3.1 3.35.4-2.5 2.3.7 3.3L6 8.7l-3 1.7.7-3.3-2.5-2.3 3.35-.4z"}]],
  bolt: [["path", {d: "M7 1L2.5 6.8H6L5 11l4.5-5.8H6z"}]],
  check: [["path", {d: "M2 6.4l2.7 2.7L10 3.2"}]],
  flask: [["path", {d: "M4.8 1.5h2.4M5 1.5v3.4L2.2 9.6c-.4.8.1 1.4.9 1.4h5.8c.8 0 1.3-.6.9-1.4L7 4.9V1.5M3.6 7.6h4.8"}]],
  book: [["path", {d: "M6 3c-1-1-2.6-1.4-4.2-1.2v7.4C3.4 9 5 9.4 6 10.4c1-1 2.6-1.4 4.2-1.2V1.8C8.6 1.6 7 2 6 3zM6 3v7.4"}]],
  gear: [["circle", {cx: 6, cy: 6, r: 1.7}],
    ["path", {d: "M6 1v1.6M6 9.4V11M1 6h1.6M9.4 6H11M2.5 2.5l1.1 1.1M8.4 8.4l1.1 1.1M9.5 2.5L8.4 3.6M3.6 8.4L2.5 9.5"}]],
  bug: [["path", {d: "M4.2 4.4a1.8 1.8 0 013.6 0v3.6a1.8 1.8 0 01-3.6 0zM4.2 5.8H1.8M7.8 5.8h2.4M4.4 3.2L3 1.8M7.6 3.2L9 1.8M4.2 8.2L2.6 9.6M7.8 8.2l1.6 1.4"}]],
  pencil: [["path", {d: "M2 10l.6-2.6L8 2l2 2-5.4 5.4zM7 3l2 2"}]],
};

export const GLYPH_NAMES = Object.keys(GLYPHS);

export const hasGlyph = (name) => Object.hasOwn(GLYPHS, name);

// Draws the glyph's shapes with the caller's svg(tag, attrs) factory; returns them as an array.
export function drawGlyph(svg, name) {
  if (!hasGlyph(name)) return [];
  return GLYPHS[name].map(([tag, attrs]) => svg(tag, attrs));
}

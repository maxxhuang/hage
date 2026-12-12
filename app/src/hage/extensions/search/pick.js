// The Palette's pick state, with no DOM: the search a pick runs. A pick is for one session, so it
// asks for sessions in the places that can hold a live or closed one, never the disk or the forgotten.

import {request} from "./rows.js";

export const PICK_STATES = ["live", "exited", "archived"];
const PICK_LIMIT = 50;

export function pickRequest(parsed) {
  const req = request(parsed, {limit: PICK_LIMIT});
  const asked = (parsed.filters.state || []).filter((s) => PICK_STATES.includes(s));
  return {...req, kinds: ["sessions"], filters: {...req.filters, state: asked.length ? asked : PICK_STATES}};
}

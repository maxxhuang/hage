// Search: the ⌘K Palette over sessions, tasks, messages and artifacts; the On disk picker and the
// Resume sheet in it; the session pick (hage.pickSession) in the same Palette; the session panel's
// Resume and Archive; and Undo after a forget.

import {createPalette} from "./palette.js";
import {mountActions, mountPalette} from "./view.js";

export {timers} from "./timers.js";

export default function register(hage) {
  const c = createPalette(hage);
  const mount = (el, ctx) => mountPalette(c, el, ctx);
  const layer = hage.layer({key: "palette", kind: "modal", mount});
  hage.sessionPicker({key: "palette", mount});

  hage.shortcut({key: "k", press: () => (c.st.pick ? c.cancelPick() : layer.isOpen() ? layer.close() : layer.open())});

  hage.header.status("search", () => ({
    text: "Search ⌘K",
    title: "Search sessions, tasks, messages and artifacts (⌘K)",
    press: () => layer.open(),
  }));

  hage.header.status("undo", () => {
    const text = c.undoText();
    return text && {text: `${text} · Undo`, title: "restore its record, without starting the agent", press: () => c.undoClose()};
  });

  hage.panel.section({key: "actions", at: "actions", order: 5, title: "", mount: (el, ctx) => mountActions(c, el, ctx)});
}

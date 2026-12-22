// Collapsible sections. The header is a button with aria-expanded inside a
// heading; the body hides with the `hidden` attribute. State comes from
// FoldState at build time, so a section paints in its final state.

import { h } from "./dom.js";
import { svgPath } from "./icons.js";
import { FoldState } from "./prefs.js";

// mdi:chevron-down
const CHEVRON = "M7.41,8.58L12,13.17L16.59,8.58L18,10L12,16L6,10L7.41,8.58Z";

let serial = 0;

export class Folds {
  constructor(view) {
    this.state = new FoldState(view);
    this.shown = new Map();
  }

  // Call at the start of a redraw; sections built after it answer "Collapse all".

  reset() {
    this.shown = new Map();
  }

  // `tag` is the heading level; `cls` styles the wrapper (a card, say).
  // `open` forces the body open without storing a choice, as a search does.
  // `aside` sits beside the header button, for a link of its own.

  section({ id, header, body, byDefault = false, tag = "h2", cls = "", open = false, aside = null }) {
    const bodyId = `fold-${++serial}`;
    const collapsed = !open && this.state.isCollapsed(id, byDefault);
    const btn = h(
      "button",
      { class: "fold-head", type: "button", "aria-expanded": String(!collapsed), "aria-controls": bodyId },
      h("span", { class: "chevron" }, svgPath(CHEVRON)),
      header,
    );
    const content = h("div", { class: "fold-body", id: bodyId, hidden: collapsed }, body);
    btn.addEventListener("click", () => {
      const next = btn.getAttribute("aria-expanded") === "true";
      this.apply(btn, content, next);
      this.state.set(id, next);
    });
    this.shown.set(id, { btn, content });
    return h("section", { class: `fold ${cls}`.trim() }, h(tag, { class: aside ? "fold-title has-aside" : "fold-title" }, btn, aside), content);
  }

  // Open one section at the next redraw.

  reveal(id) {
    this.state.set(id, false);
  }

  apply(btn, content, collapsed) {
    btn.setAttribute("aria-expanded", String(!collapsed));
    content.hidden = collapsed;
  }

  setAll(collapsed) {
    for (const { btn, content } of this.shown.values()) this.apply(btn, content, collapsed);
    this.state.setAll([...this.shown.keys()], collapsed);
  }

  // "Collapse all" and "Expand all" for the sections built since reset().

  controls() {
    return h(
      "span",
      { class: "row fold-all" },
      h("button", { class: "btn small", type: "button", onclick: () => this.setAll(true) }, "Collapse all"),
      h("button", { class: "btn small", type: "button", onclick: () => this.setAll(false) }, "Expand all"),
    );
  }
}

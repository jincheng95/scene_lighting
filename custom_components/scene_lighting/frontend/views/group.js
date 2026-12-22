// A tab that holds several views behind a row of segments. Each part is a
// full view; the group passes `show`, the dirty check and `discard` through.

import { h, replace } from "../lib/dom.js";

export class GroupView {
  constructor(ctx, parts) {
    this.ctx = ctx;
    this.parts = parts;
    this.part = parts[0].id;
    this.views = {};
    this.bar = h("div", { class: "segments wrap", role: "group", "aria-label": "Section" });
    this.body = h("div");
    this.el = h("div", null, this.bar, this.body);
  }

  isDirty() {
    return Object.values(this.views).some((v) => v.isDirty?.());
  }

  discard() {
    for (const view of Object.values(this.views)) view.discard?.();
  }

  narrowChanged() {
    this.views[this.part]?.narrowChanged?.();
  }

  async show(params = {}) {
    const { part, ...rest } = params;
    if (part && part !== this.part && this.parts.some((p) => p.id === part)) {
      const current = this.views[this.part];
      if (current?.isDirty?.()) {
        if (!window.confirm("Discard unsaved changes?")) return;
        current.discard?.();
      }
      this.part = part;
    }
    replace(
      this.bar,
      this.parts.map((p) =>
        h("button", { class: "segment", type: "button", "aria-pressed": String(p.id === this.part), onclick: () => this.show({ part: p.id }) }, p.title),
      ),
    );
    const spec = this.parts.find((p) => p.id === this.part);
    if (!this.views[spec.id]) this.views[spec.id] = new spec.View(this.ctx, spec.options);
    const view = this.views[spec.id];
    replace(this.body, view.el);
    await view.show(rest);
  }
}

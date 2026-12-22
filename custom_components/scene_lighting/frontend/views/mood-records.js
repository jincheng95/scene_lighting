// What the Moods and Seasons parts share: a redraw after each mood record saved.

import { errorBox, h, replace } from "../lib/dom.js";

export class MoodRecordsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
  }

  // The loads beside the catalogue. A subclass names its own.

  async load() {}

  get moods() {
    return Object.entries(this.catalogue.moods || {});
  }

  async show(params = {}) {
    if (!this.catalogue) replace(this.el, h("div", { class: "loading" }, "Loading…"));
    try {
      [this.catalogue] = await Promise.all([this.ctx.catalogue(), this.load(), this.ctx.pickers()]);
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.render(params);
  }

  async run(action, done) {
    try {
      await action();
      this.ctx.toast(done);
    } catch (err) {
      this.ctx.toast(this.ctx.errorText(err));
    }
    await this.show();
  }

  saveMood(name, record, done) {
    return this.run(async () => {
      await this.ctx.api.setRecord("moods", name, record);
      this.ctx.invalidate();
    }, done);
  }
}

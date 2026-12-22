// House: the state the integration holds for the whole house, in no single area.

import { slotsOf } from "../lib/areas.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { stateFold } from "./state-table.js";

const BACKEND_TEXT = {
  helpers: "The house helpers hold the state. The integration publishes no entities.",
  mirror: "The integration holds the state and keeps the house helpers in step.",
  entities: "The integration holds the state. The house helpers are not read or written.",
};

export class HouseView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.folds = new Folds("house");
  }

  async show() {
    if (!this.state) replace(this.el, h("div", { class: "loading" }, "Loading…"));
    try {
      this.state = await this.ctx.api.areasState();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.folds.reset();
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, "House state"),
        h("p", null, BACKEND_TEXT[this.state.backend] || ""),
        stateFold(this.folds, "house", slotsOf(this.state.slots, ""), { diff: this.state.mirror_diff, open: (id) => this.ctx.entity(id) }),
      ),
    );
  }
}

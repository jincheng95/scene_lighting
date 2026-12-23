// House: the state the integration holds for the whole house, in no single area.

import { slotsOf } from "../lib/areas.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { stateFold } from "./state-table.js";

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
        h("p", null, "What the integration holds for the whole house, in no single area."),
        stateFold(this.folds, "house", slotsOf(this.state.slots, ""), { open: (id) => this.ctx.entity(id) }),
      ),
    );
  }
}

// Decisions: the painters' decision log, newest first, per area.

import { button } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";

const LIMITS = [20, 50, 200];

export class DecisionsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.area = "";
    this.limit = 50;
  }

  async show() {
    if (!this.result) replace(this.el, h("div", { class: "loading" }, "Loading decisions…"));
    try {
      this.result = await this.ctx.api.decisions(this.area, this.limit);
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.render();
  }

  render() {
    const { areas, decisions } = this.result;
    const choices = this.area && !areas.includes(this.area) ? [this.area, ...areas] : areas;
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h(
          "div",
          { class: "row" },
          h(
            "select",
            { "aria-label": "Area", onchange: (ev) => ((this.area = ev.target.value), this.show()) },
            h("option", { value: "", selected: !this.area }, "All areas"),
            choices.map((a) => h("option", { value: a, selected: a === this.area }, a === "*" ? "No area (*)" : a)),
          ),
          h(
            "select",
            { "aria-label": "How many", onchange: (ev) => ((this.limit = Number(ev.target.value)), this.show()) },
            LIMITS.map((n) => h("option", { value: String(n), selected: n === this.limit }, `Last ${n}`)),
          ),
          button("Refresh", () => this.show()),
        ),
        h("p", { class: "muted" }, "Each painter run records what it read, the branches it took and the calls it sent. The log lives in memory and starts empty after a restart."),
      ),
      decisions.length
        ? h("div", { class: "card" }, decisions.map((d) => decision(d)))
        : h("div", { class: "card muted" }, "No decision recorded yet."),
    );
  }
}

function decision(d) {
  const time = new Date(d.time);
  return h(
    "details",
    null,
    h(
      "summary",
      null,
      h("span", { class: "muted" }, Number.isNaN(time.getTime()) ? d.time : time.toLocaleString()),
      h("span", { class: "chip primary" }, d.area),
      h("strong", null, d.service),
      d.branch.map((b) => h("span", { class: "chip" }, b)),
      h("span", { class: "muted" }, `${d.calls.length} call${d.calls.length === 1 ? "" : "s"}`),
      d.error ? h("span", { class: "chip error" }, "error") : null,
    ),
    d.error ? h("div", { class: "banner error" }, d.error) : null,
    section("Inputs", d.inputs),
    section("Read", d.read),
    section("Calls", d.calls),
  );
}

function section(title, value) {
  return h("div", { class: "field" }, h("span", { class: "field-label" }, title), h("pre", null, JSON.stringify(value, null, 2)));
}

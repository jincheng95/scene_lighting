// Decisions: the painters' decision log, newest first, per area. Each entry
// links to the areas and lights it names.

import { button, linkChip } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { areaIcon, lightIcon } from "../lib/icons.js";
import { lightsIn, placeOf, placesIn } from "../lib/places.js";

const LIMITS = [20, 50, 200];

export class DecisionsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.area = "";
    this.limit = 50;
  }

  async show(params = {}) {
    if (params.area !== undefined) this.area = params.area;
    if (!this.result) replace(this.el, h("div", { class: "loading" }, "Loading decisions…"));
    try {
      const [catalogue, lights] = await Promise.all([this.ctx.catalogue(), this.ctx.lights()]);
      this.lighting = catalogue.areas || {};
      this.haAreas = Object.fromEntries(lights.areas.map((a) => [a.area_id, a]));
      this.lights = new Map(lights.lights.map((l) => [l.entity_id, l]));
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
            choices.map((a) => h("option", { value: a, selected: a === this.area }, a === "*" ? "No area" : placeOf(a, this.lighting, this.haAreas)?.name || a)),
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
        ? h("div", { class: "card" }, decisions.map((d) => this.decision(d)))
        : h("div", { class: "card muted" }, "No decision recorded yet."),
    );
  }

  placeChip(place, kind = "") {
    return linkChip([areaIcon({ area_id: place.zone, icon: place.icon }, this.ctx.hass()), place.name], () => this.ctx.open("areas", { area: place.key || place.zone }), { kind });
  }

  // A single light opens in Lights; a group opens its Home Assistant dialog.

  lightChip(id) {
    const light = this.lights.get(id);
    const hass = this.ctx.hass();
    const name = light?.name || hass?.states?.[id]?.attributes?.friendly_name || id;
    return linkChip([lightIcon(light || { entity_id: id, group: true }, hass), name], () => (light ? this.ctx.open("lights", { entity_id: id }) : this.ctx.entity(id)), { title: id });
  }

  decision(d) {
    const time = new Date(d.time);
    const places = placesIn(d, this.lighting, this.haAreas);
    const lights = lightsIn(d);
    const own = placeOf(d.area, this.lighting, this.haAreas);
    return h(
      "details",
      null,
      h(
        "summary",
        null,
        h("span", { class: "muted" }, Number.isNaN(time.getTime()) ? d.time : time.toLocaleString()),
        own ? this.placeChip(own, "primary") : h("span", { class: "chip" }, d.area === "*" ? "No area" : d.area),
        h("strong", null, d.service),
        d.branch.map((b) => h("span", { class: "chip" }, b)),
        h("span", { class: "muted" }, `${d.calls.length} call${d.calls.length === 1 ? "" : "s"}, ${lights.length} light${lights.length === 1 ? "" : "s"}`),
        d.error ? h("span", { class: "chip error" }, "error") : null,
      ),
      d.error ? h("div", { class: "banner error" }, d.error) : null,
      places.length ? h("div", { class: "field" }, h("span", { class: "field-label" }, "Areas"), h("div", { class: "row" }, places.map((p) => this.placeChip(p)))) : null,
      lights.length ? h("div", { class: "field" }, h("span", { class: "field-label" }, "Lights"), h("div", { class: "row" }, lights.map((id) => this.lightChip(id)))) : null,
      section("Inputs", d.inputs),
      section("Read", d.read),
      section("Calls", d.calls),
    );
  }
}

function section(title, value) {
  return h("div", { class: "field" }, h("span", { class: "field-label" }, title), h("pre", null, JSON.stringify(value, null, 2)));
}

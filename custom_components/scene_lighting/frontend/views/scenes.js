// Scenes: browse moods and their scenes, search, and open one in the editor.
// A computed mood (the server lists them) has no scene records. Its rows
// show the bounds from defaults.areas.preset_bounds, where 0 or a missing
// entry leaves the area's own bound, and link to Areas & defaults.

import { button, swatch } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { roleKey } from "../lib/scene.js";

const UNLISTED = "\u0000unlisted";

export class ScenesView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.query = "";
    this.mood = "";
  }

  async show() {
    if (!this.data) replace(this.el, h("div", { class: "loading" }, "Loading catalogue…"));
    try {
      this.data = await this.ctx.catalogue();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.render();
  }

  render() {
    const { moods } = this.data;
    const search = h("input", {
      type: "search",
      placeholder: "Search scenes",
      value: this.query,
      class: "grow",
      "aria-label": "Search scenes",
      oninput: (ev) => {
        this.query = ev.target.value;
        this.renderList();
      },
    });
    const moodPick = h(
      "select",
      { "aria-label": "Mood", onchange: (ev) => ((this.mood = ev.target.value), this.renderList()) },
      h("option", { value: "", selected: this.mood === "" }, "All moods"),
      Object.keys(moods).map((m) => h("option", { value: m, selected: this.mood === m }, m)),
      h("option", { value: UNLISTED, selected: this.mood === UNLISTED }, "In no mood"),
    );
    this.listEl = h("div");
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("div", { class: "row" }, search, moodPick, button("New scene", () => this.ctx.open("editor", { create: true, mood: this.mood && this.mood !== UNLISTED ? this.mood : "" }), "primary")),
        h("p", { class: "muted" }, "Scenes are listed under each mood in mood order. A scene can sit in several moods; its WLED role map is per mood."),
      ),
      this.listEl,
    );
    this.renderList();
  }

  renderList() {
    const { moods, scenes, wled_roles: roles } = this.data;
    const computed = new Set(this.data.computed_moods || []);
    const q = this.query.trim().toLowerCase();
    const match = (name) => !q || name.toLowerCase().includes(q);
    const listed = new Set(Object.values(moods).flatMap((m) => m.scenes || []));
    const groups = [];
    for (const [mood, record] of Object.entries(moods)) {
      if (this.mood && this.mood !== mood) continue;
      const names = (record.scenes || []).filter(match);
      if (names.length) groups.push({ title: mood, mood, names, seasonal: record.seasonal, computed: computed.has(mood) });
    }
    if (!this.mood || this.mood === UNLISTED) {
      const names = Object.keys(scenes).filter((n) => !listed.has(n) && match(n));
      if (names.length) groups.push({ title: "In no mood", mood: "", names });
    }
    const total = groups.reduce((n, g) => n + g.names.length, 0);
    replace(
      this.listEl,
      total === 0 ? h("div", { class: "card muted" }, "No scene matches.") : null,
      groups.map((g) =>
        h(
          "section",
          { class: "card" },
          h(
            "h2",
            { class: "row" },
            g.title,
            g.seasonal ? h("span", { class: "chip" }, "seasonal") : null,
            g.computed ? h("span", { class: "chip" }, "computed") : null,
            h("span", { class: "muted" }, `${g.names.length}`),
          ),
          g.computed ? h("p", { class: "muted" }, "Adaptive paint computes these scenes from the sun within their bounds. They have no scene record or role map.") : null,
          h("ul", { class: "list" }, g.names.map((name) => h("li", null, g.computed ? this.computedRow(name) : this.row(name, g.mood, scenes[name], roles)))),
        ),
      ),
    );
  }

  computedRow(name) {
    const bounds = this.data.defaults?.areas?.preset_bounds?.[name];
    const bound = (v, unit) => (v ? `${v}${unit}` : "area");
    const text = bounds
      ? `bri ${bound(bounds.bri_min, "%")}–${bound(bounds.bri_max, "%")} · ${bound(bounds.k_min, " K")}–${bound(bounds.k_max, " K")}`
      : "Area bounds";
    return h(
      "button",
      { class: "list-item", type: "button", onclick: () => this.ctx.open("defaults", { key: "areas" }) },
      h("span", { class: "grow" }, name, h("span", { class: "sub" }, text)),
      h("span", { class: "chip" }, "computed"),
      h("span", { class: "muted" }, "Areas & defaults"),
    );
  }

  row(name, mood, scene, roles) {
    if (!scene) {
      return h("button", { class: "list-item", type: "button", onclick: () => this.ctx.open("editor", { scene: name, mood, create: true }) },
        h("span", { class: "name grow" }, name, h("span", { class: "sub" }, "Listed in the mood but missing from scenes. Open to create it.")),
        h("span", { class: "chip error" }, "missing"));
    }
    const ownMap = mood && roleKey(mood, name) in roles;
    return h(
      "button",
      { class: "list-item", type: "button", onclick: () => this.ctx.open("editor", { scene: name, mood }) },
      h("span", { class: "swatches" }, (scene.rgb || []).slice(0, 6).map((c) => swatch(c))),
      h("span", { class: "grow" }, name, h("span", { class: "sub" }, `bri ${scene.bri} · warm ${scene.warm}%`)),
      scene.dominant ? h("span", { class: "chip" }, "dominant") : null,
      scene.effects ? h("span", { class: "chip" }, `${Object.keys(scene.effects).length} effects`) : null,
      mood ? h("span", { class: ownMap ? "chip primary" : "chip" }, ownMap ? "role map" : "default roles") : null,
    );
  }
}

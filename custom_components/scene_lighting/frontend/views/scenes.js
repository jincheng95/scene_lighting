// Scenes: browse moods and their scenes, search, filter by source, and open
// one in the editor. A computed mood (the server lists them) has no scene
// records. Its rows show the bounds from defaults.areas.preset_bounds, where
// 0 or a missing entry leaves the area's own bound, and link to Areas & defaults.
//
// Each row shows the scene's served thumbnail: its photo or its wave art.
// Images and palettes can be hidden; the choice and each mood's collapsed
// state persist in localStorage and apply before the first paint.

import { button, sceneThumb, swatch, toggleSwitch } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { loadPref, savePref } from "../lib/prefs.js";
import { DEFAULT_SOURCE, roleKey, sceneSource } from "../lib/scene.js";

const UNLISTED = "\u0000unlisted";
const SHOW_KEY = "scenes.show";

export class ScenesView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.query = "";
    this.mood = "";
    this.source = "";
    this.visible = { images: true, palettes: true, ...loadPref(SHOW_KEY, {}) };
    this.folds = new Folds("scenes");
  }

  async show() {
    if (!this.data) replace(this.el, h("div", { class: "loading" }, "Loading catalogue…"));
    try {
      this.data = await this.ctx.catalogue();
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.images = await this.ctx.images().catch(() => null);
    this.render();
  }

  sourceTitle(value) {
    return (this.data.scene_sources || []).find((s) => s.value === value)?.title ?? value;
  }

  setVisible(part, on) {
    this.visible[part] = on;
    savePref(SHOW_KEY, this.visible);
    this.listEl.classList.toggle(`hide-${part}`, !on);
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
    const sourcePick = h(
      "select",
      { "aria-label": "Source", onchange: (ev) => ((this.source = ev.target.value), this.renderList()) },
      h("option", { value: "", selected: this.source === "" }, "All sources"),
      (this.data.scene_sources || []).map((s) => h("option", { value: s.value, selected: this.source === s.value }, s.title)),
    );
    this.listEl = h("div", {
      class: ["scene-list", this.visible.images ? "" : "hide-images", this.visible.palettes ? "" : "hide-palettes"].filter(Boolean).join(" "),
    });
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h(
          "div",
          { class: "row" },
          search,
          moodPick,
          sourcePick,
          button("New scene", () => this.ctx.open("editor", { create: true, mood: this.mood && this.mood !== UNLISTED ? this.mood : "" }), "primary"),
        ),
        h(
          "div",
          { class: "row" },
          toggleSwitch(this.visible.images, (on) => this.setVisible("images", on), "Images"),
          toggleSwitch(this.visible.palettes, (on) => this.setVisible("palettes", on), "Palettes"),
          this.folds.controls(),
        ),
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
    const match = (name) => (!q || name.toLowerCase().includes(q)) && (!this.source || (scenes[name] && sceneSource(scenes[name]) === this.source));
    const listed = new Set(Object.values(moods).flatMap((m) => m.scenes || []));
    const groups = [];
    for (const [mood, record] of Object.entries(moods)) {
      if (this.mood && this.mood !== mood) continue;
      if (this.source && computed.has(mood)) continue;
      const names = (record.scenes || []).filter(match);
      if (names.length) groups.push({ title: mood, mood, names, seasonal: record.seasonal, computed: computed.has(mood) });
    }
    if (!this.mood || this.mood === UNLISTED) {
      const names = Object.keys(scenes).filter((n) => !listed.has(n) && match(n));
      if (names.length) groups.push({ title: "In no mood", mood: "", names });
    }
    const total = groups.reduce((n, g) => n + g.names.length, 0);
    this.folds.reset();
    replace(
      this.listEl,
      total === 0 ? h("div", { class: "card muted" }, "No scene matches.") : null,
      groups.map((g) =>
        this.folds.section({
          id: g.mood || UNLISTED,
          cls: "card",
          open: Boolean(q),
          header: [
            h("span", { class: "grow" }, g.title),
            g.seasonal ? h("span", { class: "chip" }, "seasonal") : null,
            g.computed ? h("span", { class: "chip" }, "computed") : null,
            h("span", { class: "muted" }, `${g.names.length}`),
          ],
          body: [
            g.computed ? h("p", { class: "muted" }, "Adaptive paint computes these scenes from the sun within their bounds. They have no scene record or role map.") : null,
            h("ul", { class: "list" }, g.names.map((name) => h("li", null, g.computed ? this.computedRow(name) : this.row(name, g.mood, scenes[name], roles)))),
          ],
        }),
      ),
    );
  }

  thumb(name) {
    const info = this.images?.images?.[name];
    return sceneThumb(info ? this.ctx.api.imageUrl("thumb", name, info.revision) : "");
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
      this.thumb(name),
      h("span", { class: "grow" }, name, h("span", { class: "sub" }, text)),
      h("span", { class: "chip" }, "computed"),
      h("span", { class: "muted" }, "Areas & defaults"),
    );
  }

  row(name, mood, scene, roles) {
    if (!scene) {
      return h("button", { class: "list-item", type: "button", onclick: () => this.ctx.open("editor", { scene: name, mood, create: true }) },
        this.thumb(name),
        h("span", { class: "name grow" }, name, h("span", { class: "sub" }, "Listed in the mood but missing from scenes. Open to create it.")),
        h("span", { class: "chip error" }, "missing"));
    }
    const ownMap = mood && roleKey(mood, name) in roles;
    const source = sceneSource(scene);
    return h(
      "button",
      { class: "list-item", type: "button", onclick: () => this.ctx.open("editor", { scene: name, mood }) },
      this.thumb(name),
      h("span", { class: "swatches" }, (scene.rgb || []).slice(0, 6).map((c) => swatch(c))),
      h("span", { class: "grow" }, name, h("span", { class: "sub" }, `bri ${scene.bri} · warm ${scene.warm}%`)),
      h("span", { class: source !== DEFAULT_SOURCE ? "chip primary" : "chip" }, this.sourceTitle(source)),
      scene.dominant ? h("span", { class: "chip" }, "dominant") : null,
      scene.effects ? h("span", { class: "chip" }, `${Object.keys(scene.effects).length} effects`) : null,
      mood ? h("span", { class: ownMap ? "chip primary" : "chip" }, ownMap ? "role map" : "default roles") : null,
    );
  }
}

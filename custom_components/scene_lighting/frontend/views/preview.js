// Preview: what the resolvers and the adaptive planner give for a mood and
// scene over an area's lights. The backend calls no light service.

import { button, linkChip, swatch } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { areaIcon, lightIcon, moodIcon } from "../lib/icons.js";
import { ROLES } from "../lib/scene.js";

const KIND_TEXT = { wled_master: "WLED master", wled_segment: "WLED segment", rgb: "colour", brightness_only: "brightness only" };

export class PreviewView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.mood = "";
    this.scene = "";
    this.area = "";
  }

  async show(params = {}) {
    try {
      [this.catalogue, this.lights] = await Promise.all([this.ctx.catalogue(), this.ctx.lights()]);
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    const moods = Object.keys(this.catalogue.moods);
    if (params.mood !== undefined) this.mood = params.mood;
    if (params.scene !== undefined) this.scene = params.scene;
    if (!this.mood) this.mood = moods[0] || "";
    this.render();
    if (params.scene) this.run();
  }

  scenesFor(mood) {
    return this.catalogue.moods[mood]?.scenes || Object.keys(this.catalogue.scenes);
  }

  render() {
    const moods = Object.keys(this.catalogue.moods);
    if (this.mood && !moods.includes(this.mood)) moods.unshift(this.mood);
    const scenes = [...this.scenesFor(this.mood)];
    if (this.scene && !scenes.includes(this.scene)) scenes.unshift(this.scene);
    if (!this.scene) this.scene = scenes[0] || "";
    this.resultEl = h("div");
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, "Preview"),
        h(
          "p",
          { class: "muted" },
          "Reads the saved catalogue and the current states and labels, and calls no light service. The pool is the area's lights in the registry, less groups and manual-only lights. Resume, Glow and the Sleep night-light case are not modelled.",
        ),
        h(
          "div",
          { class: "row" },
          moodIcon(this.mood, this.catalogue.moods[this.mood]),
          h("select", { "aria-label": "Mood", onchange: (ev) => ((this.mood = ev.target.value), (this.scene = ""), this.render()) }, moods.map((m) => h("option", { value: m, selected: m === this.mood }, m))),
          h("select", { "aria-label": "Scene", onchange: (ev) => (this.scene = ev.target.value) }, scenes.map((s) => h("option", { value: s, selected: s === this.scene }, s))),
          h(
            "select",
            { "aria-label": "Area", onchange: (ev) => (this.area = ev.target.value) },
            h("option", { value: "", selected: !this.area }, "No area (resolvers only)"),
            this.lights.areas.map((a) => h("option", { value: a.area_id, selected: a.area_id === this.area }, a.name)),
          ),
          button("Run preview", () => this.run(), "primary"),
        ),
      ),
      this.resultEl,
    );
  }

  async run() {
    replace(this.resultEl, h("div", { class: "loading" }, "Resolving…"));
    const payload = { mood: this.mood, scene: this.scene };
    if (this.area) payload.area = this.area;
    try {
      this.result = await this.ctx.api.preview(payload);
    } catch (err) {
      replace(this.resultEl, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.renderResult();
  }

  renderResult() {
    const r = this.result;
    const p = r.scene_preset;
    const area = this.lights.areas.find((a) => a.area_id === r.area);
    replace(
      this.resultEl,
      area ? h("p", { class: "row" }, linkChip([areaIcon(area, this.ctx.hass()), area.name], () => this.ctx.open("areas", { area: area.area_id }))) : null,
      r.found ? null : h("div", { class: "banner warning" }, `${r.scene} is not in the catalogue. The resolvers answer with an empty preset, as the scripts do.`),
      h(
        "div",
        { class: "card" },
        h("h2", null, "Scene preset"),
        h(
          "div",
          { class: "row" },
          h("span", { class: "swatches" }, p.rgb.map((c) => swatch(c, true))),
          p.dominant.length === 3 ? h("span", { class: "row" }, "dominant", swatch(p.dominant, true)) : null,
        ),
        kv([
          ["Preset id", p.preset_id || "none"],
          ["Brightness", `${p.preset_bri} / 255`],
          ["Warm", `${p.warm}%`],
          ["Native effects", Object.entries(p.effects).map(([e, fx]) => `${e}: ${fx}`).join(", ") || "none"],
        ]),
      ),
      this.rolesCard(r),
      r.adaptive ? this.adaptiveCard(r.adaptive) : null,
      r.scene_paint ? this.sceneCard(r.scene_paint) : null,
      this.lightsCard(r),
    );
  }

  rolesCard(r) {
    const preset = r.wled_preset;
    return h(
      "div",
      { class: "card" },
      h("h2", null, "WLED"),
      kv([
        ["Role map key", h("code", null, r.wled_role_key)],
        ["Source", r.wled_roles_source === "scene" ? "the scene's own map" : "defaults.wled_roles"],
        ["Device preset", preset ? `${preset.mode}${preset.name ? `: ${preset.name}` : ""}${preset.select ? ` (${preset.select})` : ""}` : "pick an area"],
      ]),
      h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          null,
          h("thead", null, h("tr", null, ["Role", "Effect", "Palette", "Brightness", "Speed", "Intensity", "Colour"].map((t) => h("th", null, t)))),
          h(
            "tbody",
            null,
            ROLES.filter((role) => r.wled_roles[role]).map((role) => {
              const c = r.wled_roles[role];
              return h(
                "tr",
                null,
                h("td", null, role),
                h("td", null, c.effect),
                h("td", null, c.palette),
                h("td", null, String(c.brightness)),
                h("td", null, c.speed ?? "–"),
                h("td", null, c.intensity ?? "–"),
                h("td", null, c.color ? h("span", { class: "row" }, swatch(c.color.slice(0, 3)), `W ${c.color[3]}`) : "–"),
              );
            }),
          ),
        ),
      ),
    );
  }

  adaptiveCard(a) {
    if (a.error) return h("div", { class: "card" }, h("h2", null, "Adaptive"), errorBox(a.error));
    const b = a.bounds;
    return h(
      "div",
      { class: "card" },
      h("h2", null, "Adaptive"),
      kv([
        ["Sun position", String(a.sun_position)],
        ["Bounds", `${b.bri_min}–${b.bri_max}% · ${b.k_min}–${b.k_max} K`],
        ["Scene overrides", Object.values(a.overrides).some(Boolean) ? JSON.stringify(a.overrides) : "none"],
        ["Target", `${a.target_bri}% at ${a.target_k} K`],
      ]),
      h("h3", null, `Planned calls (${a.calls.length})`),
      h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          null,
          h("thead", null, h("tr", null, h("th", null, "Lights"), h("th", null, "Data"))),
          h("tbody", null, a.calls.map((c) => h("tr", null, h("td", null, h("div", { class: "row" }, c.entity_ids.map((id) => this.lightChip(id)))), h("td", null, h("code", null, paintText(c.data)))))),
        ),
      ),
    );
  }

  lightChip(id) {
    const light = this.lights.lights.find((l) => l.entity_id === id) || { entity_id: id, name: id };
    return linkChip([lightIcon(light, this.ctx.hass()), light.name], () => this.ctx.open("lights", { entity_id: id }), { title: id });
  }

  sceneCard(s) {
    return h(
      "div",
      { class: "card" },
      h("h2", null, "Scene paint"),
      kv([
        ["Colour light brightness", `${s.sp_brightness} / 255`],
        ["Warm level", `${s.warm}%`],
        ["Brightness-only lights lit", String(s.warm_on)],
      ]),
    );
  }

  lightsCard(r) {
    if (!r.lights.length) return h("div", { class: "card muted" }, r.area ? "No paintable light in this area." : "Pick an area to see per-light results.");
    return h(
      "div",
      { class: "card" },
      h("h2", null, `Lights (${r.lights.length})`),
      h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          null,
          h("thead", null, h("tr", null, ["Light", "Kind", "Paint", "Labels"].map((t) => h("th", null, t)))),
          h(
            "tbody",
            null,
            r.lights.map((l) =>
              h(
                "tr",
                null,
                h("td", null, this.lightChip(l.entity_id), h("div", { class: "muted" }, l.entity_id)),
                h("td", null, KIND_TEXT[l.kind] || l.kind, l.roles.length ? h("div", { class: "muted" }, l.roles.join(", ")) : null),
                h(
                  "td",
                  null,
                  l.paint ? h("code", null, paintText(l.paint)) : h("span", { class: "muted" }, "not painted here"),
                  l.role_config ? Object.entries(l.role_config).map(([role, c]) => h("div", { class: "muted" }, `${role}: ${c.effect} · ${c.palette}`)) : null,
                ),
                h(
                  "td",
                  null,
                  h("div", { class: "row" }, l.flags.map((f) => h("span", { class: "chip" }, f))),
                  l.invalid.map((i) => h("div", { class: "chip warning" }, `${i.labels.join(", ")} ignored`)),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

function kv(rows) {
  return h("table", null, h("tbody", null, rows.map(([k, v]) => h("tr", null, h("th", null, k), h("td", null, v)))));
}

function paintText(data) {
  return Object.entries(data)
    .map(([k, v]) => `${k}=${Array.isArray(v) ? `[${v.join(", ")}]` : v}`)
    .join("  ");
}

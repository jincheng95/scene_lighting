// Areas: by floor, each lighting area's live state, its picks and overrides,
// its light groups and the state the integration holds for it. An area with
// lights but no scenes shows its light groups alone.
//
// State comes from `areas/state`. A mood and scene pick goes through
// `areas/pick`, which runs `set_area_mood_scene` as a user pick. Overrides,
// bounds and the threshold go through `areas/set`, which writes through the
// state layer. An area's record opens in the dialog.

import { button, goLink, iconButton, linkChip, toggleSwitch } from "../lib/controls.js";
import {
  BOUNDS,
  boundValue,
  lightText,
  minutesLeft,
  remainingText,
  sceneOptions,
  slotsOf,
  stateLabel,
} from "../lib/areas.js";
import { errorBox, field, h, replace, select } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { areaIcon, floorIcon, icon, moodIcon } from "../lib/icons.js";
import { byFloor, lightingKey } from "../lib/places.js";
import { loadPref, savePref } from "../lib/prefs.js";
import { LightGroups } from "./light-groups.js";
import { stateFold } from "./state-table.js";

const KEEPS = [
  ["keep_on", "Keep on", "mdi:lightbulb-on"],
  ["keep_off", "Keep off", "mdi:lightbulb-off"],
];

const RELOAD_WAIT = 2000;
const PLAIN_KEY = "areas.plain";

export class AreasView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.folds = new Folds("areas");
    this.groups = new LightGroups(ctx);
    this.showPlain = loadPref(PLAIN_KEY, true);
  }

  isDirty() {
    return this.groups.isDirty();
  }

  discard() {
    this.groups.discard();
  }

  // `area` opens one area's card: a lighting area's key or a Home Assistant area id.

  async show({ area = "" } = {}) {
    if (!this.state) replace(this.el, h("div", { class: "loading" }, "Loading areas…"));
    const load = () => Promise.all([this.ctx.catalogue(), this.ctx.api.areasState(), this.groups.load()]);
    try {

      // An area edit reloads the integration, which answers again a moment later.

      [this.catalogue, this.state] = await load().catch(() => new Promise((resolve) => setTimeout(resolve, RELOAD_WAIT)).then(load));
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    const target = area && (area in (this.catalogue.areas || {}) ? area : lightingKey(area, this.catalogue.areas) || area);
    if (target) this.folds.reveal(target);
    if (target && !(target in (this.catalogue.areas || {}))) this.setPlain(true);
    this.render();
    if (target) this.cards[target]?.scrollIntoView({ block: "start" });
  }

  setPlain(on) {
    this.showPlain = on;
    savePref(PLAIN_KEY, on);
  }

  async run(action, done) {
    try {
      await action();
      if (done) this.ctx.toast(done);
    } catch (err) {
      this.ctx.toast(this.ctx.errorText(err));
    }
    await this.show();
  }

  haArea(zone) {
    return this.groups.lights.areas.find((a) => a.area_id === zone) || { area_id: zone, name: zone, icon: null };
  }

  zoneName(zone) {
    return this.haArea(zone).name;
  }

  zoneIcon(zone) {
    return areaIcon(this.haArea(zone), this.ctx.hass());
  }

  render() {
    const lighting = this.catalogue.areas || {};
    const differs = Object.keys(this.state.mirror_diff || {}).length;
    const zones = new Set(Object.values(lighting).flatMap((record) => record.ha_areas));
    const extras = this.groups.used().filter((id) => !zones.has(id));
    const { areas, floors = [] } = this.groups.lights;
    this.folds.reset();
    this.cards = {};
    const floorTitle = ({ floor }) => (floor.floor_id ? [floorIcon(floor), floor.name] : [icon("mdi:home-outline"), "On no floor"]);
    const sections = byFloor(lighting, areas, floors, this.showPlain ? extras : []);
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        differs ? h("div", { class: "banner warning" }, `${differs} value(s) differ from their house helper. The next helper change brings them back in step.`) : null,
        h(
          "div",
          { class: "row" },
          button("Add area", () => this.ctx.open("area", { create: true }), "primary"),
          button("Refresh", () => this.show()),
          extras.length ? toggleSwitch(this.showPlain, (on) => (this.setPlain(on), this.render()), `Areas with no scenes (${extras.length})`) : null,
          this.folds.controls(),
        ),
        h("p", { class: "muted" }, "Seasons, mood icons and abstract art are under Settings, House."),
      ),
      sections.length ? null : h("div", { class: "card muted" }, "No lighting area is declared yet."),
      sections.map((g) => [
        sections.length > 1 || g.floor.floor_id ? h("h2", { class: "floor-title" }, floorTitle(g)) : null,
        g.keys.map((key) => (this.cards[key] = this.areaCard(key))),
        g.areas.map((area) => (this.cards[area.area_id] = this.plainCard(area))),
      ]),
      this.groups.hasSpread()
        ? this.folds.section({
            id: "\u0000spread",
            cls: "card",
            byDefault: true,
            header: [icon("mdi:lightbulb-group"), h("span", { class: "grow" }, "Groups across areas")],
            body: this.groups.block(""),
          })
        : null,
    );
  }

  // An area with lights and no scenes.

  plainCard(area) {
    return this.folds.section({
      id: area.area_id,
      cls: "card",
      byDefault: true,
      header: [this.zoneIcon(area.area_id), h("span", { class: "grow" }, area.name, h("span", { class: "sub" }, "No scenes in this area"))],
      body: this.groups.block(area.area_id),
    });
  }

  areaCard(key) {
    const record = this.catalogue.areas[key];
    const live = this.state.areas[key];
    if (!live) return null;
    const zones = record.ha_areas;
    const mood = live.mood;
    const scenes = sceneOptions(this.catalogue.moods, mood, record.sleep);
    const pick = (nextMood, nextScene) =>
      this.run(() => this.ctx.api.pickScene(key, nextMood, nextScene), `${record.name} now shows ${nextMood} / ${nextScene}`);
    const many = zones.length > 1;
    return this.folds.section({
      id: key,
      cls: "card",
      byDefault: true,
      header: [
        this.zoneIcon(zones[0]),
        h("span", { class: "grow" }, record.name, h("span", { class: "sub" }, `${live.mood} / ${live.scene}`)),
        zones.map((zone) => h("span", { class: `chip ${live.zones[zone]?.state === "on" ? "primary" : ""}`.trim() }, many ? `${this.zoneName(zone)} ${stateLabel(live.zones[zone]).toLowerCase()}` : stateLabel(live.zones[zone]))),
      ],
      body: [
        h(
          "div",
          { class: "row top" },
          h("div", { class: "mood-field" }, moodIcon(mood, this.catalogue.moods[mood])),
          field("Mood", select(live.mood_options.length ? live.mood_options : [mood], mood, (m) => pick(m, sceneOptions(this.catalogue.moods, m, record.sleep)[0] || "")), "Picking a mood takes its first scene."),
          h(
            "div",
            { class: "field" },
            h("span", { class: "field-label" }, "Scene"),
            h(
              "div",
              { class: "with-link" },
              select(scenes.includes(live.scene) ? scenes : [live.scene, ...scenes], live.scene, (s) => pick(mood, s), { "aria-label": "Scene" }),
              goLink(`Open ${live.scene} in Scenes`, () => this.ctx.open("scenes", { scene: live.scene, mood })),
            ),
            h("span", { class: "help" }, "A pick clears Keep off, and Keep on for Sleep."),
          ),
          field(
            "Light threshold",
            h("input", {
              type: "number",
              min: 0,
              max: 10000,
              step: 1,
              value: live.lux_threshold,
              onchange: (ev) => this.run(() => this.ctx.api.setAreaSlot(key, "lux_threshold", "", "", Number(ev.target.value))),
            }),
            "Below this illuminance the area counts as dark.",
          ),
        ),
        zones.map((zone) => this.zoneBlock(key, zone, live, many)),
        stateFold(this.folds, key, slotsOf(this.state.slots, key), {
          diff: this.state.mirror_diff,
          zoneName: (zone) => (many ? this.zoneName(zone) : ""),
          open: (id) => this.ctx.entity(id),
        }),
        h("div", { class: "row" }, iconButton("mdi:pencil", "Edit area", () => this.ctx.open("area", { key })), linkChip([icon("mdi:history"), "Decisions"], () => this.ctx.open("decisions", { area: key }))),
      ],
    });
  }

  zoneBlock(key, zone, live, many) {
    const shown = live.zones[zone];
    return h(
      "div",
      { class: "zone" },
      many ? h("h4", { class: "row" }, this.zoneIcon(zone), this.zoneName(zone)) : null,
      h("p", { class: "muted row" }, icon(shown.presence ? "mdi:account" : "mdi:account-off"), `${shown.presence ? "Occupied" : "Empty"}. ${lightText(shown, live.lux_threshold)}.`),
      h(
        "div",
        { class: "row" },
        KEEPS.map(([kind, label, glyph]) => {
          const left = remainingText(minutesLeft(shown.keeps?.[kind], shown[kind], this.state.keep_expiry_minutes));
          return h(
            "span",
            { class: "row" },
            icon(glyph),
            toggleSwitch(shown[kind], (on) => this.run(() => this.ctx.api.setAreaSlot(key, kind, zone, "", on)), label),
            left ? h("span", { class: "muted" }, left) : null,
          );
        }),
      ),
      this.folds.section({
        id: `${key}/${zone}/limits`,
        tag: "h5",
        cls: "advanced",
        byDefault: true,
        header: h("span", { class: "grow" }, "Adaptive limits"),
        body: [
          h(
            "div",
            { class: "row bounds" },
            BOUNDS.map(([name, label, max, step]) =>
              field(
                label,
                h("input", {
                  type: "number",
                  min: 0,
                  max,
                  step,
                  value: boundValue(shown.bounds?.[name]),
                  onchange: (ev) => this.run(() => this.ctx.api.setAreaSlot(key, "bound", zone, name, Number(ev.target.value))),
                }),
              ),
            ),
          ),
          h("p", { class: "help" }, "0 uses the house-wide limit."),
        ],
      }),
      this.folds.section({
        id: `${key}/${zone}/groups`,
        tag: "h5",
        cls: "advanced",
        header: h("span", { class: "grow" }, "Light groups"),
        body: this.groups.block(zone),
      }),
    );
  }
}

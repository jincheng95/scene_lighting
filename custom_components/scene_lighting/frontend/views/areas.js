// Areas: each lighting area's live state, its picks and overrides, the state
// the integration holds for it, and the house-wide seasons.
//
// State comes from `areas/state`. A mood and scene pick goes through
// `areas/pick`, which runs `set_area_mood_scene` as a user pick. Overrides,
// bounds and the threshold go through `areas/set`, a season through
// `areas/season`; both write through the state layer. An area's record opens
// in the dialog.

import { button, toggleSwitch } from "../lib/controls.js";
import {
  BOUNDS,
  agoText,
  boundValue,
  inWindow,
  lightText,
  minutesLeft,
  remainingText,
  sceneOptions,
  slotLabel,
  slotValue,
  slotsOf,
  stateLabel,
  windowProblem,
  withWindow,
} from "../lib/areas.js";
import { errorBox, field, h, replace, select } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";

const KEEPS = [
  ["keep_on", "Keep on"],
  ["keep_off", "Keep off"],
];

const RELOAD_WAIT = 2000;

const BACKEND_TEXT = {
  helpers: "The house helpers hold the state. The integration publishes no entities.",
  mirror: "The integration holds the state and keeps the house helpers in step.",
  entities: "The integration holds the state. The house helpers are not read or written.",
};

export class AreasView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.folds = new Folds("areas");
  }

  async show() {
    if (!this.state) replace(this.el, h("div", { class: "loading" }, "Loading areas…"));
    const load = () => Promise.all([this.ctx.catalogue(), this.ctx.api.areasState()]);
    try {

      // An area edit reloads the integration, which answers again a moment later.

      [this.catalogue, this.state] = await load().catch(() => new Promise((resolve) => setTimeout(resolve, RELOAD_WAIT)).then(load));
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    this.render();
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

  zoneName(zone) {
    return this.ctx.hass()?.areas?.[zone]?.name || zone;
  }

  render() {
    const keys = Object.keys(this.catalogue.areas || {});
    const differs = Object.keys(this.state.mirror_diff || {}).length;
    this.folds.reset();
    const cards = keys.map((key) => this.areaCard(key));
    const house = this.houseCard();
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("div", { class: "row" }, h("span", { class: "grow" }, BACKEND_TEXT[this.state.backend] || ""), h("span", { class: "chip" }, this.state.backend)),
        differs ? h("div", { class: "banner warning" }, `${differs} value(s) differ from their house helper. The next helper change brings them back in step.`) : null,
        h("div", { class: "row" }, button("Add area", () => this.ctx.open("area", { create: true }), "primary"), button("Refresh", () => this.show()), this.folds.controls()),
      ),
      keys.length ? cards : h("div", { class: "card muted" }, "No lighting area is declared yet."),
      house,
    );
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
        h("span", { class: "grow" }, record.name, h("span", { class: "sub" }, `${live.mood} / ${live.scene}`)),
        zones.map((zone) => h("span", { class: `chip ${live.zones[zone]?.state === "on" ? "primary" : ""}`.trim() }, many ? `${this.zoneName(zone)} ${stateLabel(live.zones[zone]).toLowerCase()}` : stateLabel(live.zones[zone]))),
      ],
      body: [
        h(
          "div",
          { class: "row top" },
          field("Mood", select(live.mood_options.length ? live.mood_options : [mood], mood, (m) => pick(m, sceneOptions(this.catalogue.moods, m, record.sleep)[0] || "")), "Picking a mood takes its first scene."),
          field("Scene", select(scenes.includes(live.scene) ? scenes : [live.scene, ...scenes], live.scene, (s) => pick(mood, s)), "A pick clears Keep off, and Keep on for Sleep."),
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
        this.stateFold(key, slotsOf(this.state.slots, key), many),
        h("div", { class: "row" }, button("Edit area", () => this.ctx.open("area", { key }), "small")),
      ],
    });
  }

  zoneBlock(key, zone, live, many) {
    const shown = live.zones[zone];
    return h(
      "div",
      { class: "zone" },
      many ? h("h4", null, this.zoneName(zone)) : null,
      h("p", { class: "muted" }, `${shown.presence ? "Occupied" : "Empty"}. ${lightText(shown, live.lux_threshold)}.`),
      h(
        "div",
        { class: "row" },
        KEEPS.map(([kind, label]) => {
          const left = remainingText(minutesLeft(shown.keeps?.[kind], shown[kind], this.state.keep_expiry_minutes));
          return h(
            "span",
            { class: "row" },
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
    );
  }

  // Every value the state layer holds for an area, with who wrote it last and the ids that name it.

  stateFold(id, slots, many) {
    if (!slots.length) return null;
    const diff = this.state.mirror_diff || {};
    return this.folds.section({
      id: `${id}/state`,
      tag: "h5",
      cls: "advanced",
      byDefault: true,
      header: [h("span", { class: "grow" }, "Held state"), h("span", { class: "muted" }, `${slots.length}`)],
      body: h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          { class: "state-table" },
          h("thead", null, h("tr", null, ["State", "Value", "Changed", "By", "Entity", "House helper"].map((t) => h("th", null, t)))),
          h(
            "tbody",
            null,
            slots.map((slot) =>
              h(
                "tr",
                null,
                h("td", null, slotLabel(slot, many && slot.zone ? this.zoneName(slot.zone) : "")),
                h("td", null, slotValue(slot), slot.key in diff ? h("span", { class: "chip warning" }, `helper: ${diff[slot.key].legacy}`) : null),
                h("td", { title: slot.changed || "" }, agoText(slot.changed)),
                h("td", null, slot.source || ""),
                h("td", null, slot.entity_id ? h("code", null, slot.entity_id) : h("span", { class: "muted" }, "internal")),
                h("td", null, slot.legacy ? h("code", null, slot.legacy) : ""),
              ),
            ),
          ),
        ),
      ),
    });
  }

  // Seasons and the state that belongs to no area.

  houseCard() {
    const moods = Object.entries(this.catalogue.moods || {}).filter(([, record]) => record.seasonal);
    const slots = slotsOf(this.state.slots, "");
    const season = Object.fromEntries(slots.filter((s) => s.kind === "season").map((s) => [s.name, s]));
    const today = new Date();
    return this.folds.section({
      id: "\u0000house",
      cls: "card",
      header: h("span", { class: "grow" }, "House"),
      body: [
        h("h3", null, "Seasons"),
        h("p", { class: "muted" }, "A seasonal mood is offered while its switch is on. Under Entities its dates set the switch, and a flip by hand holds until the dates next turn. Under Helpers and Mirror the season automation sets it."),
        moods.length
          ? moods.map(([name, record]) => {
              const start = h("input", { type: "text", class: "date", value: record.window?.start || "", placeholder: "MM-DD", "aria-label": `${name} start` });
              const end = h("input", { type: "text", class: "date", value: record.window?.end || "", placeholder: "MM-DD", "aria-label": `${name} end` });
              const save = () => {
                const problem = windowProblem(start.value.trim(), end.value.trim());
                if (problem) return this.ctx.toast(problem);
                return this.run(async () => {
                  await this.ctx.api.setRecord("moods", name, withWindow(record, start.value.trim(), end.value.trim()));
                  this.ctx.invalidate();
                }, `${name} season saved`);
              };
              return h(
                "div",
                { class: "row" },
                toggleSwitch(season[name]?.value === "on", (on) => this.run(() => this.ctx.api.setSeason(name, on), `${name} is ${on ? "offered" : "withdrawn"}`), name),
                h("span", { class: "grow" }),
                start,
                h("span", null, "to"),
                end,
                h("span", { class: "chip" }, inWindow(record.window, today) ? "Inside its dates" : "Outside its dates"),
                button("Save dates", save, "small"),
              );
            })
          : h("p", { class: "muted" }, "No mood is marked seasonal."),
        this.stateFold("\u0000house", slots, false),
      ],
    });
  }
}

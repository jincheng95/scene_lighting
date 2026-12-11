// Areas: each lighting area's live state, its picks and overrides, and the season windows.
//
// State comes from `areas/state`. A mood and scene pick goes through
// `areas/pick`, which runs `set_area_mood_scene` as a user pick. Overrides, bounds and the threshold
// go through `areas/set`, which writes through the state layer. Field help
// comes from `areas_help` and the `state` record's help.

import { button, toggleSwitch } from "../lib/controls.js";
import { BOUNDS, boundValue, inWindow, lightText, minutesLeft, remainingText, sceneOptions, stateLabel, windowProblem, withWindow } from "../lib/areas.js";
import { errorBox, field, h, replace, select } from "../lib/dom.js";

const KEEPS = [
  ["keep_on", "Keep on"],
  ["keep_off", "Keep off"],
];

export class AreasView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
  }

  async show() {
    if (!this.state) replace(this.el, h("div", { class: "loading" }, "Loading areas…"));
    try {
      [this.catalogue, this.state] = await Promise.all([this.ctx.catalogue(), this.ctx.api.areasState()]);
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

  render() {
    const help = this.catalogue.areas_help || { sections: [] };
    const keys = Object.keys(this.catalogue.areas || {});
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, help.title || "Lighting areas"),
        h("p", { class: "muted" }, help.summary || ""),
        h("p", null, `State lives in the ${this.state.backend} backend. Change it under Defaults, Area state.`),
        Object.keys(this.state.mirror_diff || {}).length
          ? h("div", { class: "banner warning" }, `${Object.keys(this.state.mirror_diff).length} value(s) differ from their legacy helper. The next helper change brings them back in step.`)
          : null,
        button("Refresh", () => this.show()),
      ),
      keys.length ? keys.map((key) => this.areaCard(key)) : h("div", { class: "card muted" }, "No lighting area is declared. Add one to the areas section of the catalogue."),
      this.seasonCard(),
    );
  }

  areaCard(key) {
    const record = this.catalogue.areas[key];
    const live = this.state.areas[key];
    const zones = record.ha_areas;
    const mood = live.mood;
    const scenes = sceneOptions(this.catalogue.moods, mood, record.sleep);
    const pick = (nextMood, nextScene) =>
      this.run(() => this.ctx.api.pickScene(key, nextMood, nextScene), `${record.name} now shows ${nextMood} / ${nextScene}`);
    return h(
      "div",
      { class: "card" },
      h("h3", null, record.name, " ", h("span", { class: "chip" }, key)),
      h("p", { class: "muted" }, `HA areas: ${zones.join(", ")}`),
      h(
        "div",
        { class: "row" },
        field("Mood", select(live.mood_options.length ? live.mood_options : [mood], mood, (m) => pick(m, sceneOptions(this.catalogue.moods, m, record.sleep)[0] || "")), "Picking a mood takes its first scene."),
        field("Scene", select(scenes.includes(live.scene) ? scenes : [live.scene, ...scenes], live.scene, (s) => pick(mood, s)), "A pick here clears Keep off, and Keep on for Sleep."),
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
      live.pre_sleep && !["unknown", ""].includes(live.pre_sleep) ? h("p", { class: "muted" }, `Before Sleep: ${live.pre_sleep}`) : null,
      zones.map((zone) => this.zoneBlock(key, record, zone, live)),
    );
  }

  zoneBlock(key, record, zone, live) {
    const shown = live.zones[zone];
    return h(
      "div",
      { class: "zone" },
      h("h4", null, zone, " ", h("span", { class: "chip" }, stateLabel(shown))),
      h("p", { class: "muted" }, `Tracker ${shown.tracker}. ${shown.presence ? "Occupied" : "Empty"}. ${lightText(shown, live.lux_threshold)}.`),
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
      h(
        "div",
        { class: "row" },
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
      h("p", { class: "help" }, "Adaptive limits for this zone. 0 uses the house-wide limit."),
    );
  }

  seasonCard() {
    const moods = Object.entries(this.catalogue.moods || {}).filter(([, record]) => record.seasonal);
    const today = new Date();
    return h(
      "div",
      { class: "card" },
      h("h3", null, "Seasons"),
      h("p", { class: "muted" }, "A seasonal mood is offered between these dates each year. Under Entities the integration follows them; under Helpers and Mirror the season automation still decides."),
      moods.length
        ? moods.map(([name, record]) => {
            const start = h("input", { type: "text", value: record.window?.start || "", placeholder: "MM-DD", "aria-label": `${name} start` });
            const end = h("input", { type: "text", value: record.window?.end || "", placeholder: "MM-DD", "aria-label": `${name} end` });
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
              h("strong", null, name),
              start,
              h("span", null, "to"),
              end,
              h("span", { class: "chip" }, inWindow(record.window, today) ? "In season" : "Out of season"),
              button("Save", save),
            );
          })
        : h("p", { class: "muted" }, "No mood is marked seasonal."),
    );
  }
}

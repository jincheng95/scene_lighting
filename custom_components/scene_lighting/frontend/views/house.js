// House: what belongs to no single area. The seasons with their dates, an icon
// per mood, and the state the integration holds for the whole house.

import { dayText, inWindow, slotsOf, windowProblem, withWindow } from "../lib/areas.js";
import { button, monthDay, toggleSwitch } from "../lib/controls.js";
import { errorBox, h, replace } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { icon, moodIcon, moodIconName } from "../lib/icons.js";
import { stateFold } from "./state-table.js";

const BACKEND_TEXT = {
  helpers: "The house helpers hold the state. The integration publishes no entities.",
  mirror: "The integration holds the state and keeps the house helpers in step.",
  entities: "The integration holds the state. The house helpers are not read or written.",
};

const SEASON_TEXT = {
  entities: "The dates offer and withdraw the mood. The switch does it by hand, and holds until the dates next turn.",
};
const SEASON_OTHER = "The season automation offers and withdraws the mood. The dates here do not switch it.";

export class HouseView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.folds = new Folds("house");
    this.dates = {};
  }

  isDirty() {
    return Object.keys(this.dates).length > 0;
  }

  discard() {
    this.dates = {};
  }

  async show() {
    if (!this.state) replace(this.el, h("div", { class: "loading" }, "Loading…"));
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
      this.ctx.toast(done);
    } catch (err) {
      this.ctx.toast(this.ctx.errorText(err));
    }
    await this.show();
  }

  saveMood(name, record, done) {
    return this.run(async () => {
      await this.ctx.api.setRecord("moods", name, record);
      this.ctx.invalidate();
    }, done);
  }

  render() {
    const moods = Object.entries(this.catalogue.moods || {});
    const seasonal = moods.filter(([, record]) => record.seasonal);
    const slots = slotsOf(this.state.slots, "");
    const seasons = Object.fromEntries(slots.filter((s) => s.kind === "season").map((s) => [s.name, s.value === "on"]));
    this.folds.reset();
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, "Seasons"),
        h("p", { class: "muted" }, SEASON_TEXT[this.state.backend] || SEASON_OTHER),
        seasonal.length ? seasonal.map(([name, record]) => this.season(name, record, seasons[name])) : h("p", { class: "muted" }, "No mood is marked seasonal."),
      ),
      h(
        "div",
        { class: "card" },
        h("h2", null, "Mood icons"),
        h("p", { class: "muted" }, "The panel shows these beside each mood. An empty field uses the built-in icon."),
        moods.map(([name, record]) => this.moodRow(name, record)),
      ),
      h(
        "div",
        { class: "card" },
        h("h2", null, "State"),
        h("p", null, BACKEND_TEXT[this.state.backend] || ""),
        stateFold(this.folds, "house", slots, { diff: this.state.mirror_diff, open: (id) => this.ctx.entity(id) }),
      ),
    );
  }

  season(name, record, on) {
    const edit = this.dates[name] || { start: record.window?.start || "", end: record.window?.end || "" };
    const save = button("Save dates", () => {
      const problem = windowProblem(edit.start, edit.end);
      if (problem) return this.ctx.toast(problem);
      return this.run(async () => {
        await this.ctx.api.setRecord("moods", name, withWindow(record, edit.start, edit.end));
        this.ctx.invalidate();
        delete this.dates[name];
      }, `${name} season saved`);
    }, "small primary", { disabled: !this.dates[name] });
    const change = (side) => (value) => {
      edit[side] = value;
      this.dates[name] = edit;
      save.disabled = false;
    };
    const span = record.window ? `${dayText(record.window.start)} to ${dayText(record.window.end)}, every year` : "No dates";
    return h(
      "div",
      { class: "mood-row" },
      moodIcon(name, record),
      h("span", { class: "name" }, name, h("span", { class: "help" }, `${span}. ${inWindow(record.window, new Date()) ? "In season today." : "Out of season today."}`)),
      toggleSwitch(on, (next) => this.run(() => this.ctx.api.setSeason(name, next), `${name} is ${next ? "offered" : "withdrawn"}`), "Offered"),
      h("span", { class: "row" }, "From", monthDay(edit.start, change("start"), `${name} first`)),
      h("span", { class: "row" }, "to", monthDay(edit.end, change("end"), `${name} last`)),
      save,
    );
  }

  moodRow(name, record) {
    const save = (value) => {
      const next = { ...record };
      if (value) next.icon = value;
      else delete next.icon;
      if ((record.icon || "") !== (value || "")) this.saveMood(name, next, `${name} icon saved`);
    };
    let pick;
    if (customElements.get("ha-icon-picker")) {
      pick = h("ha-icon-picker", { "aria-label": `${name} icon` });
      pick.hass = this.ctx.hass();
      pick.value = record.icon || "";
      pick.placeholder = moodIconName(name);
      pick.addEventListener("value-changed", (ev) => (ev.stopPropagation(), save(ev.detail.value)));
    } else {
      pick = h("input", { type: "text", value: record.icon || "", placeholder: moodIconName(name), "aria-label": `${name} icon`, onchange: (ev) => save(ev.target.value.trim()) });
    }
    return h("div", { class: "mood-row" }, icon(moodIconName(name, record)), h("span", { class: "name" }, name), pick);
  }
}

// Seasons: when each seasonal mood is on offer, by its dates or by hand.

import { dayText, inWindow, slotsOf, windowProblem, withWindow } from "../lib/areas.js";
import { button, monthDay, toggleSwitch } from "../lib/controls.js";
import { h, replace } from "../lib/dom.js";
import { moodIcon } from "../lib/icons.js";
import { MoodRecordsView } from "./mood-records.js";

const SEASON_TEXT = {
  entities: "The dates offer and withdraw the mood. The switch does it by hand, and holds until the dates next turn.",
};
const SEASON_OTHER = "The season automation offers and withdraws the mood. The dates here do not switch it.";

export class SeasonsView extends MoodRecordsView {
  constructor(ctx) {
    super(ctx);
    this.dates = {};
  }

  isDirty() {
    return Object.keys(this.dates).length > 0;
  }

  discard() {
    this.dates = {};
  }

  async load() {
    this.state = await this.ctx.api.areasState();
  }

  render() {
    const seasonal = this.moods.filter(([, record]) => record.seasonal);
    const on = Object.fromEntries(slotsOf(this.state.slots, "").filter((s) => s.kind === "season").map((s) => [s.name, s.value === "on"]));
    replace(
      this.el,
      h(
        "div",
        { class: "card" },
        h("h2", null, "Seasons"),
        h("p", { class: "muted" }, SEASON_TEXT[this.state.backend] || SEASON_OTHER),
        seasonal.length ? seasonal.map(([name, record]) => this.season(name, record, on[name])) : h("p", { class: "muted" }, "No mood is marked seasonal."),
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
}

// Playlists: named mixes of moods and scenes for the randomizer. A list on
// one side; on the other the picked playlist, with a preview of what it plays
// at any hour and date, how it picks, and its moods and scenes.
//
// The two built-in mixes show as playlists that cannot be edited but
// can be copied. The preview runs on the server with the engine a button
// press uses, for the draft as it stands.

import { button, iconButton, limitRange, monthDay, rangeInput, sceneThumb, toggleSwitch } from "../lib/controls.js";
import { windowProblem } from "../lib/areas.js";
import { clone, deepEqual } from "../lib/diff.js";
import { debounce, errorBox, field, h, replace, select } from "../lib/dom.js";
import { Folds } from "../lib/fold.js";
import { icon, moodIcon } from "../lib/icons.js";
import {
  DEFAULT_FIT,
  MAX_WEIGHT,
  MINUTES,
  MODES,
  SPREADS,
  clockText,
  dateText,
  dayAt,
  dayIndex,
  daysIn,
  emptyPlaylist,
  freeName,
  gapText,
  moodChances,
  nameProblem,
  percentText,
  reasonText,
  sceneIn,
  sceneKey,
  setMood,
  setScene,
  sortCandidates,
  summaryText,
  toggleMood,
  toggleScene,
  weightOf,
  whenText,
} from "../lib/playlists.js";
import { TimeChart } from "./time-chart.js";

const FALLBACK_ICON = "mdi:playlist-music";
const BUILTIN = "builtin:";
const DAY_TICKS = [0, 6, 12, 18].map((hour) => ({ at: hour / 24, text: clockText(hour * 60) }));
const MONTHS = ["Jan", "Apr", "Jul", "Oct"];

export class PlaylistsView {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h("div");
    this.key = "";
    this.at = {};
    this.area = "";
    this.whenOpen = new Set();
    this.folds = new Folds("playlists");
    this.simulateSoon = debounce(() => this.simulate(), 150);
    this.dayChart = new TimeChart({
      label: "Brightness and mood chances over the day",
      at: (i) => clockText(i * this.sim.day.step),
      onPick: (share) => this.moveTo({ minute: Math.floor((share * MINUTES) / 15) * 15 }),
    });
    this.yearChart = new TimeChart({
      label: "Brightness and mood chances over the year",
      at: (i) => `Week of ${dateText(this.sim.year.dates[i])}`,
      onPick: (share) => this.moveTo({ date: dayAt(this.year, Math.floor(share * daysIn(this.year))) }),
    });
  }

  isDirty() {
    return Boolean(this.draft) && !this.builtin && (this.isNew || this.name !== this.key || !deepEqual(this.draft, this.original));
  }

  discard() {
    if (this.isNew) this.key = "";
    this.load(this.key);
  }

  get builtin() {
    return this.key.startsWith(BUILTIN);
  }

  get builtins() {
    return this.data.playlist_builtins || {};
  }

  get records() {
    return this.data.playlists || {};
  }

  get year() {
    return Number((this.at.date || this.sim?.date || new Date().toISOString()).slice(0, 4));
  }

  narrow() {
    return Boolean(this.el.getRootNode()?.host?.hasAttribute?.("narrow"));
  }

  narrowChanged() {
    if (this.data) this.render();
  }

  async show() {
    if (!this.data) replace(this.el, h("div", { class: "loading" }, "Loading playlists…"));
    const editing = this.isDirty();
    try {
      [this.data, this.images] = await Promise.all([this.ctx.catalogue(), this.ctx.images().catch(() => null), this.ctx.pickers()]);
    } catch (err) {
      replace(this.el, errorBox(this.ctx.errorText(err)));
      return;
    }
    if (!editing) this.load(this.key || (this.narrow() ? "" : Object.keys(this.records)[0] || Object.keys(this.builtins).map((m) => BUILTIN + m)[0] || ""));
    this.render();
  }

  // --- The picked playlist ---

  load(key) {
    const record = key.startsWith(BUILTIN) ? this.builtins[key.slice(BUILTIN.length)]?.record : this.records[key];
    this.key = record ? key : "";
    this.isNew = false;
    this.original = record ? { ...emptyPlaylist(), brightness: null, ...clone(record) } : null;
    this.draft = clone(this.original);
    this.name = key.startsWith(BUILTIN) ? this.builtins[key.slice(BUILTIN.length)]?.title : this.key;
    this.error = "";
    this.sim = null;
    this.whenOpen.clear();
  }

  pick(key) {
    if (key === this.key && !this.isNew) return;
    if (this.isDirty() && !window.confirm("Discard unsaved changes?")) return;
    this.load(key);
    this.render();
  }

  start(record, name) {
    if (this.isDirty() && !window.confirm("Discard unsaved changes?")) return;
    this.load("");
    this.isNew = true;
    this.draft = { ...emptyPlaylist(), brightness: null, ...clone(record), modes: [] };
    this.name = freeName(name, Object.keys(this.records));
    this.render();
    this.nameEl?.select();
  }

  // A change to the draft. The preview follows a moment later.

  change(record) {
    this.draft = record;
    this.marks();
    for (const [mood, { note }] of Object.entries(this.rowEls || {})) note.textContent = this.moodNote(mood);
    this.simulateSoon();
  }

  // Put a redrawn part in place of the old one, with the focus on the same control.

  swap(old, next) {
    const active = this.el.getRootNode()?.activeElement;
    const controls = (el) => [...el.querySelectorAll("button, input, select")];
    const place = active ? controls(old).indexOf(active) : -1;
    const label = active?.getAttribute("aria-label");
    old.replaceWith(next);
    if (place >= 0) (controls(next).find((c) => label && c.getAttribute("aria-label") === label) || controls(next)[place])?.focus();
    return next;
  }

  marks() {
    if (this.saveEl) this.saveEl.disabled = !this.isDirty();
    if (this.undoEl) this.undoEl.disabled = !this.isDirty();
    if (this.shuffleEl) this.shuffleEl.disabled = this.isDirty();
  }

  async save() {
    const name = this.name.trim();
    const others = Object.keys(this.records).filter((k) => k !== this.key);
    const problem = nameProblem(name, others);
    if (problem) return this.fail(problem);

    // The view takes no input until the stored record is back, so no edit is lost.

    this.el.inert = true;
    try {
      await this.store(name);
    } finally {
      this.el.inert = false;
    }
  }

  async store(name) {
    try {
      await this.ctx.api.setRecord("playlists", name, this.draft);
      if (this.key && this.key !== name) await this.ctx.api.deleteRecord("playlists", this.key);
    } catch (err) {
      return this.fail(this.ctx.errorText(err));
    }
    this.ctx.invalidate();
    this.data = await this.ctx.catalogue();
    this.load(name);
    this.render();
    this.ctx.toast(`${name} saved`);
  }

  async remove() {
    if (!window.confirm(`Delete the playlist ${this.key}?`)) return;
    try {
      await this.ctx.api.deleteRecord("playlists", this.key);
    } catch (err) {
      return this.fail(this.ctx.errorText(err));
    }
    this.ctx.toast(`${this.key} deleted`);
    this.ctx.invalidate();
    this.load("");
    await this.show();
  }

  async shuffle() {
    this.shuffleEl.disabled = true;
    try {
      await this.ctx.api.playPlaylist(this.key, this.area);
      const live = (await this.ctx.api.areasState()).areas[this.area];
      this.ctx.toast(`${this.data.areas[this.area].name} now shows ${live.mood} / ${live.scene}`);
    } catch (err) {
      this.ctx.toast(this.ctx.errorText(err));
    }
    this.marks();
  }

  fail(text) {
    this.error = text;
    replace(this.errorEl, errorBox(text));
  }

  // --- Layout ---

  render() {
    const list = this.list();
    const detail = this.draft ? this.detail() : h("div", { class: "card muted" }, "Pick a playlist, or start a new one.");
    const picked = Boolean(this.draft);
    if (this.narrow()) replace(this.el, picked ? detail : list);
    else replace(this.el, h("div", { class: "split" }, list, detail));
    this.marks();
    if (picked) this.simulate();
  }

  list() {
    const row = (key, name, record, glyph, note) =>
      h(
        "li",
        null,
        h(
          "button",
          { class: "list-item", type: "button", "aria-current": String(!this.isNew && key === this.key), onclick: () => this.pick(key) },
          icon(glyph),
          h("span", { class: "grow" }, name, h("span", { class: "sub" }, summaryText(record))),
          note ? h("span", { class: "chip primary" }, note) : null,
        ),
      );
    const taken = new Set(Object.values(this.records).flatMap((r) => r.modes || []));
    const mine = Object.entries(this.records);
    const modeTitle = (mode) => MODES.find(([m]) => m === mode)?.[1] || mode;
    return h(
      "div",
      { class: "card" },
      h("div", { class: "row" }, button("New playlist", () => this.start(emptyPlaylist(), "New playlist"), "primary")),
      h("h3", { class: "group-title" }, "Your playlists"),
      mine.length
        ? h("ul", { class: "list" }, mine.map(([name, r]) => row(name, name, r, r.icon || FALLBACK_ICON, (r.modes || []).map(modeTitle).join(", "))))
        : h("p", { class: "muted" }, "None yet. Start a new one, or copy a built-in rule."),
      h("h3", { class: "group-title" }, "Built in"),
      h("ul", { class: "list" }, Object.entries(this.builtins).map(([mode, b]) => row(BUILTIN + mode, b.title, b.record, b.record.icon || FALLBACK_ICON, taken.has(mode) ? "" : modeTitle(mode)))),
    );
  }

  detail() {
    this.rulesEl = this.rules();
    this.mixEl = this.mix();
    return h("div", null, this.head(), this.preview(), this.rulesEl, this.mixEl, this.candidates());
  }

  head() {
    const areas = Object.entries(this.data.areas || {});
    if (!(this.area in (this.data.areas || {}))) this.area = areas[0]?.[0] || "";
    this.errorEl = h("div", null, errorBox(this.error));
    const back = this.narrow() ? button("Back", () => this.pick(""), "small") : null;
    if (this.builtin) {
      const mode = this.key.slice(BUILTIN.length);
      const holder = Object.entries(this.records).find(([, r]) => (r.modes || []).includes(mode))?.[0];
      return h(
        "div",
        { class: "card" },
        h("div", { class: "row spread" }, icon(this.draft.icon || FALLBACK_ICON), h("h2", { class: "grow" }, this.name), back),
        h("p", { class: "muted" }, holder ? `${holder} plays in place of this built-in mix. The mix still plays when ${holder} has nothing that fits.` : "This plays while no playlist stands in for it. Copy it to change it."),
        button("Copy to edit", () => this.start(this.draft, `${this.name} mix`), "primary"),
      );
    }
    this.nameEl = h("input", { type: "text", class: "grow", value: this.name, "aria-label": "Playlist name", oninput: (ev) => ((this.name = ev.target.value), this.marks()) });
    this.saveEl = button("Save", () => this.save(), "primary");
    this.undoEl = this.isNew ? null : button("Undo changes", () => (this.discard(), this.render()));
    this.shuffleEl = this.isNew ? null : button("Shuffle now", () => this.shuffle());
    return h(
      "div",
      { class: "card" },
      h("div", { class: "row" }, this.iconPick(), this.nameEl, back),
      this.errorEl,
      h(
        "div",
        { class: "row playlist-actions" },
        this.saveEl,
        this.undoEl,
        this.isNew ? button("Cancel", () => (this.load(""), this.show())) : button("Duplicate", () => this.start(this.draft, this.key)),
        this.isNew ? null : button("Delete", () => this.remove(), "danger"),
      ),
      this.isNew || !areas.length
        ? null
        : h(
            "div",
            { class: "row" },
            this.shuffleEl,
            h("span", { class: "muted" }, "in"),
            select(areas.map(([key, a]) => ({ value: key, text: a.name })), this.area, (key) => (this.area = key), { "aria-label": "Area to shuffle" }),
          ),
    );
  }

  iconPick() {
    if (!customElements.get("ha-icon-picker")) return icon(this.draft.icon || FALLBACK_ICON);
    const pick = h("ha-icon-picker", { "aria-label": "Playlist icon", class: "icon-pick" });
    pick.hass = this.ctx.hass();
    pick.value = this.draft.icon || "";
    pick.placeholder = FALLBACK_ICON;
    pick.addEventListener("value-changed", (ev) => {
      ev.stopPropagation();
      const { icon: _, ...rest } = this.draft;
      this.change(ev.detail.value ? { ...rest, icon: ev.detail.value } : rest);
    });
    return pick;
  }

  // --- Preview over time ---

  preview() {
    this.nowEl = button("Now", () => ((this.at = {}), this.simulate()), "small");
    this.momentEl = h("p", { class: "moment", "aria-live": "polite" }, "Working out what plays…");
    this.gapEl = h("div");
    const slide = (label, max, step, onInput) => {
      const readout = h("span", { class: "readout" });
      const range = h("input", { type: "range", min: 0, max, step, "aria-label": label, oninput: (ev) => onInput(Number(ev.target.value)) });
      return { range, readout, el: h("label", { class: "time-slide" }, h("span", null, label), range, readout) };
    };
    this.timeSlide = slide("Time", MINUTES - 15, 15, (v) => this.moveTo({ minute: v }));
    this.dateSlide = slide("Date", daysIn(this.year) - 1, 1, (v) => this.moveTo({ date: dayAt(this.year, v) }));
    return h(
      "div",
      { class: "card" },
      h("div", { class: "row spread" }, h("h2", { class: "grow" }, "What plays when"), this.nowEl),
      h("p", { class: "muted" }, "Move the time and the date, or click a chart. Nothing changes in the house."),
      this.timeSlide.el,
      this.dateSlide.el,
      this.momentEl,
      this.gapEl,
      this.dayChart.el,
      this.yearChart.el,
    );
  }

  // A picked hour keeps the date shown, and the other way round.

  moveTo(patch) {
    if (!this.sim) return;
    this.at = { date: this.sim.date, minute: Math.floor(this.sim.minute / 15) * 15, ...this.at, ...patch };
    this.slides(this.at.date, this.at.minute);
    this.simulateSoon();
  }

  slides(date, minute) {
    this.dateSlide.range.max = daysIn(Number(date.slice(0, 4))) - 1;
    this.timeSlide.range.value = minute;
    this.timeSlide.readout.textContent = clockText(minute);
    this.dateSlide.range.value = dayIndex(date);
    this.dateSlide.readout.textContent = dateText(date);
    this.dayChart.move(minute / MINUTES);
    this.yearChart.move((dayIndex(date) + 0.5) / daysIn(Number(date.slice(0, 4))));
  }

  // Only the newest answer draws, so a slow one never overwrites it.

  async simulate() {
    this.simulateSoon.cancel();
    if (!this.draft) return;
    const ticket = (this.ticket = {});
    let sim;
    try {
      sim = await this.ctx.api.simulate(this.draft, this.at);
    } catch (err) {
      if (this.ticket === ticket) this.momentEl.textContent = this.ctx.errorText(err);
      return;
    }
    if (this.ticket !== ticket) return;
    this.sim = sim;
    this.drawSim();
  }

  drawSim() {
    const { sim } = this;
    const now = !("minute" in this.at) && !("date" in this.at);
    const { moment } = sim;
    this.nowEl.disabled = now;
    const sun = sim.sun.sunrise === null || sim.sun.sunset === null ? "" : ` The sun rises at ${clockText(sim.sun.sunrise)} and sets at ${clockText(sim.sun.sunset)}.`;
    const aim = moment.target === null ? "" : ` It aims for ${Math.round(moment.target)}% brightness and takes ${Math.round(moment.low)} to ${Math.round(moment.high)}%.`;
    this.momentEl.textContent = `${now ? "Now, " : ""}${dateText(sim.date)} at ${clockText(sim.minute)}. ${moment.count} ${moment.count === 1 ? "scene" : "scenes"} can play.${aim}${sun}`;
    const gap = gapText(sim);
    const picks = this.builtin ? "" : " A button press then uses the built-in rule.";
    replace(this.gapEl, gap ? h("div", { class: "banner warning" }, `${gap}${(this.draft.modes || []).length ? picks : ""}`) : null);
    const marks = [["sunrise", "Sunrise"], ["sunset", "Sunset"]].filter(([k]) => sim.sun[k] !== null).map(([k, text]) => ({ at: sim.sun[k] / MINUTES, text }));
    const days = daysIn(Number(sim.date.slice(0, 4)));
    this.dayChart.draw(sim.day, { title: `Over the day on ${dateText(sim.date)}`, ticks: DAY_TICKS, marks, cursor: 0 });
    this.yearChart.draw(sim.year, {
      title: `Over the year at ${clockText(sim.minute)}`,
      ticks: MONTHS.map((text, i) => ({ at: dayIndex(`${sim.date.slice(0, 4)}-${String(i * 3 + 1).padStart(2, "0")}-01`) / days, text })),
      cursor: 0,
    });
    this.slides(sim.date, sim.minute);
    this.drawChances();
    this.drawCandidates();
  }

  // --- How it picks ---

  rules() {
    const locked = this.builtin;
    const { draft } = this;
    const fit = draft.brightness;
    const redraw = (record) => {
      this.change(record);
      this.rulesEl = this.swap(this.rulesEl, this.rules());
    };
    const holder = (mode) => Object.entries(this.records).find(([name, r]) => name !== this.key && (r.modes || []).includes(mode))?.[0];
    return h(
      "div",
      { class: "card" },
      h("h2", null, "How it picks"),
      h(
        "div",
        { class: "field" },
        h("span", { class: "field-label" }, "Odds"),
        h(
          "div",
          { class: "segments flush", role: "group", "aria-label": "Odds" },
          SPREADS.map(([value, text]) =>
            h("button", { class: "segment", type: "button", "aria-pressed": String(draft.spread === value), disabled: locked && draft.spread !== value, onclick: () => !locked && redraw({ ...this.draft, spread: value }) }, text),
          ),
        ),
        h("span", { class: "help" }, `${SPREADS.find(([v]) => v === draft.spread)?.[2]} Weights change the odds from there.`),
      ),
      h(
        "div",
        { class: "field" },
        toggleSwitch(Boolean(fit), (on) => redraw({ ...this.draft, brightness: on ? { ...(this.lastFit || DEFAULT_FIT) } : null }), "Match brightness to the sun", { disabled: locked }),
        h("span", { class: "help" }, "Plays only scenes about as bright as the time of day asks for. Adaptive scenes follow the sun by themselves, so they always fit."),
      ),
      fit
        ? h(
            "div",
            { class: "grid" },
            this.aimFields(fit, locked),
            field(
              "Fewest scenes",
              h("input", { type: "number", min: 1, max: 1000, step: 1, value: fit.min_pool, disabled: locked, onchange: (ev) => (ev.target.value = this.setFit("min_pool", ev.target.value, 1, 1000)) }),
              "The leeway widens until this many scenes fit.",
            ),
          )
        : null,
      locked
        ? null
        : h(
            "div",
            { class: "field" },
            h("span", { class: "field-label" }, "Plays for"),
            MODES.map(([mode, text, help]) => {
              const other = holder(mode);
              return h(
                "div",
                { class: "mode-row" },
                toggleSwitch((draft.modes || []).includes(mode), (on) => redraw({ ...this.draft, modes: MODES.map(([m]) => m).filter((m) => (m === mode ? on : (this.draft.modes || []).includes(m))) }), text),
                h("span", { class: "help" }, other ? `${help} ${other} has it now; saving this playlist takes it over.` : help),
              );
            }),
          ),
    );
  }

  // --- Moods and scenes ---

  mix() {
    this.rowEls = {};
    this.folds.reset();
    const moods = Object.entries(this.data.moods || {});
    const all = (on) => {
      let next = this.draft;
      for (const [mood] of moods) if (on !== mood in next.moods) next = toggleMood(next, mood, on);
      this.change(next);
      this.mixEl = this.swap(this.mixEl, this.mix());
      this.drawChances();
    };
    return h(
      "div",
      { class: "card" },
      h("div", { class: "row spread" }, h("h2", { class: "grow" }, "Moods and scenes"), this.builtin ? null : [button("All", () => all(true), "small"), button("None", () => all(false), "small")]),
      h("p", { class: "muted" }, "A weight of 2 comes up twice as often as 1. Open a mood to weigh or leave out single scenes. A seasonal mood plays in its season, unless you give it dates of its own."),
      moods.map(([mood, record]) => this.moodRow(mood, record)),
    );
  }

  // What sets a mood apart: its season, its own times, and scenes with entries of their own.

  moodNote(mood) {
    const record = this.data.moods[mood];
    const entry = this.draft.moods[mood];
    const own = (record.scenes || []).filter((s) => sceneKey(mood, s) in this.draft.scenes).length;
    const season = record.seasonal && entry && !entry.dates ? "Only in its season" : "";
    return [season, whenText(entry), own ? `${own} ${own === 1 ? "scene" : "scenes"} with ${own === 1 ? "its" : "their"} own setting` : ""].filter(Boolean).join(" · ");
  }

  moodRow(mood, record) {
    const entry = this.draft.moods[mood];
    const chance = h("span", { class: "readout chance" });
    const note = h("span", { class: "sub" }, this.moodNote(mood));
    this.rowEls[mood] = { chance, note };
    const redraw = (next) => {
      this.change(next);
      this.swap(row, this.moodRow(mood, record));
      this.drawChances();
    };
    const set = (patch) => setMood(this.draft, mood, { ...this.draft.moods[mood], ...patch });
    const row = this.folds.section({
      id: mood,
      tag: "h3",
      cls: "mix-row",
      byDefault: true,
      header: [
        moodIcon(mood, record),
        h("span", { class: "grow" }, mood, note),
        chance,
      ],
      aside: h(
        "span",
        { class: "row mix-controls" },
        entry ? this.weightBox(entry, `${mood} weight`, (weight) => this.change(set({ weight }))) : null,
        toggleSwitch(Boolean(entry), (on) => redraw(toggleMood(this.draft, mood, on)), null, { disabled: this.builtin, "aria-label": `${mood} in the mix` }),
      ),
      body: [
        entry && !this.builtin ? this.whenBlock(mood, entry, (patch) => redraw(set(patch))) : null,
        h("ul", { class: "list" }, (record.scenes || []).map((scene) => this.sceneRow(mood, scene))),
      ],
    });
    return row;
  }

  // Store one brightness setting, held to its reach. A blank keeps the last value, which it returns.

  setFit(key, raw, min, max) {
    const value = Math.round(Number(raw));
    const next = raw !== "" && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : this.draft.brightness[key];
    this.lastFit = { ...this.draft.brightness, [key]: next };
    this.change({ ...this.draft, brightness: { ...this.lastFit } });
    return next;
  }

  // The night and day aim on one slider, and the leeway. A mix that aims higher
  // at night than by day keeps a slider for each, as one slider cannot cross.

  aimFields(fit, locked) {
    const single = (key, label, min, help) => {
      const slider = rangeInput({
        value: fit[key],
        min,
        max: 100,
        disabled: locked,
        label,
        onCommit: (value) => {
          const kept = this.setFit(key, value ?? "", min, 100);
          slider.number.value = kept;
          slider.range.value = kept;
        },
      });
      return field(`${label} (%)`, slider, help);
    };
    const help = "The aim follows the sun from one to the other, so a winter evening is dimmer than a summer one.";
    const aim =
      fit.night > fit.day
        ? [single("night", "At solar midnight", 0, help), single("day", "At solar noon", 0, "")]
        : h(
            "div",
            { class: "field" },
            h("span", { class: "field-label" }, "Brightness to aim for"),
            limitRange({
              kind: "brightness",
              low: fit.night,
              high: fit.day,
              label: "Aim",
              disabled: locked,
              texts: { low: (v) => `Midnight ${v}%`, high: (v) => `Noon ${v}%` },
              onCommit: (side, value) => this.setFit(side === "low" ? "night" : "day", value, 0, 100),
            }),
            h("span", { class: "help" }, help),
          );
    return [aim, single("tolerance", "Leeway", 1, "How far a scene may be from the aim.")];
  }

  weightBox(entry, label, onChange) {
    let held = entry.weight;
    return h(
      "label",
      { class: "weight" },
      h("span", { "aria-hidden": "true" }, "×"),
      h("input", {
        type: "number",
        min: 0,
        max: MAX_WEIGHT,
        step: "any",
        value: entry.weight,
        disabled: this.builtin,
        "aria-label": label,
        onchange: (ev) => {
          const weight = weightOf(ev.target.value);
          if (weight === null) ev.target.value = held;
          else onChange((held = weight));
        },
      }),
    );
  }

  sceneRow(mood, scene) {
    const { draft } = this;
    const key = sceneKey(mood, scene);
    const own = draft.scenes[key];
    const on = sceneIn(draft, mood, scene);
    const info = this.images?.images?.[scene];
    const row = h("li", { class: on ? "mix-scene" : "mix-scene out" });
    const redraw = (next) => {
      this.change(next);
      this.swap(row, this.sceneRow(mood, scene));
    };
    const patched = (patch) => {
      const next = { weight: 1, ...this.draft.scenes[key], ...patch };
      const plain = next.weight === 1 && !next.dates && !next.hours && mood in this.draft.moods;
      return setScene(this.draft, mood, scene, plain ? null : next);
    };
    const set = (patch) => redraw(patched(patch));

    // A weight keeps the row in place, so a click that ends the edit still lands. Weight 0 takes the scene out.

    const weigh = (weight) => (weight ? this.change(patched({ weight })) : set({ weight }));
    const open = this.whenOpen.has(key);
    return (
      replace(
        row,
        h(
          "div",
          { class: "row" },
          sceneThumb(info ? this.ctx.api.imageUrl("thumb", scene, info.revision) : ""),
          h("span", { class: "grow" }, scene, whenText(own) ? h("span", { class: "help" }, whenText(own)) : null),
          on ? this.weightBox(own || { weight: 1 }, `${scene} weight`, weigh) : null,
          on && !this.builtin
            ? iconButton("mdi:calendar-clock", "When", () => (open ? this.whenOpen.delete(key) : this.whenOpen.add(key), this.swap(row, this.sceneRow(mood, scene))), "", { "aria-expanded": String(open), "aria-label": `When ${scene} plays` })
            : null,
          toggleSwitch(on, (next) => redraw(toggleScene(this.draft, mood, scene, next)), null, { disabled: this.builtin, "aria-label": `${scene} in the mix` }),
        ),
        on && open && !this.builtin ? this.whenBlock(scene, own || {}, set) : null,
      ),
      row
    );
  }

  // Dates and hours of one entry. Both ends must be set before it counts.

  whenBlock(name, entry, onChange) {
    const dates = { start: "", end: "", ...entry.dates };
    const hours = { start: "", end: "", ...entry.hours };
    const problem = h("span", { class: "field-error", role: "alert" });
    const changeDate = (side) => (value) => {
      dates[side] = value;
      const full = (v) => /^\d\d-\d\d$/.test(v);
      if (!dates.start && !dates.end) return entry.dates && onChange({ dates: null });
      if (!full(dates.start) || !full(dates.end)) return;
      const wrong = windowProblem(dates.start, dates.end);
      if (wrong) problem.textContent = wrong;
      else onChange({ dates: { ...dates } });
    };
    const changeHour = (side) => (ev) => {
      hours[side] = ev.target.value;
      if (!hours.start && !hours.end) return entry.hours && onChange({ hours: null });
      if (!hours.start || !hours.end) return;
      if (hours.start === hours.end) problem.textContent = "Start and end are the same time.";
      else onChange({ hours: { ...hours } });
    };
    const time = (side, text) => h("input", { type: "time", value: hours[side], "aria-label": `${name} ${text}`, onchange: changeHour(side) });
    return h(
      "div",
      { class: "when-block" },
      h("div", { class: "row" }, h("span", { class: "when-name" }, "Dates"), monthDay(dates.start, changeDate("start"), `${name} first day`), "to", monthDay(dates.end, changeDate("end"), `${name} last day`), entry.dates ? button("Clear", () => onChange({ dates: null }), "small") : null),
      h("div", { class: "row" }, h("span", { class: "when-name" }, "Hours"), time("start", "from"), "to", time("end", "until"), entry.hours ? button("Clear", () => onChange({ hours: null }), "small") : null),
      problem,
    );
  }

  drawChances() {
    if (!this.sim) return;
    const chances = moodChances(this.sim.moment.candidates);
    for (const [mood, { chance }] of Object.entries(this.rowEls)) chance.textContent = mood in chances ? percentText(chances[mood]) : "";
  }

  // --- Scenes at the chosen moment ---

  candidates() {
    this.candidatesEl = h("div", { class: "card" });
    return this.candidatesEl;
  }

  drawCandidates() {
    const { playing, resting } = sortCandidates(this.sim.moment.candidates);
    const level = (c) => (c.level === null ? (this.data.computed_moods?.includes(c.mood) ? "Adapts" : "–") : `${Math.round(c.level)}%`);
    const table = (rows, last, cell) =>
      h(
        "div",
        { class: "table-wrap" },
        h("table", null, h("thead", null, h("tr", null, ["Scene", "Mood", "Brightness", last].map((t) => h("th", null, t)))), h("tbody", null, rows.map((c) => h("tr", null, h("td", null, c.scene), h("td", null, c.mood), h("td", null, level(c)), h("td", null, cell(c)))))),
      );
    const folds = (this.listFolds ||= new Folds("playlists.scenes"));
    replace(
      this.candidatesEl,
      h("h2", null, `Scenes on ${dateText(this.sim.date)} at ${clockText(this.sim.minute)}`),
      h("p", { class: "muted" }, "The scene an area shows already is passed over while others fit."),
      folds.section({ id: "playing", tag: "h3", byDefault: true, header: h("span", { class: "grow" }, `Can play (${playing.length})`), body: playing.length ? table(playing, "Chance", (c) => percentText(c.chance)) : h("p", { class: "muted" }, "Nothing fits.") }),
      resting.length ? folds.section({ id: "resting", tag: "h3", byDefault: true, header: h("span", { class: "grow" }, `Cannot play now (${resting.length})`), body: table(resting, "Why", (c) => reasonText(c.state)) }) : null,
    );
  }
}
